"""
文档处理器
统一入口，负责调用加载器和分块器
"""
from pathlib import Path
from typing import List
from langchain_core.documents import Document
from loguru import logger

from core.config import settings
from core.exceptions import FileFormatError
from .loaders import get_loader
from .splitters import DEFAULT_SPLITTER


class DocumentProcessor:
    """文档处理器统一入口"""

    def __init__(self):
        self.text_splitter = DEFAULT_SPLITTER()

    def process_file(self, file_path: str, filename: str) -> List[Document]:
        """
        处理单个文件，返回分块后的Document列表
        """
        file_ext = Path(filename).suffix.lower().lstrip(".")

        if file_ext not in settings.allowed_extensions:
            raise FileFormatError(f"不支持的文件格式: {file_ext}")

        logger.info(f"开始处理文件: {filename}")

        # 1. 加载文档
        loader = get_loader(file_ext)
        documents = loader.load(file_path, filename)

        # 2. 分块
        chunks = self.text_splitter.split_documents(documents)
        logger.info(f"文件 {filename} 解析完成，共 {len(chunks)} 个分块")

        return chunks
