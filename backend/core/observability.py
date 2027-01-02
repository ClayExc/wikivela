"""v0.8 生产可观测性（B1）：request_id 上下文追踪、脱敏结构化日志、低基数 Prometheus 指标与 live/ready 探针。

严格安全不变量：
1. 任何指标标签均严禁包含查询正文、用户 ID、邮箱、文件路径、Token 或密钥（仅允许低基数有限集合）；
2. `/health/live` 与 `/health/ready` 绝不调用任何付费模型接口；
3. `/metrics` 默认受系统管理员 Bearer 鉴权或 `WIKIVELA_METRICS_TOKEN` 保护，避免未授权暴露内部状态。
"""

from __future__ import annotations

import contextvars
import json
import logging
import re
import threading
import uuid
from collections import defaultdict
from time import perf_counter
from typing import Any

from backend.enterprise.security import redact_pii

request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar(
    "wikivela_request_id", default="-"
)

_LOG = logging.getLogger("wikivela.structured")
_UUID_SEG_RE = re.compile(r"/[a-z]{2,5}_[a-f0-9]{6,}|/[0-9a-f-]{16,}|/\d+")


def normalize_route_group(path: str) -> str:
    """将动态路径归一化为低基数路由分组，防止 Prometheus 基数爆炸。"""
    if not path:
        return "/"
    clean = path.split("?", 1)[0]
    norm = _UUID_SEG_RE.sub("/:id", clean)
    parts = [p for p in norm.split("/") if p]
    if len(parts) <= 4:
        return "/" + "/".join(parts)
    return "/" + "/".join(parts[:4]) + "/..."


def emit_structured_log(event: str, **fields: Any) -> None:
    """输出带 request_id 且经 PII 脱敏的单行 JSON 日志。"""
    safe_fields: dict[str, Any] = {
        "event": event,
        "request_id": request_id_var.get("-"),
    }
    for k, v in fields.items():
        lk = k.lower()
        if any(s in lk for s in ("secret", "token", "password", "api_key", "authorization", "cookie")):
            safe_fields[k] = "[REDACTED]"
        elif isinstance(v, str):
            safe_fields[k] = redact_pii(v)[:300]
        else:
            safe_fields[k] = v
    _LOG.info(json.dumps(safe_fields, ensure_ascii=False, sort_keys=True))


