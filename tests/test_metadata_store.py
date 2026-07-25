"""SQLite 元数据仓储测试。"""

from datetime import datetime, timezone

from langchain_core.documents import Document

from models.document import DocumentMeta
from storage.metadata_store import MetadataStore


def _meta(doc_id: str = "doc-1", md5: str = "abc") -> DocumentMeta:
    return DocumentMeta(
        doc_id=doc_id,
        filename="guide.txt",
        file_type="txt",
        file_size=12,
        upload_time=datetime.now(timezone.utc),
        md5=md5,
    )


def test_document_and_chunk_lifecycle(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()

    meta = _meta()
    assert store.create_document(meta, str(tmp_path / "guide.txt")) is True
    assert store.create_document(_meta("doc-2"), "duplicate.txt") is False

    chunks = [
        Document(
            page_content="第一段知识",
            metadata={
                "doc_id": "doc-1",
                "chunk_id": "chunk-1",
                "chunk_index": 0,
                "source": "guide.txt",
                "page": 1,
            },
        ),
        Document(
            page_content="第二段知识",
            metadata={
                "doc_id": "doc-1",
                "chunk_id": "chunk-2",
                "chunk_index": 1,
                "source": "guide.txt",
                "page": 2,
            },
        ),
    ]
    store.mark_document_ready("doc-1", chunks, ["chunk-1", "chunk-2"])

    stored = store.get_document("doc-1")
    assert stored is not None
    assert stored.meta.status == "ready"
    assert stored.meta.chunk_count == 2
    assert store.get_vector_ids("doc-1") == ["chunk-1", "chunk-2"]

    restored_chunks = store.list_chunks()
    assert [item.page_content for item in restored_chunks] == [
        "第一段知识",
        "第二段知识",
    ]
    assert restored_chunks[0].metadata["doc_id"] == "doc-1"

    stats = store.get_stats()
    assert stats.document_count == 1
    assert stats.chunk_count == 2

    assert store.delete_document("doc-1") is True
    assert store.list_chunks() == []
    assert store.delete_document("doc-1") is False


def test_chat_history_is_persistent_and_limited(tmp_path):
    db_path = tmp_path / "metadata.db"
    store = MetadataStore(str(db_path))
    store.initialize()
    store.append_exchange("session-1", "问题一", "回答一")
    store.append_exchange("session-1", "问题二", "回答二")

    # 用新实例模拟服务重启。
    restarted_store = MetadataStore(str(db_path))
    restarted_store.initialize()

    full_history = restarted_store.get_chat_history("session-1")
    assert [message.role for message in full_history] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]
    assert [message.content for message in full_history[-2:]] == ["问题二", "回答二"]

    limited = restarted_store.get_chat_history("session-1", limit_messages=2)
    assert [message.content for message in limited] == ["问题二", "回答二"]

    assert restarted_store.delete_session("session-1") is True
    assert restarted_store.session_exists("session-1") is False
