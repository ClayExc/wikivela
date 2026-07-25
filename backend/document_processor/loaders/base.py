"""文档加载器抽象。"""

from abc import ABC, abstractmethod
from typing import List

from langchain_core.documents import Document


class BaseLoader(ABC):
    """把一种文件格式转换为带来源元数据的文档页。"""

    @abstractmethod
    def load(self, file_path: str, filename: str) -> List[Document]:
        """加载文档。

        Loader 只负责格式解析，不生成业务 ``doc_id``。文档级 ID 和分块级 ID 由
        DocumentService 在入库前统一赋值，保证 SQLite 与 Chroma 可以一一对应。
        """

        raise NotImplementedError
