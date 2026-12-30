"""离线比较关键词、字符向量和混合检索。运行 python -m scripts.evaluate_retrieval。"""
from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory
import json

from backend.core.config import Settings
from backend.core.deps import build_container


def scores(ranking: list[str], expected: set[str], k: int = 5) -> tuple[float, float, float]:
    """按文档计分，返回首位命中、前 k 项召回和首次命中倒数排名。"""
    if not expected or k < 1:
        raise ValueError("评测需要相关文档，且 k 必须为正数")
    top = list(dict.fromkeys(ranking))[:k]
    first = next((i for i, doc in enumerate(top, 1) if doc in expected), None)
    return float(first == 1), len(expected.intersection(top)) / len(expected), 1 / first if first else 0.0


def evaluate(dataset: dict) -> dict:
    documents, questions = dataset["documents"], dataset["questions"]
    if not questions or not documents:
        raise ValueError("资料和问题不能为空")
    with TemporaryDirectory(prefix="wikivela-eval-") as tmp:
        cfg = Settings(_env_file=None, data_dir=tmp, embedding_backend="ngram_cosine",
                       llm_api_key="", final_top_k=5, retrieve_top_k=12,
                       sparse_weight=1.2, dense_weight=1, rrf_k=60, max_chunks_per_doc=3)
        app = build_container(cfg)
        owner = app.auth_repo.create_user(
            user_id="evaluator", username="evaluator", display_name="离线评测",
            department="", system_role="admin", password_hash="disabled",
        )
        kb = app.space_service.create_space(actor=owner, name="离线评测", description="", visibility="restricted")
        names = {}
        for key, content in documents.items():
            # 自动生成的文档编号也参与向量编码，评测时固定它以排除随机干扰。
            doc = app.document_service.upload_document(
                actor=owner, kb_id=kb["kb_id"], filename=key + ".md", raw_bytes=content.encode(),
                overrides={"policy_code": key},
            )
            if doc["index_status"] != "ready":
                raise RuntimeError(f"{key} 未完成索引")
            names[doc["version_id"]] = key
        chunks = app.doc_repo.get_chunks_by_version_ids(list(names))
        chunks.sort(key=lambda chunk: (names[chunk.version_id], chunk.chunk_index))
        if {chunk.version_id for chunk in chunks} != set(names):
            raise RuntimeError("评测文档缺少可检索的分块")
        results = []
        for question, labels in questions:
            if not question.strip() or not set(labels) <= documents.keys():
                raise ValueError(f"问题或来源无效 {question}")
            trace = app.retriever.retrieve(query=question, scoped_chunks=chunks)
            ranks = {"hybrid": trace.selected}
            for method, field in [("bm25", "bm25_rank"), ("ngram", "dense_rank")]:
                hits = [r for r in trace.candidates if getattr(r, field) is not None]
                ranks[method] = sorted(hits, key=lambda r: getattr(r, field))
            order = {key: list(dict.fromkeys(names[r.chunk.version_id] for r in hits))[:5]
                     for key, hits in ranks.items()}
            results.append({"query": question, "expected": labels, "ranking": order})

        summary = {}
        for method in ("bm25", "ngram", "hybrid"):
            rows = [scores(r["ranking"][method], set(r["expected"])) for r in results]
            summary[method] = dict(zip(("hit@1", "recall@5", "mrr@5"),
                                       (round(sum(col) / len(rows), 4) for col in zip(*rows))))
        return {"documents": len(names), "chunks": len(chunks), "questions": len(results),
                "summary": summary, "results": results}


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "samples" / "retrieval.json"
    print(json.dumps(evaluate(json.loads(path.read_text(encoding="utf-8-sig"))), ensure_ascii=False, indent=2))
