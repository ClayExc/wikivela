"""v0.6 SQLite 持久任务队列与自动化调度引擎（N62 & N65）。

核心不变量：
1. 幂等去重：相同 `idempotency_key` 重复触发只入队/运行一次。
2. 同源不并发：相同 `resource_key` 同一时刻只允许一个 `running` 任务。
3. 租约、心跳、超时、指数退避重试与重启恢复（进程中断后超时租约可自动回收继续执行）。
4. 所有者失权后自动停止（`paused_revoked`），绝不在无权限下继续同步或定时跑助手。
5. 脱敏事件流记录，按任务关联数据源同步、检索与助手运行，不暴露凭据。
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta, timezone
from time import perf_counter
from typing import Any

from backend.agents.runner import AgentService
from backend.core.deps import AppContainer
from backend.core.observability import emit_structured_log, request_id_var
from backend.core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from backend.integrations.sync_engine import SyncSourceService, redact_error
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


def _iso_after(seconds: int) -> str:
    return (datetime.now(timezone.utc) + timedelta(seconds=seconds)).isoformat()


class JobQueueService:
    def __init__(self, container: AppContainer):
        self.container = container

    def _serialize(self, row: Any) -> dict[str, Any]:
        return {
            "job_id": row["job_id"],
            "job_type": row["job_type"],
            "resource_key": row["resource_key"],
            "kb_id": row["kb_id"],
            "owner_user_id": row["owner_user_id"],
            "payload": json.loads(row["payload_json"] or "{}"),
            "status": row["status"],
            "trigger_mode": row["trigger_mode"],
            "schedule_interval_sec": row["schedule_interval_sec"],
            "next_run_at": row["next_run_at"],
            "idempotency_key": row["idempotency_key"],
            "attempt": row["attempt"],
            "max_attempts": row["max_attempts"],
            "lease_owner": row["lease_owner"],
            "lease_expires_at": row["lease_expires_at"],
            "heartbeat_at": row["heartbeat_at"],
            "timeout_seconds": row["timeout_seconds"],
            "progress": json.loads(row["progress_json"] or "{}"),
            "result": json.loads(row["result_json"] or "{}"),
            "error_message": row["error_message"],
            "elapsed_ms": row["elapsed_ms"],
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    def record_event(
        self,
        job_id: str,
        stage: str,
        level: str,
        message: str,
        detail: dict[str, Any] | None = None,
        elapsed_ms: float = 0.0,
    ) -> None:
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO job_events (
                    event_id, job_id, stage, level, message,
                    detail_json, elapsed_ms, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"jev_{uuid.uuid4().hex[:10]}",
                    job_id,
                    stage[:40],
                    level if level in {"info", "warn", "error"} else "info",
                    redact_error(message),
                    json.dumps(detail or {}, ensure_ascii=False)[:4000],
                    round(elapsed_ms, 2),
                    utc_now_iso(),
                ),
            )

    def enqueue(
        self,
        *,
        user: UserRecord,
        job_type: str,
        resource_key: str,
        kb_id: str | None,
        payload: dict[str, Any],
        trigger_mode: str = "immediate",
        schedule_interval_sec: int = 0,
        run_after_sec: int = 0,
        idempotency_key: str | None = None,
        max_attempts: int = 3,
        timeout_seconds: int = 120,
    ) -> dict[str, Any]:
        if job_type not in {"source_sync", "agent_scheduled"}:
            raise ValidationError("不支持的任务类型")
        if trigger_mode not in {"immediate", "once", "recurring"}:
            raise ValidationError("调度模式仅支持 immediate、once 或 recurring")
        if kb_id:
            self.container.space_service.require_kb_access(
                user=user, kb_id=kb_id, require_manager=True
            )
        if trigger_mode == "recurring" and schedule_interval_sec < 60:
            raise ValidationError("周期任务最小间隔为 60 秒")

        clean_idem = idempotency_key.strip()[:120] if idempotency_key else None
        if clean_idem:
            with self.container.db.connect() as conn:
                existing = conn.execute(
                    "SELECT * FROM jobs WHERE idempotency_key=?", (clean_idem,)
                ).fetchone()
            if existing:
                return self._serialize(existing)

        job_id = f"job_{uuid.uuid4().hex[:12]}"
        now = utc_now_iso()
        next_run = _iso_after(max(0, run_after_sec)) if run_after_sec > 0 else now
        req_id = request_id_var.get("-")
        enriched_payload = dict(payload)
        if req_id and req_id != "-" and "_request_id" not in enriched_payload:
            enriched_payload["_request_id"] = req_id
        with self.container.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO jobs (
                    job_id, job_type, resource_key, kb_id, owner_user_id,
                    payload_json, status, trigger_mode, schedule_interval_sec,
                    next_run_at, idempotency_key, attempt, max_attempts,
                    timeout_seconds, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, 0, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    job_type,
                    resource_key,
                    kb_id,
                    user.user_id,
                    json.dumps(enriched_payload, ensure_ascii=False),
                    trigger_mode,
                    max(0, int(schedule_interval_sec)),
                    next_run,
                    clean_idem,
                    max(1, min(5, int(max_attempts))),
                    max(10, min(600, int(timeout_seconds))),
                    now,
                    now,
                ),
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        self.container.metrics.record_job(job_type, "queued")
        emit_structured_log("job.enqueue", job_id=job_id, job_type=job_type, trigger_mode=trigger_mode)
        self.record_event(
            job_id,
            "enqueue",
            "info",
            f"任务已入队（{job_type} · {trigger_mode}）",
            {"request_id": req_id} if req_id != "-" else None,
        )
        return self._serialize(row)

    def recover_expired_leases(self) -> int:
        """恢复进程异常中断后租约已过期的 running 任务。"""
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            rows = conn.execute(
                "SELECT job_id, attempt, max_attempts FROM jobs WHERE status='running' AND lease_expires_at IS NOT NULL AND lease_expires_at < ?",
                (now,),
            ).fetchall()
            recovered = 0
            for r in rows:
                if r["attempt"] >= r["max_attempts"]:
                    conn.execute(
                        "UPDATE jobs SET status='failed', lease_owner=NULL, error_message='任务租约超时且已达最大重试次数', updated_at=? WHERE job_id=?",
                        (now, r["job_id"]),
                    )
                else:
                    conn.execute(
                        "UPDATE jobs SET status='queued', lease_owner=NULL, lease_expires_at=NULL, next_run_at=?, updated_at=? WHERE job_id=?",
                        (now, now, r["job_id"]),
                    )
                recovered += 1
        for r in rows:
            self.record_event(
                r["job_id"],
                "recover",
                "warn",
                "检测到上次执行中断或租约过期，已自动回收等待恢复",
            )
        return recovered

    def claim_next(self, worker_id: str, lease_seconds: int = 60) -> dict[str, Any] | None:
        """原子认领一条到期任务，严格保证同 resource_key 不并发。"""
        self.recover_expired_leases()
        now = utc_now_iso()
        lease_exp = _iso_after(lease_seconds)
        with self.container.db.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            # 查找到期且相同 resource_key 没有正在 running 的任务
            row = conn.execute(
                """
                SELECT j.* FROM jobs j
                WHERE j.status='queued' AND j.next_run_at <= ?
                  AND NOT EXISTS (
                      SELECT 1 FROM jobs r
                      WHERE r.resource_key = j.resource_key AND r.status = 'running'
                  )
                ORDER BY j.next_run_at ASC, j.created_at ASC
                LIMIT 1
                """,
                (now,),
            ).fetchone()
            if not row:
                return None
            conn.execute(
                """
                UPDATE jobs SET
                    status='running', attempt=attempt+1, lease_owner=?,
                    lease_expires_at=?, heartbeat_at=?, updated_at=?
                WHERE job_id=? AND status='queued'
                """,
                (worker_id, lease_exp, now, now, row["job_id"]),
            )
            claimed = conn.execute(
                "SELECT * FROM jobs WHERE job_id=?", (row["job_id"],)
            ).fetchone()
        return self._serialize(claimed)

    def heartbeat(self, job_id: str, worker_id: str, extend_seconds: int = 60) -> None:
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET heartbeat_at=?, lease_expires_at=?, updated_at=? WHERE job_id=? AND lease_owner=? AND status='running'",
                (now, _iso_after(extend_seconds), now, job_id, worker_id),
            )

    def run_claimed_job(self, job: dict[str, Any], worker_id: str = "inline") -> dict[str, Any]:
        """执行已认领的任务（校验所有者实时权限，按类型派发同步或只读助手定时任务）。"""

        job_id = job["job_id"]
        t0 = perf_counter()
        owner = self.container.auth_repo.get_by_id(job["owner_user_id"])
        if not owner or not owner.is_active:
            return self._mark_revoked(job_id, "任务所有者账号已停用或不存在，调度已停止")

        if job["kb_id"]:
            try:
                self.container.space_service.require_kb_access(
                    user=owner, kb_id=job["kb_id"], require_manager=True
                )
            except ForbiddenError:
                return self._mark_revoked(job_id, "任务所有者已失去知识库管理权限，自动化任务已停止")

        self.record_event(job_id, "start", "info", f"Worker({worker_id}) 开始第 {job['attempt']} 次执行")
        try:
            if job["job_type"] == "source_sync":
                source_id = str(job["payload"].get("source_id") or "")
                res = SyncSourceService(self.container).execute_sync(
                    user=owner,
                    source_id=source_id,
                    on_event=lambda stg, lvl, msg, det: (
                        self.heartbeat(job_id, worker_id),
                        self.record_event(job_id, stg, lvl, msg, det),
                    ),
                )
                result = res
            elif job["job_type"] == "agent_scheduled":
                agent_id = str(job["payload"].get("agent_id") or "")
                query = str(job["payload"].get("query") or "")
                # 定时助手任务强制仅允许只读工具，绝不后台无人审批写入！
                run = AgentService(self.container).start_run(
                    user=owner,
                    agent_id=agent_id,
                    query=query,
                    channel_type="scheduled_job",
                    channel_id=job_id,
                    allowed_tools_override=["kb_search", "read_source", "search_wiki"],
                )
                self.record_event(
                    job_id,
                    "agent_run",
                    "info",
                    f"只读定时助手执行完成：{run['run_id']}（{run['status']}）",
                    {"run_id": run["run_id"], "status": run["status"]},
                )
                result = {
                    "run_id": run["run_id"],
                    "status": run["status"],
                    "citations": len(run["citations"]),
                }
            else:
                raise ValidationError(f"未知任务类型：{job['job_type']}")

            elapsed = round((perf_counter() - t0) * 1000, 2)
            now = utc_now_iso()
            with self.container.db.connect() as conn:
                conn.execute(
                    """
                    UPDATE jobs SET
                        status='succeeded', result_json=?, error_message=NULL,
                        lease_owner=NULL, lease_expires_at=NULL,
                        elapsed_ms=?, updated_at=?
                    WHERE job_id=?
                    """,
                    (json.dumps(result, ensure_ascii=False), elapsed, now, job_id),
                )
                # 周期任务完成后自动排下一次
                if job["trigger_mode"] == "recurring" and job["schedule_interval_sec"] >= 60:
                    next_id = f"job_{uuid.uuid4().hex[:12]}"
                    next_at = _iso_after(int(job["schedule_interval_sec"]))
                    conn.execute(
                        """
                        INSERT INTO jobs (
                            job_id, job_type, resource_key, kb_id, owner_user_id,
                            payload_json, status, trigger_mode, schedule_interval_sec,
                            next_run_at, attempt, max_attempts, timeout_seconds,
                            created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, 'queued', 'recurring', ?, ?, 0, ?, ?, ?, ?)
                        """,
                        (
                            next_id,
                            job["job_type"],
                            job["resource_key"],
                            job["kb_id"],
                            job["owner_user_id"],
                            json.dumps(job["payload"], ensure_ascii=False),
                            job["schedule_interval_sec"],
                            next_at,
                            job["max_attempts"],
                            job["timeout_seconds"],
                            now,
                            now,
                        ),
                    )
            self.container.metrics.record_job(job["job_type"], "succeeded")
            emit_structured_log(
                "job.succeeded",
                job_id=job_id,
                job_type=job["job_type"],
                origin_request_id=job["payload"].get("_request_id", "-"),
                elapsed_ms=elapsed,
            )
            self.record_event(job_id, "done", "info", "任务执行成功", result, elapsed)
        except Exception as exc:
            elapsed = round((perf_counter() - t0) * 1000, 2)
            err = redact_error(str(exc))
            now = utc_now_iso()
            will_retry = job["attempt"] < job["max_attempts"] and job["trigger_mode"] != "immediate"
            backoff_sec = min(300, 15 * (2 ** max(0, job["attempt"] - 1)))
            self.container.metrics.record_job(
                job["job_type"], "retry" if will_retry else "failed"
            )
            emit_structured_log(
                "job.failed",
                job_id=job_id,
                job_type=job["job_type"],
                origin_request_id=job["payload"].get("_request_id", "-"),
                will_retry=will_retry,
                elapsed_ms=elapsed,
            )
            with self.container.db.connect() as conn:
                if will_retry:
                    conn.execute(
                        """
                        UPDATE jobs SET
                            status='queued', next_run_at=?, error_message=?,
                            lease_owner=NULL, lease_expires_at=NULL,
                            elapsed_ms=?, updated_at=?
                        WHERE job_id=?
                        """,
                        (_iso_after(backoff_sec), err, elapsed, now, job_id),
                    )
                else:
                    conn.execute(
                        """
                        UPDATE jobs SET
                            status='failed', error_message=?,
                            lease_owner=NULL, lease_expires_at=NULL,
                            elapsed_ms=?, updated_at=?
                        WHERE job_id=?
                        """,
                        (err, elapsed, now, job_id),
                    )
            self.record_event(
                job_id,
                "error",
                "error",
                f"任务执行失败{f'（{backoff_sec}s 后退避重试）' if will_retry else ''}：{err}",
                {},
                elapsed,
            )

        with self.container.db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        return self._serialize(row)

    def _mark_revoked(self, job_id: str, reason: str) -> dict[str, Any]:
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                """
                UPDATE jobs SET
                    status='paused_revoked', error_message=?,
                    lease_owner=NULL, lease_expires_at=NULL, updated_at=?
                WHERE job_id=?
                """,
                (reason, now, job_id),
            )
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        self.record_event(job_id, "auth", "warn", reason)
        return self._serialize(row)

    def process_one(self, worker_id: str = "inline") -> dict[str, Any] | None:
        claimed = self.claim_next(worker_id=worker_id)
        if not claimed:
            return None
        return self.run_claimed_job(claimed, worker_id=worker_id)

    def list_jobs(
        self,
        user: UserRecord,
        *,
        status: str | None = None,
        job_type: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        manageable = {
            s["kb_id"]
            for s in self.container.space_service.list_spaces(user)
            if user.system_role == "admin" or s["user_role"] == "manager"
        }
        with self.container.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM jobs ORDER BY created_at DESC LIMIT ?",
                (max(1, min(200, limit)),),
            ).fetchall()
        out = []
        for r in rows:
            if user.system_role != "admin":
                if r["owner_user_id"] != user.user_id and r["kb_id"] not in manageable:
                    continue
            if status and r["status"] != status:
                continue
            if job_type and r["job_type"] != job_type:
                continue
            out.append(self._serialize(r))
        return out

    def get_job_with_events(self, user: UserRecord, job_id: str) -> dict[str, Any]:
        with self.container.db.connect() as conn:
            row = conn.execute("SELECT * FROM jobs WHERE job_id=?", (job_id,)).fetchone()
        if not row:
            raise NotFoundError("任务不存在")
        if user.system_role != "admin" and row["owner_user_id"] != user.user_id:
            if not row["kb_id"]:
                raise ForbiddenError("无权查看该任务详情")
            self.container.space_service.require_kb_access(
                user=user, kb_id=row["kb_id"], require_manager=True
            )
        with self.container.db.connect() as conn:
            ev_rows = conn.execute(
                "SELECT * FROM job_events WHERE job_id=? ORDER BY created_at ASC",
                (job_id,),
            ).fetchall()
        item = self._serialize(row)
        item["events"] = [
            {
                "event_id": e["event_id"],
                "stage": e["stage"],
                "level": e["level"],
                "message": e["message"],
                "detail": json.loads(e["detail_json"] or "{}"),
                "elapsed_ms": e["elapsed_ms"],
                "created_at": e["created_at"],
            }
            for e in ev_rows
        ]
        return item

    def cancel_job(self, user: UserRecord, job_id: str) -> dict[str, Any]:
        item = self.get_job_with_events(user, job_id)
        if item["status"] not in {"queued", "running"}:
            raise ConflictError("仅排队中或运行中的任务可取消")
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='cancelled', lease_owner=NULL, lease_expires_at=NULL, updated_at=? WHERE job_id=?",
                (now, job_id),
            )
        self.record_event(job_id, "cancel", "warn", f"已由 {user.display_name} 取消任务")
        return self.get_job_with_events(user, job_id)

    def sync_source_recurring_schedule(
        self, *, user: UserRecord, source: dict[str, Any]
    ) -> dict[str, Any] | None:
        """按数据源启停状态与周期配置自动维护对应 `recurring` 队列任务。"""
        resource_key = f"source:{source['source_id']}"
        now = utc_now_iso()
        interval = int(source.get("schedule_interval_sec") or 0)
        enabled = bool(source.get("enabled", True))
        with self.container.db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='cancelled', updated_at=? WHERE resource_key=? AND trigger_mode='recurring' AND status='queued'",
                (now, resource_key),
            )
        if not enabled or interval < 60:
            return None
        return self.enqueue(
            user=user,
            job_type="source_sync",
            resource_key=resource_key,
            kb_id=source["kb_id"],
            payload={"source_id": source["source_id"], "source_name": source["name"]},
            trigger_mode="recurring",
            schedule_interval_sec=interval,
            run_after_sec=interval,
        )

    def retry_job(self, user: UserRecord, job_id: str, execute_now: bool = True) -> dict[str, Any]:
        item = self.get_job_with_events(user, job_id)
        if item["status"] not in {"failed", "cancelled"}:
            raise ConflictError("仅失败或已取消的任务支持重试")
        now = utc_now_iso()
        with self.container.db.connect() as conn:
            conn.execute(
                "UPDATE jobs SET status='queued', attempt=0, error_message=NULL, next_run_at=?, updated_at=? WHERE job_id=?",
                (now, now, job_id),
            )
        self.record_event(job_id, "retry", "info", f"由 {user.display_name} 手动触发重试")
        if execute_now:
            claimed = self.claim_next(worker_id="retry")
            if claimed and claimed["job_id"] == job_id:
                self.run_claimed_job(claimed, worker_id="retry")
        return self.get_job_with_events(user, job_id)
