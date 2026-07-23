"""
文档管理接口
"""
import os
import uuid
from pathlib import Path
from fastapi import APIRouter, UploadFile, File, HTTPException
from pydantic import BaseModel
from typing import List, Optional
from loguru import logger

from core.config import settings
from core.response import success_response
from core.deps import doc_processor, vector_store

router = APIRouter()

# 内存中保存文档元数据（后续换成SQLite）
documents_meta = {}


class DocumentInfo(BaseModel):
    doc_id: str
    filename: str
    file_size: int
    chunk_count: int
    upload_time: str


@router.post("/upload", summary="上传文档")
async def upload_document(file: UploadFile = File(...)):
    """上传文档并建立索引"""
    # 检查文件大小
    file_size = 0
    file_ext = Path(file.filename).suffix.lower().lstrip(".")

    if file_ext not in settings.allowed_extensions:
        from core.exceptions import FileFormatError
        raise FileFormatError(f"不支持的文件格式: {file_ext}")

    # 保存文件
    doc_id = str(uuid.uuid4())
    safe_filename = f"{doc_id}_{file.filename}"
    save_path = Path(settings.upload_dir) / safe_filename

    content = await file.read()
    file_size = len(content)

    if file_size > settings.max_file_size:
        from core.exceptions import FileTooLargeError
        raise FileTooLargeError(f"文件大小超过限制: {file_size} > {settings.max_file_size}")

    with open(save_path, "wb") as f:
        f.write(content)

    logger.info(f"文件已保存: {save_path}, 大小: {file_size} bytes")

    # 处理文档
    try:
        chunks = doc_processor.process_file(str(save_path), file.filename)
        # 添加到向量库
        vector_store.add_documents(chunks)

        # 保存元数据
        from datetime import datetime
        doc_info = DocumentInfo(
            doc_id=doc_id,
            filename=file.filename,
            file_size=file_size,
            chunk_count=len(chunks),
            upload_time=datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        )
        documents_meta[doc_id] = {
            "info": doc_info,
            "save_path": str(save_path),
            "chunk_ids": [chunk.metadata.get("chunk_id") for chunk in chunks]
        }

        return success_response(doc_info.model_dump(), message="上传成功")
    except Exception as e:
        # 处理失败删除文件
        if save_path.exists():
            os.remove(save_path)
        logger.error(f"文档处理失败: {str(e)}")
        raise


@router.get("/list", summary="获取文档列表")
async def list_documents():
    """获取所有已上传文档"""
    doc_list = [meta["info"].model_dump() for meta in documents_meta.values()]
    return success_response({
        "total": len(doc_list),
        "list": doc_list
    })


@router.delete("/{doc_id}", summary="删除文档")
async def delete_document(doc_id: str):
    """删除指定文档"""
    if doc_id not in documents_meta:
        from core.exceptions import DocumentNotFoundError
        raise DocumentNotFoundError(f"文档不存在: {doc_id}")

    doc_meta = documents_meta[doc_id]

    # 删除文件
    save_path = Path(doc_meta["save_path"])
    if save_path.exists():
        os.remove(save_path)

    # 从向量库删除（简化版，后续完善）
    # vector_store.delete(doc_meta["chunk_ids"])

    # 删除元数据
    del documents_meta[doc_id]

    return success_response(message="删除成功")
