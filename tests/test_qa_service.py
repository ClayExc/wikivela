"""问答服务与会话持久化测试。"""

from langchain_core.documents import Document
from langchain_core.messages import AIMessage
from langchain_core.runnables import RunnableLambda

from models.chat import ChatRequest
from services.qa_service import QAService
from storage.metadata_store import MetadataStore


class FakeRetriever:
    def __init__(self, documents):
        self.documents = documents
        self.queries = []

    def invoke(self, query, **kwargs):
        self.queries.append(query)
        return self.documents


def _fake_llm():
    return RunnableLambda(
        lambda _: AIMessage(
            content="这是模拟回答[1]",
            usage_metadata={
                "input_tokens": 8,
                "output_tokens": 4,
                "total_tokens": 12,
            },
        )
    )


def test_chat_persists_history_and_usage(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    retriever = FakeRetriever(
        [
            Document(
                page_content="测试资料正文",
                metadata={"source": "guide.txt", "page": 1},
            )
        ]
    )
    service = QAService(retriever, store, _fake_llm)

    response = service.chat(ChatRequest(query="资料写了什么？"))

    assert response.answer == "这是模拟回答[1]"
    assert response.sources[0].filename == "guide.txt"
    assert response.usage.total_tokens == 12
    history = service.get_history(response.session_id)
    assert [message.role for message in history] == ["user", "assistant"]


def test_no_context_does_not_initialize_llm(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    retriever = FakeRetriever([])

    def unexpected_llm_load():
        raise AssertionError("无检索上下文时不应加载或调用 LLM")

    service = QAService(retriever, store, unexpected_llm_load)
    response = service.chat(ChatRequest(query="未知问题"))

    assert response.answer == "根据现有资料无法回答这个问题。"
    assert response.usage.total_tokens == 0
