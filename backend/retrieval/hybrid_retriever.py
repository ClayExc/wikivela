"""先授权过滤的增量混合检索器（按版本增量 BM25Plus + BLAS 向量余弦 + 加权 RRF + 可选 Reranker / FTS5 对照）。

v0.8 核心演进：
- 按 ``version_id`` 缓存不可变倒排块与连续 float32 向量矩阵，写入单份文档不再触发全库重建或跨库缓存失效；
- 稀疏评分与 ``BM25Plus(k1=1.5, b=0.75, delta=0)`` 数学等价，且严格仅在已授权、已生效版本白名单内计算 IDF 与分数；
- 支持 ``WIKIVELA_SPARSE_BACKEND=fts5`` 旁路对照（白名单先过滤再截断，并按授权范围重算精确分数）；
- 支持可选外部 Reranker 精排，超时或协议异常时自动回退 RRF 并明确记录降级原因。
"""

from __future__ import annotations

import math
import re
import threading
from collections import Counter, OrderedDict, defaultdict
from dataclasses import dataclass, field
from functools import lru_cache
from time import perf_counter
from typing import Any, Sequence

import httpx
import jieba
import numpy as np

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
    initial_rank: int | None = None
    rerank_score: float | None = None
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
    rerank_ms: float = 0.0
    index_build_ms: float = 0.0
    total_ms: float = 0.0
    sparse_backend: str = "incremental"
    rerank_applied: bool = False
    rerank_model: str | None = None
    rerank_degradation: str | None = None
    reused_version_count: int = 0
    rebuilt_version_count: int = 0
    scope_view_hit: bool = False
    ranking_source: str = "rrf"  # qwen3_reranker | reranker | rrf_fallback | rrf
    rerank_called: bool = False
    rerank_fallback_reason: str | None = None
    recall_top_ids: list[str] = field(default_factory=list)
    rerank_top_ids: list[str] = field(default_factory=list)
    covered_entities: list[str] = field(default_factory=list)
    missing_entities: list[str] = field(default_factory=list)
    table_scope_warnings: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _VersionIndexBlock:
    """单个 version_id 的只读增量索引块（强引用 ChunkRow 防止对象 id 复用）。"""

    version_id: str
    chunks: tuple[ChunkRow, ...]
    n_chunks: int
    doc_lens: np.ndarray  # float32[n_chunks]
    total_len: float
    postings: dict[str, tuple[np.ndarray, np.ndarray]]  # term -> (local_idx[int32], tf[float32])
    dense_matrix: np.ndarray | None  # float32[n_chunks, dim]
    vector_dim: int
    embedding_backends: frozenset[str]


