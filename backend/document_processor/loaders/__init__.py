"""
文档加载器
"""
from .base import BaseLoader
from .pdf_loader import PDFLoader
from .text_loader import TextLoader
from .office_loader import DOCXLoader, PPTXLoader, XLSXLoader

# 加载器映射
LOADER_MAP = {
    "pdf": PDFLoader,
    "txt": TextLoader,
    "md": TextLoader,
    "docx": DOCXLoader,
    "pptx": PPTXLoader,
    "xlsx": XLSXLoader,
}

def get_loader(file_ext: str) -> BaseLoader:
    """根据文件扩展名获取加载器"""
    loader_cls = LOADER_MAP.get(file_ext.lower())
    if not loader_cls:
        raise ValueError(f"不支持的文件格式: {file_ext}")
    return loader_cls()

__all__ = [
    "BaseLoader",
    "PDFLoader",
    "TextLoader",
    "DOCXLoader",
    "PPTXLoader",
    "XLSXLoader",
    "get_loader",
]
