"""BGE CrossEncoder 精排模块。"""

from typing import TYPE_CHECKING, List, Optional

from langchain_core.documents import Document

if TYPE_CHECKING:
    from sentence_transformers import CrossEncoder

from core.config import settings
from core.exceptions import ModelLoadError
from core.llm import configure_huggingface_environment


class BGEReranker:
    """按 Query-Document 相关性重新排序候选分块。"""

    def __init__(
        self,
        model_name: Optional[str] = None,
        device: Optional[str] = None,
    ):
        self.model_name = model_name or settings.reranker_model
        self.device = device or settings.reranker_device
        self.model: Optional["CrossEncoder"] = None
        self._load_model()

    def _load_model(self) -> None:
        """仅在明确启用精排后加载模型。"""

        configure_huggingface_environment()
        try:
            from sentence_transformers import CrossEncoder

            self.model = CrossEncoder(
                self.model_name,
                device=self.device,
                max_length=512,
                local_files_only=settings.reranker_local_files_only,
            )
        except Exception as exc:
            raise ModelLoadError(
                f"重排序模型加载失败：{self.model_name}。"
                f"请检查 {settings.hf_endpoint} 的网络访问，"
                "或将 RERANKER_MODEL 配置为已下载的本地模型目录。"
            ) from exc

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
        scores = self.score_documents(query, documents)
        scored_docs = list(zip(documents, scores))
        scored_docs.sort(key=lambda x: x[1], reverse=True)

        result: List[Document] = []
        for document, score in scored_docs[:top_k]:
            document.metadata["rerank_score"] = float(score)
            result.append(document)
        return result

    def score_documents(
        self,
        query: str,
        documents: List[Document],
    ) -> List[float]:
        """批量计算相关性分数，不改变候选顺序和文档元数据。"""

        if not documents:
            return []

        pairs = [(query, doc.page_content) for doc in documents]
        scores = self.model.predict(  # type: ignore[union-attr]
            pairs,
            batch_size=settings.reranker_batch_size,
            show_progress_bar=False,
        )
        return [float(score) for score in scores]
