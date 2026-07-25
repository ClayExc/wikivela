"""知识库状态接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from core.deps import get_metadata_store, get_vector_store
from core.metrics import runtime_metrics
from core.response import success_response
from models.document import KnowledgeBaseStats
from storage.metadata_store import MetadataStore
from vectorstore.chroma_store import VectorStoreManager

router = APIRouter()
MetadataStoreDep = Annotated[MetadataStore, Depends(get_metadata_store)]
VectorStoreDep = Annotated[VectorStoreManager, Depends(get_vector_store)]


@router.get("/stats", summary="知识库统计")
async def get_stats(
    metadata_store: MetadataStoreDep,
    vector_store: VectorStoreDep,
):
    """分别读取 SQLite 和 Chroma 统计，便于发现两边数据不一致。"""

    stats = await run_in_threadpool(metadata_store.get_stats)
    vector_count = await run_in_threadpool(vector_store.get_collection_stats)
    result = KnowledgeBaseStats(
        **stats.model_dump(exclude={"vector_count"}),
        vector_count=vector_count,
    )
    return success_response(result.model_dump())


@router.get("/runtime-metrics", summary="运行指标")
async def get_runtime_metrics():
    """返回当前单机进程的聚合运行状态，不包含用户输入或文档正文。"""

    return success_response(runtime_metrics.snapshot().model_dump())
