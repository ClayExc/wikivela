"""可插拔文本向量编码器。

默认提供零外部模型下载的 ``ngram_cosine`` 词法/字符 n-gram 余弦向量，与 BM25 组成
确定性混合检索（并诚实标明 ``is_neural=False``）；显式配置后可切换为
``sentence_transformers``（如 BGE-M3）或 OpenAI 兼容 ``/embeddings`` 接口。
"""

from __future__ import annotations

import hashlib
import re
from typing import Protocol, Sequence

import httpx
import jieba
import numpy as np

from backend.core.config import Settings


class EmbeddingProvider(Protocol):
    backend_name: str
    is_neural: bool

    def embed_texts(self, texts: Sequence[str]) -> list[np.ndarray]: ...

    def embed_query(self, query: str) -> np.ndarray: ...


def encoder_id(embedder: EmbeddingProvider) -> str:
    """标记向量空间，不记录服务地址、密钥或凭据。"""
    if isinstance(embedder, NgramCosineEmbedder):
        return f"ngram_cosine:v1:{embedder.dim}"
    name = getattr(embedder, "model_name", None) or getattr(embedder, "model", "")
    endpoint = getattr(embedder, "base_url", "")
    signature = hashlib.sha256(f"{endpoint}\n{name}".encode()).hexdigest()[:24]
    return f"{embedder.backend_name}:v1:{signature}"


class NgramCosineEmbedder:
    """基于字符 2/3-gram 与 jieba 词元的 L2 归一化特征哈希向量。

    优势：零模型下载、毫秒级响应、对中文口语改写（共享词素/子串）有良好补充。
    局限：不是深度语义模型，运行时与评测报告中必须如实标注。
    """

    backend_name = "ngram_cosine"
    is_neural = False

    def __init__(self, dim: int = 512):
        self.dim = dim

    def _encode_one(self, text: str) -> np.ndarray:
        vec = np.zeros(self.dim, dtype=np.float32)
        cleaned = re.sub(r"\s+", "", text.lower())
        if not cleaned:
            return vec

        features: list[tuple[str, float]] = []
        # 1) 字符 2-gram 与 3-gram：捕捉中文近义与口语共享词素（如“差旅费”/“差旅报销”）
        for n, weight in ((2, 1.0), (3, 0.8)):
            if len(cleaned) >= n:
                for i in range(len(cleaned) - n + 1):
                    features.append((f"c{n}:{cleaned[i:i + n]}", weight))
        # 2) jieba 词元与英文/制度编码 token：强化术语与精确文号权重
        for tok in jieba.cut(text.lower()):
            tok = tok.strip()
            if len(tok) >= 2:
                features.append((f"w:{tok}", 1.6))
        for code in re.findall(r"[a-z]{2,}(?:-[a-z0-9]+)+", text.lower()):
            features.append((f"code:{code}", 2.5))

        for feat, weight in features:
            digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
            bucket = int.from_bytes(digest[:4], "little") % self.dim
            sign = 1.0 if (digest[4] & 1) == 0 else -1.0
            vec[bucket] += sign * weight

        norm = float(np.linalg.norm(vec))
        if norm > 0:
            vec /= norm
        return vec

    def embed_texts(self, texts: Sequence[str]) -> list[np.ndarray]:
        return [self._encode_one(t) for t in texts]

    def embed_query(self, query: str) -> np.ndarray:
        return self._encode_one(query)


class SentenceTransformerEmbedder:
    """可选本地神经向量模型（延迟加载，不阻塞模块导入）。"""

    backend_name = "sentence_transformers"
    is_neural = True

    def __init__(self, model_name: str):
        self.model_name = model_name
        self._model = None

    def _get_model(self):
        if self._model is None:
            from sentence_transformers import SentenceTransformer

            self._model = SentenceTransformer(self.model_name)
        return self._model

    def embed_texts(self, texts: Sequence[str]) -> list[np.ndarray]:
        if not texts:
            return []
        arr = self._get_model().encode(
            list(texts), normalize_embeddings=True, convert_to_numpy=True
        )
        return [np.asarray(row, dtype=np.float32) for row in arr]

    def embed_query(self, query: str) -> np.ndarray:
        return self.embed_texts([query])[0]


class OpenAICompatibleEmbedder:
    """可选 OpenAI 兼容 /embeddings 远程接口。"""

    backend_name = "openai_compatible"
    is_neural = True

    def __init__(self, *, base_url: str, api_key: str, model: str, timeout: float):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    def embed_texts(self, texts: Sequence[str]) -> list[np.ndarray]:
        if not texts:
            return []
        with httpx.Client(timeout=self.timeout) as client:
            resp = client.post(
                f"{self.base_url}/embeddings",
                headers={"Authorization": f"Bearer {self.api_key}"} if self.api_key else {},
                json={"model": self.model, "input": list(texts)},
            )
            resp.raise_for_status()
            payload = resp.json()
        rows = sorted(payload["data"], key=lambda item: item["index"])
        if [row["index"] for row in rows] != list(range(len(texts))):
            raise ValueError("向量服务返回的分块序号不完整")
        vectors: list[np.ndarray] = []
        for row in rows:
            arr = np.asarray(row["embedding"], dtype=np.float32)
            if (arr.ndim != 1 or not arr.size or not np.isfinite(arr).all()
                    or (vectors and vectors[0].shape != arr.shape)):
                raise ValueError("向量服务返回的维度或数值无效")
            norm = float(np.linalg.norm(arr))
            if norm > 0:
                arr /= norm
            vectors.append(arr)
        return vectors

    def embed_query(self, query: str) -> np.ndarray:
        return self.embed_texts([query])[0]


def build_embedder(settings: Settings) -> EmbeddingProvider:
    if settings.embedding_backend == "sentence_transformers":
        return SentenceTransformerEmbedder(settings.embedding_model)
    if settings.embedding_backend == "openai_compatible":
        separate = settings.embedding_base_url.strip()
        base = separate or settings.chat_base_url.removesuffix("/chat/completions")
        if not base:
            raise ValueError("请设置 WIKIVELA_EMBEDDING_BASE_URL")
        return OpenAICompatibleEmbedder(
            base_url=base,
            api_key=settings.embedding_api_key if separate else (settings.embedding_api_key or settings.llm_api_key),
            model=settings.embedding_model,
            timeout=settings.llm_timeout_seconds,
        )
    return NgramCosineEmbedder()
