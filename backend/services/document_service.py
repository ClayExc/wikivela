"""文档生命周期服务。"""

from __future__ import annotations

import hashlib
import io
import uuid
from pathlib import Path
from typing import BinaryIO, List, Union

from langchain_core.documents import Document
from loguru import logger

from cache.redis_coordinator import RedisCoordinator
from core.config import settings
from core.exceptions import (
    AppException,
    DocumentNotFoundError,
    DuplicateDocumentError,
    FileFormatError,
    FileTooLargeError,
)
from core.metrics import runtime_metrics
from document_processor.processor import DocumentProcessor
from models.document import DocumentMeta
from retriever.hybrid_retriever import HybridRetriever
from storage.metadata_store import MetadataStore
from vectorstore.chroma_store import VectorStoreManager


class DocumentService:
    """协调文件系统、文档处理、向量库、SQLite 和 BM25。"""

    def __init__(
        self,
        processor: DocumentProcessor,
        vector_store: VectorStoreManager,
        retriever: HybridRetriever,
        metadata_store: MetadataStore,
        redis_coordinator: RedisCoordinator | None = None,
    ):
        self.processor = processor
        self.vector_store = vector_store
        self.retriever = retriever
        self.metadata_store = metadata_store
        self.redis_coordinator = redis_coordinator

    @staticmethod
    def _sanitize_filename(filename: str) -> str:
        """移除客户端路径片段，避免目录穿越和无效文件名。"""

        if not filename:
            raise FileFormatError("文件名不能为空")

        normalized = filename.replace("\\", "/")
        safe_name = normalized.rsplit("/", 1)[-1].replace("\x00", "").strip()
        if safe_name in {"", ".", ".."}:
            raise FileFormatError("文件名无效")

        # Windows 常见文件系统单个名称上限为 255；为 UUID 前缀预留空间。
        if len(safe_name) > 180:
            path = Path(safe_name)
            safe_name = f"{path.stem[:160]}{path.suffix[:20]}"
        return safe_name

    @staticmethod
    def _as_stream(content: Union[bytes, BinaryIO]) -> BinaryIO:
        if isinstance(content, bytes):
            return io.BytesIO(content)
        return content

    def _save_upload(
        self,
        source: BinaryIO,
        save_path: Path,
    ) -> tuple[int, str]:
        """分块写入上传文件，同时执行大小限制和 MD5 计算。"""

        try:
            source.seek(0)
        except (AttributeError, OSError):
            pass

        total_size = 0
        digest = hashlib.md5()
        with save_path.open("xb") as destination:
            while True:
                block = source.read(settings.upload_buffer_size)
                if not block:
                    break
                total_size += len(block)
                if total_size > settings.max_file_size:
                    raise FileTooLargeError(
                        f"文件大小超过 {settings.max_file_size} 字节限制"
                    )
                digest.update(block)
                destination.write(block)

        return total_size, digest.hexdigest()

    @staticmethod
    def _annotate_chunks(
        chunks: List[Document],
        doc_id: str,
        filename: str,
        file_type: str,
    ) -> list[str]:
        """写入跨 SQLite/Chroma 共享的稳定 ID 和检索元数据。"""

        vector_ids: list[str] = []
        for index, chunk in enumerate(chunks):
            chunk_id = str(uuid.uuid4())
            vector_ids.append(chunk_id)
            chunk.metadata.update(
                {
                    "doc_id": doc_id,
                    "chunk_id": chunk_id,
                    "chunk_index": index,
                    "source": filename,
                    "file_type": file_type,
                }
            )
        return vector_ids

    def _upload_document_impl(
        self,
        filename: str,
        content: Union[bytes, BinaryIO],
    ) -> DocumentMeta:
        """上传、解析并索引文档，任一步失败都会尽可能回滚已写入资源。"""

        safe_filename = self._sanitize_filename(filename)
        file_ext = Path(safe_filename).suffix.lower().lstrip(".")
        if file_ext not in settings.allowed_extensions:
            raise FileFormatError(f"不支持的文件格式: {file_ext}")

        settings.ensure_directories()
        doc_id = str(uuid.uuid4())
        save_path = Path(settings.upload_dir) / f"{doc_id}_{safe_filename}"
        vector_ids: list[str] = []
        metadata_created = False

        try:
            file_size, file_md5 = self._save_upload(
                self._as_stream(content),
                save_path,
            )
            logger.info("文件已保存: {}, 大小: {} bytes", save_path, file_size)

            duplicate = self.metadata_store.find_document_by_md5(file_md5)
            if duplicate:
                raise DuplicateDocumentError(
                    f"相同内容的文档已存在: {duplicate.meta.doc_id}"
                )

            doc_meta = DocumentMeta(
                doc_id=doc_id,
                filename=safe_filename,
                file_type=file_ext,
                file_size=file_size,
                chunk_count=0,
                status="processing",
                md5=file_md5
            )
            if not self.metadata_store.create_document(doc_meta, str(save_path)):
                duplicate = self.metadata_store.find_document_by_md5(file_md5)
                duplicate_id = duplicate.meta.doc_id if duplicate else "unknown"
                raise DuplicateDocumentError(
                    f"相同内容的文档已存在: {duplicate_id}"
                )
            metadata_created = True

            chunks = self.processor.process_file(str(save_path), safe_filename)
            vector_ids = self._annotate_chunks(
                chunks,
                doc_id,
                safe_filename,
                file_ext,
            )
            self.vector_store.add_documents(chunks, ids=vector_ids)
            self.metadata_store.mark_document_ready(doc_id, chunks, vector_ids)

            # BM25 是可重建的派生数据。更新失败不回滚已持久化的文档，重启即可恢复。
            try:
                self.retriever.add_documents(chunks)
            except Exception:
                logger.exception("BM25 增量重建失败，将在下次启动时恢复")

            stored = self.metadata_store.get_document(doc_id)
            if stored is None:
                raise RuntimeError(f"文档入库后无法读取元数据: {doc_id}")
            logger.info(
                "文档处理完成: {}, doc_id={}, chunks={}",
                safe_filename,
                doc_id,
                len(chunks),
            )
            runtime_metrics.document_uploaded()
            return stored.meta
        except Exception as exc:
            # 如果 Chroma 写入成功而 SQLite 更新失败，显式向量 ID 使补偿删除可行。
            if vector_ids:
                try:
                    self.vector_store.delete(vector_ids)
                except Exception:
                    logger.exception("回滚向量失败: doc_id={}", doc_id)
            if metadata_created:
                try:
                    self.metadata_store.delete_document(doc_id)
                except Exception:
                    logger.exception("回滚元数据失败: doc_id={}", doc_id)
            try:
                save_path.unlink(missing_ok=True)
            except OSError:
                logger.exception("回滚上传文件失败: {}", save_path)

            logger.error("文档处理失败: {}", exc)
            if isinstance(exc, AppException):
                raise
            raise

    def upload_document(
        self,
        filename: str,
        content: Union[bytes, BinaryIO],
    ) -> DocumentMeta:
        """上传文档，并避免多个 Worker 同时处理同名资源。"""

        if self.redis_coordinator is None:
            return self._upload_document_impl(filename, content)
        safe_filename = self._sanitize_filename(filename)
        lock_name = hashlib.sha256(
            safe_filename.casefold().encode("utf-8")
        ).hexdigest()
        with self.redis_coordinator.distributed_lock(
            f"upload:{lock_name}"
        ):
            return self._upload_document_impl(safe_filename, content)

    def list_documents(self) -> List[DocumentMeta]:
        """从 SQLite 获取跨重启持久化的文档列表。"""

        return self.metadata_store.list_documents()

    def _delete_document_impl(self, doc_id: str) -> None:
        """删除向量、元数据、BM25 分块和原始文件。"""

        stored = self.metadata_store.get_document(doc_id)
        if stored is None:
            raise DocumentNotFoundError(f"文档不存在: {doc_id}")

        vector_ids = self.metadata_store.get_vector_ids(doc_id)
        self.vector_store.delete(vector_ids)

        if not self.metadata_store.delete_document(doc_id):
            raise DocumentNotFoundError(f"文档不存在: {doc_id}")
        self.retriever.remove_document(doc_id)

        try:
            Path(stored.save_path).unlink(missing_ok=True)
        except OSError:
            # 文件是原始归档，不影响已经完成的知识库删除语义。
            logger.exception("原始文件删除失败，需人工清理: {}", stored.save_path)
        logger.info(f"文档已删除: {doc_id}")
        runtime_metrics.document_deleted()

    def delete_document(self, doc_id: str) -> None:
        """删除文档；分布式锁防止并发请求重复删除同一资源。"""

        if self.redis_coordinator is None:
            self._delete_document_impl(doc_id)
            return
        with self.redis_coordinator.distributed_lock(
            f"document:{doc_id}"
        ):
            self._delete_document_impl(doc_id)
