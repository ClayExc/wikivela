"""
统一异常定义
"""
class AppException(Exception):
    def __init__(self, code: int, message: str):
        self.code = code
        self.message = message
        super().__init__(message)

class ParamError(AppException):
    def __init__(self, message: str = "参数错误"):
        super().__init__(40001, message)

class FileFormatError(AppException):
    def __init__(self, message: str = "文件格式不支持"):
        super().__init__(40002, message)

class FileTooLargeError(AppException):
    def __init__(self, message: str = "文件过大"):
        super().__init__(40003, message)

class DocumentNotFoundError(AppException):
    def __init__(self, message: str = "文档不存在"):
        super().__init__(40401, message)

class LLMCallError(AppException):
    def __init__(self, message: str = "模型调用失败"):
        super().__init__(50001, message)

class VectorStoreError(AppException):
    def __init__(self, message: str = "向量库操作失败"):
        super().__init__(50002, message)

class DocumentParseError(AppException):
    def __init__(self, message: str = "文档解析失败"):
        super().__init__(50003, message)
