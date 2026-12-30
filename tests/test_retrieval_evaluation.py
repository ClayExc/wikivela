from pathlib import Path
import json

import pytest

from scripts.evaluate_retrieval import evaluate, scores


def test_scoring_counts_unique_documents_and_respects_cutoff():
    assert scores(["X", "X", "A", "B"], {"A", "B"}, k=2) == (0, 0.5, 0.5)
    assert scores([], {"A"}) == (0, 0, 0)
    assert scores(["A"], {"A"}) == (1, 1, 1)
    with pytest.raises(ValueError):
        scores([], set())


def test_offline_corpus():
    path = Path(__file__).resolve().parents[1] / "samples" / "retrieval.json"
    dataset = json.loads(path.read_text(encoding="utf-8-sig"))
    result = evaluate(dataset)
    assert result == evaluate(dataset), "同一批资料重复导入后排序必须可复现"
    assert result["documents"] == len(dataset["documents"])
    assert result["questions"] == len(dataset["questions"])
    assert set(result["summary"]) == {"bm25", "ngram", "hybrid"}
    for row in result["results"]:
        assert set(row["ranking"]) == set(result["summary"])
    assert result["summary"]["hybrid"]["recall@5"] > 0


@pytest.mark.parametrize("other", [{}, {"two": "# 课程\n绘画入门。"}])
def test_exact_term_in_small_library(other):
    result = evaluate({
        "documents": {"one": "# 手册\n无线配对使用蓝牙。", **other},
        "questions": [["蓝牙。", ["one"]]],
    })
    assert result["results"][0]["ranking"]["bm25"] == ["one"]
