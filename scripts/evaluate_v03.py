"""四格式评测。开发集和留出集独立统计，拒答另计。"""
from pathlib import Path
import hashlib
import json
import tempfile

from backend.core.config import Settings
from backend.core.deps import build_container
from scripts.evaluate_retrieval import scores


def run():
    root = Path(__file__).resolve().parents[1] / "samples"
    raw = (root / "v03-evaluation.json").read_bytes()
    dataset = json.loads(raw.decode("utf-8-sig"))
    report = {"sha256":hashlib.sha256(raw).hexdigest(), "summary":{}, "results":[]}
    with tempfile.TemporaryDirectory() as tmp:
        app = build_container(Settings(_env_file=None, data_dir=tmp, embedding_backend="ngram_cosine",
            llm_model="", llm_api_key="", llm_provider="custom"))
        owner = app.auth_repo.create_user(user_id="qa", username="qa", display_name="评测",
            department="", system_role="admin", password_hash="disabled")
        kb = app.space_service.create_space(actor=owner,name="多格式评测",description="",visibility="restricted")
        names = {}
        for key, doc in dataset["documents"].items():
            name = key + "." + doc["ext"]
            data = (root / "v03" / name).read_bytes() if doc["ext"] in ("pdf","docx") else doc["content"].encode()
            row = app.document_service.upload_document(actor=owner,kb_id=kb["kb_id"],filename=name,
                raw_bytes=data,overrides={"title":doc["title"],"policy_code":key})
            if row["index_status"] != "ready":
                raise RuntimeError(name)
            names[row["version_id"]] = key
        for case in dataset["questions"]:
            if not set(case["expected"]) <= dataset["documents"].keys():
                raise ValueError(case)
            result = app.qa_service.chat(user=owner,kb_ids=[kb["kb_id"]],query=case["query"])
            trace = result["retrieval_trace"]
            if not trace or trace.get("degradation"):
                raise RuntimeError(case)
            selected = sorted((h for h in trace["candidates"] if h["final_rank"]), key=lambda h:h["final_rank"])
            report["results"].append(dict(**case, status=result["status"],
                ranking=[h["policy_code"] for h in selected],
                citations=[names[c["version_id"]] for c in result["citations"]]))
        for split in ("dev","holdout"):
            cases = [r for r in report["results"] if r["split"] == split]
            yes = [r for r in cases if r["expected"]]
            no = [r for r in cases if not r["expected"]]
            if not yes or not no:
                raise ValueError("缺少可答或拒答样本")
            rows = [scores(r["ranking"],set(r["expected"])) for r in yes]
            report["summary"][split] = dict(answerable=len(yes), unsupported=len(no),
                correct_refusals=sum(r["status"]=="insufficient_evidence" for r in no),
                incorrect_refusals=sum(r["status"]=="insufficient_evidence" for r in yes),
                **dict(zip(("hit@1","recall@5","mrr@5"),[round(sum(col)/len(rows),4) for col in zip(*rows)])))
    return report


if __name__ == "__main__":
    print(json.dumps(run(),ensure_ascii=False,indent=2))
