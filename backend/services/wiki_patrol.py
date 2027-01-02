"""v0.9 B2 自维护 Wiki 变更影响差异、手工编辑保护合并与知识巡检服务。

核心不变量（保护 R3 / R4）：
1. 资料更新后列出受影响主题页、旧版 vs 新版证据差异与合并建议；
2. 已人工修订的 Wiki 正文绝不被自动覆盖——仅更新来源引用映射并生成非破坏性合并修订，保留全部手工段落；
3. 巡检覆盖：来源过时主题页、来源失效阻断页、重导入导致分块手工编辑冲突、过期文档版本与库内 FAQ 冲突；
   支持复核处理并再次验证。
"""

from __future__ import annotations

import difflib
import json
import uuid
from datetime import date
from typing import Any

from backend.core.exceptions import ConflictError, NotFoundError
from backend.services.wiki import Wiki
from backend.storage.auth_repo import UserRecord
from backend.storage.db import utc_now_iso


def build_impact_with_diffs(conn: Any, user: UserRecord, kb_id: str) -> dict[str, Any]:
    """返回受资料变更影响的 Wiki 主题页，附带旧版 vs 新版证据差异与手工修订标记。"""
    wiki = Wiki(conn, user)
    wiki.access(kb_id)
    auto_map = {
        r["page_id"]: int(r["auto_revision"])
        for r in conn.execute(
            "SELECT page_id, auto_revision FROM wiki_topics WHERE kb_id = ?", (kb_id,)
        ).fetchall()
    }
    impacted: list[dict[str, Any]] = []

    for row in conn.execute("SELECT page_id, revision, published_revision FROM wiki_pages WHERE kb_id = ?", (kb_id,)):
        pid = row["page_id"]
        try:
            detail = wiki.detail(pid)
        except NotFoundError:
            continue
        if detail["status"] not in {"needs_review", "blocked"}:
            continue

        is_manual = pid not in auto_map or int(row["revision"]) != auto_map[pid]
        evidence_diffs: list[dict[str, Any]] = []
        for ref in detail.get("source_refs") or []:
            if ref.get("status") != "outdated":
                continue
            latest_ver = conn.execute(
                """
                SELECT version_id, version_label FROM document_versions
                WHERE doc_id = ? AND kb_id = ? AND index_status = 'ready' AND is_active = 1
                ORDER BY created_at DESC LIMIT 1
                """,
                (ref["doc_id"], kb_id),
            ).fetchone()
            new_chunk = None
            if latest_ver:
                new_chunk = conn.execute(
                    """
                    SELECT chunk_id, clause_code, section_path, content
                    FROM chunks WHERE version_id = ?
                    ORDER BY chunk_index ASC LIMIT 1
                    """,
                    (latest_ver["version_id"],),
                ).fetchone()
            old_excerpt = ref.get("excerpt", "")
            new_excerpt = (new_chunk["content"][:320] if new_chunk else "")
            diff_text = "\n".join(
                difflib.unified_diff(
                    old_excerpt.splitlines(),
                    new_excerpt.splitlines(),
                    fromfile=f"{ref['doc_title']} {ref['version_label']}",
                    tofile=f"{ref['doc_title']} {latest_ver['version_label'] if latest_ver else '最新'}",
                    lineterm="",
                )
            )
            evidence_diffs.append(
                {
                    "ref_index": ref["ref_index"],
                    "doc_id": ref["doc_id"],
                    "doc_title": ref["doc_title"],
                    "old_version_id": ref["version_id"],
                    "old_version_label": ref["version_label"],
                    "old_excerpt": old_excerpt,
                    "new_version_id": latest_ver["version_id"] if latest_ver else None,
                    "new_version_label": latest_ver["version_label"] if latest_ver else None,
                    "new_chunk_id": new_chunk["chunk_id"] if new_chunk else None,
                    "new_excerpt": new_excerpt,
                    "diff": diff_text,
                }
            )
        impacted.append(
            {
                "page_id": pid,
                "title": detail["title"],
                "status": detail["status"],
                "revision": detail["revision"],
                "published_revision": detail["published_revision"],
                "is_manually_edited": is_manual,
                "suggested_action": (
                    "保留人工修订并合并最新来源引用"
                    if is_manual and detail["status"] == "needs_review"
                    else ("可自动刷新来源草稿" if detail["status"] == "needs_review" else "原来源已删除，请替换或归档")
                ),
                "outdated_docs": detail.get("outdated_docs", []),
                "evidence_diffs": evidence_diffs,
            }
        )
    return {"kb_id": kb_id, "impacted_count": len(impacted), "items": impacted}


