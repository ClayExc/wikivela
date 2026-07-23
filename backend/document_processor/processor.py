"""
文档解析与分块模块
"""
from langchain_core.documents import Document
from typing import List
from pathlib import Path

from core.config import settings


class DocumentProcessor:
    """文档处理器"""

    def __init__(self):
        self.chunk_size = settings.chunk_size
        self.chunk_overlap = settings.chunk_overlap

    def load_document(self, file_path: str) -> List[Document]:
        """
        加载并解析文档
        支持: PDF, DOCX, PPTX, XLSX, MD, TXT
        """
        path = Path(file_path)
        suffix = path.suffix.lower()

        # TODO: 根据文件类型选择不同的加载器
        # PDF: PyPDFLoader / Unstructured
        # DOCX: Docx2txtLoader
        # Markdown: UnstructuredMarkdownLoader
        # TXT: TextLoader

        raise NotImplementedError("文档加载功能开发中...")

    def split_documents(self, documents: List[Document]) -> List[Document]:
        """
        文档分块
        策略: 语义分块 / 递归字符分块
        """
        # TODO: 实现分块逻辑
        # 基础版: RecursiveCharacterTextSplitter
        # 进阶版: SemanticChunker (语义分块)

        raise NotImplementedError("文档分块功能开发中...")

    def process_file(self, file_path: str) -> List[Document]:
        """完整处理流程：加载 + 分块"""
        docs = self.load_document(file_path)
        chunks = self.split_documents(docs)
        return chunks
