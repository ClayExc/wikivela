"""v0.8 可选 Reranker 精排客户端与持久化设置服务（默认关闭，超时/异常自动回退 RRF）。

安全与成本边界：
1. 默认关闭（enabled=False），绝不自动触发任何外部付费模型调用；
2. 服务端凭据仅从环境变量读取（`WIKIVELA_RERANK_API_KEY`），数据库仅保存非敏感地址/模型名/开关/top_n；
3. 仅接收已通过服务端 RBAC 授权过滤的候选片段，控制最大候选数（`top_n`）与超时；
4. 协议异常、HTTP 4xx/5xx 或超时一律平滑回退原始 RRF 排名，并在 `degradation` 如实记录原因。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from time import perf_counter
from typing import Any, Sequence
from urllib.parse import urlsplit

import httpx

from backend.core.config import Settings
from backend.core.exceptions import ConflictError, ForbiddenError, ValidationError
from backend.retrieval.hybrid_retriever import RankedChunk
from backend.storage.auth_repo import UserRecord
from backend.storage.db import Database, utc_now_iso


@dataclass
class RerankOutcome:
    applied: bool = False
    model: str | None = None
    reordered: list[RankedChunk] | None = None
    degradation: str | None = None
    ranking_source: str = "rrf"  # qwen3_reranker | reranker | rrf_fallback | rrf
    fallback_reason: str | None = None  # reranker_timeout | reranker_error | not_configured | None
    reranker_called: bool = False


def _validate_rerank_url(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if not url:
        return ""
    parsed = urlsplit(url)
    is_loopback = parsed.hostname in {"127.0.0.1", "localhost", "::1"}
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValidationError("Reranker 服务地址不合法")
    if parsed.scheme == "http" and not is_loopback:
        raise ValidationError("非本机回环的 Reranker 地址必须使用 HTTPS")
    return url


class RerankerService:
    """管理 Reranker 与查询改写开关配置，并执行受控 HTTP 精排调用。"""

    def __init__(self, settings: Settings, db: Database, metrics: Any | None = None):
        self.settings = settings
        self.db = db
        self.metrics = metrics
        self._ensure_table()

    def _ensure_table(self) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS rerank_settings (
                    id INTEGER PRIMARY KEY CHECK(id = 1),
                    revision INTEGER NOT NULL DEFAULT 0,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    provider TEXT NOT NULL DEFAULT 'openai_compatible',
                    base_url TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    top_n INTEGER NOT NULL DEFAULT 12,
                    enable_query_rewrite INTEGER NOT NULL DEFAULT 0,
                    updated_by TEXT,
                    updated_at TEXT
                )
                """
            )
            conn.execute(
                "INSERT OR IGNORE INTO rerank_settings (id, revision, enabled) VALUES (1, 0, 0)"
            )

    def _api_key(self) -> str:
        return (
            self.settings.rerank_api_key
            or os.environ.get("WIKIVELA_RERANK_API_KEY", "")
        ).strip()

    def get_effective_config(self) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM rerank_settings WHERE id = 1").fetchone()
        if row and int(row["revision"]) > 0:
            enabled = bool(row["enabled"])
            provider = row["provider"] or "openai_compatible"
            base_url = (row["base_url"] or "").strip() or self.settings.rerank_base_url.strip()
            model = (row["model"] or "").strip() or self.settings.rerank_model.strip()
            top_n = max(2, min(30, int(row["top_n"] or 12)))
            enable_rewrite = bool(row["enable_query_rewrite"])
            revision = int(row["revision"])
        else:
            enabled = bool(self.settings.rerank_enabled)
            provider = self.settings.rerank_provider
            base_url = self.settings.rerank_base_url.strip()
            model = self.settings.rerank_model.strip()
            top_n = max(2, min(30, int(self.settings.rerank_top_n)))
            enable_rewrite = bool(self.settings.enable_query_rewrite)
            revision = 0

        has_key = bool(self._api_key())
        is_loopback = urlsplit(base_url).hostname in {"127.0.0.1", "localhost", "::1"} if base_url else False
        configured = bool(base_url and model and (has_key or is_loopback))
        return {
            "revision": revision,
            "enabled": enabled,
            "configured": configured,
            "provider": provider,
            "base_url": base_url,
            "model": model,
            "top_n": top_n,
            "has_key": has_key,
            "enable_query_rewrite": enable_rewrite,
            "timeout_seconds": self.settings.rerank_timeout_seconds,
        }

    def update_config(
        self,
        *,
        admin: UserRecord,
        revision: int,
        enabled: bool,
        provider: str,
        base_url: str,
        model: str,
        top_n: int,
        enable_query_rewrite: bool,
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可修改精排与改写配置")
        clean_url = _validate_rerank_url(base_url)
        clean_model = model.strip()[:120]
        clean_top_n = max(2, min(30, int(top_n)))
        with self.db.connect() as conn:
            row = conn.execute("SELECT revision FROM rerank_settings WHERE id = 1").fetchone()
            cur_rev = int(row["revision"]) if row else 0
            if cur_rev != revision:
                raise ConflictError("精排配置已被其他管理员修改，请刷新后重试")
            conn.execute(
                """
                UPDATE rerank_settings SET
                    revision = ?, enabled = ?, provider = ?, base_url = ?,
                    model = ?, top_n = ?, enable_query_rewrite = ?,
                    updated_by = ?, updated_at = ?
                WHERE id = 1
                """,
                (
                    cur_rev + 1,
                    1 if enabled else 0,
                    provider.strip()[:40] or "openai_compatible",
                    clean_url[:300],
                    clean_model,
                    clean_top_n,
                    1 if enable_query_rewrite else 0,
                    admin.user_id,
                    utc_now_iso(),
                ),
            )
        return self.get_effective_config()

    def test_connection(
        self, *, admin: UserRecord, base_url: str, model: str
    ) -> dict[str, Any]:
        if admin.system_role != "admin":
            raise ForbiddenError("仅系统管理员可试连 Reranker 服务")
        clean_url = _validate_rerank_url(base_url)
        clean_model = model.strip()
        if not clean_url or not clean_model:
            raise ValidationError("请填写 Reranker 服务地址与模型名称")
        t0 = perf_counter()
        try:
            scores = self._call_rerank_api(
                base_url=clean_url,
                model=clean_model,
                query="差旅报销标准",
                documents=["一线城市住宿上限 800 元/晚", "办公楼门禁卡申领流程"],
                top_n=2,
            )
            elapsed = round((perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": len(scores) >= 1,
                "elapsed_ms": elapsed,
                "message": f"精排服务试连成功，返回 {len(scores)} 条评分（{elapsed} ms）",
            }
        except Exception as exc:
            elapsed = round((perf_counter() - t0) * 1000.0, 2)
            return {
                "ok": False,
                "elapsed_ms": elapsed,
                "message": f"精排服务试连失败：{exc}",
            }

    def _call_rerank_api(
        self,
        *,
        base_url: str,
        model: str,
        query: str,
        documents: list[str],
        top_n: int,
    ) -> list[tuple[int, float]]:
        endpoint = base_url if base_url.endswith("/rerank") else f"{base_url}/rerank"
        headers: dict[str, str] = {"Content-Type": "application/json"}
        api_key = self._api_key()
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        payload = {
            "model": model,
            "query": query,
            "documents": documents,
            "top_n": min(top_n, len(documents)),
        }
        with httpx.Client(timeout=self.settings.rerank_timeout_seconds) as client:
            resp = client.post(endpoint, headers=headers, json=payload)
            resp.raise_for_status()
            data = resp.json()
        raw_results = data.get("results") or data.get("data") or []
        parsed: list[tuple[int, float]] = []
        for item in raw_results:
            idx = item.get("index")
            score = item.get("relevance_score", item.get("score"))
            if isinstance(idx, int) and 0 <= idx < len(documents) and isinstance(score, (int, float)):
                parsed.append((idx, float(score)))
        if not parsed:
            raise ValueError("Rerank 响应未包含有效的 results/index/relevance_score")
        return parsed

    def rerank(
        self, *, query: str, candidates: Sequence[RankedChunk]
    ) -> RerankOutcome:
        cfg = self.get_effective_config()
        if not cfg["enabled"]:
            return RerankOutcome(applied=False, ranking_source="rrf")
        if not cfg["configured"]:
            return RerankOutcome(
                applied=False,
                model=cfg["model"] or None,
                degradation="Reranker 已开启但缺少服务地址、模型或凭据，已回退 RRF 排序。",
                ranking_source="rrf_fallback",
                fallback_reason="not_configured",
            )
        cand_list = list(candidates)
        if len(cand_list) <= 1:
            return RerankOutcome(applied=False, model=cfg["model"], ranking_source="rrf")

        limit = min(int(cfg["top_n"]), len(cand_list))
        head = cand_list[:limit]
        tail = cand_list[limit:]
        docs = [
            f"{c.chunk.doc_title} {c.chunk.section_path}\n{c.chunk.content[:1000]}"
            for c in head
        ]
        model_name = str(cfg["model"] or "")
        source_tag = "qwen3_reranker" if "qwen3" in model_name.lower() else "reranker"
        try:
            scored = self._call_rerank_api(
                base_url=cfg["base_url"],
                model=model_name,
                query=query,
                documents=docs,
                top_n=limit,
            )
            scored.sort(key=lambda x: x[1], reverse=True)
            seen: set[int] = set()
            reordered: list[RankedChunk] = []
            for idx, sc in scored:
                if idx in seen:
                    continue
                seen.add(idx)
                item = head[idx]
                item.rerank_score = round(sc, 6)
                reordered.append(item)
            for idx, item in enumerate(head):
                if idx not in seen:
                    reordered.append(item)
            reordered.extend(tail)
            if self.metrics is not None:
                self.metrics.record_model_call("rerank", "ok")
            return RerankOutcome(
                applied=True,
                model=model_name,
                reordered=reordered,
                ranking_source=source_tag,
                reranker_called=True,
            )
        except httpx.TimeoutException:
            if self.metrics is not None:
                self.metrics.record_model_call("rerank", "timeout")
            return RerankOutcome(
                applied=False,
                model=model_name,
                degradation="Reranker 请求超时，已自动回退原始 RRF 排序。",
                ranking_source="rrf_fallback",
                fallback_reason="reranker_timeout",
                reranker_called=True,
            )
        except Exception:
            if self.metrics is not None:
                self.metrics.record_model_call("rerank", "error")
            return RerankOutcome(
                applied=False,
                model=model_name,
                degradation="Reranker 服务暂不可用或响应异常，已自动回退原始 RRF 排序。",
                ranking_source="rrf_fallback",
                fallback_reason="reranker_error",
                reranker_called=True,
            )
