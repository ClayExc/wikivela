"""BM25 + 稠密向量 + 加权 RRF + 可选 Reranker 的混合检索器。"""

from __future__ import annotations

import hashlib
import json
from collections import OrderedDict
from copy import deepcopy
from concurrent.futures import (
    ThreadPoolExecutor,
    TimeoutError as FuturesTimeoutError,
)
from time import monotonic, perf_counter
from threading import RLock
from typing import Callable, List, Optional, Sequence

import jieba
from langchain_core.documents import Document
from loguru import logger
from rank_bm25 import BM25Okapi

from core.config import settings
from core.metrics import runtime_metrics
from cache.redis_coordinator import RedisCoordinator
from models.retrieval import (
    ContextSelectionStats,
    RankedDocument,
    RetrievalMode,
    RetrievalOutcome,
    RetrievalTimings,
)
from vectorstore.chroma_store import VectorStoreManager
from .reranker import BGEReranker


class HybridRetriever:
    """维护内存 BM25，并与持久化 Chroma 检索结果融合。"""

    def __init__(
        self,
        vector_store_factory: Callable[[], VectorStoreManager],
        redis_coordinator: RedisCoordinator | None = None,
        corpus_loader: Callable[[], List[Document]] | None = None,
    ):
        self._vector_store_factory = vector_store_factory
        self.redis_coordinator = redis_coordinator
        self._corpus_loader = corpus_loader
        self.top_k = settings.retrieve_top_k
        self.final_top_k = settings.rerank_top_k
        self.rerank_candidate_k = settings.rerank_candidate_k
        self.rrf_k = settings.rrf_k
        self.dense_weight = settings.dense_rrf_weight
        self.sparse_weight = settings.sparse_rrf_weight
        self.context_compression_enabled = settings.context_compression_enabled
        self.context_dedup_threshold = settings.context_dedup_threshold
        self.context_max_chunks_per_document = (
            settings.context_max_chunks_per_document
        )
        self.bm25: Optional[BM25Okapi] = None
        self.documents: List[Document] = []
        self.reranker: Optional[BGEReranker] = None
        self._lock = RLock()
        self._reranker_lock = RLock()
        self._cache_lock = RLock()
        self._cache: OrderedDict[tuple, tuple[float, RetrievalOutcome]] = (
            OrderedDict()
        )
        self._corpus_revision = 0
        self._executor = ThreadPoolExecutor(
            max_workers=2,
            thread_name_prefix="hybrid-retrieve",
        )
        # 精排使用独立单线程，避免大型 CrossEncoder 抢占 Dense/BM25 检索线程。
        # 单线程也能阻止多个相同请求同时把 CPU 和内存压满。
        self._reranker_executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix="hybrid-rerank",
        )
        self._reranker_disabled_until = 0.0

    @property
    def vector_store_manager(self) -> VectorStoreManager:
        """第一次稠密检索时才触发 Embedding/Chroma 初始化。"""

        return self._vector_store_factory()

    def _init_reranker(self) -> None:
        """线程安全地延迟初始化体积较大的 Reranker。"""

        if self.reranker is not None:
            return
        with self._reranker_lock:
            if self.reranker is None:
                self.reranker = BGEReranker()

    @staticmethod
    def _tokenize(text: str) -> list[str]:
        """中文分词并过滤空白 token。"""

        return [token for token in jieba.cut(text) if token.strip()]

    @staticmethod
    def _document_key(document: Document) -> str:
        """优先使用稳定 chunk_id，旧数据回退到内容摘要。"""

        chunk_id = str(document.metadata.get("chunk_id") or "")
        if chunk_id:
            return chunk_id
        raw_key = (
            f"{document.metadata.get('source', '')}|"
            f"{document.metadata.get('page', '')}|"
            f"{document.page_content}"
        )
        return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()

    @staticmethod
    def _where_filter(
        allowed_doc_ids: Optional[Sequence[str]],
    ) -> Optional[dict]:
        """把统一 doc_id 白名单转换为 Chroma where 表达式。"""

        if allowed_doc_ids is None:
            return None
        doc_ids = list(dict.fromkeys(allowed_doc_ids))
        if not doc_ids:
            return None
        if len(doc_ids) == 1:
            return {"doc_id": doc_ids[0]}
        return {"doc_id": {"$in": doc_ids}}

    def build_index(
        self,
        documents: List[Document],
        *,
        publish_change: bool = False,
        external_version: int | None = None,
    ) -> None:
        """从 SQLite 恢复的全部分块重建 BM25 索引。"""

        with self._lock:
            self.documents = list(documents)
            if not self.documents:
                self.bm25 = None
            else:
                tokenized_corpus = [
                    self._tokenize(doc.page_content) for doc in self.documents
                ]
                self.bm25 = BM25Okapi(tokenized_corpus)
        # 任何语料变化都会让既有候选失效。即使新语料为空也必须清缓存，
        # 否则删除最后一篇文档后仍可能返回旧答案。
        self._invalidate_cache(
            publish_change=publish_change,
            external_version=external_version,
        )

    def _invalidate_cache(
        self,
        *,
        publish_change: bool = False,
        external_version: int | None = None,
    ) -> None:
        """清空本地缓存，并按需发布或接收跨 Worker 语料版本。"""

        with self._cache_lock:
            if external_version is not None:
                self._corpus_revision = external_version
            elif publish_change and self.redis_coordinator is not None:
                remote_version = self.redis_coordinator.bump_corpus_version()
                self._corpus_revision = (
                    remote_version
                    if remote_version > 0
                    else self._corpus_revision + 1
                )
            else:
                remote_version = (
                    self.redis_coordinator.ensure_corpus_version()
                    if self.redis_coordinator is not None
                    else 0
                )
                self._corpus_revision = (
                    remote_version
                    if remote_version > 0
                    else self._corpus_revision + 1
                )
            self._cache.clear()

    def _ensure_corpus_current(self) -> None:
        """查询前检查 Redis 语料版本，必要时从 SQLite 重建当前 Worker 的 BM25。"""

        if self.redis_coordinator is None or self._corpus_loader is None:
            return
        remote_version = self.redis_coordinator.get_corpus_version()
        if remote_version <= 0 or remote_version == self._corpus_revision:
            return
        logger.info(
            "检测到跨 Worker 语料变更，重建 BM25: local={}, remote={}",
            self._corpus_revision,
            remote_version,
        )
        self.build_index(
            self._corpus_loader(),
            external_version=remote_version,
        )

    def _cache_key(
        self,
        query: str,
        mode: RetrievalMode,
        allowed_doc_ids: Optional[Sequence[str]],
    ) -> tuple:
        """构造包含过滤范围与检索参数的稳定缓存键。"""

        scope = (
            None
            if allowed_doc_ids is None
            else tuple(sorted(set(allowed_doc_ids)))
        )
        return (
            self._corpus_revision,
            query.strip(),
            mode,
            scope,
            self.top_k,
            self.final_top_k,
            self.rerank_candidate_k,
            self.rrf_k,
            self.dense_weight,
            self.sparse_weight,
            self.context_compression_enabled,
            self.context_dedup_threshold,
            self.context_max_chunks_per_document,
        )

    def _get_cached(self, key: tuple) -> Optional[RetrievalOutcome]:
        """读取未过期结果；深拷贝避免 final_rank 等字段被调用方修改。"""

        lookup_start = perf_counter()
        with self._cache_lock:
            cached = self._cache.get(key)
            if cached is None:
                return None
            created_at, outcome = cached
            if monotonic() - created_at > settings.cache_ttl:
                self._cache.pop(key, None)
                return None
            self._cache.move_to_end(key)
            result = deepcopy(outcome)
        # 命中时阶段并未重新执行，返回本次缓存读取耗时，避免把首次检索延迟
        # 错记到运行指标和前端调试面板。
        result.timings = RetrievalTimings(
            cache_hit=True,
            rerank_applied=result.mode == "hybrid_rerank",
            total_ms=(perf_counter() - lookup_start) * 1000,
        )
        return result

    @staticmethod
    def _serialize_document(document: Document) -> dict:
        return {
            "page_content": document.page_content,
            "metadata": document.metadata,
        }

    @staticmethod
    def _deserialize_document(payload: dict) -> Document:
        return Document(
            page_content=str(payload["page_content"]),
            metadata=dict(payload.get("metadata") or {}),
        )

    @classmethod
    def _serialize_outcome(cls, outcome: RetrievalOutcome) -> dict:
        return {
            "query": outcome.query,
            "mode": outcome.mode,
            "documents": [
                cls._serialize_document(document)
                for document in outcome.documents
            ],
            "candidates": [
                {
                    "document": cls._serialize_document(candidate.document),
                    "dense_rank": candidate.dense_rank,
                    "dense_distance": candidate.dense_distance,
                    "bm25_rank": candidate.bm25_rank,
                    "bm25_score": candidate.bm25_score,
                    "rrf_score": candidate.rrf_score,
                    "rerank_score": candidate.rerank_score,
                    "final_rank": candidate.final_rank,
                }
                for candidate in outcome.candidates
            ],
            "timings": outcome.timings.model_dump(),
            "context_selection": outcome.context_selection.model_dump(),
        }

    @classmethod
    def _deserialize_outcome(cls, payload: dict) -> RetrievalOutcome:
        return RetrievalOutcome(
            query=str(payload["query"]),
            mode=payload["mode"],
            documents=[
                cls._deserialize_document(document)
                for document in payload.get("documents", [])
            ],
            candidates=[
                RankedDocument(
                    document=cls._deserialize_document(item["document"]),
                    dense_rank=item.get("dense_rank"),
                    dense_distance=item.get("dense_distance"),
                    bm25_rank=item.get("bm25_rank"),
                    bm25_score=item.get("bm25_score"),
                    rrf_score=item.get("rrf_score"),
                    rerank_score=item.get("rerank_score"),
                    final_rank=item.get("final_rank"),
                )
                for item in payload.get("candidates", [])
            ],
            timings=RetrievalTimings.model_validate(
                payload.get("timings") or {}
            ),
            context_selection=ContextSelectionStats.model_validate(
                payload.get("context_selection") or {}
            ),
        )

    @staticmethod
    def _distributed_cache_key(key: tuple) -> str:
        serialized = json.dumps(
            key,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        digest = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        return f"retrieval:{digest}"

    def _get_distributed_cached(
        self,
        key: tuple,
    ) -> Optional[RetrievalOutcome]:
        if self.redis_coordinator is None:
            return None
        lookup_start = perf_counter()
        payload = self.redis_coordinator.get_json(
            self._distributed_cache_key(key)
        )
        if payload is None:
            return None
        try:
            result = self._deserialize_outcome(payload)
        except Exception:
            self.redis_coordinator.delete(
                self._distributed_cache_key(key)
            )
            return None
        result.timings = RetrievalTimings(
            cache_hit=True,
            rerank_applied=result.mode == "hybrid_rerank",
            total_ms=(perf_counter() - lookup_start) * 1000,
        )
        # 回填本地 LRU，后续相同请求不再产生 Redis 网络往返。
        with self._cache_lock:
            self._cache[key] = (monotonic(), deepcopy(result))
        return result

    def _put_cached(self, key: tuple, outcome: RetrievalOutcome) -> None:
        """写入有限 LRU 缓存，防止长期运行时无界增长。"""

        with self._cache_lock:
            self._cache[key] = (monotonic(), deepcopy(outcome))
            self._cache.move_to_end(key)
            while len(self._cache) > settings.cache_max_entries:
                self._cache.popitem(last=False)
        if self.redis_coordinator is not None:
            self.redis_coordinator.set_json(
                self._distributed_cache_key(key),
                self._serialize_outcome(outcome),
                ttl=settings.redis_cache_ttl,
            )

    def add_documents(self, documents: List[Document]) -> None:
        """添加分块后重建索引。

        ``rank_bm25`` 不支持真正增量更新；当前单机规模下重建简单且可预测。
        """

        with self._lock:
            combined = list(self.documents) + list(documents)
        self.build_index(combined, publish_change=True)

    def remove_document(self, doc_id: str) -> None:
        """删除指定文档的全部 BM25 分块。"""

        with self._lock:
            remaining = [
                document
                for document in self.documents
                if document.metadata.get("doc_id") != doc_id
            ]
        self.build_index(remaining, publish_change=True)

    def dense_retrieve_scored(
        self,
        query: str,
        k: Optional[int] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> List[RankedDocument]:
        """稠密检索并保留 Chroma 距离和排名。"""

        if allowed_doc_ids is not None and not allowed_doc_ids:
            return []
        results = self.vector_store_manager.similarity_search_with_score(
            query,
            k=k or self.top_k,
            where_filter=self._where_filter(allowed_doc_ids),
        )
        return [
            RankedDocument(
                document=document,
                dense_rank=rank,
                dense_distance=float(distance),
            )
            for rank, (document, distance) in enumerate(results, start=1)
        ]

    def dense_retrieve(
        self,
        query: str,
        k: Optional[int] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> List[Document]:
        """兼容旧调用方的稠密检索接口。"""

        return [
            item.document
            for item in self.dense_retrieve_scored(
                query,
                k=k,
                allowed_doc_ids=allowed_doc_ids,
            )
        ]

    def bm25_retrieve_scored(
        self,
        query: str,
        k: Optional[int] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> List[RankedDocument]:
        """BM25 检索并保留原始分数、排名及 doc_id 过滤语义。"""

        with self._lock:
            bm25 = self.bm25
            documents = list(self.documents)
        if bm25 is None:
            return []

        tokenized_query = self._tokenize(query)
        if not tokenized_query:
            return []

        allowed = set(allowed_doc_ids) if allowed_doc_ids is not None else None
        scores = bm25.get_scores(tokenized_query)
        ranked = sorted(
            (
                (index, float(score))
                for index, score in enumerate(scores)
                if score > 0
                and (
                    allowed is None
                    or str(documents[index].metadata.get("doc_id") or "") in allowed
                )
            ),
            key=lambda item: item[1],
            reverse=True,
        )
        return [
            RankedDocument(
                document=documents[index],
                bm25_rank=rank,
                bm25_score=score,
            )
            for rank, (index, score) in enumerate(
                ranked[: k or self.top_k],
                start=1,
            )
        ]

    def bm25_retrieve(
        self,
        query: str,
        k: Optional[int] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> List[Document]:
        """兼容旧调用方的 BM25 文档列表接口。"""

        return [
            item.document
            for item in self.bm25_retrieve_scored(
                query,
                k=k,
                allowed_doc_ids=allowed_doc_ids,
            )
        ]

    def sparse_retrieve(
        self,
        query: str,
        k: Optional[int] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> List[Document]:
        """稀疏检索别名。"""

        return self.bm25_retrieve(query, k, allowed_doc_ids)

    def _rrf_fusion_scored(
        self,
        dense_results: List[RankedDocument],
        sparse_results: List[RankedDocument],
    ) -> List[RankedDocument]:
        """融合两路排名，并保留每一路的原始观测值。"""

        merged: dict[str, RankedDocument] = {}
        for results, weight in (
            (dense_results, self.dense_weight),
            (sparse_results, self.sparse_weight),
        ):
            for item in results:
                key = self._document_key(item.document)
                candidate = merged.get(key)
                if candidate is None:
                    candidate = RankedDocument(document=item.document, rrf_score=0.0)
                    merged[key] = candidate

                if item.dense_rank is not None:
                    candidate.dense_rank = item.dense_rank
                    candidate.dense_distance = item.dense_distance
                    rank = item.dense_rank
                else:
                    candidate.bm25_rank = item.bm25_rank
                    candidate.bm25_score = item.bm25_score
                    rank = item.bm25_rank

                if rank is not None:
                    candidate.rrf_score = (candidate.rrf_score or 0.0) + (
                        weight / (self.rrf_k + rank)
                    )

        return sorted(
            merged.values(),
            key=lambda item: item.rrf_score or 0.0,
            reverse=True,
        )

    @staticmethod
    def rrf_fusion(
        results_list: List[List[Document]],
        k: int = 60,
    ) -> List[Document]:
        """保留原有公共辅助方法，执行等权 RRF。"""

        scores: dict[str, float] = {}
        documents: dict[str, Document] = {}
        for results in results_list:
            for rank, document in enumerate(results, start=1):
                key = HybridRetriever._document_key(document)
                documents.setdefault(key, document)
                scores[key] = scores.get(key, 0.0) + 1 / (k + rank)
        return [
            documents[key]
            for key, _ in sorted(
                scores.items(),
                key=lambda item: item[1],
                reverse=True,
            )
        ]

    def _score_rerank_candidates(
        self,
        query: str,
        candidates: List[RankedDocument],
    ) -> list[float]:
        """在线程池内完成模型延迟加载与打分。"""

        self._init_reranker()
        return self.reranker.score_documents(  # type: ignore[union-attr]
            query,
            [candidate.document for candidate in candidates],
        )

    def _rerank_candidates(
        self,
        query: str,
        candidates: List[RankedDocument],
    ) -> tuple[List[RankedDocument], bool, str | None]:
        """在时间预算内精排；超时或失败时安全保留 RRF 融合顺序。"""

        if not candidates:
            return [], True, None
        rerank_candidates = candidates[
            : max(self.rerank_candidate_k, self.final_top_k)
        ]
        if monotonic() < self._reranker_disabled_until:
            runtime_metrics.rerank_finished(applied=False)
            return candidates, False, "circuit_open"

        future = self._reranker_executor.submit(
            self._score_rerank_candidates,
            query,
            rerank_candidates,
        )
        try:
            scores = future.result(
                timeout=settings.reranker_timeout_seconds
            )
        except FuturesTimeoutError:
            # Python 线程无法强制中止已经进入底层推理的调用。取消尚未开始的任务，
            # 同时打开熔断窗口，防止后续请求继续排队消耗 CPU。
            future.cancel()
            self._reranker_disabled_until = (
                monotonic() + settings.reranker_circuit_breaker_seconds
            )
            runtime_metrics.rerank_finished(
                applied=False,
                timed_out=True,
            )
            logger.warning(
                "Reranker 超过 {:.1f} 秒预算，已降级为 Hybrid；"
                "未来 {} 秒跳过精排",
                settings.reranker_timeout_seconds,
                settings.reranker_circuit_breaker_seconds,
            )
            if not settings.reranker_fail_open:
                raise
            return candidates, False, "timeout"
        except Exception:
            self._reranker_disabled_until = (
                monotonic() + settings.reranker_circuit_breaker_seconds
            )
            runtime_metrics.rerank_finished(applied=False)
            logger.exception("Reranker 执行失败，已降级为 Hybrid")
            if not settings.reranker_fail_open:
                raise
            return candidates, False, "error"

        for candidate, score in zip(rerank_candidates, scores, strict=True):
            candidate.rerank_score = score
        rerank_candidates.sort(
            key=lambda item: item.rerank_score
            if item.rerank_score is not None
            else float("-inf"),
            reverse=True,
        )
        runtime_metrics.rerank_finished(applied=True)
        return rerank_candidates, True, None

    @staticmethod
    def _timed(callable_, *args, **kwargs):
        start = perf_counter()
        result = callable_(*args, **kwargs)
        return result, (perf_counter() - start) * 1000

    @staticmethod
    def _document_scope_key(candidate: RankedDocument) -> str:
        """用于来源多样性约束的文档级键，兼容旧分块缺少 doc_id。"""

        metadata = candidate.document.metadata
        return str(
            metadata.get("doc_id")
            or metadata.get("source")
            or HybridRetriever._document_key(candidate.document)
        )

    @staticmethod
    def _content_ngrams(text: str, size: int = 3) -> set[str]:
        """生成轻量字符 n-gram，用于识别递归分块产生的高度重叠文本。"""

        normalized = "".join(text.lower().split())
        if not normalized:
            return set()
        if len(normalized) <= size:
            return {normalized}
        return {
            normalized[index:index + size]
            for index in range(len(normalized) - size + 1)
        }

    def _is_near_duplicate(
        self,
        candidate: RankedDocument,
        selected_signatures: list[set[str]],
    ) -> bool:
        signature = self._content_ngrams(candidate.document.page_content)
        if not signature:
            return False
        for existing in selected_signatures:
            union = signature | existing
            if not union:
                continue
            similarity = len(signature & existing) / len(union)
            if similarity >= self.context_dedup_threshold:
                return True
        return False

    def _select_context_candidates(
        self,
        candidates: List[RankedDocument],
    ) -> tuple[List[RankedDocument], ContextSelectionStats]:
        """先去除近重复，再优先选择不同文档，最后按原排名补足 Top-K。"""

        if not self.context_compression_enabled:
            selected = candidates[: self.final_top_k]
            return selected, ContextSelectionStats(
                input_candidates=len(candidates),
                unique_candidates=len(candidates),
                selected_candidates=len(selected),
                distinct_documents=len({
                    self._document_scope_key(candidate)
                    for candidate in selected
                }),
            )

        unique: list[RankedDocument] = []
        signatures: list[set[str]] = []
        duplicates_removed = 0
        for candidate in candidates:
            if self._is_near_duplicate(candidate, signatures):
                duplicates_removed += 1
                continue
            unique.append(candidate)
            signatures.append(
                self._content_ngrams(candidate.document.page_content)
            )

        selected: list[RankedDocument] = []
        deferred: list[RankedDocument] = []
        per_document: dict[str, int] = {}
        for candidate in unique:
            scope_key = self._document_scope_key(candidate)
            if (
                per_document.get(scope_key, 0)
                >= self.context_max_chunks_per_document
            ):
                deferred.append(candidate)
                continue
            selected.append(candidate)
            per_document[scope_key] = per_document.get(scope_key, 0) + 1
            if len(selected) >= self.final_top_k:
                break

        # 知识库只有单个长文档时仍需要足够上下文，因此在多样性优先后按原排名补足。
        if len(selected) < self.final_top_k:
            selected_keys = {
                self._document_key(candidate.document)
                for candidate in selected
            }
            for candidate in deferred:
                if self._document_key(candidate.document) in selected_keys:
                    continue
                selected.append(candidate)
                selected_keys.add(self._document_key(candidate.document))
                if len(selected) >= self.final_top_k:
                    break

        return selected, ContextSelectionStats(
            input_candidates=len(candidates),
            unique_candidates=len(unique),
            selected_candidates=len(selected),
            near_duplicates_removed=duplicates_removed,
            distinct_documents=len({
                self._document_scope_key(candidate)
                for candidate in selected
            }),
            max_chunks_per_document=self.context_max_chunks_per_document,
        )

    @staticmethod
    def _expand_parent_context(
        selected: List[RankedDocument],
    ) -> tuple[List[RankedDocument], List[Document]]:
        """把命中的语义子块扩展为父级正文，并去除同一父级的重复上下文。"""

        if not settings.parent_context_enabled:
            return selected, [candidate.document for candidate in selected]

        kept: list[RankedDocument] = []
        documents: list[Document] = []
        seen_parents: set[str] = set()
        for candidate in selected:
            metadata = candidate.document.metadata
            parent_id = str(metadata.get("parent_id") or "")
            parent_content = str(metadata.get("parent_content") or "").strip()
            if parent_id and parent_id in seen_parents:
                continue
            if parent_id:
                seen_parents.add(parent_id)
            kept.append(candidate)
            if not parent_content:
                # 旧向量或普通分块没有父级正文时保持原对象，避免仅因功能开关
                # 打开就改写公开元数据。
                documents.append(candidate.document)
                continue
            documents.append(
                Document(
                    page_content=parent_content,
                    metadata={
                        **metadata,
                        "matched_child_content": candidate.document.page_content,
                        "parent_context_expanded": True,
                    },
                )
            )
        return kept, documents

    def retrieve_with_trace(
        self,
        query: str,
        *,
        mode: Optional[RetrievalMode] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> RetrievalOutcome:
        """执行指定检索模式并返回统一候选、最终文档和阶段耗时。"""

        if mode is None:
            mode = "hybrid_rerank" if settings.reranker_enabled else "hybrid"
        if mode not in {"dense", "hybrid", "hybrid_rerank"}:
            raise ValueError(f"不支持的检索模式: {mode}")
        total_start = perf_counter()
        self._ensure_corpus_current()

        # 显式空白名单代表过滤条件没有匹配文档，应避免加载 Embedding/LLM。
        if allowed_doc_ids is not None and not allowed_doc_ids:
            return RetrievalOutcome(
                query=query,
                mode=mode,
                documents=[],
                candidates=[],
                timings=RetrievalTimings(
                    total_ms=(perf_counter() - total_start) * 1000
                ),
            )

        cache_key = None
        if settings.cache_enabled:
            cache_key = self._cache_key(query, mode, allowed_doc_ids)
            cached = self._get_cached(cache_key)
            if cached is None:
                cached = self._get_distributed_cached(cache_key)
            if cached is not None:
                runtime_metrics.cache_lookup(hit=True)
                return cached
            runtime_metrics.cache_lookup(hit=False)

        dense_ms = 0.0
        sparse_ms = 0.0
        fusion_ms = 0.0
        rerank_ms = 0.0
        rerank_applied = False
        rerank_degraded_reason: str | None = None
        effective_mode = mode

        if mode == "dense":
            dense_results, dense_ms = self._timed(
                self.dense_retrieve_scored,
                query,
                self.top_k,
                allowed_doc_ids,
            )
            candidates = dense_results
        else:
            dense_future = self._executor.submit(
                self._timed,
                self.dense_retrieve_scored,
                query,
                self.top_k,
                allowed_doc_ids,
            )
            sparse_future = self._executor.submit(
                self._timed,
                self.bm25_retrieve_scored,
                query,
                self.top_k,
                allowed_doc_ids,
            )
            dense_results, dense_ms = dense_future.result()
            sparse_results, sparse_ms = sparse_future.result()

            fusion_start = perf_counter()
            candidates = self._rrf_fusion_scored(
                dense_results,
                sparse_results,
            )
            fusion_ms = (perf_counter() - fusion_start) * 1000

        if mode == "hybrid_rerank":
            rerank_start = perf_counter()
            (
                candidates,
                rerank_applied,
                rerank_degraded_reason,
            ) = self._rerank_candidates(query, candidates)
            rerank_ms = (perf_counter() - rerank_start) * 1000
            if not rerank_applied:
                effective_mode = "hybrid"

        selected, context_selection = self._select_context_candidates(
            candidates
        )
        selected, context_documents = self._expand_parent_context(selected)
        context_selection = context_selection.model_copy(
            update={
                "selected_candidates": len(selected),
                "distinct_documents": len(
                    {
                        self._document_scope_key(candidate)
                        for candidate in selected
                    }
                ),
            }
        )
        for candidate in candidates:
            candidate.final_rank = None
        for rank, candidate in enumerate(selected, start=1):
            candidate.final_rank = rank

        timings = RetrievalTimings(
            dense_ms=dense_ms,
            sparse_ms=sparse_ms,
            fusion_ms=fusion_ms,
            rerank_ms=rerank_ms,
            rerank_applied=rerank_applied,
            rerank_degraded_reason=rerank_degraded_reason,
            total_ms=(perf_counter() - total_start) * 1000,
        )
        outcome = RetrievalOutcome(
            query=query,
            mode=effective_mode,
            documents=context_documents,
            candidates=candidates,
            timings=timings,
            context_selection=context_selection,
        )
        # 降级结果不写入 hybrid_rerank 缓存；熔断恢复后允许再次尝试精排。
        if cache_key is not None and (
            mode != "hybrid_rerank" or rerank_applied
        ):
            self._put_cached(cache_key, outcome)
        return outcome

    def retrieve(
        self,
        query: str,
        enable_rerank: Optional[bool] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> List[Document]:
        """兼容原有调用：返回最终文档列表。"""

        if enable_rerank is None:
            enable_rerank = settings.reranker_enabled
        mode: RetrievalMode = "hybrid_rerank" if enable_rerank else "hybrid"
        return self.retrieve_with_trace(
            query,
            mode=mode,
            allowed_doc_ids=allowed_doc_ids,
        ).documents

    def invoke(self, query: str, **kwargs) -> List[Document]:
        """兼容 LangChain Retriever 的 ``invoke`` 调用约定。"""

        return self.retrieve(
            query,
            enable_rerank=kwargs.get("enable_rerank"),
            allowed_doc_ids=kwargs.get("allowed_doc_ids"),
        )

    def close(self) -> None:
        """释放检索线程池。"""

        self._executor.shutdown(wait=False, cancel_futures=True)
        self._reranker_executor.shutdown(wait=False, cancel_futures=True)
