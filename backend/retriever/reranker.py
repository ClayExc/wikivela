"""BGE CrossEncoder 精排模块。"""

import os
from typing import List, Optional

from langchain_core.documents import Document
from sentence_transformers import CrossEncoder

from core.config import settings

# 尊重部署环境中的显式配置。
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")


class BGEReranker:
    """按 Query-Document 相关性重新排序候选分块。"""

    def __init__(
        self,
        model_name: Optional[str] = None,
        device: Optional[str] = None,
    ):
        self.model_name = model_name or settings.reranker_model
        self.device = device or settings.reranker_device
        self.model: Optional[CrossEncoder] = None
        self._load_model()

    def _load_model(self) -> None:
        """仅在明确启用精排后加载模型。"""

        self.model = CrossEncoder(
            self.model_name,
            device=self.device,
            max_length=512,
        )

    def rerank(
        self,
        query: str,
        documents: List[Document],
        top_k: Optional[int] = None,
    ) -> List[Document]:
        """对候选分块精排，并把分数写入返回文档的元数据。"""

        if not documents:
            return []

        top_k = top_k or settings.rerank_top_k
        pairs = [(query, doc.page_content) for doc in documents]
        scores = self.model.predict(  # type: ignore[union-attr]
            pairs,
            batch_size=settings.reranker_batch_size,
            show_progress_bar=False,
        )
        scored_docs = list(zip(documents, scores))
        scored_docs.sort(key=lambda x: x[1], reverse=True)

        result: List[Document] = []
        for document, score in scored_docs[:top_k]:
            document.metadata["rerank_score"] = float(score)
            result.append(document)
        return result
