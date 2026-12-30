"""工作台使用真实 SQLite、用户和文档，覆盖跨库访问与版本聚合。"""
from fastapi.testclient import TestClient
from backend.core.config import Settings
from backend.main import create_app


def test_workspace(tmp_path):
    app = create_app(Settings(data_dir=str(tmp_path), llm_api_key="", embedding_backend="ngram_cosine"))
    api = TestClient(app)
    root = "/api/v1"
    recent = root + "/workspace/recent"
    search = root + "/workspace/search"
    assert api.get(recent).status_code == 401
    owner = dict(username="admin", password="test-password", display_name="管理员")
    token = api.post(root + "/auth/bootstrap", json=owner).json()["access_token"]
    api.headers["Authorization"] = "Bearer " + token
    reader = dict(username="member", password="test-password", display_name="成员", system_role="member")
    uid = api.post(root + "/auth/users", json=reader).json()["user_id"]
    member = TestClient(app)
    auth = member.post(root + "/auth/login", json={"username":"member","password":"test-password"})
    member.headers["Authorization"] = "Bearer " + auth.json()["access_token"]
    spaces = root + "/spaces"
    a,b = [api.post(spaces, json={"name": n}).json()["kb_id"] for n in ("设计", "内部")]
    assert all(s["document_count"] == 0 and s["last_document_at"] is None for s in api.get(spaces).json())
    members = f"{spaces}/{a}/members"
    api.post(members, json={"user_id":uid}).raise_for_status()

    def upload(kb, name, content):
        result = api.post(f"{spaces}/{kb}/documents/upload",
                          files={"file":(name,content.encode(),"text/markdown")})
        result.raise_for_status()
        assert result.json()["index_status"] == "ready"
        return result.json()

    first = upload(a, "guide.md", "# 使用指南\n## 输入\nVega42 输入\n## 输出\nVega42 输出")
    upload(b, "guide.md", "# 使用指南\nVega42 PRIVATE")
    assert len(api.get(recent, params={"limit":1}).json()) == 1
    assert len(api.get(recent).json()) == 2
    assert api.get(recent, params={"limit":0}).status_code in (400,422)
    assert len(member.get(recent).json()) == 1
    assert member.get(search, params={"q":"   "}).json() == []
    assert len(api.get(search, params={"q":"使用指南"}).json()) == 2
    results = member.get(search, params={"q":"vega42"}).json()
    assert len(results) == 1 and "PRIVATE" not in str(results)
    hit = results[0]
    assert hit["doc_id"] == first["doc_id"] and "Vega42" in hit["excerpt"]
    chunk = root + "/chunks/" + hit["chunk_id"]
    source = root + "/versions/" + hit["version_id"] + "/source"
    assert member.get(chunk).is_success and member.get(source).is_success
    assert member.get(spaces).json()[0]["last_document_at"] == hit["updated_at"]
    api.delete(members + "/" + uid).raise_for_status()
    assert member.get(search, params={"q":"Vega42"}).json() == []
    assert member.get(recent).json() == []
    assert member.get(chunk).status_code == member.get(source).status_code == 403
    api.delete(root + "/documents/" + first["doc_id"]).raise_for_status()
    assert [item["kb_id"] for item in api.get(recent).json()] == [b]
    assert [item["kb_id"] for item in api.get(search, params={"q":"vega42"}).json()] == [b]


def test_versions_are_counted_as_one_document(tmp_path):
    from scripts.seed_demo import seed_demo_data
    app = create_app(Settings(data_dir=str(tmp_path), llm_api_key="", embedding_backend="ngram_cosine"))
    c = app.state.container
    seed_demo_data(c)
    space = next(x for x in c.space_service.list_spaces(c.auth_repo.get_by_username("admin"))
                 if x["kb_id"] == "kb-public")
    assert space["ready_versions"] > space["document_count"] == 1
    recent = c.doc_repo.recent_documents(user_id="admin", is_admin=True, limit=5)
    assert len([d for d in recent if d["kb_id"] == "kb-public"]) == 1
