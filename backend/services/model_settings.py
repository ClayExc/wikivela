"""管理员试连与发布。只持久化服务代号和模型标识，不持久化密钥。"""
import hashlib
import json
import secrets
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import httpx

from backend.core.config import Settings
from backend.core.exceptions import ConflictError, ValidationError
from backend.core.providers import BASE_URLS
from backend.ingestion.embeddings import encoder_id
from backend.qa.llm_client import OpenAICompatibleLLMClient


class ModelSettingsService:
    def __init__(self, cfg: Settings, db, client, embedder):
        self.base = cfg
        self.db = db
        self.client = client
        self.embedder = embedder
        self.lock = Lock()
        self.tests = {}
        with db.connect() as conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS chat_settings(
                id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL,
                current_json TEXT, previous_json TEXT)""")
            conn.execute("INSERT OR IGNORE INTO chat_settings(id, revision) VALUES(1,0)")
            row = self._read(conn)
        self.client.settings = self.resolve(row["current_json"])

    @staticmethod
    def _read(conn):
        return conn.execute("SELECT * FROM chat_settings WHERE id=1").fetchone()

    def profile(self, provider, model):
        if provider == self.base.llm_provider:
            return self.base.model_copy(update={
                "llm_model": model,
                "llm_api_key": self.base.llm_api_key or self.base.provider_keys.get(provider, ""),
            })
        return self.base.model_copy(update={
            "llm_provider": provider, "llm_model": model, "llm_base_url": "",
            "llm_api_key": self.base.provider_keys.get(provider, ""),
        })

    @staticmethod
    def _target(cfg):
        return hashlib.sha256(cfg.chat_base_url.encode()).hexdigest()

    def resolve(self, raw):
        if not raw:
            return self.base
        data = json.loads(raw)
        cfg = self.profile(data["provider"], data["model"])
        if self._target(cfg) != data["target"]:
            return cfg.model_copy(update={"llm_model": ""})
        return cfg

    @staticmethod
    def describe(cfg):
        url = urlsplit(cfg.chat_base_url)
        # 不回显地址中的认证字段、路径参数或查询串。
        safe = f"{url.scheme}://{url.netloc}" if url.hostname and "@" not in url.netloc else ""
        if cfg.chat_base_url == BASE_URLS[cfg.llm_provider]:
            safe = cfg.chat_base_url
        return dict(provider=cfg.llm_provider, base_url=safe, has_key=bool(cfg.llm_api_key.strip()))

    def providers(self):
        result = []
        for provider in BASE_URLS:
            cfg = self.profile(provider, "probe")
            result.append(dict(**self.describe(cfg), available=cfg.llm_configured))
        return result

    def settings(self):
        with self.db.connect() as conn:
            row = self._read(conn)
            count = conn.execute("""SELECT COUNT(*) FROM chunks c
                JOIN document_versions v ON c.version_id=v.version_id
                WHERE v.is_active=1 AND v.index_status='ready' AND
                (c.embedding_backend != ? OR length(c.vector_blob)=0 OR
                 (? > 0 AND length(c.vector_blob) != ? * 4))""",
                (encoder_id(self.embedder), getattr(self.embedder, "dim", 0),
                 getattr(self.embedder, "dim", 0))).fetchone()[0]
        cfg = self.resolve(row["current_json"])
        return dict(**self.describe(cfg), revision=row["revision"], configured=cfg.llm_configured,
                    source="workspace" if row["current_json"] else "environment",
                    can_restore=row["revision"] > 0, model=cfg.llm_model,
                    embedding_backend=self.embedder.backend_name,
                    embedding_model=self.base.embedding_model if self.embedder.is_neural else "ngram-v1",
                    embedding_remote=self.embedder.backend_name=="openai_compatible", incompatible_chunks=count)

    @staticmethod
    def check_revision(row, revision):
        if row["revision"] != revision:
            raise ConflictError("配置已变更，请刷新后重新测试")

    def probe(self, user_id, draft):
        with self.db.connect() as conn:
            self.check_revision(self._read(conn), draft.revision)
        cfg = self.profile(draft.provider, draft.model)
        if not cfg.llm_configured:
            raise ValidationError("此服务缺少地址或凭据，请联系部署管理员")
        start = monotonic()
        test_id = None
        try:
            for _ in OpenAICompatibleLLMClient(cfg).stream_chat(
                system_prompt="连接测试，只需简短回复。", user_prompt="请只回复 OK"
            ):
                if monotonic() - start > cfg.llm_timeout_seconds:
                    raise httpx.TimeoutException("timeout")
        except httpx.TimeoutException:
            message = "连接超时，请检查网络或稍后重试"
        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            hint = {401:"检查凭据",403:"检查模型权限",404:"检查地址和模型名称",429:"检查额度或稍后重试"}
            message = f"服务返回 HTTP {status}，请{hint.get(status,'检查服务和模型名称')}"
        except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
            message = "未收到完整流式回答，请检查地址、模型和协议"
        else:
            test_id = secrets.token_urlsafe(24)
            with self.lock:
                self.tests[user_id] = (test_id, draft.provider, draft.model, draft.revision, monotonic()+300)
            message = "已收到完整流式回答"
        return dict(ok=bool(test_id), message=message, test_id=test_id, latency_ms=round((monotonic()-start)*1000))

    def publish(self, user_id, revision, draft=None):
        with self.lock:
            with self.db.connect() as conn:
                conn.execute("BEGIN IMMEDIATE")
                row = self._read(conn)
                self.check_revision(row, revision)
                if draft is None:
                    if not revision:
                        raise ConflictError("暂无可恢复的配置")
                    new = row["previous_json"]
                else:
                    proof = self.tests.get(user_id)
                    if (not proof or proof[-1] < monotonic() or
                            proof[:4] != (draft.test_id, draft.provider, draft.model, revision)):
                        raise ConflictError("测试结果已失效，请重新试连")
                    cfg = self.profile(draft.provider, draft.model)
                    new = json.dumps(dict(provider=draft.provider, model=draft.model, target=self._target(cfg)))
                cfg = self.resolve(new)
                if new and not cfg.llm_configured:
                    raise ConflictError("服务地址或凭据已变更，请重新测试")
                conn.execute("""UPDATE chat_settings SET current_json=?,previous_json=current_json,
                             revision=revision+1 WHERE id=1""",(new,))
            self.client.settings = cfg
            self.tests.clear()
        return self.settings()
