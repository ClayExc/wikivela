"""纯文本和 Markdown 文件加载器。"""

from typing import List

from langchain_core.documents import Document
from loguru import logger

from core.exceptions import DocumentParseError
from .base import BaseLoader


class TextLoader(BaseLoader):
    """读取 UTF-8/GB18030 编码的文本文件。"""

    def load(self, file_path: str, filename: str) -> List[Document]:
        try:
            # UTF-8-SIG 同时兼容普通 UTF-8 和带 BOM 的 Windows 文本。
            try:
                with open(file_path, "r", encoding="utf-8-sig") as f:
                    text = f.read()
            except UnicodeDecodeError:
                # GB18030 是 GBK 的超集，兼容更多中文字符。
                with open(file_path, "r", encoding="gb18030") as f:
                    text = f.read()

            if not text.strip():
                return []

            return [
                Document(
                    page_content=text.strip(),
                    metadata={"source": filename, "page": 1},
                )
            ]
        except Exception as e:
            logger.error(f"文本文件解析失败: {filename}, {str(e)}")
            raise DocumentParseError(f"文件解析失败: {str(e)}")
