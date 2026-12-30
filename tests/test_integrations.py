import json
import httpx
import pytest

from backend.core.config import Settings
from backend.core.deps import build_container
from backend.core.providers import BASE_URLS
from backend.ingestion.connectors import SourceFile, confluence, feishu, gitlab
from backend.qa.llm_client import OpenAICompatibleLLMClient
from scripts.sync_source import sync


def chat(monkeypatch, provider, events, **kwargs):
    cfg = Settings(_env_file=None, llm_provider=provider, llm_model="test",
                   llm_api_key="" if provider in {"ollama","litellm"} else "fake",
                   llm_base_url=kwargs.get("base", ""))
    def handle(req):
        assert str(req.url) == (kwargs.get("base") or BASE_URLS[provider]) + "/chat/completions"
        body = json.loads(req.content)
        assert body["stream"] and body["model"] == "test"
        assert bool(cfg.llm_api_key) == ("authorization" in req.headers)
        return httpx.Response(200, text="".join("data: " + item + "\n\n" for item in events))
    factory = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: factory(transport=httpx.MockTransport(handle), **kw))
    return "".join(OpenAICompatibleLLMClient(cfg).stream_chat(system_prompt="a", user_prompt="b"))


def delta(s):
    return json.dumps({"choices":[{"delta":{"content":s}}]})


@pytest.mark.parametrize("provider", [k for k in BASE_URLS if k != "custom"])
def test_stream_profiles(monkeypatch, provider):
    assert chat(monkeypatch, provider, [delta("<thi"),delta("nk>private</th"),delta("ink>回答 [1]"),"[DONE]"]) == "回答 [1]"


@pytest.mark.parametrize("events", [[delta("partial")],["[DONE]"],["not-json"],['{"error":{ "code":42 }}']])
def test_failed_stream(monkeypatch, events):
    with pytest.raises(ValueError):
        chat(monkeypatch,"custom",events,base="https://local.test/v1")


def test_source_protocols():
    def handle(req):
        url, params = req.url.path, req.url.params
        if url.endswith("/nodes"):
            if "parent_node_token" in params:
                return httpx.Response(200,json={"code":0,"data":{"items":[{"obj_type":"docx","obj_token":"id","title":"笔记"}]}})
            return httpx.Response(200,json={"code":0,"data":{"items":[{"obj_type":"sheet","obj_token":"s","title":"表","node_token":"n","has_child":True}]}})
        if url.endswith("/raw_content"):
            return httpx.Response(200,json={"code":0,"data":{"content":"飞书正文"}})
        if url.endswith("/files"):
            page = "page_token" in params
            return httpx.Response(200,json={"code":0,"data":{"has_more":not page,"page_token":"next",
                "files":[{"token":"f","name":"note.md","type":"file"}] if page else []}})
        if url.endswith("/download"):
            return httpx.Response(200,content=b"note")
        if url.endswith("/pages"):
            assert req.url.host == "example.test"
            if "cursor" in params:
                return httpx.Response(200,json={"results":[]})
            return httpx.Response(200,json={"results":[{"title":"页面","id":"21","body":{"storage":{"value":"<p>A &amp; B</p>"}}}],
                "_links":{"next":"https://another.test/?cursor=abc"}})
        if "/commits/" in url:
            return httpx.Response(200,json={"id":"fixed"})
        if url.endswith("/tree"):
            assert params["ref"]=="fixed" and params["path"]=="docs"
            return httpx.Response(200,json=[{"path":"docs/a.md","type":"blob"},{"path":"docs/code.py","type":"blob"}])
        assert url.endswith("/files/docs/a.md/raw") and params["ref"]=="fixed"
        return httpx.Response(200,content=b"# Guide")
    with httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(handle)) as client:
        assert [x.content.decode() for x in feishu(client,"wiki",True)] == ["飞书正文"]
        assert [x.content for x in feishu(client,"dir",False)] == [b"note"]
        assert [x.content for x in confluence(client,"123")] == [b"A & B"]
        assert [x.content for x in gitlab(client,"g/p","main","docs")] == [b"# Guide"]


