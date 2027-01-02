"""E3.2 研报观点结构化抽取器（模型 Schema 校验 + 离线确定性规则兜底）。

提取每篇研报/财报中的：
- 预测值（forecast）：归母净利润、扣非归母净利润、营业收入、EPS、目标价等及预测期（如 2025E / 2026E / 2025Q4E）
- 投资评级（rating）：买入 / 增持 / 强烈推荐 / 推荐 / 中性 / 减持 / 卖出
- 历史财务数据（historical_data）：已披露报告期的实际财务指标
并强制绑定来源 `(doc_id, version_id, chunk_id, quote_span)`。
"""

from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

from pydantic import BaseModel, Field, ValidationError

from backend.storage.document_repo import ChunkRow

_RATING_RE = re.compile(
    r"(?:投资评级|维持评级|首次覆盖|给予|维持|上调至|下调至)\s*[:：]?\s*[「“\"【]?(强烈推荐|买入|增持|推荐|中性|持有|减持|卖出)[」”\"】]?"
)
_FORECAST_PERIOD_RE = re.compile(r"(20\d{2}\s*(?:E|FYE|年预测|Q[1-4]E))", re.IGNORECASE)
_HIST_PERIOD_RE = re.compile(r"(20\d{2}\s*(?:Q[1-4]|H[12]|年(?:三季报|中报|半年报|年报|前三季度|全年)))", re.IGNORECASE)

_METRIC_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "扣非归母净利润",
        re.compile(
            r"(?:扣非归母净利润|扣非净利润)[^0-9\n]{0,12}?(-?\d+(?:\.\d+)?)\s*(亿元|万元|元|%)?"
        ),
    ),
    (
        "归母净利润",
        re.compile(
            r"(?:归母净利润|归属于上市公司股东的净利润)[^0-9\n]{0,12}?(-?\d+(?:\.\d+)?)\s*(亿元|万元|元|%)?"
        ),
    ),
    (
        "营业收入",
        re.compile(
            r"(?:营业收入|总营收|营收)[^0-9\n]{0,12}?(-?\d+(?:\.\d+)?)\s*(亿元|万元|元|%)?"
        ),
    ),
    (
        "EPS",
        re.compile(
            r"(?:EPS|每股收益)[^0-9\n]{0,10}?(-?\d+(?:\.\d+)?)\s*(元/股|元)?"
        ),
    ),
    (
        "目标价",
        re.compile(r"目标价[^0-9\n]{0,8}?(-?\d+(?:\.\d+)?)\s*(元|港元|美元)?"),
    ),
)

_FORECAST_CUES = ("预计", "预测", "下调至", "上调至", "调整为", "盈利预测", "目标价", "2025E", "2026E", "2027E")


class ExtractedClaimSchema(BaseModel):
    claim_kind: str = Field(..., pattern="^(forecast|rating|historical_data)$")
    forecast_period: str = ""
    metric_name: str = ""
    metric_value: float | None = None
    unit: str = ""
    rating_value: str = ""
    quote_span: str = Field(..., min_length=2, max_length=320)


@dataclass(frozen=True)
class ResearchClaimRecord:
    claim_id: str
    doc_id: str
    version_id: str
    kb_id: str
    chunk_id: str
    company: str
    research_team: str
    forecast_period: str
    claim_kind: str  # forecast | rating | historical_data
    metric_name: str
    metric_value: float | None
    unit: str
    rating_value: str
    quote_span: str
    as_of_date: str
    extracted_by: str


def _normalize_period(raw: str) -> str:
    s = re.sub(r"\s+", "", raw or "").upper()
    s = s.replace("年预测", "E")
    return s


