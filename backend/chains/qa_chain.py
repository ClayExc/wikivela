"""基于 LCEL 子链的检索增强问答流程。"""

from __future__ import annotations

from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from models.retrieval import RetrievalOutcome, RetrievalTimings


class QAChainManager:
    """组合问题改写、检索、上下文格式化和答案生成。"""

    NO_CONTEXT_ANSWER = "根据现有资料无法回答这个问题。"

    def __init__(
        self,
        llm_factory: Callable[[], BaseChatModel],
        retriever,
    ):
        self._llm_factory = llm_factory
        self.retriever = retriever

    @staticmethod
    def _format_docs(documents: List[Any]) -> str:
        """把分块组织为与来源编号稳定对应的 Prompt 上下文。"""

        formatted = []
        for index, document in enumerate(documents, start=1):
            source = document.metadata.get("source", "未知")
            page = document.metadata.get("page")
            metadata_location = document.metadata.get("location")
            location = (
                f"，{metadata_location}"
                if metadata_location
                else (f"，第 {page} 页" if page is not None else "")
            )
            formatted.append(
                f"[{index}] 来源：{source}{location}\n{document.page_content}"
            )
        return "\n\n".join(formatted)

    @staticmethod
    def _extract_answer_and_usage(message: Any) -> tuple[str, Dict[str, int]]:
        """兼容不同 OpenAI 网关返回的 Token 字段命名。"""

        if isinstance(message, str):
            return message, {}

        content = getattr(message, "content", str(message))
        if isinstance(content, list):
            # 新版聊天模型可能返回 content block 列表。
            content = "".join(
                block.get("text", "") if isinstance(block, dict) else str(block)
                for block in content
            )

        raw_usage = getattr(message, "usage_metadata", None) or {}
        if not raw_usage:
            response_metadata = getattr(message, "response_metadata", {}) or {}
            raw_usage = response_metadata.get("token_usage", {}) or {}

        prompt_tokens = int(
            raw_usage.get("input_tokens", raw_usage.get("prompt_tokens", 0))
        )
        completion_tokens = int(
            raw_usage.get("output_tokens", raw_usage.get("completion_tokens", 0))
        )
        total_tokens = int(
            raw_usage.get(
                "total_tokens",
                prompt_tokens + completion_tokens,
            )
        )
        return str(content), {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": total_tokens,
        }

    def _answer(
        self,
        prompt: ChatPromptTemplate,
        inputs: Dict[str, Any],
    ) -> tuple[str, Dict[str, int]]:
        """延迟获取 LLM 并生成最终答案。"""

        response = (prompt | self._llm_factory()).invoke(inputs)
        return self._extract_answer_and_usage(response)

    @staticmethod
    def _base_qa_prompt() -> ChatPromptTemplate:
        """基础问答 Prompt；非流式和流式链必须共用同一份约束。"""

        system_prompt = """
你是一个专业的知识库问答助手。请根据提供的上下文信息回答用户的问题。

回答规则：
1. 只使用上下文中的信息回答问题，不要编造内容
2. 如果上下文中没有答案，请明确说"根据现有资料无法回答这个问题"
3. 回答要准确、简洁、有条理
4. 引用关键信息时，在对应句子末尾标注来源编号，格式为[1][2]，编号和下方来源列表对应
5. 当前只有 {source_count} 个来源，只能使用 [1] 到 [{source_count}]；严禁编造、越界或猜测来源编号

上下文信息（编号从1开始）：
{context}
        """.strip()
        return ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            ("human", "{input}"),
        ])

    @staticmethod
    def _history_qa_prompt() -> ChatPromptTemplate:
        """带原始对话历史的答案生成 Prompt。"""

        return ChatPromptTemplate.from_messages([
            (
                "system",
                """根据以下上下文回答问题。
回答规则：
1. 只使用上下文中的信息回答，不要编造
2. 引用关键信息时在句末标注来源编号[1][2]
3. 当前只有 {source_count} 个来源，只能使用 [1] 到 [{source_count}]；严禁编造、越界或猜测来源编号

上下文（编号从1开始）：
{context}""",
            ),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])

    @staticmethod
    def _contextualize_prompt() -> ChatPromptTemplate:
        """把依赖上下文的追问改写为可独立检索的问题。"""

        return ChatPromptTemplate.from_messages([
            (
                "system",
                "根据聊天历史，将用户的最新问题改写为独立、完整的问题。"
                "直接输出改写后的问题，不要解释。",
            ),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])

    def _retrieve(self, query: str, inputs: Dict[str, Any]):
        """统一调用带 trace 的检索入口，供单轮和多轮链复用。"""

        if hasattr(self.retriever, "retrieve_with_trace"):
            return self.retriever.retrieve_with_trace(
                query,
                allowed_doc_ids=inputs.get("allowed_doc_ids"),
            )

        # 兼容测试 Fake 和第三方仅实现 LangChain invoke 协议的 Retriever。
        documents = self.retriever.invoke(query)
        return RetrievalOutcome(
            query=query,
            mode="hybrid",
            documents=documents,
            candidates=[],
            timings=RetrievalTimings(),
        )

    def prepare_retrieval(
        self,
        input_text: str,
        *,
        history: Optional[List[BaseMessage]] = None,
        allowed_doc_ids: Optional[Sequence[str]] = None,
    ) -> RetrievalOutcome:
        """完成可选问题改写并检索，供 SSE 在生成答案前发送候选信息。"""

        history = history or []
        retrieval_query = input_text
        if history:
            contextualize_chain = (
                self._contextualize_prompt()
                | self._llm_factory()
                | StrOutputParser()
            )
            retrieval_query = contextualize_chain.invoke(
                {
                    "input": input_text,
                    "chat_history": history,
                }
            )
        return self._retrieve(
            retrieval_query,
            {"allowed_doc_ids": allowed_doc_ids},
        )

    def stream_answer(
        self,
        input_text: str,
        documents: List[Any],
        *,
        history: Optional[List[BaseMessage]] = None,
    ) -> Iterator[tuple[str, Dict[str, int]]]:
        """逐块生成答案。

        LangChain 的 ``stream`` 返回增量消息块；Token 用量通常只出现在最后一个
        块，因此调用方需要保留最后一次非零用量，而不是对各块简单累加。
        """

        history = history or []
        if history:
            prompt = self._history_qa_prompt()
            inputs = {
                "input": input_text,
                "chat_history": history,
                "context": self._format_docs(documents),
                "source_count": len(documents),
            }
        else:
            prompt = self._base_qa_prompt()
            inputs = {
                "input": input_text,
                "context": self._format_docs(documents),
                "source_count": len(documents),
            }

        for message in (prompt | self._llm_factory()).stream(inputs):
            yield self._extract_answer_and_usage(message)

    def create_qa_chain(self):
        """创建基础 RAG 调用函数。"""

        prompt = self._base_qa_prompt()

        def chain(inputs):
            retrieval = self._retrieve(inputs["input"], inputs)
            docs = retrieval.documents
            if not docs:
                return {
                    "input": inputs["input"],
                    "context": [],
                    "answer": self.NO_CONTEXT_ANSWER,
                    "usage": {},
                    "retrieval": retrieval,
                }

            answer, usage = self._answer(
                prompt,
                {
                    "input": inputs["input"],
                    "context": self._format_docs(docs),
                    "source_count": len(docs),
                },
            )
            return {
                "input": inputs["input"],
                "context": docs,
                "answer": answer,
                "usage": usage,
                "retrieval": retrieval,
            }

        return chain

    def create_history_aware_chain(self):
        """创建支持多轮问题改写的 RAG 调用函数。"""

        contextualize_q_prompt = self._contextualize_prompt()
        qa_prompt = self._history_qa_prompt()

        def chain(inputs):
            if inputs.get("chat_history"):
                contextualize_chain = (
                    contextualize_q_prompt
                    | self._llm_factory()
                    | StrOutputParser()
                )
                standalone_question = contextualize_chain.invoke(inputs)
                retrieval = self._retrieve(standalone_question, inputs)
            else:
                retrieval = self._retrieve(inputs["input"], inputs)
            docs = retrieval.documents

            if not docs:
                return {
                    "input": inputs["input"],
                    "context": [],
                    "answer": self.NO_CONTEXT_ANSWER,
                    "usage": {},
                    "retrieval": retrieval,
                }

            answer, usage = self._answer(
                qa_prompt,
                {
                    **inputs,
                    "context": self._format_docs(docs),
                    "source_count": len(docs),
                },
            )
            return {
                "input": inputs["input"],
                "context": docs,
                "answer": answer,
                "usage": usage,
                "retrieval": retrieval,
            }

        return chain
