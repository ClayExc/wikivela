"""PDF 文档加载器，支持可搜索文本与按需扫描页 OCR。"""

from typing import List, Optional

from pypdf import PdfReader
from langchain_core.documents import Document
from loguru import logger

from core.exceptions import DocumentParseError
from core.config import settings
from document_processor.ocr import OCRPageExtractor, RapidOCRPageExtractor
from .base import BaseLoader


class PDFLoader(BaseLoader):
    """按页提取文本；低文本页可按配置回退到本机 OCR。"""

    def __init__(self, ocr_extractor: Optional[OCRPageExtractor] = None):
        self._ocr_extractor = ocr_extractor

    def _extract_ocr(self, file_path: str, page_number: int) -> str:
        if self._ocr_extractor is None:
            self._ocr_extractor = RapidOCRPageExtractor()
        return self._ocr_extractor.extract_page(
            file_path,
            page_number,
            dpi=settings.ocr_dpi,
            language=settings.ocr_language,
        )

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
                extracted_text = (page.extract_text() or "").strip()
                text = extracted_text
                ocr_applied = False
                if (
                    settings.ocr_enabled
                    and len(extracted_text) < settings.ocr_min_text_chars
                ):
                    ocr_text = self._extract_ocr(file_path, page_num).strip()
                    if ocr_text:
                        text = ocr_text
                        ocr_applied = True
                        logger.info(
                            "扫描页 OCR 完成: filename={}, page={}, chars={}",
                            filename,
                            page_num,
                            len(ocr_text),
                        )
                if text:
                    documents.append(
                        Document(
                            page_content=text,
                            metadata={
                                "source": filename,
                                "page": page_num,
                                "ocr_applied": ocr_applied,
                                "text_layer_chars": len(extracted_text),
                            },
                        )
                    )

            return documents
        except DocumentParseError:
            raise
        except Exception as exc:
            logger.error("PDF 解析失败: {}, {}", filename, exc)
            raise DocumentParseError(f"PDF 解析失败: {exc}") from exc
