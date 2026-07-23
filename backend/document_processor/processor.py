"""
文档处理器
支持PDF解析和递归字符分块
"""
from pathlib import Path
from typing import List
import uuid
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from pypdf import PdfReader
from loguru import logger

from core.config import settings
from core.exceptions import DocumentParseError, FileFormatError


class DocumentProcessor:
    """文档处理器"""

    def __init__(self):
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=settings.chunk_size,
            chunk_overlap=settings.chunk_overlap,
            separators=["\n\n", "\n", "。", "！", "？", "；", "，", " ", ""],
            length_function=len,
        )

    def process_file(self, file_path: str, filename: str) -> List[Document]:
        """
        处理单个文件，返回分块后的Document列表
        """
        file_ext = Path(filename).suffix.lower().lstrip(".")

        if file_ext not in settings.allowed_extensions:
            raise FileFormatError(f"不支持的文件格式: {file_ext}")

        logger.info(f"开始处理文件: {filename}")

        # 根据文件类型选择解析器
        if file_ext == "pdf":
            documents = self._parse_pdf(file_path, filename)
        elif file_ext == "txt" or file_ext == "md":
            documents = self._parse_text(file_path, filename)
        else:
            # 其他格式暂不支持，先抛异常
            raise FileFormatError(f"暂不支持的格式: {file_ext}，当前仅支持PDF/TXT/MD")

        # 分块
        chunks = self.text_splitter.split_documents(documents)
        logger.info(f"文件 {filename} 解析完成，共 {len(chunks)} 个分块")

        return chunks

    def _parse_pdf(self, file_path: str, filename: str) -> List[Document]:
        """解析PDF文件"""
        try:
            reader = PdfReader(file_path)
            documents = []

            for page_num, page in enumerate(reader.pages, start=1):
                text = page.extract_text()
                if text and text.strip():
                    doc = Document(
                        page_content=text.strip(),
                        metadata={
                            "source": filename,
                            "page": page_num,
                            "doc_id": str(uuid.uuid4())
                        }
                    )
                    documents.append(doc)

            return documents
        except Exception as e:
            logger.error(f"PDF解析失败: {filename}, {str(e)}")
            raise DocumentParseError(f"PDF解析失败: {str(e)}")

    def _parse_text(self, file_path: str, filename: str) -> List[Document]:
        """解析TXT/MD文件"""
        try:
            with open(file_path, "r", encoding="utf-8") as f:
                text = f.read()

            if not text.strip():
                return []

            doc = Document(
                page_content=text.strip(),
                metadata={
                    "source": filename,
                    "page": 1,
                    "doc_id": str(uuid.uuid4())
                }
            )
            return [doc]
        except UnicodeDecodeError:
            # 尝试gbk编码
            with open(file_path, "r", encoding="gbk") as f:
                text = f.read()
            doc = Document(
                page_content=text.strip(),
                metadata={
                    "source": filename,
                    "page": 1,
                    "doc_id": str(uuid.uuid4())
                }
            )
            return [doc]
        except Exception as e:
            logger.error(f"文本文件解析失败: {filename}, {str(e)}")
            raise DocumentParseError(f"文件解析失败: {str(e)}")