def test_sync_versions_and_access(tmp_path):
    c=build_container(Settings(_env_file=None,data_dir=str(tmp_path),llm_api_key="",embedding_backend="ngram_cosine"))
    def user(name, role):
        return c.auth_repo.create_user(user_id=name,username=name,display_name=name,department="",system_role=role,password_hash="disabled")
    admin=user("admin","admin")
    kb=c.space_service.create_space(actor=admin,name="团队",description="",visibility="restricted")["kb_id"]
    source={"kind":"gitlab","root":"21"}
    def run(body, dry=False):
        return sync(c,admin,kb,source,[SourceFile("a","文档","guide.txt",body.encode())],dry)
    from backend.core.exceptions import ForbiddenError
    with pytest.raises(ForbiddenError):
        sync(c,user("reader","member"),kb,source,[])
    assert run("初稿",True)["found"] == 1
    assert c.doc_repo.list_versions_for_kb(kb) == []
    assert run("初稿")["created"] == 1
    assert run("初稿")["unchanged"] == 1
    assert run("修订内容")["updated"] == 1
    rows=c.doc_repo.list_versions_for_kb(kb,include_superseded=True)
    assert len(rows)==2 and len({r["doc_id"] for r in rows})==1
    assert all(r["source_origin"]=="gitlab" for r in rows)
    assert sum(r["is_active"] for r in rows)==1
    assert run("修订内容")["unchanged"] == 1


def test_code_is_not_a_citation():
    from backend.qa.citations import CitationStreamFilter, validate_citations
    source = "结论 [1] [9]，行内 `x[7]`\n```py\nx[8]\n```\n[2]"
    stream = CitationStreamFilter(2)
    out = "".join(stream.feed(char) for char in source)
    tail, stats = stream.finish()
    assert out + tail == source.replace("[9]", "")
    assert stats == validate_citations(source, 2)
    assert stats.removed_numbers == [9]


def test_independent_embedding_endpoint():
    from backend.ingestion.embeddings import build_embedder
    settings = Settings(_env_file=None, llm_provider="deepseek", llm_api_key="private",
                        embedding_backend="openai_compatible", embedding_model="embed",
                        embedding_api_key="", embedding_base_url="http://127.0.0.1:11434/v1")
    embedder = build_embedder(settings)
    assert embedder.api_key == "" and embedder.base_url.endswith("11434/v1")


def test_source_api_errors_stop_pagination():
    def fail(request):
        return httpx.Response(200, json={"code":999, "msg":"denied"})
    with httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(fail)) as client:
        with pytest.raises(ValueError):
            list(feishu(client,"wiki",True))
    def repeat(request):
        return httpx.Response(200,json={"code":0,"data":{"files":[],"page_token":"x","has_more":True}})
    with httpx.Client(base_url="https://example.test", transport=httpx.MockTransport(repeat)) as client:
        with pytest.raises(ValueError):
            list(feishu(client,"folder",False))


def test_local_edit_is_protected(tmp_path):
    c = build_container(Settings(_env_file=None, data_dir=str(tmp_path), llm_api_key="", embedding_backend="ngram_cosine"))
    owner = c.auth_repo.create_user(user_id="owner", username="owner", display_name="Owner", department="", system_role="admin", password_hash="disabled")
    kb = c.space_service.create_space(actor=owner, name="资料", description="", visibility="restricted")["kb_id"]
    source = {"kind": "feishu-wiki", "root": "space"}
    def pull(body):
        return sync(c, owner, kb, source, [SourceFile("doc", "手册", "doc.txt", body.encode())])
    assert pull("外部原始资料")["created"] == 1
    doc = c.doc_repo.list_versions_for_kb(kb)[0]
    local = c.document_service.update_document(actor=owner, doc_id=doc["doc_id"],
        filename="local.txt", raw_bytes="人工更新".encode())
    assert pull("远程更新")["failed"] == 1
    assert c.doc_repo.list_versions_for_kb(kb)[0]["version_id"] == local["version_id"]


def test_credentials_are_scoped(monkeypatch):
    from argparse import Namespace
    from scripts.sync_source import connection
    monkeypatch.setenv("WIKIVELA_GITLAB_TOKEN","git-only")
    monkeypatch.setenv("WIKIVELA_FEISHU_TOKEN","feishu-only")
    monkeypatch.setenv("WIKIVELA_CONFLUENCE_TOKEN","confluence-only")
    monkeypatch.setenv("WIKIVELA_CONFLUENCE_EMAIL","user@example.test")
    assert connection(Namespace(kind="gitlab",host=None)) == ("https://gitlab.com",{"PRIVATE-TOKEN":"git-only"})
    assert connection(Namespace(kind="feishu-drive",host=None))[1] == {"Authorization":"Bearer feishu-only"}
    assert connection(Namespace(kind="confluence",host="https://team.atlassian.net"))[1]["Authorization"].startswith("Basic ")
    with pytest.raises(ValueError):
        connection(Namespace(kind="gitlab", host="http://example.test"))


def test_redirect_does_not_forward_token():
    seen = []
    def redirect(request):
        seen.append(request.url.host)
        return httpx.Response(302, headers={"Location":"https://elsewhere.test/file"})
    with httpx.Client(base_url="https://source.test", transport=httpx.MockTransport(redirect)) as client:
        with pytest.raises(httpx.HTTPStatusError):
            list(gitlab(client,"a/b","main",""))
    assert seen == ["source.test"]
