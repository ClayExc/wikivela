"""把旧版“只有 Chroma、没有 SQLite”的分块映射导入新元数据仓储。

默认只预览，不写数据库。确认分组结果后运行：

    python scripts/migrate_legacy_chroma.py --apply

该脚本不重新计算向量，也不修改 Chroma 内容；它复用现有 vector ID，按 ``source``
元数据把分块归并为文档。迁移完成后重启服务，BM25 会从 SQLite 自动重建。
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "backend"))

import chromadb
from chromadb.errors import NotFoundError
from langchain_core.documents import Document

from core.config import settings
from models.document import DocumentMeta
from storage.metadata_store import MetadataStore


def find_source_file(source: str) -> Path | None:
    """在上传目录中查找原文件或旧版 UUID 前缀文件。"""

    upload_dir = Path(settings.upload_dir)
    candidates = [
        path
        for path in upload_dir.glob("*")
        if path.is_file()
        and (path.name == source or path.name.endswith(f"_{source}"))
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def file_md5(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def load_legacy_groups() -> dict[str, list[dict[str, Any]]]:
    """读取 Chroma，并按来源文件名分组。"""

    client = chromadb.PersistentClient(path=settings.chroma_persist_dir)
    try:
        collection = client.get_collection(settings.chroma_collection_name)
    except NotFoundError:
        return {}

    result = collection.get(include=["documents", "metadatas"])
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    ids = result.get("ids") or []
    documents = result.get("documents") or []
    metadatas = result.get("metadatas") or []
    for index, vector_id in enumerate(ids):
        metadata = dict(metadatas[index] or {})
        source = str(metadata.get("source") or "legacy-unknown.txt")
        groups[source].append(
            {
                "vector_id": vector_id,
                "content": documents[index] or "",
                "metadata": metadata,
            }
        )
    return dict(groups)


def migrate(apply: bool) -> int:
    settings.ensure_directories()
    groups = load_legacy_groups()
    if not groups:
        print("未发现可迁移的 Chroma 分块。")
        return 0

    store = MetadataStore(settings.sqlite_db_path)
    store.initialize()
    print(f"发现 {len(groups)} 个来源文件：")

    migrated = 0
    for source, records in sorted(groups.items()):
        source_file = find_source_file(source)
        size = source_file.stat().st_size if source_file else 0
        digest = file_md5(source_file) if source_file else None
        print(
            f"- {source}: chunks={len(records)}, "
            f"file={'found' if source_file else 'missing'}"
        )
        if not apply:
            continue
        if digest and store.find_document_by_md5(digest):
            print("  跳过：SQLite 中已有相同内容")
            continue

        doc_id = str(uuid.uuid4())
        fallback_path = Path(settings.upload_dir) / f"{doc_id}_{Path(source).name}"
        meta = DocumentMeta(
            doc_id=doc_id,
            filename=Path(source).name,
            file_type=Path(source).suffix.lower().lstrip(".") or "txt",
            file_size=size,
            upload_time=datetime.now(timezone.utc),
            md5=digest,
        )
        if not store.create_document(
            meta,
            str(source_file or fallback_path),
        ):
            print("  跳过：MD5 唯一约束冲突")
            continue

        chunks = []
        vector_ids = []
        for index, record in enumerate(records):
            vector_id = str(record["vector_id"])
            metadata = dict(record["metadata"])
            metadata.update(
                {
                    "doc_id": doc_id,
                    "chunk_id": vector_id,
                    "chunk_index": index,
                    "source": Path(source).name,
                }
            )
            chunks.append(
                Document(
                    page_content=record["content"],
                    metadata=metadata,
                )
            )
            vector_ids.append(vector_id)
        store.mark_document_ready(doc_id, chunks, vector_ids)
        migrated += 1

    if apply:
        print(f"迁移完成：新增 {migrated} 个文档。请重启服务。")
    else:
        print("当前为预览模式；添加 --apply 后才会写入 SQLite。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="迁移旧版 Chroma 元数据")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="确认执行 SQLite 写入；默认仅预览",
    )
    args = parser.parse_args()
    return migrate(args.apply)


if __name__ == "__main__":
    raise SystemExit(main())
