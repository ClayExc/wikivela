"""Wiki 直接走真实管理、文档与主题接口。"""
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from backend.main import create_app
from backend.core.config import Settings

W = "/api/v1/wiki"


@pytest.fixture
def workspace(tmp_path):
    app = create_app(Settings(_env_file=None,data_dir=str(tmp_path),embedding_backend="ngram_cosine",llm_api_key="",llm_model=""))
    a,b = TestClient(app),TestClient(app)
    profile = dict(username="admin",display_name="Admin",password="test-password")
    token = a.post("/api/v1/auth/bootstrap",json=profile).json()["access_token"]
    a.headers["Authorization"]="Bearer "+token
    profile.update(username="member",display_name="Member")
    uid = a.post("/api/v1/auth/users",json={**profile,"system_role":"member"}).json()["user_id"]
    token = b.post("/api/v1/auth/login",json=profile).json()["access_token"]
    b.headers["Authorization"]="Bearer "+token
    kb,other=[a.post("/api/v1/spaces",json={"name":name}).json()["kb_id"] for name in ["团队","其他"]]
    a.post(f"/api/v1/spaces/{kb}/members",json={"user_id":uid}).raise_for_status()
    def source(space,name,index):
        result=a.post(f"/api/v1/spaces/{space}/documents/upload",
            files={"file":(name+".md",f"# {name}\n示例资料 {name}".encode())}).json()
        vid=result["version_id"]
        chunk=a.get(f"/api/v1/versions/{vid}/chunks").json()["items"][0]
        return dict(doc_id=result["doc_id"],version_id=vid,chunk_id=chunk["chunk_id"],ref_index=index)
    refs=[source(kb,"A",1),source(kb,"B",2)]
    draft=dict(kb_id=kb,title="团队指南",content="内容 [1] [2]",summary="摘要",base_revision=0,source_refs=refs)
    return a,b,uid,draft,source(other,"X",1)


def test_wiki_visibility_history_and_concurrency(workspace):
    a,b,uid,draft,foreign=workspace
    base=W+"/spaces/"+draft["kb_id"]
    assert b.post(W+"/drafts",json=draft).status_code==403
    assert a.post(W+"/drafts",json={**draft,"source_refs":[foreign]}).status_code==409
    assert a.get(base).json()==[]
    page=a.post(W+"/drafts",json=draft).json()
    pid=page["page_id"]
    url=W+"/pages/"+pid
    assert b.get(url).status_code==404 and b.get(base).json()==[]
    assert b.get(url+"/revisions").status_code==403
    assert b.post(url+"/publish",json={"revision":1}).status_code==403
    for _ in range(2):
        assert a.post(url+"/publish",json={"revision":1}).json()["status"]=="published"
    assert len(a.get(url+"/revisions").json())==1
    with ThreadPoolExecutor(2) as pool:
        def save(i):
            return a.post(W+"/drafts",json={**draft,"page_id":pid,"base_revision":1,
                         "content":f"保密草稿{i} [1]"}).status_code
        assert sorted(pool.map(save,[1,2]))==[200,409]
    assert "保密草稿" not in b.get(url).text and b.get(url).json()["revision"]==1
    restored=a.post(url+"/restore",json={"target_revision":1,"base_revision":2}).json()
    assert restored["revision"]==3 and restored["content"]==draft["content"]
    assert restored["published_revision"]==1
    a.delete(f"/api/v1/spaces/{draft['kb_id']}/members/{uid}").raise_for_status()
    for route in (url,base,url+"/revisions"):
        assert b.get(route).status_code==403


def test_wiki_impact_and_deletion(workspace):
    a,b,_,draft,_=workspace
    base=W+"/spaces/"+draft["kb_id"]
    def publish(data):
        p=a.post(W+"/drafts",json=data).json()
        a.post(W+"/pages/"+p["page_id"]+"/publish",json={"revision":1}).raise_for_status()
        return p["page_id"]
    first=publish(draft)
    second=publish({**draft,"title":"共享来源","content":"[1]","source_refs":draft["source_refs"][:1]})
    third=publish({**draft,"title":"独立页面","content":"[1]","related_page_ids":[first],
                   "source_refs":[{**draft["source_refs"][1],"ref_index":1}]})
    url=W+"/pages/"+first
    doc=draft["source_refs"][0]["doc_id"]
    docs=a.app.state.container
    docs.document_service.update_document(actor=docs.auth_repo.get_by_username("admin"),
        doc_id=doc,filename="new.md",raw_bytes=b"# new\nchanged")
    assert {p["page_id"] for p in a.get(base+"/impact").json()["affected_pages"]}=={first,second}
    assert b.get(url).json()["status"]=="needs_review"
    assert b.get(W+"/pages/"+third).json()["status"]=="published"
    a.delete("/api/v1/documents/"+doc).raise_for_status()
    assert b.get(url).status_code==404
    assert [p["page_id"] for p in b.get(base).json()]==[third]
    assert b.get(W+"/pages/"+third).json()["related_pages"]==[]
    assert "团队指南" not in a.get(url+"/revisions").text
    assert a.post(url+"/restore",json={"target_revision":1,"base_revision":1}).status_code==409


