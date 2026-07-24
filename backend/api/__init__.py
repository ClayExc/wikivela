"""
API层
"""
from .chat import router as chat_router
from .document import router as document_router

__all__ = ["chat_router", "document_router"]
