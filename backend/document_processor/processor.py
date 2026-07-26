"""文档解析与分块的统一入口。"""

from pathlib import Path
from typing import List, Optional

from langchain_core.documents import Document
from loguru import logger

from core.config import settings
from core.exceptions import DocumentParseError, FileFormatError
from .loaders import get_loader
from .splitters import BaseSplitter, DEFAULT_SPLITTER


class DocumentProcessor:
    """根据扩展名选择 Loader，再通过可替换的 Splitter 生成分块。"""

    def __init__(self, text_splitter: Optional[BaseSplitter] = None):
        self.text_splitter = text_splitter or DEFAULT_SPLITTER()

    def process_file(self, file_path: str, filename: str) -> List[Document]:
        """处理单个文件并返回分块后的 LangChain Document 列表。"""

        file_ext = Path(filename).suffix.lower().lstrip(".")

        if file_ext not in settings.allowed_extensions:
            raise FileFormatError(f"不支持的文件格式: {file_ext}")

        logger.info(f"开始处理文件: {filename}")

        # 1. 加载文档
        loader = get_loader(file_ext)
        documents = loader.load(file_path, filename)
        if not documents:
            detail = (
                "；如果是扫描版 PDF，请安装可选 OCR 依赖并设置 OCR_ENABLED=true"
                if file_ext == "pdf"
                else ""
            )
            raise DocumentParseError(
                f"未从文档中提取到有效文本{detail}"
            )

        # 2. 分块
        chunks = self.text_splitter.split_documents(documents)
        if not chunks:
            raise DocumentParseError("文档分块结果为空")

        logger.info(f"文件 {filename} 解析完成，共 {len(chunks)} 个分块")

        return chunks
