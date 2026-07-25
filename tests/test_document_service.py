"""文档服务的跨存储一致性测试。"""

from pathlib import Path

import pytest
from langchain_core.documents import Document

from core.config import settings
from core.exceptions import DuplicateDocumentError, VectorStoreError
from services.document_service import DocumentService
from storage.metadata_store import MetadataStore


class FakeProcessor:
    def process_file(self, file_path: str, filename: str):
        assert Path(file_path).exists()
        return [
            Document(
                page_content="可检索的测试知识",
                metadata={"source": filename, "page": 1},
            )
        ]


class FakeVectorStore:
    def __init__(self, fail_on_add: bool = False):
        self.fail_on_add = fail_on_add
        self.added_ids = []
        self.deleted_ids = []

    def add_documents(self, documents, ids=None):
        if self.fail_on_add:
            raise VectorStoreError("模拟向量库故障")
        self.added_ids.extend(ids or [])
        return list(ids or [])

    def delete(self, ids):
        self.deleted_ids.extend(ids)


class FakeRetriever:
    def __init__(self):
        self.documents = []
        self.removed_doc_ids = []

    def add_documents(self, documents):
        self.documents.extend(documents)

    def remove_document(self, doc_id):
        self.removed_doc_ids.append(doc_id)
        self.documents = [
            document
            for document in self.documents
            if document.metadata.get("doc_id") != doc_id
        ]


def _service(tmp_path, vector_store=None):
    metadata_store = MetadataStore(str(tmp_path / "metadata.db"))
    metadata_store.initialize()
    vector_store = vector_store or FakeVectorStore()
    retriever = FakeRetriever()
    service = DocumentService(
        processor=FakeProcessor(),
        vector_store=vector_store,
        retriever=retriever,
        metadata_store=metadata_store,
    )
    return service, metadata_store, vector_store, retriever


def test_upload_assigns_stable_ids_and_delete_cleans_every_store(
    tmp_path,
    monkeypatch,
):
    upload_dir = tmp_path / "uploads"
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))

    service, store, vector_store, retriever = _service(tmp_path)
    result = service.upload_document("../危险路径/guide.txt", b"hello knowledge")

    assert result.filename == "guide.txt"
    assert result.status == "ready"
    assert result.chunk_count == 1
    assert store.get_vector_ids(result.doc_id) == vector_store.added_ids
    assert retriever.documents[0].metadata["doc_id"] == result.doc_id
    assert retriever.documents[0].metadata["file_type"] == "txt"
    assert (
        retriever.documents[0].metadata["chunk_id"]
        == vector_store.added_ids[0]
    )

    stored = store.get_document(result.doc_id)
    assert stored is not None
    assert Path(stored.save_path).exists()

    service.delete_document(result.doc_id)
    assert store.get_document(result.doc_id) is None
    assert vector_store.deleted_ids == vector_store.added_ids
    assert retriever.removed_doc_ids == [result.doc_id]
    assert not Path(stored.save_path).exists()


def test_duplicate_upload_is_rejected_without_leaving_file(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))

    service, store, _, _ = _service(tmp_path)
    service.upload_document("guide.txt", b"same content")

    with pytest.raises(DuplicateDocumentError):
        service.upload_document("copy.txt", b"same content")

    assert len(store.list_documents()) == 1
    assert len(list(upload_dir.iterdir())) == 1


def test_vector_failure_rolls_back_file_and_metadata(tmp_path, monkeypatch):
    upload_dir = tmp_path / "uploads"
    monkeypatch.setattr(settings, "upload_dir", str(upload_dir))
    failing_vector_store = FakeVectorStore(fail_on_add=True)
    service, store, _, _ = _service(tmp_path, failing_vector_store)

    with pytest.raises(VectorStoreError):
        service.upload_document("guide.txt", b"will rollback")

    assert store.list_documents() == []
    assert list(upload_dir.iterdir()) == []
