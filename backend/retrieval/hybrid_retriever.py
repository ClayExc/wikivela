"""先授权过滤的混合检索器（BM25 + 向量余弦 + 加权 RRF）。

精简自旧项目 ``HybridRetriever``：
- 保留：jieba BM25、向量余弦召回、加权 RRF 融合、按片段 ID 去重、单文档多样性控制与检索追踪。
- 移除：结果缓存（避免撤权/换版本后陈旧泄露）、Redis 协调、HyDE、阻塞型 CPU Reranker。
- 安全边界：仅对已通过服务端授权与生效日过滤的 ``ChunkRow`` 白名单评分，绝不越界召回。
"""

from __future__ import annotations

from collections import OrderedDict
import re
import threading
from functools import lru_cache
from dataclasses import dataclass, field
from time import perf_counter
from typing import Sequence

import jieba
import numpy as np
import httpx
from rank_bm25 import BM25Plus

from backend.core.config import Settings
from backend.ingestion.embeddings import EmbeddingProvider, encoder_id
from backend.storage.document_repo import ChunkRow


@dataclass
class RankedChunk:
    chunk: ChunkRow
    bm25_rank: int | None = None
    bm25_score: float | None = None
    dense_rank: int | None = None
    dense_score: float | None = None
    rrf_score: float = 0.0
    final_rank: int | None = None


@dataclass
class RetrievalTrace:
    query: str
    retrieval_mode: str
    embedding_backend: str
    is_neural_embedding: bool
    scoped_chunk_count: int
    degradation: str | None = None
    token_cache_hits: int = 0
    candidates: list[RankedChunk] = field(default_factory=list)
    selected: list[RankedChunk] = field(default_factory=list)
    bm25_ms: float = 0.0
    dense_ms: float = 0.0
    total_ms: float = 0.0


_CODE_TOKEN_RE = re.compile(r"[A-Za-z0-9]+(?:[-_.][A-Za-z0-9]+)+")


def tokenize_for_bm25(text: str) -> list[str]:
    """中文 jieba 分词并额外保留完整制度文号、内部标记与条款编号。"""

    tokens: list[str] = []
    for code in _CODE_TOKEN_RE.findall(text):
        tokens.append(code.lower())
    for tok in jieba.cut(text):
        cleaned = tok.strip().lower()
        if any(ch.isalnum() for ch in cleaned):
            tokens.append(cleaned)
    return tokens


