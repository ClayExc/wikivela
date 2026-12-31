import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest
from fastapi.testclient import TestClient

from backend.core.config import Settings
from backend.main import create_app


@pytest.fixture
def server():
    calls = []
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            calls.append((self.path, body))
            if body["model"] == "denied":
                self.send_error(401, "do-not-leak")
                return
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            if body["model"] != "empty":
                text = "OK" if body["messages"][1]["content"] == "请只回复 OK" else "由模型回答 [1]"
                self.wfile.write(("data: "+json.dumps({"choices":[{"delta":{"content":text}}]})+"\n\n").encode())
                if body["model"] != "cut":
                    self.wfile.write(b"data: [DONE]\n\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as http:
        thread = Thread(target=http.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{http.server_port}/v1", calls
        finally:
            http.shutdown()
            thread.join()


@pytest.fixture
def setup(tmp_path, server):
    url, calls = server
    config = Settings(_env_file=None, data_dir=str(tmp_path), embedding_backend="ngram_cosine",
                      llm_api_key="do-not-leak", llm_model="", llm_provider="custom", llm_base_url=url,
                      provider_keys={})
    app = create_app(config)
    admin, member = TestClient(app,base_url="http://testserver/api/v1"), TestClient(app,base_url="http://testserver/api/v1")
    def account(name):
        return dict(username=name, password="test-password", display_name=name)
    def authorize(client, res):
        res.raise_for_status()
        client.headers["Authorization"] = "Bearer "+res.json()["access_token"]
    authorize(admin, admin.post("auth/bootstrap", json=account("owner")))
    uid = admin.post("auth/users", json=account("reader")).json()["user_id"]
    authorize(member, member.post("auth/login", json=account("reader")))
    kb = admin.post("spaces",json={"name":"设计"}).json()["kb_id"]
    admin.post(f"spaces/{kb}/members", json={"user_id":uid}).raise_for_status()
    text = "\n".join(f"## 小节 {i}\n色彩设计要点 {i}" for i in range(23))
    v = admin.post(f"spaces/{kb}/documents/upload",files={"file":("Guide.md",text.encode())}).json()
    assert v["index_status"] == "ready"
    return admin, member, kb, v["version_id"], calls


def test_model_lifecycle(setup):
    a, b, kb, _, calls = setup
    for path in ("models/providers", "models/settings"):
        assert b.get(path).status_code == 403
        assert "do-not-leak" not in a.get(path).text
    draft = dict(revision=0, provider="custom", model="demo")
    assert b.post("models/test",json=draft).status_code == 403
    assert a.post("models/test",json=dict(draft,base_url="http://elsewhere")).status_code in (400,422)
    assert not calls
    for model in ("denied","empty","cut"):
        failed = a.post("models/test",json=dict(draft,model=model))
        assert not failed.json()["ok"] and "do-not-leak" not in failed.text
        assert not a.get("models/settings").json()["configured"]
    test = a.post("models/test",json=draft).json()
    assert test["ok"] and "色彩" not in str(calls)
    ticket = dict(draft, test_id=test["test_id"])
    assert a.post("models/activate",json=dict(ticket,model="changed")).status_code == 409
    assert b.post("models/activate",json=ticket).status_code == 403
    assert a.post("models/activate",json=ticket).json()["revision"] == 1
    assert a.post("models/activate",json=ticket).status_code == 409
    assert a.post("models/restore",json={"revision":0}).status_code == 409
    restarted = create_app(a.app.state.container.settings)
    saved = restarted.state.container.model_settings.settings()
    assert saved["model"] == "demo" and saved["configured"]
    live = TestClient(restarted, base_url="http://testserver/api/v1",headers=dict(a.headers))
    answer = live.post("chat",json={"query":"色彩设计", "kb_ids":[kb]}).json()
    assert answer["response_mode"] == "llm_grounded" and "由模型回答" in answer["answer"]
    assert live.post("models/restore",json={"revision":1}).json()["configured"] is False
    assert not create_app(a.app.state.container.settings).state.container.llm_client.configured


def test_inspect_and_chunks(setup):
    a,b,kb,version,calls = setup
    chunks = f"versions/{version}/chunks"
    first = b.get(chunks).json()
    assert first["total"] == 23 and len(first["items"]) == 20
    second = b.get(chunks,params={"cursor":first["next_cursor"]}).json()
    assert len(second["items"]) == 3 and second["next_cursor"] is None
    assert len({x["chunk_id"] for x in first["items"]+second["items"]})==23
    payload = {"query":"色彩设计","kb_ids":[kb]}
    path = "retrieval/inspect"
    assert b.post(path,json=payload).status_code == 403
    assert a.post(path,json=dict(payload,kb_ids=[])).status_code in (400,422)
    assert a.post(path,json=dict(payload,document_ids=["missing"])).status_code == 404
    first_run = a.post(path,json=payload).json()
    trace = first_run["retrieval_trace"]
    assert trace["scoped_chunk_count"]==23 and trace["token_cache_hits"]==0
    assert trace["candidates"][0]["excerpt"]
    assert a.post(path,json=payload).json()["retrieval_trace"]["token_cache_hits"]==23
    assert a.get("sessions").json()==[] and not calls
    chat = a.post("chat",json=payload).json()
    assert chat["citations"] == first_run["citations"]
    uid = b.get("auth/me").json()["user_id"]
    a.delete(f"spaces/{kb}/members/{uid}").raise_for_status()
    assert b.get(chunks).status_code==403 and b.post("chat",json=payload).status_code==403


@pytest.mark.parametrize("change",["model","dimension"])
def test_incompatible_index(setup,change):
    a,_,kb,_,_ = setup
    container = a.app.state.container
    with container.db.connect() as conn:
        if change=="model":
            conn.execute("UPDATE chunks SET embedding_backend='unknown-encoder'")
        else:
            conn.execute("UPDATE chunks SET vector_blob=zeroblob(1024)")
    trace = a.post("retrieval/inspect",json={"query":"色彩设计","kb_ids":[kb]}).json()["retrieval_trace"]
    assert trace["degradation"] and trace["retrieval_mode"]=="bm25_only"
    assert trace["candidates"] and all(x["dense_rank"] is None for x in trace["candidates"])


def test_rebuild_backup_and_failure(setup, tmp_path):
    import sqlite3
    from scripts.reindex_vectors import rebuild
    from backend.ingestion.embeddings import encoder_id, NgramCosineEmbedder

    a, _, kb, _, _ = setup
    c = a.app.state.container
    with c.db.connect() as conn:
        conn.execute("UPDATE chunks SET embedding_backend='legacy'")
    assert c.model_settings.settings()["incompatible_chunks"] == 23
    class Broken(NgramCosineEmbedder):
        def embed_texts(self, texts):
            return super().embed_texts(texts[:-1])
    with pytest.raises(ValueError):
        rebuild(c.db, Broken(), tmp_path/"failure.db")
    assert c.model_settings.settings()["incompatible_chunks"] == 23
    backup = tmp_path/"backup.db"
    assert rebuild(c.db, c.embedder, backup) == 23
    with pytest.raises(FileExistsError):
        rebuild(c.db, c.embedder, backup)
    assert c.model_settings.settings()["incompatible_chunks"] == 0
    conn = sqlite3.connect(backup)
    try:
        assert conn.execute("SELECT count(*) FROM chunks WHERE embedding_backend='legacy'").fetchone()[0] == 23
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    trace = a.post("retrieval/inspect",json={"query":"色彩设计","kb_ids":[kb]}).json()["retrieval_trace"]
    assert trace["degradation"] is None and trace["candidates"][0]["dense_rank"]
