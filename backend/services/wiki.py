"""库内主题页操作。来源只存身份，读取时按真实分块校验权限与状态。"""
import json
import uuid

from backend.core.exceptions import ConflictError, ForbiddenError, NotFoundError, ValidationError
from backend.qa.citations import validate_citations
from backend.storage.db import utc_now_iso
from backend.storage.document_repo import format_location_label


class Wiki:
    def __init__(self, conn, user):
        self.conn = conn
        self.user = user

    def access(self, kb, write=False):
        row = self.conn.execute("""
            SELECT m.role FROM knowledge_bases k
            LEFT JOIN kb_memberships m ON m.kb_id=k.kb_id AND m.user_id=?
            WHERE k.kb_id=?""", (self.user.user_id, kb)).fetchone()
        if row is None or (self.user.system_role != "admin" and not row["role"]):
            raise ForbiddenError("无权访问该知识库")
        manager = self.user.system_role == "admin" or row["role"] == "manager"
        if write and not manager:
            raise ForbiddenError("需要知识库管理权限")
        return manager

    def page(self, page_id, write=False):
        page = self.conn.execute("SELECT * FROM wiki_pages WHERE page_id=?", (page_id,)).fetchone()
        if not page:
            raise NotFoundError("主题页不存在")
        return page, self.access(page["kb_id"], write)

    def version(self, page, number):
        row = self.conn.execute("SELECT * FROM wiki_revisions WHERE page_id=? AND revision=?",
                                (page["page_id"], number)).fetchone()
        if not row:
            raise NotFoundError("主题页版本不存在")
        return row

    def sources(self, kb, refs, *, strict=False, full=False):
        result, changed = [], {}
        indices = {ref["ref_index"] for ref in refs}
        if len(indices) != len(refs) or len({ref["chunk_id"] for ref in refs}) != len(refs):
            raise ValidationError("来源编号或段落重复")
        for ref in refs:
            row = self.conn.execute("""
                SELECT c.*, d.title, v.version_label, v.location_unit, v.is_active,
                       (SELECT version_label FROM document_versions
                        WHERE doc_id=d.doc_id AND index_status='ready' AND is_active=1
                        ORDER BY updated_at DESC LIMIT 1) AS latest
                FROM chunks c JOIN documents d ON c.doc_id=d.doc_id AND c.kb_id=d.kb_id
                JOIN document_versions v ON c.version_id=v.version_id AND v.doc_id=c.doc_id
                WHERE c.kb_id=? AND c.doc_id=? AND c.version_id=? AND c.chunk_id=?
                AND v.kb_id=c.kb_id AND v.index_status='ready'
                """, (kb, ref["doc_id"], ref["version_id"], ref["chunk_id"])).fetchone()
            if not row:
                raise ConflictError("来源不可用，请重新选择同库的有效段落")
            if not row["is_active"]:
                if strict:
                    raise ConflictError("来源已更新，请重新选择段落后发布")
                changed[row["doc_id"]] = dict(doc_id=row["doc_id"], doc_title=row["title"],
                    old_version_label=row["version_label"], new_version_label=row["latest"], reason="来源已更新")
            location = format_location_label(**{key: row[key] for key in (
                "location_unit","clause_code","line_start","line_end","page_number","paragraph_start","paragraph_end")})
            result.append(dict(**ref, doc_title=row["title"], version_label=row["version_label"],
                location_label=location, section_path=row["section_path"],
                excerpt=row["content"] if full else row["content"][:320],
                status="ok" if row["is_active"] else "outdated"))
        return result, list(changed.values())

    def snapshot(self, page, number):
        row = self.version(page, number)
        data = json.loads(row["payload"])
        try:
            refs, changed = self.sources(page["kb_id"], data["source_refs"])
        except ConflictError:
            # 不返回已失效来源对应的摘要、标题、正文或引用。
            return dict(title="来源不可用", summary="", content="", source_refs=[], related_page_ids=[],
                        status="blocked", outdated_docs=[], blocked_reason="来源已删除或不可访问")
        return {**data, "source_refs": refs, "outdated_docs": changed,
                "status": "needs_review" if changed else ("published" if row["published_at"] else "draft")}

    def detail(self, page_id, summary_only=False):
        page, manager = self.page(page_id)
        published = page["published_revision"]
        number = page["revision"] if manager else published
        if not number:
            raise NotFoundError("主题页尚未发布")
        row = self.version(page, number)
        data = self.snapshot(page, number)
        pub = self.snapshot(page, published) if published and number != published else data
        if not manager and data["status"] == "blocked":
            raise NotFoundError("主题页来源不可用")
        item = dict(page_id=page_id, kb_id=page["kb_id"], title=data["title"], summary=data["summary"],
                    status=data["status"], revision=number, published_revision=published,
                    has_draft=number != published, source_count=len(data["source_refs"]),
                    updated_at=row["created_at"], published_at=self.version(page, published)["published_at"] if published else None)
        if summary_only:
            return item
        links = []
        for target in data.pop("related_page_ids"):
            try:
                linked, _ = self.page(target)
                if linked["kb_id"] != page["kb_id"] or not linked["published_revision"]:
                    continue
                other = self.snapshot(linked, linked["published_revision"])
                if other["status"] != "blocked":
                    links.append(dict(page_id=target,title=other["title"],status=other["status"]))
            except NotFoundError:
                continue
        if manager and published and pub["status"] != "blocked" and data["status"] != "blocked":
            item.update({"published_"+k:pub[k] for k in ("title","summary","content","source_refs")})
        return {**item, **data, "related_pages":links}

    def directory(self, kb, query, status):
        self.access(kb)
        items = []
        for row in self.conn.execute("SELECT page_id FROM wiki_pages WHERE kb_id=?", (kb,)):
            try:
                item = self.detail(row["page_id"], summary_only=True)
            except NotFoundError:
                continue
            if status not in ("","all",item["status"]):
                continue
            if query.strip().casefold() in item["title"].casefold():
                items.append(item)
        return sorted(items,key=lambda r:r["updated_at"],reverse=True)

    def save(self, kb, page_id, base, data):
        self.access(kb, True)
        if page_id:
            page, _ = self.page(page_id, True)
            if page["kb_id"] != kb or page["revision"] != base:
                raise ConflictError("页面已更新，请刷新后合并修改")
        else:
            if base:
                raise ConflictError("新页面的初始修订号应为 0")
            page_id = "wp_" + uuid.uuid4().hex
            self.conn.execute("INSERT INTO wiki_pages(page_id,kb_id) VALUES(?,?)",(page_id,kb))
        self.sources(kb, data["source_refs"])
        for target in data["related_page_ids"]:
            other, _ = self.page(target)
            if target == page_id or other["kb_id"] != kb or not other["published_revision"]:
                raise ValidationError("只允许关联同库已发布的其他主题页")
        self.conn.execute("INSERT INTO wiki_revisions VALUES(?,?,?,?,?,NULL)",
            (page_id, base+1, json.dumps(data,ensure_ascii=False), self.user.display_name,utc_now_iso()))
        self.conn.execute("UPDATE wiki_pages SET revision=? WHERE page_id=?", (base+1,page_id))
        return self.detail(page_id)

    def publish(self, page_id, revision, reviewed):
        page, _ = self.page(page_id, True)
        if page["revision"] != revision:
            raise ConflictError("页面已有新修订，请重新检查")
        if page["published_revision"] == revision:
            return self.detail(page_id)
        data = json.loads(self.version(page,revision)["payload"])
        self.sources(page["kb_id"],data["source_refs"],strict=True)
        check = validate_citations(data["content"], {ref["ref_index"] for ref in data["source_refs"]})
        if not data["content"].strip() or check.invalid or not check.valid:
            raise ValidationError("发布前请在正文中插入有效来源，检查引用编号")
        if data.get("generated_by_model") and not reviewed:
            raise ValidationError("请先人工复核生成的草稿")
        self.conn.execute("UPDATE wiki_revisions SET published_at=? WHERE page_id=? AND revision=?",
                          (utc_now_iso(),page_id,revision))
        self.conn.execute("UPDATE wiki_pages SET published_revision=? WHERE page_id=?",(revision,page_id))
        return self.detail(page_id)

    def history(self, page_id):
        page, _ = self.page(page_id, True)
        history = []
        for row in self.conn.execute("SELECT * FROM wiki_revisions WHERE page_id=? ORDER BY revision DESC",(page_id,)):
            data = self.snapshot(page,row["revision"])
            entry = dict(row)
            del entry["payload"]
            history.append({**entry, "title":data["title"], "summary":data["summary"],"content":data["content"],
                "source_count":len(data["source_refs"]), "blocked_reason":data.get("blocked_reason"),
                "status":"blocked" if data["status"]=="blocked" else ("published" if row["published_at"] else "draft")})
        return history

    def impact(self,kb):
        self.access(kb, True)
        affected = []
        for page in self.conn.execute("SELECT * FROM wiki_pages WHERE kb_id=? AND published_revision IS NOT NULL",(kb,)):
            data = self.snapshot(page,page["published_revision"])
            if data["status"] in ("needs_review","blocked"):
                affected.append(dict(page_id=page["page_id"],title=data["title"],status=data["status"],
                                     changed_docs=data["outdated_docs"]))
        return dict(kb_id=kb,affected_pages=affected)