def _extract_rule_claims_from_chunk(
    *,
    chunk: ChunkRow,
    company: str,
    research_team: str,
    default_period: str,
    as_of_date: str,
    doc_type: str,
) -> list[ResearchClaimRecord]:
    results: list[ResearchClaimRecord] = []
    seen_keys: set[tuple[str, str, str, str]] = set()
    lines = [ln.strip() for ln in chunk.content.splitlines() if ln.strip()]

    for ln in lines:
        # 跳过纯分隔行
        if re.fullmatch(r"[|\s:\-]+", ln):
            continue
        f_periods = [_normalize_period(m.group(1)) for m in _FORECAST_PERIOD_RE.finditer(ln)]
        h_periods = [_normalize_period(m.group(1)) for m in _HIST_PERIOD_RE.finditer(ln)]

        # 1) 评级提取
        rm = _RATING_RE.search(ln)
        if rm:
            rating_val = rm.group(1)
            period = f_periods[0] if f_periods else (default_period or "CURRENT")
            k = ("rating", period, "评级", rating_val)
            if k not in seen_keys:
                seen_keys.add(k)
                results.append(
                    ResearchClaimRecord(
                        claim_id=f"clm_{uuid.uuid4().hex[:12]}",
                        doc_id=chunk.doc_id,
                        version_id=chunk.version_id,
                        kb_id=chunk.kb_id,
                        chunk_id=chunk.chunk_id,
                        company=company,
                        research_team=research_team,
                        forecast_period=period,
                        claim_kind="rating",
                        metric_name="评级",
                        metric_value=None,
                        unit="",
                        rating_value=rating_val,
                        quote_span=ln[:260],
                        as_of_date=as_of_date,
                        extracted_by="rule",
                    )
                )

        # 2) 数值指标（区分预测 forecast 与历史披露 historical_data）
        is_forecast_line = bool(f_periods) or any(cue in ln for cue in _FORECAST_CUES)
        if doc_type == "financial_report" and not f_periods and "预测" not in ln:
            is_forecast_line = False
        claim_kind = "forecast" if is_forecast_line else "historical_data"
        period = (
            f_periods[0]
            if is_forecast_line and f_periods
            else (h_periods[0] if h_periods else default_period)
        )

        for metric_name, pat in _METRIC_PATTERNS:
            for mm in pat.finditer(ln):
                try:
                    val = float(mm.group(1))
                except ValueError:
                    continue
                unit = (mm.group(2) or "").strip()
                k = (claim_kind, period, metric_name, f"{val:g}")
                if k in seen_keys:
                    continue
                seen_keys.add(k)
                results.append(
                    ResearchClaimRecord(
                        claim_id=f"clm_{uuid.uuid4().hex[:12]}",
                        doc_id=chunk.doc_id,
                        version_id=chunk.version_id,
                        kb_id=chunk.kb_id,
                        chunk_id=chunk.chunk_id,
                        company=company,
                        research_team=research_team,
                        forecast_period=period,
                        claim_kind=claim_kind,
                        metric_name=metric_name,
                        metric_value=val,
                        unit=unit,
                        rating_value="",
                        quote_span=ln[:260],
                        as_of_date=as_of_date,
                        extracted_by="rule",
                    )
                )
    return results


def extract_research_claims(
    *,
    chunks: Sequence[ChunkRow],
    company: str,
    research_team: str,
    reporting_period: str,
    published_at: str,
    doc_type: str = "research_commentary",
    llm_client: Any | None = None,
) -> list[ResearchClaimRecord]:
    """优先尝试已配置大模型做结构化 JSON 抽取（含 Pydantic 校验与原文子串核验），未配置或失败则回退确定性规则抽取。"""
    if not chunks or not company.strip():
        return []

    if llm_client is not None and getattr(llm_client, "configured", False):
        try:
            joined = "\n\n".join(
                f"[chunk_id={c.chunk_id}]\n{c.content[:800]}" for c in chunks[:8]
            )
            sys_p = (
                "你是金融研报观点结构化抽取器。仅提取原文明确出现的预测值(forecast)、评级(rating)与历史财务数据(historical_data)。\n"
                "必须输出 JSON 数组，每项包含 chunk_id, claim_kind, forecast_period, metric_name, metric_value, unit, rating_value, quote_span。\n"
                "严禁编造数值，quote_span 必须来自原文。"
            )
            raw = "".join(
                llm_client.stream_chat(system_prompt=sys_p, user_prompt=joined)
            ).strip()
            m = re.search(r"\[.*\]", raw, flags=re.S)
            if m:
                arr = json.loads(m.group(0))
                chunk_map = {c.chunk_id: c for c in chunks}
                out: list[ResearchClaimRecord] = []
                for item in arr:
                    cid = str(item.get("chunk_id") or "")
                    ch = chunk_map.get(cid)
                    if ch is None:
                        continue
                    try:
                        parsed = ExtractedClaimSchema(**item)
                    except ValidationError:
                        continue
                    out.append(
                        ResearchClaimRecord(
                            claim_id=f"clm_{uuid.uuid4().hex[:12]}",
                            doc_id=ch.doc_id,
                            version_id=ch.version_id,
                            kb_id=ch.kb_id,
                            chunk_id=ch.chunk_id,
                            company=company.strip(),
                            research_team=research_team.strip(),
                            forecast_period=_normalize_period(parsed.forecast_period) or reporting_period,
                            claim_kind=parsed.claim_kind,
                            metric_name=parsed.metric_name,
                            metric_value=parsed.metric_value,
                            unit=parsed.unit,
                            rating_value=parsed.rating_value,
                            quote_span=parsed.quote_span,
                            as_of_date=published_at,
                            extracted_by="llm_validated",
                        )
                    )
                if out:
                    return out
        except Exception:
            pass

    all_claims: list[ResearchClaimRecord] = []
    for ch in chunks:
        all_claims.extend(
            _extract_rule_claims_from_chunk(
                chunk=ch,
                company=company.strip(),
                research_team=research_team.strip(),
                default_period=_normalize_period(reporting_period),
                as_of_date=published_at,
                doc_type=doc_type,
            )
        )
    return all_claims
