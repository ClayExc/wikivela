"""
文档分块器
"""
from .base import BaseSplitter
from .recursive_splitter import RecursiveChineseSplitter
from .structure_splitter import StructureAwareSplitter

# 默认分块器
DEFAULT_SPLITTER = StructureAwareSplitter

__all__ = [
    "BaseSplitter",
    "RecursiveChineseSplitter",
    "StructureAwareSplitter",
    "DEFAULT_SPLITTER",
]
