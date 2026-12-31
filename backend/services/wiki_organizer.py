"""按资料标签与标题整理引用草稿。仅处理当前库，自动任务不调用模型。"""
from collections import defaultdict
import hashlib
import json
import logging
import re

from backend.services.wiki import Wiki
from backend.services.wiki_semantic import semantic_topics
from backend.core.exceptions import ConflictError


def _plain(value):
    # 摘录仅作为文本，避免原文里的编号、链接或标题成为主题页标记。
    return re.sub(r"\s+", " ", re.sub(r"[#`~*_<>|]", " ", value)).strip().translate(
        str.maketrans({"[":"［","]":"］"}))


def _topics(conn, kb):
    """优先首个标签。同主题按稳定文档 ID 分组，长文档按章节顺序轮流取片段。"""
    groups = defaultdict(lambda: defaultdict(list))
    rows = conn.execute("""
        SELECT d.title, d.tags_json, c.doc_id, c.version_id, c.chunk_id,
               v.version_label, substr(c.content,1,600) AS content
        FROM documents d JOIN document_versions v ON v.doc_id=d.doc_id AND d.kb_id=v.kb_id
        JOIN chunks c ON c.version_id=v.version_id AND c.kb_id=d.kb_id AND c.doc_id=d.doc_id
        WHERE d.kb_id=? AND v.index_status='ready' AND v.is_active=1
        ORDER BY d.doc_id,v.created_at DESC,v.version_id,c.chunk_index
    """, (kb,))
    for r in rows:
        tags = json.loads(r["tags_json"] or "[]")
        key = "tag:"+tags[0].casefold() if tags else "doc:"+r["doc_id"]
        entries = groups[key][r["doc_id"]]
        if len(entries) < 3:
            entries.append(r)
    for key, docs in groups.items():
        first = next(iter(docs.values()))[0]
        title = (json.loads(first["tags_json"]) or [first["title"]])[0]
        # 先覆盖每份文档的第一段，再补充第二、第三段。
        selected = [items[i] for i in range(3) for items in docs.values() if i < len(items)][:48]
        selected.sort(key=lambda row:row["doc_id"])
        refs, lines = [], []
        last = None
        for i, row in enumerate(selected, 1):
            if last != row["version_id"]:
                lines.append("## " + _plain(row["title"]) + " · " + _plain(row["version_label"]))
                last = row["version_id"]
            body = _plain(row["content"])
            short = body[:200].rstrip() + ("…" if len(body)>200 else "")
            lines.append(f"- {short} [{i}]")
            refs.append(dict(ref_index=i,doc_id=row["doc_id"],version_id=row["version_id"],chunk_id=row["chunk_id"]))
        doc_count = len({ref["doc_id"] for ref in refs})
        data = dict(title=title[:200], summary=f"摘录自 {doc_count} 份文档，共 {len(refs)} 个片段",
                    content="\n\n".join(lines), source_refs=refs,related_page_ids=[],generated_by_model=False)
        yield key, data, len(docs)-doc_count, [], "tags"


def organize(wiki, kb, *, apply=False, changed_doc=None, mode=None, preview_id=None):
    """调用方在单一快照或写事务内运行。已手工修订的草稿永远不会被自动覆盖。"""
    wiki.access(kb, True)
    conn = wiki.conn
    config = conn.execute("SELECT * FROM wiki_automation WHERE kb_id=?", (kb,)).fetchone()
    mapped = {row["topic_key"]:row for row in conn.execute("""
        SELECT t.*,p.revision,p.published_revision,r.payload FROM wiki_topics t
        JOIN wiki_pages p ON t.page_id=p.page_id
        JOIN wiki_revisions r ON r.page_id=p.page_id AND r.revision=p.revision
        WHERE t.kb_id=?""", (kb,))}
    titles = {json.loads(r[0])["title"].casefold() for r in conn.execute("""
        SELECT r.payload FROM wiki_pages p JOIN wiki_revisions r ON r.page_id=p.page_id
        WHERE p.kb_id=? AND (p.revision=r.revision OR p.published_revision=r.revision)""", (kb,))}
    items = []
    configured = config["mode"] if config else "tags"
    mode = mode or configured
    fingerprint = hashlib.sha256(f"{kb}:{mode}".encode())
    topics = semantic_topics(conn,kb,_plain,mapped) if mode == "semantic" else _topics(conn,kb)
    for key, data, omitted, sources, method in topics:
        row = mapped.get(key)
        old = json.loads(row["payload"]) if row else {}
        if changed_doc and not any(r["doc_id"] == changed_doc for r in
                                   data["source_refs"] + old.get("source_refs", [])):
            continue
        if row:
            if row["revision"] != row["auto_revision"]:
                action = "protected"
            elif old == data:
                action = "unchanged"
            else:
                action = "update"
        else:
            action = "protected" if data["title"].casefold() in titles else "create"
        page_id = row["page_id"] if row else None
        fingerprint.update(json.dumps([key, data, action, page_id, row["revision"] if row else 0],
                                      sort_keys=True, ensure_ascii=False).encode())
        if apply and action in ("create","update"):
            page = wiki.save(kb,page_id,row["revision"] if row else 0,data)
            page_id = page["page_id"]
            conn.execute("""INSERT INTO wiki_topics VALUES(?,?,?,?)
                ON CONFLICT(kb_id,topic_key) DO UPDATE SET auto_revision=excluded.auto_revision""",
                (kb,key,page_id,page["revision"]))
        titles.add(data["title"].casefold())
        items.append(dict(title=data["title"],action=action,page_id=page_id, sources=sources, method=method,
                          summary=data["summary"],omitted=omitted))
    if apply and preview_id and preview_id != fingerprint.hexdigest():
        raise ConflictError("资料或主题已变化，本次未保存。请重新预览后再整理。")
    if apply and changed_doc is None:
        conn.execute("UPDATE wiki_automation SET last_error=NULL WHERE kb_id=?", (kb,))
    return dict(enabled=bool(config and config["enabled"]),items=items,mode=mode,configured_mode=configured,
                preview_id=fingerprint.hexdigest(),
                last_error=config["last_error"] if config and not apply else None)


def after_document(db, actor, kb, doc_id):
    """文档已提交；整理失败只报告错误，不回滚或误标入库结果。"""
    try:
        with db.connect() as conn:
            if not conn.execute("SELECT 1 FROM wiki_automation WHERE kb_id=? AND enabled=1",(kb,)).fetchone():
                return
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("SELECT 1 FROM wiki_automation WHERE kb_id=? AND enabled=1",(kb,)).fetchone():
                organize(Wiki(conn,actor),kb,apply=True,changed_doc=doc_id)
    except Exception:
        logging.getLogger(__name__).warning("Wiki 整理失败，文档已保留")
        try:
            with db.connect() as conn:
                conn.execute("UPDATE wiki_automation SET last_error=? WHERE kb_id=?",
                             ("上次自动整理失败，请重新预览并重试",kb))
        except Exception:
            logging.getLogger(__name__).warning("无法保存 Wiki 整理状态")
