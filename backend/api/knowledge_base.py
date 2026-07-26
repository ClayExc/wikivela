"""知识库状态接口。"""

from typing import Annotated

from fastapi import APIRouter, Depends
from starlette.concurrency import run_in_threadpool

from core.deps import get_metadata_store, get_vector_store
from core.metrics import runtime_metrics
from core.response import success_response
from models.document import KnowledgeBaseStats
from models.quality import KnowledgeBaseIntegrity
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


@router.get("/quality-stats", summary="问答质量统计")
async def get_quality_stats(metadata_store: MetadataStoreDep):
    """返回匿名聚合质量数据，不包含问题、答案或来源正文。"""

    result = await run_in_threadpool(metadata_store.get_quality_stats)
    return success_response(result.model_dump(mode="json"))


@router.get("/integrity", summary="知识库一致性检查")
async def get_integrity(
    metadata_store: MetadataStoreDep,
    vector_store: VectorStoreDep,
):
    """只读比较 SQLite 分块、Chroma 向量和原始文件是否一致。"""

    counts = await run_in_threadpool(metadata_store.get_integrity_counts)
    vector_count = await run_in_threadpool(vector_store.get_collection_stats)
    issues: list[str] = []
    if counts["orphan_chunks"]:
        issues.append(f"发现 {counts['orphan_chunks']} 个孤立分块")
    if counts["missing_source_files"]:
        issues.append(f"发现 {counts['missing_source_files']} 个原始文件缺失")
    if counts["sqlite_chunks"] != vector_count:
        issues.append(
            "SQLite 分块数与 Chroma 向量数不一致："
            f"{counts['sqlite_chunks']} / {vector_count}"
        )
    result = KnowledgeBaseIntegrity(
        **counts,
        vector_count=vector_count,
        consistent=not issues,
        issues=issues,
    )
    return success_response(result.model_dump())
