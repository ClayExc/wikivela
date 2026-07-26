"""SQLite 元数据仓储测试。"""

from datetime import datetime, timezone

from langchain_core.documents import Document

from models.document import DocumentMeta
from models.quality import QAQualityAudit
from models.retrieval import RetrievalFilter
from storage.metadata_store import MetadataStore


def _meta(
    doc_id: str = "doc-1",
    md5: str = "abc",
    file_type: str = "txt",
) -> DocumentMeta:
    return DocumentMeta(
        doc_id=doc_id,
        filename="guide.txt",
        file_type=file_type,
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


def test_session_list_uses_first_question_title_and_supports_rename(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    store.append_exchange(
        "session-1",
        "这是第一条问题，用于生成会话标题",
        "第一条回答",
    )
    store.append_exchange("session-1", "追问", "追问回答")
    store.append_exchange("session-2", "另一个问题", "另一个回答")

    total, sessions = store.list_sessions(page=1, page_size=10)

    assert total == 2
    first = next(item for item in sessions if item.session_id == "session-1")
    assert first.title == "这是第一条问题，用于生成会话标题"
    assert first.message_count == 4
    assert first.last_message == "追问回答"

    assert store.rename_session("session-1", "手动标题") is True
    _, renamed_sessions = store.list_sessions(page=1, page_size=10)
    renamed = next(
        item for item in renamed_sessions if item.session_id == "session-1"
    )
    assert renamed.title == "手动标题"


def test_quality_audit_is_aggregated_and_cascades_with_session(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    store.append_exchange("session-1", "问题", "回答[1]")
    store.record_qa_audit(
        QAQualityAudit(
            session_id="session-1",
            source_count=2,
            citations_total=2,
            citations_valid=1,
            citations_invalid=1,
            answer_char_count=12,
            prompt_tokens=20,
            completion_tokens=8,
            total_tokens=28,
            retrieval_ms=15,
            elapsed_ms=120,
            cache_hit=False,
            retrieval_mode="hybrid",
            context_candidates=10,
            context_selected=5,
        )
    )

    stats = store.get_quality_stats()
    assert stats.answers_total == 1
    assert stats.answers_with_sources == 1
    assert stats.answers_with_valid_citations == 1
    assert stats.citation_validity_rate == 0.5
    assert stats.citation_coverage_rate == 1.0
    assert stats.average_total_tokens == 28

    assert store.delete_session("session-1") is True
    assert store.get_quality_stats().answers_total == 0


def test_integrity_counts_find_missing_source_file(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()
    missing_path = tmp_path / "missing.txt"
    assert store.create_document(_meta(), str(missing_path))
    chunk = Document(
        page_content="知识",
        metadata={
            "doc_id": "doc-1",
            "chunk_id": "chunk-1",
            "chunk_index": 0,
        },
    )
    store.mark_document_ready("doc-1", [chunk], ["chunk-1"])

    counts = store.get_integrity_counts()

    assert counts["ready_documents"] == 1
    assert counts["sqlite_chunks"] == 1
    assert counts["orphan_chunks"] == 0
    assert counts["missing_source_files"] == 1


def test_resolve_document_ids_uses_and_between_filter_groups(tmp_path):
    store = MetadataStore(str(tmp_path / "metadata.db"))
    store.initialize()

    assert store.create_document(
        _meta("pdf-1", "pdf-md5", "pdf"),
        str(tmp_path / "one.pdf"),
    )
    assert store.create_document(
        _meta("txt-1", "txt-md5", "txt"),
        str(tmp_path / "one.txt"),
    )
    assert store.create_document(
        _meta("processing", "processing-md5", "pdf"),
        str(tmp_path / "processing.pdf"),
    )

    for doc_id in ("pdf-1", "txt-1"):
        chunk = Document(
            page_content=doc_id,
            metadata={
                "doc_id": doc_id,
                "chunk_id": f"{doc_id}-chunk",
                "chunk_index": 0,
            },
        )
        store.mark_document_ready(
            doc_id,
            [chunk],
            [f"{doc_id}-chunk"],
        )

    assert set(store.resolve_document_ids(file_types=["pdf", "txt"])) == {
        "pdf-1",
        "txt-1",
    }
    assert store.resolve_document_ids(
        doc_ids=["pdf-1", "txt-1"],
        file_types=["pdf"],
    ) == ["pdf-1"]
    assert "processing" not in store.resolve_document_ids(file_types=["pdf"])

    degraded = store.resolve_retrieval_filter(
        RetrievalFilter(
            doc_ids=["missing-doc"],
            file_types=["pdf"],
        )
    )
    assert degraded.allowed_doc_ids == ["pdf-1"]
    assert degraded.ignored_doc_ids == ["missing-doc"]
    assert degraded.effective is not None
    assert degraded.effective.doc_ids == []
    assert degraded.effective.file_types == ["pdf"]

    mixed = store.resolve_retrieval_filter(
        RetrievalFilter(
            doc_ids=["pdf-1", "missing-doc", "txt-1"],
            file_types=["pdf"],
        )
    )
    assert mixed.allowed_doc_ids == ["pdf-1"]
    assert mixed.ignored_doc_ids == ["missing-doc"]
    assert mixed.effective is not None
    assert mixed.effective.doc_ids == ["pdf-1", "txt-1"]

    invalid_only = store.resolve_retrieval_filter(
        RetrievalFilter(doc_ids=["missing-doc"])
    )
    assert invalid_only.allowed_doc_ids == []
    assert invalid_only.ignored_doc_ids == ["missing-doc"]

    empty_intersection = store.resolve_retrieval_filter(
        RetrievalFilter(doc_ids=["txt-1"], file_types=["pdf"])
    )
    assert empty_intersection.allowed_doc_ids == []
    assert empty_intersection.ignored_doc_ids == []

    missing_type = store.resolve_retrieval_filter(
        RetrievalFilter(file_types=["md"])
    )
    assert missing_type.allowed_doc_ids == []

    unfiltered = store.resolve_retrieval_filter(None)
    assert unfiltered.allowed_doc_ids is None
    assert unfiltered.effective is None
