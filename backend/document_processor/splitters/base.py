"""文本分块器抽象。"""

from abc import ABC, abstractmethod
from typing import List

from langchain_core.documents import Document


class BaseSplitter(ABC):
    """把解析后的文档页切分为适合检索的文本块。"""

    @abstractmethod
    def split_documents(self, documents: List[Document]) -> List[Document]:
        """对文档进行分块。"""

        raise NotImplementedError
