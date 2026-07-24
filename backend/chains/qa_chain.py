"""
问答Chain
基于LangChain 1.x LCEL表达式实现
"""
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder
from langchain_core.language_models import BaseLLM


class QAChainManager:
    """问答Chain管理器"""

    def __init__(self, llm: BaseLLM, retriever):
        self.llm = llm
        self.retriever = retriever

    def create_qa_chain(self):
        """
        基础RAG问答链（纯LCEL实现）
        返回可调用对象，输入: {"input": "问题"}
        输出: {"input": ..., "context": ..., "answer": ...}
        """
        system_prompt = """
你是一个专业的知识库问答助手。请根据提供的上下文信息回答用户的问题。

回答规则：
1. 只使用上下文中的信息回答问题，不要编造内容
2. 如果上下文中没有答案，请明确说"根据现有资料无法回答这个问题"
3. 回答要准确、简洁、有条理
4. 引用关键信息时，在对应句子末尾标注来源编号，格式为[1][2]，编号和下方来源列表对应

上下文信息（编号从1开始）：
{context}
        """.strip()

        prompt = ChatPromptTemplate.from_messages([
            ("system", system_prompt),
            ("human", "{input}"),
        ])

        def format_docs(docs):
            formatted = []
            for i, doc in enumerate(docs, start=1):
                source = doc.metadata.get('source', '未知')
                page = doc.metadata.get('page', '?')
                formatted.append(f"[{i}] 来源: {source}, 第{page}页\n{doc.page_content}")
            return "\n\n".join(formatted)

        # LLM链（不包含retriever，因为自定义retriever不是Runnable）
        llm_chain = prompt | self.llm | StrOutputParser()

        def chain(inputs):
            # 1. 先检索
            docs = self.retriever.invoke(inputs["input"])
            # 2. 格式化上下文
            context = format_docs(docs)
            # 3. 调用LLM
            answer = llm_chain.invoke({"input": inputs["input"], "context": context})
            return {
                "input": inputs["input"],
                "context": docs,
                "answer": answer
            }

        return chain

    def create_history_aware_chain(self):
        """
        支持多轮对话的问答链
        先改写问题，再检索，再回答
        """
        # 1. 问题改写
        contextualize_q_prompt = ChatPromptTemplate.from_messages([
            ("system", "根据聊天历史，将用户的最新问题改写为独立、完整的问题。直接输出改写后的问题，不要解释。"),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])
        contextualize_chain = contextualize_q_prompt | self.llm | StrOutputParser()

        # 2. 问答Prompt
        qa_prompt = ChatPromptTemplate.from_messages([
            ("system", """根据以下上下文回答问题。
回答规则：
1. 只使用上下文中的信息回答，不要编造
2. 引用关键信息时在句末标注来源编号[1][2]

上下文（编号从1开始）：
{context}"""),
            MessagesPlaceholder("chat_history"),
            ("human", "{input}"),
        ])

        def format_docs(docs):
            formatted = []
            for i, doc in enumerate(docs, start=1):
                source = doc.metadata.get('source', '未知')
                page = doc.metadata.get('page', '?')
                formatted.append(f"[{i}] 来源: {source}, 第{page}页\n{doc.page_content}")
            return "\n\n".join(formatted)

        answer_chain = qa_prompt | self.llm | StrOutputParser()

        def chain(inputs):
            if inputs.get("chat_history"):
                # 有历史，先改写问题
                standalone_question = contextualize_chain.invoke(inputs)
                docs = self.retriever.invoke(standalone_question)
            else:
                # 无历史，直接检索
                docs = self.retriever.invoke(inputs["input"])
            # 格式化上下文
            context = format_docs(docs)
            answer = answer_chain.invoke({**inputs, "context": context})
            return {
                "input": inputs["input"],
                "context": docs,
                "answer": answer
            }

        return chain
