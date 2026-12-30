"""无缓存、先授权过滤的混合检索器（BM25 + 向量余弦 + 加权 RRF）。

精简自旧项目 ``HybridRetriever``：
- 保留：jieba BM25、向量余弦召回、加权 RRF 融合、近重复去重、单文档多样性控制与检索追踪。
- 移除：结果缓存（避免撤权/换版本后陈旧泄露）、Redis 协调、HyDE、阻塞型 CPU Reranker。
- 安全边界：仅对已通过服务端授权与生效日过滤的 ``ChunkRow`` 白名单评分，绝不越界召回。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from time import perf_counter
from typing import Sequence

import jieba
import numpy as np
from rank_bm25 import BM25Okapi

from backend.core.config import Settings
from backend.ingestion.embeddings import EmbeddingProvider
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
        if cleaned:
            tokens.append(cleaned)
    return tokens


def _char_ngrams(text: str, n: int = 3) -> set[str]:
    compact = "".join(text.lower().split())
    if not compact:
        return set()
    if len(compact) <= n:
        return {compact}
    return {compact[i : i + n] for i in range(len(compact) - n + 1)}


class HybridRetriever:
    """在已授权、已生效版本白名单内执行 BM25 + 向量余弦 + 加权 RRF 检索。"""

    def __init__(self, settings: Settings, embedder: EmbeddingProvider):
        self.settings = settings
        self.embedder = embedder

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

        # 1) 稀疏路：BM25（在白名单子集上即时建索引，零缓存、绝对不越界）
        t_bm25 = perf_counter()
        corpus_tokens = [
            tokenize_for_bm25(
                f"{c.policy_code} {c.doc_title} {c.section_path} {c.clause_code} {c.content}"
            )
            for c in chunks
        ]
        query_tokens = tokenize_for_bm25(query)
        bm25_ranked: list[tuple[int, float]] = []
        if query_tokens and any(corpus_tokens):
            bm25 = BM25Okapi(corpus_tokens)
            scores = bm25.get_scores(query_tokens)
            bm25_ranked = sorted(
                (
                    (idx, float(score))
                    for idx, score in enumerate(scores)
                    if score > 0.0
                ),
                key=lambda item: item[1],
                reverse=True,
            )[:k_recall]
        bm25_ms = (perf_counter() - t_bm25) * 1000.0

        # 2) 向量路：余弦相似度（仅计算维度一致的白名单分块）
        t_dense = perf_counter()
        q_vec = self.embedder.embed_query(query)
        dense_ranked: list[tuple[int, float]] = []
        if q_vec.size > 0 and float(np.linalg.norm(q_vec)) > 0.0:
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

        # 4) 近重复去重与来源多样性选择
        selected: list[RankedChunk] = []
        deferred: list[RankedChunk] = []
        seen_sigs: list[set[str]] = []
        per_version: dict[str, int] = {}

        for cand in candidates:
            sig = _char_ngrams(cand.chunk.content)
            is_dup = False
            for existing in seen_sigs:
                union = sig | existing
                if union and (len(sig & existing) / len(union)) >= self.settings.context_dedup_threshold:
                    is_dup = True
                    break
            if is_dup:
                continue
            seen_sigs.append(sig)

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
            selected=selected,
            bm25_ms=round(bm25_ms, 2),
            dense_ms=round(dense_ms, 2),
            total_ms=round((perf_counter() - t0) * 1000.0, 2),
        )