class _MergedScopeView:
    """严格绑定到精确授权版本块组合与向量空间的延迟合并视图（并发安全、有界内存）。"""

    __slots__ = (
        "blocks",
        "chunks",
        "dense_matrix",
        "total_docs",
        "total_len",
        "nbytes",
        "_term_lock",
        "_term_cache",
    )

    def __init__(
        self,
        blocks: tuple[tuple[int, _VersionIndexBlock], ...],
        chunks: tuple[ChunkRow, ...],
        dense_matrix: np.ndarray | None,
        total_len: float,
    ):
        self.blocks = blocks
        self.chunks = chunks
        self.dense_matrix = dense_matrix
        self.total_docs = len(chunks)
        self.total_len = total_len
        self.nbytes = int(dense_matrix.nbytes) if dense_matrix is not None else 0
        self._term_lock = threading.Lock()
        self._term_cache: dict[str, tuple[np.ndarray, np.ndarray, np.ndarray] | None] = {}

    def get_term_posting(
        self, term: str
    ) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
        """懒加载合并词项倒排 (global_idxs, tfs, doc_lens_subset)，避免重复遍历数百个版本块。"""
        with self._term_lock:
            if term in self._term_cache:
                return self._term_cache[term]
        idx_parts: list[np.ndarray] = []
        tf_parts: list[np.ndarray] = []
        dl_parts: list[np.ndarray] = []
        for blk_off, blk in self.blocks:
            p = blk.postings.get(term)
            if p is not None:
                loc_idxs, tfs = p
                idx_parts.append(loc_idxs + blk_off)
                tf_parts.append(tfs)
                dl_parts.append(blk.doc_lens[loc_idxs])
        entry: tuple[np.ndarray, np.ndarray, np.ndarray] | None = None
        if idx_parts:
            if len(idx_parts) == 1:
                entry = (idx_parts[0], tf_parts[0], dl_parts[0])
            else:
                entry = (
                    np.concatenate(idx_parts),
                    np.concatenate(tf_parts),
                    np.concatenate(dl_parts),
                )
        with self._term_lock:
            if len(self._term_cache) < 2048:
                self._term_cache[term] = entry
        return entry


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
    """在已授权、已生效版本白名单内执行增量 BM25 + 向量余弦 + 加权 RRF + 可选 Rerank 检索。"""

    _MAX_SCOPE_VIEWS = 8
    _MAX_SCOPE_VIEW_BYTES = 160 * 1024 * 1024  # 160 MB 合并矩阵总内存上限

    def __init__(self, settings: Settings, embedder: EmbeddingProvider):
        self.settings = settings
        self.embedder = embedder
        self._terms = lru_cache(maxsize=65536)(tokenize_for_bm25)
        self._version_lock = threading.RLock()
        # key: (version_id, group_identity) -> _VersionIndexBlock
        self._version_blocks: OrderedDict[tuple[str, Any], _VersionIndexBlock] = OrderedDict()
        # 延迟合并视图：严格按 (embedding_space, tuple((vid, id(blk)) ...)) 隔离授权范围与版本组合
        self._scope_lock = threading.Lock()
        self._scope_views: OrderedDict[tuple[Any, ...], _MergedScopeView] = OrderedDict()
        self._scope_seen: OrderedDict[tuple[Any, ...], int] = OrderedDict()
        self._scope_building: set[tuple[Any, ...]] = set()
        self._scope_total_bytes = 0

    def _build_version_block(
        self, version_id: str, v_chunks: Sequence[ChunkRow]
    ) -> tuple[_VersionIndexBlock, int]:
        """构建单个版本的小型倒排与向量矩阵（通常 1~40 个分块，耗时 ~1-4ms）。"""
        hits_before = self._terms.cache_info().hits
        n = len(v_chunks)
        doc_lens = np.zeros(n, dtype=np.float32)
        raw_postings: dict[str, tuple[list[int], list[float]]] = defaultdict(
            lambda: ([], [])
        )
        backends: set[str] = set()
        for local_i, c in enumerate(v_chunks):
            backends.add(c.embedding_backend)
            text = f"{c.policy_code} {c.doc_title} {c.section_path} {c.clause_code} {c.content}"
            toks = self._terms(text) if len(text) <= 2048 else tokenize_for_bm25(text)
            doc_lens[local_i] = float(len(toks))
            if toks:
                tf_map = Counter(toks)
                for term, cnt in tf_map.items():
                    idxs, tfs = raw_postings[term]
                    idxs.append(local_i)
                    tfs.append(float(cnt))
        hits = min(n, self._terms.cache_info().hits - hits_before)

        postings: dict[str, tuple[np.ndarray, np.ndarray]] = {
            term: (
                np.asarray(idxs, dtype=np.int32),
                np.asarray(tfs, dtype=np.float32),
            )
            for term, (idxs, tfs) in raw_postings.items()
        }

        dense_mat: np.ndarray | None = None
        vec_dim = 0
        if n > 0:
            first_shape = v_chunks[0].vector.shape
            if (
                len(first_shape) == 1
                and first_shape[0] > 0
                and all(c.vector.shape == first_shape for c in v_chunks)
            ):
                dense_mat = np.vstack([c.vector for c in v_chunks]).astype(
                    np.float32, copy=False
                )
                vec_dim = int(first_shape[0])

        chunks_tuple = v_chunks if isinstance(v_chunks, tuple) else tuple(v_chunks)
        block = _VersionIndexBlock(
            version_id=version_id,
            chunks=chunks_tuple,
            n_chunks=n,
            doc_lens=doc_lens,
            total_len=float(doc_lens.sum()),
            postings=postings,
            dense_matrix=dense_mat,
            vector_dim=vec_dim,
            embedding_backends=frozenset(backends),
        )
        return block, hits

    def _resolve_version_blocks(
        self, scoped_chunks: Sequence[ChunkRow]
    ) -> tuple[list[tuple[int, _VersionIndexBlock]], Sequence[ChunkRow], int, int, int]:
        """批量查表（单次加锁）并仅在锁外构建缺失版本块，消除 500 次锁争用。"""
        pre_grouped = getattr(scoped_chunks, "version_groups", None)
        if pre_grouped is not None:
            grouped: list[tuple[str, Sequence[ChunkRow], Any]] = [
                (vid, v_tuple, id(v_tuple)) for vid, v_tuple in pre_grouped
            ]
        else:
            raw_groups: list[tuple[str, list[ChunkRow]]] = []
            for c in scoped_chunks:
                if raw_groups and raw_groups[-1][0] == c.version_id:
                    raw_groups[-1][1].append(c)
                else:
                    raw_groups.append((c.version_id, [c]))
            grouped = [
                (vid, v_list, tuple(id(c) for c in v_list))
                for vid, v_list in raw_groups
            ]

        resolved: list[_VersionIndexBlock | None] = [None] * len(grouped)
        missing_idxs: list[int] = []
        token_hits = 0
        reused_vers = 0
        rebuilt_vers = 0

        with self._version_lock:
            for idx, (vid, v_chunks, ident) in enumerate(grouped):
                key = (vid, ident)
                cached = self._version_blocks.get(key)
                if cached is not None:
                    self._version_blocks.move_to_end(key)
                    resolved[idx] = cached
                    token_hits += len(v_chunks)
                    reused_vers += 1
                else:
                    missing_idxs.append(idx)

        if missing_idxs:
            built_pairs: list[tuple[int, tuple[str, Any], _VersionIndexBlock]] = []
            for idx in missing_idxs:
                vid, v_chunks, ident = grouped[idx]
                blk, h = self._build_version_block(vid, v_chunks)
                token_hits += h
                rebuilt_vers += 1
                built_pairs.append((idx, (vid, ident), blk))
            with self._version_lock:
                for idx, key, blk in built_pairs:
                    self._version_blocks[key] = blk
                    self._version_blocks.move_to_end(key)
                    resolved[idx] = blk
                while len(self._version_blocks) > 8192:
                    self._version_blocks.popitem(last=False)

        blocks: list[tuple[int, _VersionIndexBlock]] = []
        offset = 0
        for blk in resolved:
            assert blk is not None
            blocks.append((offset, blk))
            offset += blk.n_chunks

        chunks_seq: Sequence[ChunkRow]
        if pre_grouped is not None:
            chunks_seq = scoped_chunks
        else:
            flat: list[ChunkRow] = []
            for _, blk in blocks:
                flat.extend(blk.chunks)
            chunks_seq = flat
        return blocks, chunks_seq, token_hits, reused_vers, rebuilt_vers

    def _get_or_promote_scope_view(
        self,
        *,
        scope_key: tuple[Any, ...],
        blocks: list[tuple[int, _VersionIndexBlock]],
        chunks: Sequence[ChunkRow],
        total_len: float,
        dense_compatible: bool,
    ) -> _MergedScopeView | None:
        """延迟合并视图：首次出现不额外拷贝大矩阵，重复访问同一精确授权范围时单飞合并并受内存上限保护。"""
        if len(blocks) < 4:
            return None

        should_build = False
        with self._scope_lock:
            existing = self._scope_views.get(scope_key)
            if existing is not None:
                self._scope_views.move_to_end(scope_key)
                return existing
            seen = self._scope_seen.get(scope_key, 0) + 1
            self._scope_seen[scope_key] = seen
            self._scope_seen.move_to_end(scope_key)
            while len(self._scope_seen) > 64:
                self._scope_seen.popitem(last=False)
            if seen >= 2 and scope_key not in self._scope_building:
                self._scope_building.add(scope_key)
                should_build = True

        if not should_build:
            return None

        try:
            dense_mat: np.ndarray | None = None
            if dense_compatible:
                mats = [blk.dense_matrix for _, blk in blocks if blk.dense_matrix is not None]
                if len(mats) == len(blocks) and mats:
                    est_bytes = sum(m.nbytes for m in mats)
                    if est_bytes <= self._MAX_SCOPE_VIEW_BYTES:
                        dense_mat = np.concatenate(mats, axis=0)
            chunks_t = chunks if isinstance(chunks, tuple) else tuple(chunks)
            view = _MergedScopeView(
                blocks=tuple(blocks),
                chunks=chunks_t,
                dense_matrix=dense_mat,
                total_len=total_len,
            )
            with self._scope_lock:
                self._scope_views[scope_key] = view
                self._scope_views.move_to_end(scope_key)
                self._scope_total_bytes += view.nbytes
                while (
                    len(self._scope_views) > self._MAX_SCOPE_VIEWS
                    or self._scope_total_bytes > self._MAX_SCOPE_VIEW_BYTES
                ):
                    _, evicted = self._scope_views.popitem(last=False)
                    self._scope_total_bytes = max(0, self._scope_total_bytes - evicted.nbytes)
            return view
        finally:
            with self._scope_lock:
                self._scope_building.discard(scope_key)

    def retrieve(
        self,
        *,
        query: str,
        scoped_chunks: Sequence[ChunkRow],
        top_k: int | None = None,
        final_top_k: int | None = None,
        sparse_backend: str | None = None,
        fts5_candidate_ids: set[str] | None = None,
        reranker: Any | None = None,
        graph_chunk_scores: dict[str, float] | None = None,
        group_entities: Sequence[str] | None = None,
        per_entity_k: int = 3,
        chunk_entity_map: dict[str, str] | None = None,
    ) -> RetrievalTrace:
        t0 = perf_counter()
        k_recall = top_k or self.settings.retrieve_top_k
        k_final = final_top_k or self.settings.final_top_k
        active_sparse = sparse_backend or self.settings.sparse_backend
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
                sparse_backend=active_sparse,
                total_ms=round((perf_counter() - t0) * 1000.0, 2),
            )

        # 按 version_id 批量查表并仅增量构建新增/变更版本块
        t_build = perf_counter()
        blocks, chunks, token_hits, reused_vers, rebuilt_vers = (
            self._resolve_version_blocks(scoped_chunks)
        )
        total_docs = len(chunks)
        total_len = sum(b.total_len for _, b in blocks)
        space = encoder_id(self.embedder)
        dense_compatible = not any(
            space not in blk.embedding_backends or len(blk.embedding_backends) > 1
            for _, blk in blocks
        )
        scope_key = (space, tuple((blk.version_id, id(blk)) for _, blk in blocks))
        scope_view = self._get_or_promote_scope_view(
            scope_key=scope_key,
            blocks=blocks,
            chunks=chunks,
            total_len=total_len,
            dense_compatible=dense_compatible,
        )
        index_build_ms = (perf_counter() - t_build) * 1000.0

        # 1) 稀疏路：与 BM25Plus(k1=1.5, b=0.75, delta=0) 数学等价的增量倒排评分
        t_bm25 = perf_counter()
        query_tokens = tokenize_for_bm25(query)
        avgdl = total_len / total_docs if total_docs > 0 and total_len > 0 else 1.0

        bm25_scores_all = np.zeros(total_docs, dtype=np.float64)
        bm25_ranked: list[tuple[int, float]] = []
        if query_tokens and total_len > 0:
            scores = bm25_scores_all
            k1 = 1.5
            b_param = 0.75
            if scope_view is not None:
                # 稳态复用：懒合并词项倒排，按词项出现次数一次向量化计分
                for q, q_mult in Counter(query_tokens).items():
                    posting = scope_view.get_term_posting(q)
                    if posting is None:
                        continue
                    g_idxs, tfs, dls = posting
                    df = int(g_idxs.size)
                    if df <= 0:
                        continue
                    idf = math.log((total_docs + 1.0) / df) * q_mult
                    denom = k1 * (1.0 - b_param + b_param * dls / avgdl) + tfs
                    scores[g_idxs] += idf * (tfs * (k1 + 1.0)) / denom
            else:
                df_cache: dict[str, int] = {}
                for q, q_mult in Counter(query_tokens).items():
                    df = df_cache.get(q)
                    if df is None:
                        df = 0
                        for _, blk in blocks:
                            p = blk.postings.get(q)
                            if p is not None:
                                df += int(p[0].size)
                        df_cache[q] = df
                    if df <= 0:
                        continue
                    idf = math.log((total_docs + 1.0) / df) * q_mult
                    for blk_off, blk in blocks:
                        p = blk.postings.get(q)
                        if p is None:
                            continue
                        loc_idxs, tfs = p
                        denom = k1 * (1.0 - b_param + b_param * blk.doc_lens[loc_idxs] / avgdl) + tfs
                        scores[blk_off + loc_idxs] += idf * (tfs * (k1 + 1.0)) / denom

            # 若启用 FTS5 旁路对照，仅保留 FTS5 召回的授权候选并在授权范围重算精确得分
            if active_sparse == "fts5" and fts5_candidate_ids is not None:
                if not fts5_candidate_ids:
                    scores[:] = 0.0
                else:
                    mask = np.fromiter(
                        (c.chunk_id in fts5_candidate_ids for c in chunks),
                        dtype=bool,
                        count=total_docs,
                    )
                    scores[~mask] = 0.0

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

        # 2) 向量路：稳态单次 BLAS 矩阵向量乘（释放 GIL）+ 首查按块向量化 argpartition（零万级 Python 循环）
        t_dense = perf_counter()
        degradation = None
        q_vec = np.empty(0)
        if not dense_compatible:
            degradation = "向量模型与资料索引不一致，请重新索引或恢复原模型。"
        else:
            try:
                q_vec = self.embedder.embed_query(query)
                if q_vec.ndim != 1 or not np.isfinite(q_vec).all() or any(
                    blk.dense_matrix is None or blk.vector_dim != q_vec.shape[0]
                    for _, blk in blocks
                ):
                    degradation = "向量维度或数值异常，请检查模型和索引。"
                    q_vec = np.empty(0)
            except (RuntimeError, ValueError, ImportError, KeyError, TypeError, httpx.HTTPError):
                degradation = "向量服务暂不可用。"
        if degradation:
            mode = "bm25_only"

        all_sims = np.zeros(total_docs, dtype=np.float32)
        dense_ranked: list[tuple[int, float]] = []
        if q_vec.size > 0 and float(np.linalg.norm(q_vec)) > 0.0:
            q_f32 = q_vec.astype(np.float32, copy=False)
            if (
                scope_view is not None
                and scope_view.dense_matrix is not None
                and scope_view.dense_matrix.shape[1] == q_f32.size
            ):
                all_sims = scope_view.dense_matrix @ q_f32
            else:
                for blk_off, blk in blocks:
                    if blk.dense_matrix is not None and blk.vector_dim == q_f32.size:
                        all_sims[blk_off : blk_off + blk.n_chunks] = blk.dense_matrix @ q_f32
            pos = np.flatnonzero(all_sims > 0.03)
            if pos.size > 0:
                if pos.size > k_recall:
                    top_local = np.argpartition(all_sims[pos], -k_recall)[-k_recall:]
                    top_pos = pos[top_local]
                else:
                    top_pos = pos
                dense_ranked = sorted(
                    ((int(idx), float(all_sims[idx])) for idx in top_pos),
                    key=lambda item: item[1],
                    reverse=True,
                )
        dense_ms = (perf_counter() - t_dense) * 1000.0

        # 3) 加权 RRF 融合（含可选同业对比按公司/实体分组授权召回配额）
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

        # E1.3: 同业对比按公司分组召回（严格限于已授权 scoped_chunks 内，防止结果集中于单家企业）
        clean_entities = [e.strip() for e in (group_entities or ()) if e and e.strip()]
        entity_chunk_ids: dict[str, set[str]] = {}
        covered_entities: list[str] = []
        missing_entities: list[str] = []
        if len(clean_entities) >= 2:
            quota = max(1, int(per_entity_k))
            for ent in clean_entities:
                ent_low = ent.lower()
                ent_idxs: list[int] = []
                for idx, c in enumerate(chunks):
                    mapped = (chunk_entity_map or {}).get(c.doc_id) or (chunk_entity_map or {}).get(c.version_id) or ""
                    if (mapped and mapped.lower() == ent_low) or (
                        ent_low in c.doc_title.lower()
                        or ent_low in c.section_path.lower()
                        or ent_low in c.content.lower()
                    ):
                        ent_idxs.append(idx)
                if not ent_idxs:
                    missing_entities.append(ent)
                    continue
                covered_entities.append(ent)
                ent_bm25 = sorted(
                    ((i, float(bm25_scores_all[i])) for i in ent_idxs if bm25_scores_all[i] > 0.0),
                    key=lambda x: x[1],
                    reverse=True,
                )[:quota]
                ent_dense = sorted(
                    ((i, float(all_sims[i])) for i in ent_idxs if all_sims[i] > 0.03),
                    key=lambda x: x[1],
                    reverse=True,
                )[:quota]
                if not ent_bm25 and not ent_dense:
                    # 该公司在授权范围内存在资料但与附加词项重合度低，按向量分保底召回
                    ent_dense = sorted(
                        ((i, float(all_sims[i])) for i in ent_idxs),
                        key=lambda x: x[1],
                        reverse=True,
                    )[: min(2, quota)]
                ent_cids: set[str] = set()
                for rank, (idx, score) in enumerate(ent_bm25, start=1):
                    chunk = chunks[idx]
                    ent_cids.add(chunk.chunk_id)
                    item = merged.setdefault(chunk.chunk_id, RankedChunk(chunk=chunk))
                    if item.bm25_rank is None:
                        item.bm25_rank = rank
                        item.bm25_score = score
                    item.rrf_score += 0.65 * self.settings.sparse_weight / (rrf_k + rank)
                for rank, (idx, score) in enumerate(ent_dense, start=1):
                    chunk = chunks[idx]
                    ent_cids.add(chunk.chunk_id)
                    item = merged.setdefault(chunk.chunk_id, RankedChunk(chunk=chunk))
                    if item.dense_rank is None:
                        item.dense_rank = rank
                        item.dense_score = score
                    item.rrf_score += 0.65 * self.settings.dense_weight / (rrf_k + rank)
                entity_chunk_ids[ent] = ent_cids

        # v0.9 B4: 可选图谱 1–2 跳授权候选融合（仅限 scoped_chunks 内已授权分块）
        if graph_chunk_scores:
            scoped_by_id = {c.chunk_id: c for c in chunks}
            g_ranked = sorted(
                (
                    (cid, sc)
                    for cid, sc in graph_chunk_scores.items()
                    if cid in scoped_by_id and sc > 0.0
                ),
                key=lambda x: x[1],
                reverse=True,
            )[:k_recall]
            for rank, (cid, _gscore) in enumerate(g_ranked, start=1):
                chunk = scoped_by_id[cid]
                item = merged.setdefault(chunk.chunk_id, RankedChunk(chunk=chunk))
                item.rrf_score += 0.45 / (rrf_k + rank)

        candidates = sorted(
            merged.values(),
            key=lambda item: (
                item.rrf_score,
                item.bm25_score or 0.0,
                item.dense_score or 0.0,
            ),
            reverse=True,
        )
        for init_r, cand in enumerate(candidates, start=1):
            cand.initial_rank = init_r
        recall_top_ids = [c.chunk.chunk_id for c in candidates[:k_recall]]

        # 4) 可选 Reranker 精排（仅对已授权候选重排；失败自动回退 RRF）
        rerank_ms = 0.0
        rerank_applied = False
        rerank_model: str | None = None
        rerank_degradation: str | None = None
        ranking_source = "rrf"
        rerank_called = False
        rerank_fallback_reason: str | None = None
        if reranker is not None and candidates:
            t_rr = perf_counter()
            rr_outcome = reranker.rerank(query=query, candidates=candidates)
            rerank_ms = (perf_counter() - t_rr) * 1000.0
            rerank_model = rr_outcome.model
            ranking_source = getattr(rr_outcome, "ranking_source", "rrf")
            rerank_called = bool(getattr(rr_outcome, "reranker_called", False))
            rerank_fallback_reason = getattr(rr_outcome, "fallback_reason", None)
            if rr_outcome.applied and rr_outcome.reordered:
                candidates = rr_outcome.reordered
                rerank_applied = True
            elif rr_outcome.degradation:
                rerank_degradation = rr_outcome.degradation
                degradation = (
                    f"{degradation}；{rr_outcome.degradation}"
                    if degradation
                    else rr_outcome.degradation
                )
        rerank_top_ids = [c.chunk.chunk_id for c in candidates[:k_recall]]

        # 单文档多样性控制 + 同业对比按公司均衡轮询选择（防止单家企业独占 Top-K）
        selected: list[RankedChunk] = []
        selected_ids: set[str] = set()
        deferred: list[RankedChunk] = []
        per_version: dict[str, int] = {}

        if len(covered_entities) >= 2 and k_final >= len(covered_entities):
            # 每家覆盖公司优先各取最高分 1 条，随后再按正常排序与单文档上限补齐
            for ent in covered_entities:
                ent_cids = entity_chunk_ids.get(ent, set())
                for cand in candidates:
                    if cand.chunk.chunk_id in ent_cids and cand.chunk.chunk_id not in selected_ids:
                        selected.append(cand)
                        selected_ids.add(cand.chunk.chunk_id)
                        per_version[cand.chunk.version_id] = per_version.get(cand.chunk.version_id, 0) + 1
                        break

        for cand in candidates:
            if len(selected) >= k_final:
                break
            if cand.chunk.chunk_id in selected_ids:
                continue
            ver_key = cand.chunk.version_id
            if per_version.get(ver_key, 0) >= self.settings.max_chunks_per_doc:
                deferred.append(cand)
                continue
            selected.append(cand)
            selected_ids.add(cand.chunk.chunk_id)
            per_version[ver_key] = per_version.get(ver_key, 0) + 1

        if len(selected) < k_final:
            for cand in deferred:
                if cand.chunk.chunk_id in selected_ids:
                    continue
                selected.append(cand)
                selected_ids.add(cand.chunk.chunk_id)
                if len(selected) >= k_final:
                    break

        for rank, item in enumerate(selected, start=1):
            item.final_rank = rank

        from backend.research.table_parser import detect_table_scope_conflicts

        table_warnings = (
            detect_table_scope_conflicts([s.chunk.content for s in selected])
            if selected
            else []
        )

        return RetrievalTrace(
            query=query,
            retrieval_mode=mode,
            embedding_backend=self.embedder.backend_name,
            is_neural_embedding=self.embedder.is_neural,
            scoped_chunk_count=len(chunks),
            candidates=candidates,
            token_cache_hits=token_hits,
            degradation=degradation,
            selected=selected,
            bm25_ms=round(bm25_ms, 2),
            dense_ms=round(dense_ms, 2),
            rerank_ms=round(rerank_ms, 2),
            index_build_ms=round(index_build_ms, 2),
            total_ms=round((perf_counter() - t0) * 1000.0, 2),
            sparse_backend=active_sparse,
            rerank_applied=rerank_applied,
            rerank_model=rerank_model,
            rerank_degradation=rerank_degradation,
            reused_version_count=reused_vers,
            rebuilt_version_count=rebuilt_vers,
            scope_view_hit=scope_view is not None,
            ranking_source=ranking_source,
            rerank_called=rerank_called,
            rerank_fallback_reason=rerank_fallback_reason,
            recall_top_ids=recall_top_ids,
            rerank_top_ids=rerank_top_ids,
            covered_entities=covered_entities,
            missing_entities=missing_entities,
            table_scope_warnings=table_warnings,
        )
