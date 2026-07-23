"""
统一异常定义
"""
from typing import Any, Optional


class AppException(Exception):
    """应用基础异常类"""
    def __init__(
        self,
        code: int,
        message: str,
        data: Optional[Any] = None
    ):
        self.code = code
        self.message = message
        self.data = data
        super().__init__(message)


class ParamError(AppException):
    """参数错误"""
    def __init__(self, message: str = "参数错误"):
        super().__init__(code=40001, message=message)


class FileFormatError(AppException):
    """文件格式不支持"""
    def __init__(self, message: str = "不支持的文件格式"):
        super().__init__(code=40002, message=message)


class FileTooLargeError(AppException):
    """文件过大"""
    def __init__(self, message: str = "文件超过大小限制"):
        super().__init__(code=40003, message=message)


class DocumentNotFoundError(AppException):
    """文档不存在"""
    def __init__(self, message: str = "文档不存在"):
        super().__init__(code=40401, message=message)


class LLMCallError(AppException):
    """模型调用失败"""
    def __init__(self, message: str = "大模型调用失败"):
        super().__init__(code=50001, message=message)


class VectorStoreError(AppException):
    """向量库操作失败"""
    def __init__(self, message: str = "向量库操作失败"):
        super().__init__(code=50002, message=message)


class DocumentParseError(AppException):
    """文档解析失败"""
    def __init__(self, message: str = "文档解析失败"):
        super().__init__(code=50003, message=message)