class MetricsRegistry:
    """轻量线程安全低基数 Prometheus 指标注册表（零外部强依赖）。"""

    _BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._http_total: dict[tuple[str, str, str], int] = defaultdict(int)
        self._http_dur_sum: dict[tuple[str, str], float] = defaultdict(float)
        self._http_dur_count: dict[tuple[str, str], int] = defaultdict(int)
        self._http_dur_buckets: dict[tuple[str, str, float], int] = defaultdict(int)
        self._retrieval_count: dict[str, int] = defaultdict(int)
        self._retrieval_sum: dict[str, float] = defaultdict(float)
        self._retrieval_cache: dict[str, int] = defaultdict(int)
        self._model_calls: dict[tuple[str, str], int] = defaultdict(int)
        self._model_tokens: dict[tuple[str, str], int] = defaultdict(int)
        self._model_usage_unknown: dict[str, int] = defaultdict(int)
        self._job_events: dict[tuple[str, str], int] = defaultdict(int)
        self._errors: dict[str, int] = defaultdict(int)

    def record_http(self, method: str, path: str, status_code: int, duration_sec: float) -> None:
        m = method.upper()[:8]
        rg = normalize_route_group(path)
        sc = f"{status_code // 100}xx"
        with self._lock:
            self._http_total[(m, rg, sc)] += 1
            self._http_dur_sum[(m, rg)] += max(0.0, duration_sec)
            self._http_dur_count[(m, rg)] += 1
            for b in self._BUCKETS:
                if duration_sec <= b:
                    self._http_dur_buckets[(m, rg, b)] += 1
            if status_code >= 500:
                self._errors["http_5xx"] += 1

    def record_retrieval(
        self, mode: str, duration_sec: float, *, cache_hit: bool | None = None
    ) -> None:
        safe_mode = re.sub(r"[^a-z0-9_]", "_", mode.lower())[:32] or "unknown"
        with self._lock:
            self._retrieval_count[safe_mode] += 1
            self._retrieval_sum[safe_mode] += max(0.0, duration_sec)
            if cache_hit is not None:
                self._retrieval_cache["hit" if cache_hit else "miss"] += 1

    def record_model_call(
        self,
        kind: str,
        outcome: str,
        *,
        prompt_tokens: int | None = None,
        completion_tokens: int | None = None,
    ) -> None:
        k = re.sub(r"[^a-z0-9_]", "_", kind.lower())[:24] or "llm"
        o = re.sub(r"[^a-z0-9_]", "_", outcome.lower())[:24] or "ok"
        with self._lock:
            self._model_calls[(k, o)] += 1
            if o not in {"ok", "success"}:
                self._errors[f"model_{k}"] += 1
            elif k in {"llm", "vlm", "embedding"}:
                if prompt_tokens is None and completion_tokens is None:
                    self._model_usage_unknown[k] += 1
                else:
                    if prompt_tokens is not None and prompt_tokens > 0:
                        self._model_tokens[(k, "prompt")] += int(prompt_tokens)
                    if completion_tokens is not None and completion_tokens > 0:
                        self._model_tokens[(k, "completion")] += int(completion_tokens)

    def record_job(self, kind: str, status: str) -> None:
        k = re.sub(r"[^a-z0-9_]", "_", kind.lower())[:24] or "job"
        s = re.sub(r"[^a-z0-9_]", "_", status.lower())[:24] or "unknown"
        with self._lock:
            self._job_events[(k, s)] += 1
            if s == "failed":
                self._errors[f"job_{k}"] += 1

    def record_error(self, category: str) -> None:
        c = re.sub(r"[^a-z0-9_]", "_", category.lower())[:32] or "unknown"
        with self._lock:
            self._errors[c] += 1

    def render_prometheus(self, *, db_ready: int = 1, active_jobs: int = 0, failed_jobs: int = 0) -> str:
        lines: list[str] = [
            "# HELP wikivela_ready Readiness gauge (1=ready, 0=degraded)",
            "# TYPE wikivela_ready gauge",
            f"wikivela_ready {1 if db_ready else 0}",
            "# HELP wikivela_background_jobs Current background job queue gauge",
            "# TYPE wikivela_background_jobs gauge",
            f'wikivela_background_jobs{{state="active"}} {int(active_jobs)}',
            f'wikivela_background_jobs{{state="failed"}} {int(failed_jobs)}',
        ]
        with self._lock:
            lines.append("# HELP wikivela_http_requests_total Total HTTP requests by low-cardinality route group")
            lines.append("# TYPE wikivela_http_requests_total counter")
            for (m, rg, sc), cnt in sorted(self._http_total.items()):
                lines.append(
                    f'wikivela_http_requests_total{{method="{m}",route="{rg}",status_class="{sc}"}} {cnt}'
                )

            lines.append("# HELP wikivela_http_request_duration_seconds HTTP request latency histogram")
            lines.append("# TYPE wikivela_http_request_duration_seconds histogram")
            for (m, rg), total_cnt in sorted(self._http_dur_count.items()):
                for b in self._BUCKETS:
                    bc = self._http_dur_buckets.get((m, rg, b), 0)
                    lines.append(
                        f'wikivela_http_request_duration_seconds_bucket{{method="{m}",route="{rg}",le="{b}"}} {bc}'
                    )
                lines.append(
                    f'wikivela_http_request_duration_seconds_bucket{{method="{m}",route="{rg}",le="+Inf"}} {total_cnt}'
                )
                lines.append(
                    f'wikivela_http_request_duration_seconds_sum{{method="{m}",route="{rg}"}} {self._http_dur_sum[(m, rg)]:.6f}'
                )
                lines.append(
                    f'wikivela_http_request_duration_seconds_count{{method="{m}",route="{rg}"}} {total_cnt}'
                )

            lines.append("# HELP wikivela_retrieval_duration_seconds_sum Retrieval time sum by mode")
            lines.append("# TYPE wikivela_retrieval_duration_seconds_sum counter")
            for mode, s in sorted(self._retrieval_sum.items()):
                lines.append(f'wikivela_retrieval_duration_seconds_sum{{mode="{mode}"}} {s:.6f}')
                lines.append(f'wikivela_retrieval_duration_seconds_count{{mode="{mode}"}} {self._retrieval_count[mode]}')

            lines.append("# HELP wikivela_retrieval_cache_total Retrieval cache hits and misses")
            lines.append("# TYPE wikivela_retrieval_cache_total counter")
            for res_lbl, cnt in sorted(self._retrieval_cache.items()):
                lines.append(f'wikivela_retrieval_cache_total{{result="{res_lbl}"}} {cnt}')

            lines.append("# HELP wikivela_model_calls_total Model and reranker invocation counts")
            lines.append("# TYPE wikivela_model_calls_total counter")
            for (k, o), cnt in sorted(self._model_calls.items()):
                lines.append(f'wikivela_model_calls_total{{kind="{k}",outcome="{o}"}} {cnt}')

            lines.append("# HELP wikivela_model_tokens_total Model token usage counts")
            lines.append("# TYPE wikivela_model_tokens_total counter")
            for (k, tt), cnt in sorted(self._model_tokens.items()):
                lines.append(f'wikivela_model_tokens_total{{kind="{k}",token_type="{tt}"}} {cnt}')

            lines.append("# HELP wikivela_model_usage_unknown_total Successful model calls without upstream token usage")
            lines.append("# TYPE wikivela_model_usage_unknown_total counter")
            for k, cnt in sorted(self._model_usage_unknown.items()):
                lines.append(f'wikivela_model_usage_unknown_total{{kind="{k}"}} {cnt}')

            lines.append("# HELP wikivela_job_events_total Background job event counts")
            lines.append("# TYPE wikivela_job_events_total counter")
            for (k, s), cnt in sorted(self._job_events.items()):
                lines.append(f'wikivela_job_events_total{{kind="{k}",status="{s}"}} {cnt}')

            lines.append("# HELP wikivela_errors_total Error counts by category")
            lines.append("# TYPE wikivela_errors_total counter")
            for cat, cnt in sorted(self._errors.items()):
                lines.append(f'wikivela_errors_total{{category="{cat}"}} {cnt}')

        return "\n".join(lines) + "\n"