def test_wiki_model_is_draft_only(workspace,monkeypatch):
    a,b,_,draft,foreign=workspace
    llm=a.app.state.container.llm_client
    body=dict(kb_id=draft["kb_id"],topic="指南",source_refs=draft["source_refs"])
    assert a.post(W+"/generate",json=body).status_code==503
    monkeypatch.setattr(llm,"settings",llm.settings.model_copy(update={"llm_provider":"ollama","llm_model":"fixture"}))
    def model(**kw):
        assert "示例资料 A" in kw["user_prompt"] and "示例资料 X" not in kw["user_prompt"]
        yield "参考 [1]"
    monkeypatch.setattr(llm,"stream_chat",model)
    assert b.post(W+"/generate",json=body).status_code==403
    assert a.post(W+"/generate",json={**body,"source_refs":[foreign]}).status_code==409
    assert a.post(W+"/generate",json=body).json()["content"]=="参考 [1]"
    assert a.get(W+"/spaces/"+draft["kb_id"]).json()==[]
    p=a.post(W+"/drafts",json={**draft,"generated_by_model":True}).json()
    publish=W+"/pages/"+p["page_id"]+"/publish"
    assert a.post(publish,json={"revision":1}).status_code==400
    assert a.post(publish,json={"revision":1,"reviewed":True}).status_code==200
    monkeypatch.setattr(llm,"stream_chat",lambda **kw:iter(["错误 [8]"]))
    assert a.post(W+"/generate",json=body).status_code==400


def test_sparse_reference_numbers_and_stale_publish(workspace):
    a, _, _, draft, _ = workspace
    ref = draft["source_refs"][1]
    saved = a.post(W+"/drafts", json={**draft, "source_refs":[ref], "content":"保留 [2]，代码 `a[9]`"}).json()
    url = W+"/pages/"+saved["page_id"]
    assert a.post(url+"/publish",json={"revision":1}).status_code == 200
    changed = {**draft, "page_id":saved["page_id"], "base_revision":1,
               "source_refs":[ref], "content":"错误的引用 [1]"}
    a.post(W+"/drafts",json=changed).raise_for_status()
    assert a.post(url+"/publish",json={"revision":2}).status_code == 400
    assert a.post(url+"/publish",json={"revision":1}).status_code == 409
    assert a.get(url).json()["published_revision"] == 1


def test_organize_preview_idempotency_and_manual_protection(workspace):
    a, b, _, draft, _ = workspace
    kb = draft["kb_id"]
    url = W + "/spaces/" + kb
    def run(**options):
        res = a.post(url+"/organize",json=options)
        res.raise_for_status()
        return res.json()
    assert b.post(url+"/organize",json={"apply":True}).status_code == 403
    assert len(run()["items"]) == 2 and not a.get(url).json()
    result = run(apply=True,enabled=True)
    assert result["enabled"] and not b.get(url).json()
    assert all(r["action"] == "unchanged" for r in run(apply=True)["items"])
    item = result["items"][0]
    page = a.get(W+"/pages/"+item["page_id"]).json()
    assert page["revision"] == 1 and page["status"] == "draft"
    ref = page["source_refs"][0]
    a.post(W+"/drafts",json={**draft,"page_id":page["page_id"],"base_revision":1,
          "content":"经理已修订 [1]","title":"手工修订"}).raise_for_status()
    c = a.app.state.container
    c.document_service.update_document(actor=c.auth_repo.get_by_username("admin"),doc_id=ref["doc_id"],
        filename="next.txt",raw_bytes=b"changed content")
    assert a.get(W+"/pages/"+page["page_id"]).json()["content"]=="经理已修订 [1]"
    assert "protected" in [x["action"] for x in run()["items"]]
    def add(name):
        c.document_service.upload_document(actor=c.auth_repo.get_by_username("admin"), kb_id=kb,
            filename=name+".txt", raw_bytes=name.encode(), tags=["设计"])
    add("first")
    add("second")
    grouped = [x for x in a.get(url).json() if x["title"]=="设计"]
    assert len(grouped)==1 and grouped[0]["source_count"]==2
    assert grouped[0]["revision"]==2 and grouped[0]["has_draft"]
    assert not run(enabled=False)["enabled"]
    add("third")
    assert a.get(W+"/pages/"+grouped[0]["page_id"]).json()["revision"]==2
    assert b.get(url).json()==[]


