"""业务异常及其稳定错误码。

``code`` 用于客户端识别业务错误，``status_code`` 保留标准 HTTP 语义。两者分开后，
监控系统可以按 HTTP 状态聚合，前端仍能依赖稳定的业务错误码。
"""


class AppException(Exception):
    """所有可预期业务异常的基类。"""

    def __init__(self, code: int, message: str, status_code: int = 400):
        self.code = code
        self.message = message
        self.status_code = status_code
        super().__init__(message)


class ParamError(AppException):
    def __init__(self, message: str = "参数错误"):
        super().__init__(40001, message, status_code=400)


class FileFormatError(AppException):
    def __init__(self, message: str = "文件格式不支持"):
        super().__init__(40002, message, status_code=415)


class FileTooLargeError(AppException):
    def __init__(self, message: str = "文件过大"):
        super().__init__(40003, message, status_code=413)


class DuplicateDocumentError(AppException):
    def __init__(self, message: str = "文档已存在"):
        super().__init__(40901, message, status_code=409)


class DocumentNotFoundError(AppException):
    def __init__(self, message: str = "文档不存在"):
        super().__init__(40401, message, status_code=404)


class SessionNotFoundError(AppException):
    def __init__(self, message: str = "会话不存在"):
        super().__init__(40402, message, status_code=404)


class LLMCallError(AppException):
    def __init__(self, message: str = "模型调用失败"):
        super().__init__(50001, message, status_code=502)


class ModelLoadError(AppException):
    """Embedding / Reranker 模型无法从远端或本地缓存加载。"""

    def __init__(self, message: str = "模型加载失败"):
        super().__init__(50005, message, status_code=503)


class VectorStoreError(AppException):
    def __init__(self, message: str = "向量库操作失败"):
        super().__init__(50002, message, status_code=500)


class DocumentParseError(AppException):
    def __init__(self, message: str = "文档解析失败"):
        super().__init__(50003, message, status_code=422)


class PersistenceError(AppException):
    def __init__(self, message: str = "元数据存储操作失败"):
        super().__init__(50004, message, status_code=500)


class InfrastructureUnavailableError(AppException):
    """Redis 等可恢复基础设施暂时不可用。"""

    def __init__(self, message: str = "基础设施暂时不可用"):
        super().__init__(50301, message, status_code=503)


class ServiceBusyError(AppException):
    """并发保护拒绝继续排队，提示客户端稍后重试。"""

    def __init__(self, message: str = "服务繁忙，请稍后重试"):
        super().__init__(50302, message, status_code=503)
