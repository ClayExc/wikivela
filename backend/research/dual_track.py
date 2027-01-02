"""E2.3 新财报已发布但暂无最新点评时的双轨分列引擎。

当授权且 <= as_of_time 的资料中，同一公司存在比最新研究点评更新的财报披露时，
必须将「最新财报披露数据」与「此前研究判断（暂无最新点评）」结构化分列，
绝不把旧点评当成新财报后的最新结论。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

from backend.retrieval.hybrid_retriever import RankedChunk


@dataclass(frozen=True)
class DualTrackResult:
    triggered: bool
    company: str = ""
    latest_report_date: str = ""
    latest_commentary_date: str = ""
    disclosure_items: tuple[dict[str, Any], ...] = ()
    prior_view_items: tuple[dict[str, Any], ...] = ()
    formatted_answer: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "triggered": self.triggered,
            "company": self.company,
            "latest_report_date": self.latest_report_date,
            "latest_commentary_date": self.latest_commentary_date,
            "disclosure_items": list(self.disclosure_items),
            "prior_view_items": list(self.prior_view_items),
        }


def build_dual_track_answer(
    *,
    selected: Sequence[RankedChunk],
    citations: Sequence[dict[str, Any]],
    doc_research_meta: dict[str, dict[str, Any]],
    target_companies: Sequence[str] = (),
    is_peer_comparison: bool = False,
    table_warnings: Sequence[str] = (),
) -> DualTrackResult:
    """检查召回结果是否存在「新财报发布但暂无最新点评」情形，若是则生成结构化双轨答复。

    不变量：
    - 同业多公司对比（is_peer_comparison=True）时，不覆盖为单公司双轨视图，以免丢失同业数据；
    - 若问句明确指向某家公司，仅对该目标公司检查新财报与旧点评时点差。
    """
    if not selected or not doc_research_meta or is_peer_comparison:
        return DualTrackResult(triggered=False)

    cit_by_chunk = {c["chunk_id"]: c["citation_index"] for c in citations}
    target_set = {c.strip() for c in target_companies if c and c.strip()}

    # 按公司分组检查是否存在 financial_report 与 research_commentary 的时点差
    reports_by_comp: dict[str, list[tuple[str, RankedChunk, dict[str, Any]]]] = {}
    comms_by_comp: dict[str, list[tuple[str, RankedChunk, dict[str, Any]]]] = {}
    for item in selected:
        meta = doc_research_meta.get(item.chunk.doc_id)
        if not meta:
            continue
        comp = str(meta.get("company") or "").strip()
        if not comp:
            continue
        if target_set and comp not in target_set:
            continue
        dtype = str(meta.get("doc_type") or "")
        pub = str(meta.get("published_at") or "")
        if dtype == "financial_report":
            reports_by_comp.setdefault(comp, []).append((pub, item, meta))
        elif dtype == "research_commentary":
            comms_by_comp.setdefault(comp, []).append((pub, item, meta))

    for comp, reps in reports_by_comp.items():
        reps.sort(key=lambda x: x[0], reverse=True)
        latest_rep_date = reps[0][0]
        comms = sorted(comms_by_comp.get(comp, []), key=lambda x: x[0], reverse=True)
        latest_comm_date = comms[0][0] if comms else ""

        # 仅当同时存在旧点评且新财报严格晚于旧点评，或目标公司确实存在新财报暂无点评且为单公司核对时触发
        if latest_rep_date and (not latest_comm_date or latest_rep_date > latest_comm_date):
            if not comms and not target_set:
                continue
            disc_items: list[dict[str, Any]] = []
            prior_items: list[dict[str, Any]] = []
            lines: list[str] = [
                f"**时点核对说明（{comp}）**：已检测到 `{latest_rep_date}` 发布的最新财报披露，当前暂无该财报发布后的最新研究点评；以下严格分列**最新披露数据**与**此前研究判断**，请业务人员勿将旧判断直接当作新财报后的最新结论。"
            ]
            lines.append("\n### 一、最新财报披露数据")
            for pub, item, meta in reps[:3]:
                cidx = cit_by_chunk.get(item.chunk.chunk_id, 1)
                excerpt = " ".join(
                    ln.strip()
                    for ln in item.chunk.content.splitlines()
                    if ln.strip() and not ln.lstrip().startswith("#")
                )[:220]
                period = meta.get("reporting_period") or ""
                disc_items.append(
                    {
                        "doc_id": item.chunk.doc_id,
                        "doc_title": item.chunk.doc_title,
                        "published_at": pub,
                        "reporting_period": period,
                        "citation_index": cidx,
                        "excerpt": excerpt,
                    }
                )
                lines.append(
                    f"- **{item.chunk.doc_title}**（披露时间：`{pub}`{f' · {period}' if period else ''}）：{excerpt} [{cidx}]"
                )

            lines.append("\n### 二、此前研究判断（暂无最新点评，待研究员复核）")
            if comms:
                for pub, item, meta in comms[:3]:
                    cidx = cit_by_chunk.get(item.chunk.chunk_id, 1)
                    excerpt = " ".join(
                        ln.strip()
                        for ln in item.chunk.content.splitlines()
                        if ln.strip() and not ln.lstrip().startswith("#")
                    )[:220]
                    team = meta.get("research_team") or "研究团队"
                    prior_items.append(
                        {
                            "doc_id": item.chunk.doc_id,
                            "doc_title": item.chunk.doc_title,
                            "published_at": pub,
                            "research_team": team,
                            "citation_index": cidx,
                            "excerpt": excerpt,
                        }
                    )
                    lines.append(
                        f"- **{item.chunk.doc_title}**（{team} · 发布于 `{pub}`，早于新财报）：{excerpt} [{cidx}]"
                    )
            else:
                lines.append(
                    f"- 截至当前时点，授权知识库中尚无关于「{comp}」的正式研究点评，涉及投资评级或盈利预测调整的结论请交由研究员补充判断。"
                )

            if table_warnings:
                lines.append("\n> **口径核对提示**：" + "；".join(table_warnings))

            return DualTrackResult(
                triggered=True,
                company=comp,
                latest_report_date=latest_rep_date,
                latest_commentary_date=latest_comm_date,
                disclosure_items=tuple(disc_items),
                prior_view_items=tuple(prior_items),
                formatted_answer="\n".join(lines),
            )

    return DualTrackResult(triggered=False)
