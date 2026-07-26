"""文档分块器。"""

from .base import BaseSplitter
from .recursive_splitter import RecursiveChineseSplitter
from .semantic_splitter import SemanticParentChildSplitter
from .structure_splitter import StructureAwareSplitter

# 默认使用结构感知分块；语义分块由依赖工厂按配置显式启用。
DEFAULT_SPLITTER = StructureAwareSplitter

__all__ = [
    "BaseSplitter",
    "RecursiveChineseSplitter",
    "SemanticParentChildSplitter",
    "StructureAwareSplitter",
    "DEFAULT_SPLITTER",
]
