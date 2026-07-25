"""文档上传、列表和删除接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends, File, UploadFile
from starlette.concurrency import run_in_threadpool

from core.deps import get_document_service
from core.response import success_response
from services.document_service import DocumentService

router = APIRouter()
DocumentServiceDep = Annotated[DocumentService, Depends(get_document_service)]


@router.post("/upload", summary="上传文档")
async def upload_document(
    service: DocumentServiceDep,
    file: UploadFile = File(...),
):
    """传递 SpooledTemporaryFile 给线程池，避免把整个上传文件读进内存。"""

    try:
        doc_meta = await run_in_threadpool(
            service.upload_document,
            file.filename or "",
            file.file,
        )
        return success_response(
            doc_meta.model_dump(mode="json"),
            message="上传成功",
        )
    finally:
        await file.close()


@router.get("/list", summary="文档列表")
async def list_documents(service: DocumentServiceDep):
    docs = await run_in_threadpool(service.list_documents)
    return success_response({
        "total": len(docs),
        "list": [document.model_dump(mode="json") for document in docs],
    })


@router.delete("/{doc_id}", summary="删除文档")
async def delete_document(doc_id: str, service: DocumentServiceDep):
    await run_in_threadpool(service.delete_document, doc_id)
    return success_response(message="删除成功")