class HybridRetriever:
    """在已授权、已生效版本白名单内执行 BM25 + 向量余弦 + 加权 RRF 检索。"""

    def __init__(self, settings: Settings, embedder: EmbeddingProvider):
        self.settings = settings
        self.embedder = embedder
        self._terms = lru_cache(maxsize=65536)(tokenize_for_bm25)
        self._index_lock = threading.RLock()
        # 仅按已通过 RBAC 过滤的不可变 ChunkRow 对象标识缓存编译后的 BM25 与向量矩阵，绝不跨权限复用
        self._index_cache: OrderedDict[
            tuple[int, ...],
            tuple[tuple[ChunkRow, ...], BM25Plus | None, np.ndarray | None],
        ] = OrderedDict()

    def _get_or_build_index(
        self, chunks: list[ChunkRow]
    ) -> tuple[BM25Plus | None, np.ndarray | None, int]:
        cache_key = tuple(id(c) for c in chunks)
        with self._index_lock:
            cached = self._index_cache.get(cache_key)
            if cached is not None:
                self._index_cache.move_to_end(cache_key)
                _, bm25_cached, mat_cached = cached
                return bm25_cached, mat_cached, len(chunks)

            hits_before = self._terms.cache_info().hits
            corpus_tokens = []
            for c in chunks:
                text = f"{c.policy_code} {c.doc_title} {c.section_path} {c.clause_code} {c.content}"
                corpus_tokens.append(
                    self._terms(text) if len(text) <= 2048 else tokenize_for_bm25(text)
                )
            hits = min(len(chunks), self._terms.cache_info().hits - hits_before)
            bm25_obj = (
                BM25Plus(corpus_tokens, delta=0) if any(corpus_tokens) else None
            )

            dense_mat: np.ndarray | None = None
            if chunks:
                first_shape = chunks[0].vector.shape
                if (
                    len(first_shape) == 1
                    and first_shape[0] > 0
                    and all(c.vector.shape == first_shape for c in chunks)
                ):
                    dense_mat = np.vstack([c.vector for c in chunks]).astype(
                        np.float32, copy=False
                    )

            self._index_cache[cache_key] = (tuple(chunks), bm25_obj, dense_mat)
            self._index_cache.move_to_end(cache_key)
            while len(self._index_cache) > 8:
                self._index_cache.popitem(last=False)
            return bm25_obj, dense_mat, hits

    def retrieve(
        self,
        *,
        query: str,
        scoped_chunks: Sequence[ChunkRow],
        top_k: int | None = None,
        final_top_k: int | None = None,
    ) -> RetrievalTrace:
        t0 = perf_counter()
        k_recall = top_k or self.settings.retrieve_top_k
        k_final = final_top_k or self.settings.final_top_k
        mode = (
            "hybrid_bm25_neural"
            if self.embedder.is_neural
            else "hybrid_bm25_ngram"
        )

        if not scoped_chunks or not query.strip():
            return RetrievalTrace(
                query=query,
                retrieval_mode=mode,
                embedding_backend=self.embedder.backend_name,
                is_neural_embedding=self.embedder.is_neural,
                scoped_chunk_count=len(scoped_chunks),
                total_ms=(perf_counter() - t0) * 1000.0,
            )

        chunks = list(scoped_chunks)

        # 1) BM25 路：复用授权白名单级别的编译索引与分词缓存（最高 65,536 分块）
        t_bm25 = perf_counter()
        bm25, dense_mat, hits = self._get_or_build_index(chunks)
        query_tokens = tokenize_for_bm25(query)
        bm25_ranked: list[tuple[int, float]] = []
        if query_tokens and bm25 is not None:
            scores = bm25.get_scores(query_tokens)
            pos_idxs = np.flatnonzero(scores > 0.0)
            if pos_idxs.size > 0:
                if pos_idxs.size > k_recall:
                    top_local = np.argpartition(scores[pos_idxs], -k_recall)[-k_recall:]
                    top_idxs = pos_idxs[top_local]
                else:
                    top_idxs = pos_idxs
                bm25_ranked = sorted(
                    ((int(idx), float(scores[idx])) for idx in top_idxs),
                    key=lambda item: item[1],
                    reverse=True,
                )
        bm25_ms = (perf_counter() - t_bm25) * 1000.0

        # 2) 向量路：BLAS 矩阵向量乘余弦相似度（仅计算维度一致的白名单分块）
        t_dense = perf_counter()
        degradation = None
        q_vec = np.empty(0)
        space = encoder_id(self.embedder)
        if any(chunk.embedding_backend != space for chunk in chunks):
            degradation = "向量模型与资料索引不一致，请重新索引或恢复原模型。"
        else:
            try:
                q_vec = self.embedder.embed_query(query)
                if q_vec.ndim != 1 or not np.isfinite(q_vec).all() or any(
                    chunk.vector.shape != q_vec.shape for chunk in chunks
                ):
                    degradation = "向量维度或数值异常，请检查模型和索引。"
                    q_vec = np.empty(0)
            except (RuntimeError, ValueError, ImportError, KeyError, TypeError, httpx.HTTPError):
                degradation = "向量服务暂不可用。"
        if degradation:
            mode = "bm25_only"
        dense_ranked: list[tuple[int, float]] = []
        if q_vec.size > 0 and float(np.linalg.norm(q_vec)) > 0.0:
            if dense_mat is not None and dense_mat.shape[1] == q_vec.size:
                sims = dense_mat @ q_vec.astype(np.float32, copy=False)
                pos = np.flatnonzero(sims > 0.03)
                if pos.size > 0:
                    if pos.size > k_recall:
                        top_local = np.argpartition(sims[pos], -k_recall)[-k_recall:]
                        top_idxs = pos[top_local]
                    else:
                        top_idxs = pos
                    dense_ranked = sorted(
                        ((int(idx), float(sims[idx])) for idx in top_idxs),
                        key=lambda item: item[1],
                        reverse=True,
                    )
            else:
                scored_dense: list[tuple[int, float]] = []
                for idx, chunk in enumerate(chunks):
                    c_vec = chunk.vector
                    if c_vec.size == q_vec.size and c_vec.size > 0:
                        sim = float(np.dot(q_vec, c_vec))
                        if sim > 0.03:
                            scored_dense.append((idx, sim))
                dense_ranked = sorted(
                    scored_dense, key=lambda item: item[1], reverse=True
                )[:k_recall]
        dense_ms = (perf_counter() - t_dense) * 1000.0

        # 3) 加权 RRF 融合
        merged: dict[str, RankedChunk] = {}
        rrf_k = self.settings.rrf_k
        for rank, (idx, score) in enumerate(bm25_ranked, start=1):
            chunk = chunks[idx]
            item = merged.setdefault(chunk.chunk_id, RankedChunk(chunk=chunk))
            item.bm25_rank = rank
            item.bm25_score = score
            item.rrf_score += self.settings.sparse_weight / (rrf_k + rank)

        for rank, (idx, score) in enumerate(dense_ranked, start=1):
            chunk = chunks[idx]
            item = merged.setdefault(chunk.chunk_id, RankedChunk(chunk=chunk))
            item.dense_rank = rank
            item.dense_score = score
            item.rrf_score += self.settings.dense_weight / (rrf_k + rank)

        candidates = sorted(
            merged.values(),
            key=lambda item: (
                item.rrf_score,
                item.bm25_score or 0.0,
                item.dense_score or 0.0,
            ),
            reverse=True,
        )

        # 同一片段已在 RRF 按 ID 合并。保留不同来源的相似内容，避免丢失数值或否定词。
        selected: list[RankedChunk] = []
        deferred: list[RankedChunk] = []
        per_version: dict[str, int] = {}

        for cand in candidates:
            ver_key = cand.chunk.version_id
            if per_version.get(ver_key, 0) >= self.settings.max_chunks_per_doc:
                deferred.append(cand)
                continue
            selected.append(cand)
            per_version[ver_key] = per_version.get(ver_key, 0) + 1
            if len(selected) >= k_final:
                break

        if len(selected) < k_final:
            for cand in deferred:
                selected.append(cand)
                if len(selected) >= k_final:
                    break

        for rank, item in enumerate(selected, start=1):
            item.final_rank = rank

        return RetrievalTrace(
            query=query,
            retrieval_mode=mode,
            embedding_backend=self.embedder.backend_name,
            is_neural_embedding=self.embedder.is_neural,
            scoped_chunk_count=len(chunks),
            candidates=candidates,
            token_cache_hits=hits,
            degradation=degradation,
            selected=selected,
            bm25_ms=round(bm25_ms, 2),
            dense_ms=round(dense_ms, 2),
            total_ms=round((perf_counter() - t0) * 1000.0, 2),
        )