def test_auto_organize_failure_keeps_document(workspace,monkeypatch):
    a,_,_,draft,_=workspace
    kb=draft["kb_id"]
    url=W+"/spaces/"+kb+"/organize"
    a.post(url,json={"enabled":True}).raise_for_status()
    from backend.services import wiki_organizer
    def fail(*args,**kwargs):
        raise RuntimeError("simulated")
    with monkeypatch.context() as m:
        m.setattr(wiki_organizer,"organize",fail)
        result = a.post(f"/api/v1/spaces/{kb}/documents/upload",
            files={"file":("guide.txt",b"not lost")})
        assert result.json()["index_status"]=="ready"
    assert a.post(url,json={}).json()["last_error"]
    a.post(url,json={"apply":True}).raise_for_status()
    assert not a.post(url,json={}).json()["last_error"]


def test_semantic_groups_are_scoped_and_idempotent(workspace):
    import numpy as np
    a, reader, _, data, _ = workspace
    kb = data["kb_id"]
    path = W + "/spaces/" + kb
    api = path + "/organize"
    c = a.app.state.container
    v = np.array([1, 0], dtype=np.float32).tobytes()
    with c.db.connect() as db:
        db.execute("UPDATE chunks SET vector_blob=?,embedding_backend='local:v1:sample'", (v,))
    options = {"mode":"semantic"}
    assert reader.post(api, json=options).status_code == 403
    preview = a.post(api,json=options).json()
    assert len(preview["items"]) == 1
    assert set(preview["items"][0]["sources"]) == {"A","B"}
    assert preview["items"][0]["method"] == "neural"
    assert a.get(path).json() == []
    out = a.post(api,json=dict(options,apply=True,enabled=True)).json()
    pid = out["items"][0]["page_id"]
    assert a.post(api,json={}).json()["items"][0]["action"] == "unchanged"
    assert reader.get(path).json() == []
    page = a.get(W+"/pages/"+pid).json()
    assert len(page["source_refs"]) == 2
    assert {r["doc_id"] for r in page["source_refs"]} == {r["doc_id"] for r in data["source_refs"]}
    manual = dict(data,page_id=pid,base_revision=1,content="人工修改 [1]")
    a.post(W+"/drafts",json=manual).raise_for_status()
    assert a.post(api,json=dict(options,apply=True)).json()["items"][0]["action"]=="protected"
    assert a.get(W+"/pages/"+pid).json()["content"]=="人工修改 [1]"
    with c.db.connect() as db:
        db.execute("UPDATE chunks SET embedding_backend='legacy' WHERE doc_id=?", (data["source_refs"][0]["doc_id"],))
    assert a.post(api,json=options).status_code == 409
    assert a.post(api,json={"mode":"tags","enabled":False}).json()["enabled"] is False


def test_lexical_organization_with_new_files(workspace):
    a, _, _, data, _ = workspace
    kb = data["kb_id"]
    api = W + "/spaces/" + kb + "/organize"
    c = a.app.state.container
    assert a.post(api,json={"mode":"semantic","enabled":True}).json()["enabled"]
    for name in ("一","二","三"):
        c.document_service.upload_document(actor=c.auth_repo.get_by_username("admin"),kb_id=kb,
            filename="网页图像导出"+name+".txt",
            raw_bytes=("网页图像导出规范：导出图片时选择网页模式，保留原有背景和透明度。示例"+name).encode())
    results = a.post(api,json={}).json()["items"]
    item = next(x for x in results if len(x["sources"])==3)
    assert item["method"]=="lexical"
    assert item["action"]=="unchanged"
    assert a.get(W+"/pages/"+item["page_id"]).json()["revision"]==2


def test_organize_detects_stale_preview_and_rolls_back(workspace):
    a, _, _, draft, _ = workspace
    kb = draft["kb_id"]
    path = W + "/spaces/" + kb
    api = path + "/organize"
    preview = a.post(api,json={}).json()
    a.post(f"/api/v1/spaces/{kb}/documents/upload",files={"file":("extra.txt",b"extra information")}).raise_for_status()
    stale = a.post(api,json={"apply":True,"enabled":True,"preview_id":preview["preview_id"]})
    assert stale.status_code == 409
    assert not a.get(path).json()
    fresh = a.post(api,json={}).json()
    assert not fresh["enabled"]
    a.post(api,json={"apply":True,"preview_id":fresh["preview_id"]}).raise_for_status()
    assert len(a.get(path).json()) == 3
