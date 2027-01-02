"""E1.2 同业对比与研究追问上下文补全器（补全公司与报告期，严禁篡改数值、时点与否定条件）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

_PERIOD_RE = re.compile(
    r"(?:20\d{2}\s*(?:Q[1-4]|H[12]|FY|E|年\s*(?:第?[一二三四1-4]季(?:度|报)?|三季报|中报|半年报|年报|前三季度|上半年|全年))|\d{2}Q[1-4]|\d{2}H[12])",
    re.IGNORECASE,
)
_PEER_TRIGGER_RE = re.compile(
    r"(?:同业对比|对比|比较|相比|横向|PK|两家|三家|多家|各自|分别|vs\.?|与.+相比)",
    re.IGNORECASE,
)
_FOLLOWUP_PRONOUN_RE = re.compile(
    r"(?:它们|他们|这两家|这几家|两家|上述|该(?:公司|企业|标的)|同期|同报告期|那|呢[？?]?$|毛利率呢|净利润呢|扣非呢|单季呢|评级呢|预测呢)"
)
_COMPARE_PAIR_RE = re.compile(
    r"(?:对比|比较)\s*([\u4e00-\u9fffA-Za-z0-9]{2,16}?)\s*(?:和|与|、|及|vs\.?)\s*([\u4e00-\u9fffA-Za-z0-9]{2,16}?)(?:在|的|20\d{2}|Q[1-4]|H[12]|年|营收|净利|毛利|盈利|评级|预测|单季|累计|同业|$|\s)"
)
_METRIC_TERMS = (
    "扣非归母净利润",
    "归母净利润",
    "净利润",
    "营业收入",
    "营收",
    "毛利率",
    "净利率",
    "EPS",
    "ROE",
    "现金流",
    "存货周转",
    "评级",
    "目标价",
    "盈利预测",
)
_NEGATION_TOKENS = ("不", "无", "非", "禁止", "不能", "不得", "未", "不含", "除外")


@dataclass(frozen=True)
class ResolvedQueryContext:
    original_query: str
    effective_query: str
    companies: tuple[str, ...] = ()
    reporting_periods: tuple[str, ...] = ()
    metrics: tuple[str, ...] = ()
    is_peer_comparison: bool = False
    as_of_time: str | None = None
    carried_from_history: bool = False
    negations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "original_query": self.original_query,
            "effective_query": self.effective_query,
            "companies": list(self.companies),
            "reporting_periods": list(self.reporting_periods),
            "metrics": list(self.metrics),
            "is_peer_comparison": self.is_peer_comparison,
            "as_of_time": self.as_of_time,
            "carried_from_history": self.carried_from_history,
            "negations": list(self.negations),
        }


def _extract_periods(text: str) -> list[str]:
    found: list[str] = []
    for m in _PERIOD_RE.finditer(text):
        p = re.sub(r"\s+", "", m.group(0))
        if p and p not in found:
            found.append(p)
    return found


def _extract_companies(text: str, known_companies: Sequence[str] | None = None) -> list[str]:
    found: list[str] = []
    if known_companies:
        # 长名字优先匹配，避免子串重复
        for comp in sorted({c.strip() for c in known_companies if c and len(c.strip()) >= 2}, key=len, reverse=True):
            if comp in text and comp not in found:
                found.append(comp)
    for m in _COMPARE_PAIR_RE.finditer(text):
        for g in (m.group(1), m.group(2)):
            c = g.strip("的在，,。？? ")
            if len(c) >= 2 and c not in found and not _PERIOD_RE.fullmatch(c):
                found.append(c)
    return found


def _extract_metrics(text: str) -> list[str]:
    return [m for m in _METRIC_TERMS if m.lower() in text.lower()]


def resolve_research_query_context(
    *,
    query: str,
    history_turns: Sequence[dict[str, Any]] | None = None,
    known_companies: Sequence[str] | None = None,
    as_of_time: str | None = None,
) -> ResolvedQueryContext:
    """解析同业对比实体与报告期；追问省略公司或报告期时从最近授权历史补全且绝不篡改原条件。"""
    q = query.strip()
    companies = _extract_companies(q, known_companies)
    periods = _extract_periods(q)
    metrics = _extract_metrics(q)
    negations = tuple(t for t in _NEGATION_TOKENS if t in q)

    carried = False
    need_carry = bool(history_turns) and (
        not companies
        or not periods
        or bool(_FOLLOWUP_PRONOUN_RE.search(q))
    )

    if need_carry and history_turns:
        # 仅当当前问句是追问（缺公司或含指代词或较短）时才从最近用户轮次继承
        is_followup = (
            bool(_FOLLOWUP_PRONOUN_RE.search(q))
            or (not companies and len(q) <= 36)
            or (bool(companies) and not periods and len(q) <= 32)
        )
        if is_followup:
            user_turns = [
                str(t.get("content") or "")
                for t in history_turns[-6:]
                if t.get("role", "user") == "user" and t.get("content")
            ]
            for prev in reversed(user_turns):
                if not companies:
                    prev_comps = _extract_companies(prev, known_companies)
                    if prev_comps:
                        companies = prev_comps
                        carried = True
                if not periods:
                    prev_periods = _extract_periods(prev)
                    if prev_periods:
                        periods = prev_periods
                        carried = True
                if companies and periods:
                    break

    effective = q
    if carried:
        additions: list[str] = []
        missing_comps = [c for c in companies if c not in q]
        if missing_comps:
            additions.append("、".join(missing_comps))
        missing_periods = [p for p in periods if p not in q]
        if missing_periods:
            additions.append(" ".join(missing_periods))
        if additions:
            effective = f"{' '.join(additions)} {q}".strip()

    is_peer = len(companies) >= 2 or (bool(_PEER_TRIGGER_RE.search(effective)) and len(companies) >= 2)
    return ResolvedQueryContext(
        original_query=q,
        effective_query=effective,
        companies=tuple(companies),
        reporting_periods=tuple(periods),
        metrics=tuple(metrics),
        is_peer_comparison=is_peer,
        as_of_time=as_of_time,
        carried_from_history=carried,
        negations=negations,
    )
