"""
LangChain Chains 模块
【面试坑点1】LangChain 1.x 全面转向LCEL表达式语言
- 旧版: RetrievalQA.from_chain_type() 已废弃
- 新版: create_retrieval_chain + create_stuff_documents_chain (LCEL风格)
【面试坑点2】多轮对话API变化
- 旧版: ConversationalRetrievalChain
- 新版: create_history_aware_retriever + create_retrieval_chain 组合
"""
from langchain.chains import create_retrieval_chain
from langchain.chains.combine_documents import create_stuff_documents_chain
from langchain.chains.history_aware_retriever import create_history_aware_retriever
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.language_models import BaseLLM

from core.config import settings


class QAChainManager:
    """问答Chain管理器"""

    def __init__(self, llm: BaseLLM, retriever):
        self.llm = llm
        self.retriever = retriever

    def create_qa_chain(self):
        """
        创建基础RAG问答Chain（LCEL风格）
        返回的Chain输入: {"input": "问题"}
        返回的Chain输出: {"input": ..., "context": ..., "answer": ...}
        """
        system_prompt = """
你是一个专业的知识库问答助手。请根据提供的上下文信息回答用户的问题。

回答规则：
1. 只使用上下文中的信息回答问题，不要编造内容
2. 如果上下文中没有答案，请明确说"根据现有资料无法回答这个问题"
3. 回答要准确、简洁、有条理
4. 引用关键信息时，标注来源文档名称

上下文信息：
{context}
        """.strip()

        prompt = ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            ("human", "{input}"),
        ])

        # Step 1: 创建文档组合链
        question_answer_chain = create_stuff_documents_chain(self.llm, prompt)

        # Step 2: 创建检索链（LCEL管道）
        rag_chain = create_retrieval_chain(self.retriever, question_answer_chain)

        return rag_chain

    def create_history_aware_chain(self):
        """
        创建支持多轮对话的检索链
        【面试考点】先改写问题（结合历史），再检索，再生成
        """
        # 1. 问题改写Prompt
        contextualize_q_prompt = ChatPromptTemplate.from_messages([
            ("system", "根据聊天历史，将用户的最新问题改写为独立、完整的问题。直接输出改写后的问题，不要解释。"),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])

        # 2. 创建带历史感知的检索器
        history_aware_retriever = create_history_aware_retriever(
            self.llm, self.retriever, contextualize_q_prompt
        )

        # 3. 问答Prompt
        qa_prompt = ChatPromptTemplate.from_messages([
            ("system", "根据以下上下文回答问题。\n\n上下文：{context}"),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])

        # 4. 组合完整Chain
        question_answer_chain = create_stuff_documents_chain(self.llm, qa_prompt)
        rag_chain = create_retrieval_chain(history_aware_retriever, question_answer_chain)

        return rag_chain

    def create_stream_chain(self):
        """流式输出Chain（SSE用）"""
        # LangChain 1.x 流式用 .stream() 方法
        return self.create_qa_chain()