def apply_source_update_preserve_manual(
    conn: Any, user: UserRecord, page_id: str, expected_revision: int
) -> dict[str, Any]:
    """将过期引用升级到当前最新就绪版本并附带变更提示，严格保留原手工修订正文。"""
    wiki = Wiki(conn, user)
    page, _ = wiki.page(page_id, write=True)
    if int(page["revision"]) != int(expected_revision):
        raise ConflictError("主题页已有新修订，请刷新后再合并来源更新")

    row = wiki.version(page, page["revision"])
    data = json.loads(row["payload"])
    kb_id = page["kb_id"]
    new_refs: list[dict[str, Any]] = []
    update_notes: list[str] = []

    for ref in data.get("source_refs") or []:
        cur = conn.execute(
            "SELECT is_active FROM document_versions WHERE version_id = ?",
            (ref["version_id"],),
        ).fetchone()
        if cur and cur["is_active"]:
            new_refs.append(ref)
            continue
        latest_ver = conn.execute(
            """
            SELECT version_id, version_label FROM document_versions
            WHERE doc_id = ? AND kb_id = ? AND index_status = 'ready' AND is_active = 1
            ORDER BY created_at DESC LIMIT 1
            """,
            (ref["doc_id"], kb_id),
        ).fetchone()
        if not latest_ver:
            continue
        target_chunk = conn.execute(
            """
            SELECT chunk_id, content FROM chunks
            WHERE version_id = ? ORDER BY chunk_index ASC LIMIT 1
            """,
            (latest_ver["version_id"],),
        ).fetchone()
        if not target_chunk:
            continue
        new_refs.append(
            {
                "ref_index": ref["ref_index"],
                "doc_id": ref["doc_id"],
                "version_id": latest_ver["version_id"],
                "chunk_id": target_chunk["chunk_id"],
            }
        )
        snippet = target_chunk["content"].replace("\n", " ").strip()[:160]
        update_notes.append(
            f"- 来源 [{ref['ref_index']}] 已更新至 **{latest_ver['version_label']}**：{snippet} [{ref['ref_index']}]"
        )

    if not new_refs:
        raise ConflictError("没有可自动映射的新版本来源，请手动重新挑选来源段落")

    # 严格保留人工正文，仅追加非破坏性来源更新对照小节
    content = data.get("content") or ""
    if update_notes:
        note_block = "\n\n### 来源版本更新核对（已保留原有手工内容）\n" + "\n".join(update_notes)
        if "### 来源版本更新核对" not in content:
            content = content.rstrip() + note_block
        else:
            content = content.split("### 来源版本更新核对")[0].rstrip() + note_block

    updated_data = {
        **data,
        "content": content,
        "source_refs": new_refs,
    }
    return wiki.save(kb_id, page_id, int(page["revision"]), updated_data)


