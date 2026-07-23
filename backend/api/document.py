"""
文档管理接口
"""
from fastapi import APIRouter, UploadFile, File
from typing import List
import os
from pathlib import Path

from core.config import settings

router = APIRouter()


@router.post("/upload")
async def upload_document(file: UploadFile = File(...)):
    """
    上传文档并加入知识库
    支持格式: PDF, DOCX, PPTX, XLSX, MD, TXT
    """
    # 确保上传目录存在
    upload_dir = Path(settings.upload_dir)
    upload_dir.mkdir(parents=True, exist_ok=True)

    # 保存文件
    file_path = upload_dir / file.filename
    with open(file_path, "wb") as f:
        content = await file.read()
        f.write(content)

    # TODO: 调用文档解析模块进行分块和向量化

    return {
        "filename": file.filename,
        "size": len(content),
        "status": "uploaded",
        "message": "文件上传成功，待处理"
    }


@router.get("/list")
async def list_documents():
    """获取知识库文档列表"""
    # TODO: 从数据库或向量库获取文档列表
    upload_dir = Path(settings.upload_dir)
    if not upload_dir.exists():
        return {"documents": []}

    files = []
    for f in upload_dir.iterdir():
        if f.is_file():
            files.append({
                "name": f.name,
                "size": f.stat().st_size,
                "created": f.stat().st_ctime
            })

    return {"documents": files}


@router.delete("/{doc_id}")
async def delete_document(doc_id: str):
    """删除指定文档及其向量数据"""
    # TODO: 实现文档删除逻辑
    return {"status": "success", "message": f"文档 {doc_id} 删除成功（待实现）"}
