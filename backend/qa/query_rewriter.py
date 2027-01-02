"""v0.8 可选查询改写器（默认关闭，仅对歧义短追问按需改写，严禁篡改日期、数字、否定词与限定范围）。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

from backend.qa.llm_client import OpenAICompatibleLLMClient

_AMBIGUOUS_PRONOUN_RE = re.compile(
    r"(?:它|他|她|这[个份条项类些]|那[个份条项类些]|上述|前面|刚才|同样|也适用|呢[？?]?$|怎么办|多少钱|上限呢|标准呢)"
)
_NUMBER_RE = re.compile(r"\d+(?:\.\d+)?")
_DATE_RE = re.compile(r"\d{4}[-/年]\d{1,2}(?:[-/月]\d{1,2})?")
_PROPER_CODE_RE = re.compile(r"\b(?:[A-Z][A-Za-z0-9_-]{1,}|[A-Z]\d+)\b")
_NEGATION_TOKENS = ("不", "无", "非", "禁止", "不能", "不得", "未", "免", "除外", "不含")


@dataclass
class RewriteResult:
    original_query: str
    effective_query: str
    rewritten: bool = False
    skipped_reason: str | None = None
    guardrail_rejected: bool = False


def should_attempt_rewrite(query: str, history_turns: Sequence[dict[str, Any]]) -> bool:
    """仅在存在授权历史轮次且当前问句短小或含指代歧义时触发。"""
    if not history_turns:
        return False
    q = query.strip()
    if len(q) <= 2 or len(q) > 80:
        return False
    return len(q) <= 18 or bool(_AMBIGUOUS_PRONOUN_RE.search(q))


def validate_rewrite_guardrails(original: str, candidate: str) -> tuple[bool, str | None]:
    """硬约束护栏：改写后绝不能丢失或篡改原问句中的日期、数字、专名代号与否定条件。"""
    cand = candidate.strip()
    if not cand or len(cand) > 200 or "\n" in cand:
        return False, "改写结果格式无效或过长"

    orig_dates = set(_DATE_RE.findall(original))
    cand_dates = set(_DATE_RE.findall(cand))
    if not orig_dates.issubset(cand_dates):
        return False, "改写丢弃或篡改了原问句中的日期条件"

    orig_nums = set(_NUMBER_RE.findall(original))
    cand_nums = set(_NUMBER_RE.findall(cand))
    if not orig_nums.issubset(cand_nums):
        return False, "改写丢弃或篡改了原问句中的数值条件"

    orig_codes = {c.lower() for c in _PROPER_CODE_RE.findall(original)}
    cand_lower = cand.lower()
    for code in orig_codes:
        if code not in cand_lower:
            return False, f"改写丢失了原问句中的专名或代号（{code}）"

    for neg in _NEGATION_TOKENS:
        if neg in original and neg not in cand:
            return False, f"改写丢失了原问句否定条件（{neg}）"
    return True, None


def maybe_rewrite_query(
    *,
    query: str,
    history_turns: Sequence[dict[str, Any]],
    llm_client: OpenAICompatibleLLMClient,
    enabled: bool,
) -> RewriteResult:
    """按需执行受护栏保护的查询改写；关闭、无模型、非歧义或异常时一律回退原问句。"""
    if not enabled:
        return RewriteResult(query, query, rewritten=False, skipped_reason="disabled")
    if not llm_client.configured:
        return RewriteResult(query, query, rewritten=False, skipped_reason="no_llm")
    if not should_attempt_rewrite(query, history_turns):
        return RewriteResult(query, query, rewritten=False, skipped_reason="not_ambiguous")

    recent = history_turns[-3:]
    hist_text = "\n".join(f"- {t.get('content', '').strip()}" for t in recent if t.get("content"))
    system_prompt = (
        "你是企业知识库检索查询改写器。请结合最近历史问题，将当前包含指代或省略的追问补全为一句清晰、独立的中文检索问句。\n"
        "硬性要求：\n"
        "1. 只能补全省略的主语或主题，严禁更改、删减或编造原问题中的任何日期、数字、金额、人名与否定词（如不、不得、不含）；\n"
        "2. 只输出改写后的单行问句，不要解释、不要加引号、不超过 80 字。"
    )
    user_prompt = f"最近历史问题：\n{hist_text}\n\n当前追问：{query}\n\n改写后的独立检索问句："

    try:
        chunks = list(
            llm_client.stream_chat(system_prompt=system_prompt, user_prompt=user_prompt)
        )
        candidate = "".join(chunks).strip().strip("「」\"'“”")
    except Exception:
        return RewriteResult(query, query, rewritten=False, skipped_reason="llm_error")

    ok, reason = validate_rewrite_guardrails(query, candidate)
    if not ok:
        return RewriteResult(
            query,
            query,
            rewritten=False,
            skipped_reason=reason,
            guardrail_rejected=True,
        )
    if candidate == query.strip():
        return RewriteResult(query, query, rewritten=False, skipped_reason="unchanged")
    return RewriteResult(query, candidate, rewritten=True)