def patrol_knowledge_base(conn: Any, user: UserRecord, kb_id: str) -> dict[str, Any]:
    """知识库健康巡检：检测过时 Wiki、阻断 Wiki、过期制度、分块重导入冲突与库内 FAQ 冲突。"""
    wiki = Wiki(conn, user)
    wiki.access(kb_id)
    resolved_rows = conn.execute(
        "SELECT issue_id, status, resolution_note, resolved_at FROM wiki_patrol_resolutions WHERE kb_id = ?",
        (kb_id,),
    ).fetchall()
    resolved_map = {r["issue_id"]: dict(r) for r in resolved_rows}

    issues: list[dict[str, Any]] = []

    # 1) Wiki 过时与阻断页
    impact_info = build_impact_with_diffs(conn, user, kb_id)
    for item in impact_info["items"]:
        itype = "blocked_wiki" if item["status"] == "blocked" else "outdated_wiki"
        iid = f"{itype}:{item['page_id']}:r{item['revision']}"
        issues.append(
            {
                "issue_id": iid,
                "issue_type": itype,
                "severity": "high" if itype == "blocked_wiki" else "medium",
                "target_id": item["page_id"],
                "title": f"Wiki 主题「{item['title']}」{'来源失效' if itype == 'blocked_wiki' else '来源已更新'}",
                "detail": item["suggested_action"],
                "resolved": iid in resolved_map,
                "resolution": resolved_map.get(iid),
            }
        )

    # 2) 已过生效期的活跃文档版本
    today_iso = date.today().isoformat()
    exp_rows = conn.execute(
        """
        SELECT v.version_id, v.doc_id, v.version_label, v.effective_to, d.title
        FROM document_versions v
        JOIN documents d ON d.doc_id = v.doc_id
        WHERE v.kb_id = ? AND v.is_active = 1 AND v.index_status = 'ready'
          AND v.effective_to IS NOT NULL AND v.effective_to != '' AND v.effective_to < ?
        """,
        (kb_id, today_iso),
    ).fetchall()
    for r in exp_rows:
        iid = f"expired_version:{r['version_id']}"
        issues.append(
            {
                "issue_id": iid,
                "issue_type": "expired_version",
                "severity": "medium",
                "target_id": r["version_id"],
                "title": f"文档「{r['title']}」({r['version_label']}) 已过生效截止日 {r['effective_to']}",
                "detail": "请上传最新生效版本或归档旧版本",
                "resolved": iid in resolved_map,
                "resolution": resolved_map.get(iid),
            }
        )

    # 3) 分块曾被手工编辑，但文档后续重导入了新版本（提醒人工核对是否迁移微调）
    conflict_rows = conn.execute(
        """
        SELECT DISTINCT cr.doc_id, cr.version_id AS edited_version_id, d.title,
               (SELECT v2.version_id FROM document_versions v2
                WHERE v2.doc_id = cr.doc_id AND v2.is_active = 1 AND v2.index_status = 'ready'
                ORDER BY v2.created_at DESC LIMIT 1) AS active_version_id
        FROM chunk_revisions cr
        JOIN documents d ON d.doc_id = cr.doc_id
        WHERE cr.kb_id = ?
        """,
        (kb_id,),
    ).fetchall()
    for r in conflict_rows:
        if r["active_version_id"] and r["active_version_id"] != r["edited_version_id"]:
            iid = f"chunk_reimport_conflict:{r['doc_id']}:{r['active_version_id']}"
            issues.append(
                {
                    "issue_id": iid,
                    "issue_type": "chunk_reimport_conflict",
                    "severity": "medium",
                    "target_id": r["doc_id"],
                    "title": f"文档「{r['title']}」重导入新版本，旧版曾有分块人工修订",
                    "detail": "请核对旧版分块人工修订是否需要同步至新版本",
                    "resolved": iid in resolved_map,
                    "resolution": resolved_map.get(iid),
                }
            )

    # 4) 库内同名 FAQ 冲突检测
    faq_dups = conn.execute(
        """
        SELECT normalized_question, COUNT(*) AS cnt, COUNT(DISTINCT answer) AS ans_cnt
        FROM faq_entries
        WHERE kb_id = ? AND enabled = 1 AND review_status = 'approved'
        GROUP BY normalized_question
        HAVING ans_cnt > 1
        """,
        (kb_id,),
    ).fetchall()
    for r in faq_dups:
        iid = f"faq_conflict:{kb_id}:{r['normalized_question'][:40]}"
        issues.append(
            {
                "issue_id": iid,
                "issue_type": "faq_conflict",
                "severity": "high",
                "target_id": r["normalized_question"][:60],
                "title": f"库内存在 {r['ans_cnt']} 条答案冲突的已审核 FAQ（{r['normalized_question'][:30]}）",
                "detail": "请统一保留唯一标准答案并停用重复条目",
                "resolved": iid in resolved_map,
                "resolution": resolved_map.get(iid),
            }
        )

    open_count = sum(1 for i in issues if not i["resolved"])
    return {
        "kb_id": kb_id,
        "total_issues": len(issues),
        "open_issues": open_count,
        "resolved_issues": len(issues) - open_count,
        "issues": issues,
    }


def resolve_patrol_issue(
    conn: Any,
    user: UserRecord,
    *,
    kb_id: str,
    issue_id: str,
    issue_type: str,
    target_id: str,
    resolution_note: str = "",
) -> dict[str, Any]:
    wiki = Wiki(conn, user)
    wiki.access(kb_id, write=True)
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO wiki_patrol_resolutions (
            issue_id, kb_id, issue_type, target_id, status, resolution_note, actor_user_id, resolved_at
        ) VALUES (?, ?, ?, ?, 'resolved', ?, ?, ?)
        ON CONFLICT(issue_id) DO UPDATE SET
            status = 'resolved',
            resolution_note = excluded.resolution_note,
            actor_user_id = excluded.actor_user_id,
            resolved_at = excluded.resolved_at
        """,
        (issue_id[:160], kb_id, issue_type[:40], target_id[:120], resolution_note.strip()[:300], user.user_id, now),
    )
    return {"ok": True, "issue_id": issue_id, "resolved_at": now}
