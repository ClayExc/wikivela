"""业务服务层。实例由 ``core.deps`` 统一创建。"""

from .document_service import DocumentService
from .qa_service import QAService

__all__ = ["DocumentService", "QAService"]
