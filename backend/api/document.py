"""
文档管理接口
"""
from fastapi import APIRouter, UploadFile, File
from models.document import DocumentMeta
from services.document_service import document_service
from core.response import success_response

router = APIRouter()

@router.post("/upload", summary="上传文档")
async def upload_document(file: UploadFile = File(...)):
    content = await file.read()
    doc_meta = document_service.upload_document(file.filename, content)
    return success_response(doc_meta.model_dump(), message="上传成功")

@router.get("/list", summary="文档列表")
async def list_documents():
    docs = document_service.list_documents()
    return success_response({
        "total": len(docs),
        "list": [d.model_dump() for d in docs]
    })

@router.delete("/{doc_id}", summary="删除文档")
async def delete_document(doc_id: str):
    document_service.delete_document(doc_id)
    return success_response(message="删除成功")
