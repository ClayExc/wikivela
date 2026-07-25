"""PDF 文档加载器。"""

from typing import List

from pypdf import PdfReader
from langchain_core.documents import Document
from loguru import logger

from core.exceptions import DocumentParseError
from .base import BaseLoader


class PDFLoader(BaseLoader):
    """按页提取可搜索 PDF 的文本，并保留页码。"""

    def load(self, file_path: str, filename: str) -> List[Document]:
        try:
            reader = PdfReader(file_path)
            if reader.is_encrypted:
                try:
                    reader.decrypt("")
                except Exception as exc:
                    raise DocumentParseError("暂不支持有密码的 PDF") from exc

            documents = []

            for page_num, page in enumerate(reader.pages, start=1):
                text = page.extract_text()
                if text and text.strip():
                    documents.append(
                        Document(
                            page_content=text.strip(),
                            metadata={"source": filename, "page": page_num},
                        )
                    )

            return documents
        except DocumentParseError:
            raise
        except Exception as e:
            logger.error(f"PDF解析失败: {filename}, {str(e)}")
            raise DocumentParseError(f"PDF解析失败: {str(e)}")
