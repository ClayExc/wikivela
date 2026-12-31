"""v0.7 持久化安全控制：SQLite 原子限流桶、防篡改 SHA-256 审计哈希链与 PII 脱敏。"""

from __future__ import annotations

import hashlib
import json
import re
import time
from typing import Any

from backend.core.exceptions import AppError
from backend.storage.db import Database, utc_now_iso

_GENESIS_HASH = "0" * 64
_PHONE_RE = re.compile(r"(?<!\d)(1[3-9]\d)\d{4}(\d{4})(?!\d)")
_IDCARD_RE = re.compile(r"(?<!\d)(\d{4})\d{10,12}([0-9Xx]{2})(?!\d)")
_EMAIL_RE = re.compile(r"([A-Za-z0-9._%+-]{2})[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")
_SECRET_RE = re.compile(
    r"(Bearer\s+[A-Za-z0-9._\-]+|Basic\s+[A-Za-z0-9+/=]+|sk-[A-Za-z0-9_\-]{6,}|wv_[A-Za-z0-9_\-]{6,})",
    re.IGNORECASE,
)


def redact_pii(text: str) -> str:
    """对手机号、身份证号、邮箱与密钥进行不可逆脱敏。"""
    s = str(text or "")
    s = _SECRET_RE.sub("[REDACTED]", s)
    s = _IDCARD_RE.sub(r"\1************\2", s)
    s = _PHONE_RE.sub(r"\1****\2", s)
    s = _EMAIL_RE.sub(r"\1***\2", s)
    return s


def check_db_rate_limit(
    db: Database, bucket_key: str, rpm: int, window_seconds: float = 60.0
) -> None:
    """基于 SQLite 事务的持久化滑动窗口限流（跨重启与多 worker 一致）。"""
    limit = max(1, int(rpm))
    now = time.time()
    cutoff = now - window_seconds
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute(
            "DELETE FROM rate_limit_buckets WHERE bucket_key=? AND hit_ts < ?",
            (bucket_key, cutoff),
        )
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM rate_limit_buckets WHERE bucket_key=?",
            (bucket_key,),
        ).fetchone()
        if row and int(row["cnt"]) >= limit:
            raise AppError(
                "请求过于频繁，已触发持久化限流保护，请稍后再试",
                code="RATE_LIMITED",
                status_code=429,
            )
        conn.execute(
            "INSERT INTO rate_limit_buckets (bucket_key, hit_ts) VALUES (?, ?)",
            (bucket_key, now),
        )


def _compute_entry_hash(
    prev_hash: str,
    actor_user_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str,
    kb_id: str | None,
    outcome: str,
    detail_json: str,
    created_at: str,
) -> str:
    payload = json.dumps(
        [
            prev_hash,
            actor_user_id or "",
            action,
            resource_type,
            resource_id,
            kb_id or "",
            outcome,
            detail_json,
            created_at,
        ],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def append_audit_chain(
    db: Database,
    *,
    actor_user_id: str | None,
    action: str,
    resource_type: str,
    resource_id: str,
    kb_id: str | None = None,
    outcome: str = "success",
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """写入带前驱哈希链的防篡改审计记录。"""
    sanitized_detail = {
        k: redact_pii(v) if isinstance(v, str) else v
        for k, v in (detail or {}).items()
    }
    detail_json = json.dumps(sanitized_detail, ensure_ascii=False, sort_keys=True)
    created_at = utc_now_iso()
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        last = conn.execute(
            "SELECT entry_hash FROM enterprise_audit_chain ORDER BY id DESC LIMIT 1"
        ).fetchone()
        prev_hash = last["entry_hash"] if last else _GENESIS_HASH
        entry_hash = _compute_entry_hash(
            prev_hash,
            actor_user_id,
            action,
            resource_type,
            resource_id,
            kb_id,
            outcome,
            detail_json,
            created_at,
        )
        cur = conn.execute(
            """
            INSERT INTO enterprise_audit_chain (
                actor_user_id, action, resource_type, resource_id, kb_id,
                outcome, detail_json, prev_hash, entry_hash, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                actor_user_id,
                action,
                resource_type,
                resource_id,
                kb_id,
                outcome,
                detail_json,
                prev_hash,
                entry_hash,
                created_at,
            ),
        )
        row_id = cur.lastrowid
    return {
        "id": row_id,
        "action": action,
        "outcome": outcome,
        "prev_hash": prev_hash,
        "entry_hash": entry_hash,
        "created_at": created_at,
    }


def verify_audit_chain(db: Database) -> dict[str, Any]:
    """逐条校验审计链哈希连续性，检出任意修改、伪造或中间删行。"""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM enterprise_audit_chain ORDER BY id ASC"
        ).fetchall()
    expected_prev = _GENESIS_HASH
    checked = 0
    for row in rows:
        checked += 1
        if row["prev_hash"] != expected_prev:
            return {
                "ok": False,
                "checked_entries": checked,
                "broken_at_id": row["id"],
                "reason": f"审计记录 #{row['id']} 的前驱哈希断裂（疑似被删行或篡改）",
            }
        recomputed = _compute_entry_hash(
            row["prev_hash"],
            row["actor_user_id"],
            row["action"],
            row["resource_type"],
            row["resource_id"],
            row["kb_id"],
            row["outcome"],
            row["detail_json"],
            row["created_at"],
        )
        if recomputed != row["entry_hash"]:
            return {
                "ok": False,
                "checked_entries": checked,
                "broken_at_id": row["id"],
                "reason": f"审计记录 #{row['id']} 内容校验和不匹配（已被篡改）",
            }
        expected_prev = row["entry_hash"]
    return {
        "ok": True,
        "checked_entries": checked,
        "head_hash": expected_prev,
        "broken_at_id": None,
        "reason": "审计哈希链完整无篡改",
    }


def list_audit_chain(db: Database, limit: int = 50) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM enterprise_audit_chain ORDER BY id DESC LIMIT ?",
            (max(1, min(200, limit)),),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "actor_user_id": r["actor_user_id"],
            "action": r["action"],
            "resource_type": r["resource_type"],
            "resource_id": r["resource_id"],
            "kb_id": r["kb_id"],
            "outcome": r["outcome"],
            "detail": json.loads(r["detail_json"] or "{}"),
            "prev_hash": r["prev_hash"][:12],
            "entry_hash": r["entry_hash"][:12],
            "created_at": r["created_at"],
        }
        for r in rows
    ]
