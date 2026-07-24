"""
文档分块器
"""
from .base import BaseSplitter
from .recursive_splitter import RecursiveChineseSplitter

# 默认分块器
DEFAULT_SPLITTER = RecursiveChineseSplitter

__all__ = ["BaseSplitter", "RecursiveChineseSplitter", "DEFAULT_SPLITTER"]