def new_request_id(incoming: str | None = None) -> str:
    if incoming:
        cleaned = re.sub(r"[^A-Za-z0-9_.\-]", "", incoming.strip())[:64]
        if cleaned:
            return cleaned
    return f"req_{uuid.uuid4().hex[:12]}"


def evaluate_readiness(container: Any) -> tuple[bool, dict[str, Any]]:
    """就绪检查：验证数据库连通、迁移完整性与后台队列状态；绝不调用付费模型。"""
    t0 = perf_counter()
    checks: dict[str, Any] = {}
    ok = True

    try:
        with container.db.connect() as conn:
            conn.execute("SELECT 1").fetchone()
            mig_cnt = 0
            has_mig = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='schema_migrations'"
            ).fetchone()
            if has_mig:
                mig_cnt = int(
                    conn.execute("SELECT COUNT(*) FROM schema_migrations").fetchone()[0]
                )
            failed_jobs = 0
            active_jobs = 0
            for tbl in ("jobs", "background_jobs"):
                has_tbl = conn.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (tbl,)
                ).fetchone()
                if has_tbl:
                    failed_jobs += int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM {tbl} WHERE status IN ('failed', 'paused_revoked')"
                        ).fetchone()[0]
                    )
                    active_jobs += int(
                        conn.execute(
                            f"SELECT COUNT(*) FROM {tbl} WHERE status IN ('queued', 'running')"
                        ).fetchone()[0]
                    )
            has_batches = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='ingestion_batches'"
            ).fetchone()
            if has_batches:
                failed_jobs += int(
                    conn.execute(
                        "SELECT COUNT(*) FROM ingestion_batches WHERE status IN ('failed', 'partial_failed')"
                    ).fetchone()[0]
                )
                active_jobs += int(
                    conn.execute(
                        "SELECT COUNT(*) FROM ingestion_batches WHERE status IN ('queued', 'running')"
                    ).fetchone()[0]
                )
        checks["database"] = {"ok": True, "migrations": mig_cnt}
        checks["jobs"] = {
            "ok": True,
            "active_jobs": active_jobs,
            "failed_jobs": failed_jobs,
            "degraded": failed_jobs > 0,
        }
    except Exception as exc:
        ok = False
        checks["database"] = {"ok": False, "error": str(exc)[:200]}
        checks["jobs"] = {"ok": False, "active_jobs": 0, "failed_jobs": 0}

    return ok, {
        "status": "ready" if ok else "not_ready",
        "elapsed_ms": round((perf_counter() - t0) * 1000.0, 2),
        "checks": checks,
    }
