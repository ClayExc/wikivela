"""通用制度条款结构化规则提取器（零业务示例硬编码）。

从解析后的 Markdown 条款原文自动提取两类可复核、可确认的结构化规则：
1. 数值阈值规则（threshold）：如「满 X 元需……；不满 X 元……」「超过 Y 天须……」；
2. 材料清单规则（checklist）：从包含清单/材料/凭证/附件的章节提取结构化条目。

所有阈值、单位、结论和清单条目均直接来自文档本身，管理端可逐条复核或停用。
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass

import jieba

from backend.ingestion.markdown_parser import ParsedChunk, ParsedDocument


@dataclass(frozen=True)
class ExtractedRule:
    rule_id: str
    chunk_id: str
    rule_type: str  # 'threshold' | 'checklist'
    clause_code: str
    section_path: str
    subject: str
    metric_name: str
    unit: str
    operator: str
    threshold_value: float | None
    true_outcome: str
    false_outcome: str
    checklist_items: list[str]
    topic_keywords: list[str]
    source_excerpt: str
    confirmed: bool = True


_PROSE_THRESHOLD_RE = re.compile(
    r"(?P<metric>[\u4e00-\u9fffA-Za-z0-9]{0,12}?)"
    r"(?P<op>达到或超过|不少于|不低于|大于等于|满|达到|超过|大于|高于|>=|≥|>)"
    r"\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>万元|元|天|工作日|日|小时|%|次)"
    r"(?:（[^）]*）|\([^)]*\))?"
    r"\s*(?P<true_out>[^；。\n]+)"
    r"(?:[；;，,]\s*(?:不满|低于|小于|不足|未满|未达|不超过|以下(?:（含）)?)\s*"
    r"(?:\d+(?:\.\d+)?)\s*(?:万元|元|天|工作日|日|小时|%|次)?\s*(?P<false_out>[^；。\n]+))?"
)

_TABLE_COND_RE = re.compile(
    r"(?P<op>达到或超过|不少于|不低于|大于等于|满|达到|超过|大于|高于|>=|≥|>|"
    r"不满|低于|小于|不足|未满|不超过|<=|≤|<)"
    r"\s*(?P<value>\d+(?:\.\d+)?)\s*(?P<unit>万元|元|天|工作日|日|小时|%|次)"
)

_CHECKLIST_HINT_RE = re.compile(r"(材料|清单|凭证|附件|留档|归档|提交|所需|准备)")
_BULLET_LINE_RE = re.compile(r"^\s*(?:[-*+]|(?:\d+[\.\、]))\s+(.+?)\s*$")

_STOPWORDS = {
    "的", "了", "和", "与", "或", "及", "在", "对", "按", "由", "为", "是",
    "自", "起", "止", "至", "等", "以", "及", "中", "含", "即可", "必须",
    "应当", "须", "需", "请", "本", "该", "条", "章", "节", "公司", "员工",
}


def _normalize_operator(op_text: str) -> str:
    if op_text in {"满", "达到", "达到或超过", "不少于", "不低于", "大于等于", ">=", "≥"}:
        return ">="
    if op_text in {"超过", "大于", "高于", ">"}:
        return ">"
    if op_text in {"不超过", "<=", "≤"}:
        return "<="
    return "<"


def _normalize_value_and_unit(raw_value: str, raw_unit: str) -> tuple[float, str]:
    value = float(raw_value)
    if raw_unit == "万元":
        return value * 10_000.0, "元"
    return value, raw_unit


def _clean_outcome(text: str) -> str:
    cleaned = text.strip().rstrip("。；;，, ")
    cleaned = re.sub(r"^(?:须由|需由|应由|须经|需经|应当由|由)", "需要", cleaned)
    if not cleaned.startswith("需要") and (
        cleaned.startswith("须") or cleaned.startswith("需")
    ):
        cleaned = "需要" + cleaned[1:]
    return cleaned


def _extract_keywords(*texts: str) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for text in texts:
        for tok in jieba.cut(text):
            tok = tok.strip()
            if (
                len(tok) < 2
                or tok in _STOPWORDS
                or tok.isdigit()
                or not re.search(r"[\u4e00-\u9fffA-Za-z]", tok)
            ):
                continue
            low = tok.lower()
            if low not in seen:
                seen.add(low)
                tokens.append(tok)
    return tokens[:24]


def _extract_threshold_from_chunk(chunk: ParsedChunk) -> list[ExtractedRule]:
    """优先从正文自然语句提取阈值规则，若无则回退解析 Markdown 表格。"""

    rules: list[ExtractedRule] = []
    text = chunk.parent_content
    # 只扫描非表格正文行，避免同一条款的正文与摘要表重复提取
    prose_lines = [
        ln for ln in text.splitlines() if not ln.lstrip().startswith("|")
    ]
    prose_text = "\n".join(prose_lines)

    seen_signatures: set[tuple[str, float, str]] = set()
    for match in _PROSE_THRESHOLD_RE.finditer(prose_text):
        operator = _normalize_operator(match.group("op"))
        threshold_value, unit = _normalize_value_and_unit(
            match.group("value"), match.group("unit")
        )
        sig = (operator, threshold_value, unit)
        if sig in seen_signatures:
            continue
        seen_signatures.add(sig)

        raw_metric = (match.group("metric") or "").strip()
        metric_name = raw_metric or ("金额" if unit == "元" else "数值")
        raw_true = (match.group("true_out") or "").strip()
        raw_false = (match.group("false_out") or "").strip()
        true_outcome = _clean_outcome(raw_true)
        if raw_false:
            false_outcome = raw_false.strip().rstrip("。；; ")
        else:
            false_outcome = f"未触发「{true_outcome}」条件"

        excerpt = match.group(0).strip()
        keywords = _extract_keywords(
            chunk.heading,
            chunk.section_path,
            metric_name,
            raw_true,
            raw_false,
        )
        rules.append(
            ExtractedRule(
                rule_id=f"rule_{uuid.uuid4().hex[:12]}",
                chunk_id=chunk.chunk_id,
                rule_type="threshold",
                clause_code=chunk.clause_code,
                section_path=chunk.section_path,
                subject=chunk.heading,
                metric_name=metric_name,
                unit=unit,
                operator=operator,
                threshold_value=threshold_value,
                true_outcome=true_outcome,
                false_outcome=false_outcome,
                checklist_items=[],
                topic_keywords=keywords,
                source_excerpt=excerpt,
                confirmed=True,
            )
        )

    if rules:
        return rules

    # 回退：从 Markdown 条件表格提取阈值规则
    table_rows = [
        [cell.strip() for cell in ln.strip().strip("|").split("|")]
        for ln in text.splitlines()
        if ln.lstrip().startswith("|")
        and not re.match(r"^\s*\|[\s:\-|]+\|\s*$", ln)
    ]
    if len(table_rows) >= 2:
        positive: tuple[str, float, str, str, str] | None = None
        negative_outcome = ""
        for row in table_rows[1:]:
            if len(row) < 2:
                continue
            metric_cell = row[0] if len(row) >= 3 else "金额"
            cond_cell = row[1] if len(row) >= 3 else row[0]
            outcome_cell = row[-1]
            m = _TABLE_COND_RE.search(cond_cell)
            if not m:
                continue
            op = _normalize_operator(m.group("op"))
            val, unit = _normalize_value_and_unit(
                m.group("value"), m.group("unit")
            )
            if op in {">=", ">"}:
                positive = (op, val, unit, metric_cell, outcome_cell)
            else:
                negative_outcome = outcome_cell
        if positive is not None:
            op, val, unit, metric_cell, true_out = positive
            rules.append(
                ExtractedRule(
                    rule_id=f"rule_{uuid.uuid4().hex[:12]}",
                    chunk_id=chunk.chunk_id,
                    rule_type="threshold",
                    clause_code=chunk.clause_code,
                    section_path=chunk.section_path,
                    subject=chunk.heading,
                    metric_name=metric_cell or "金额",
                    unit=unit,
                    operator=op,
                    threshold_value=val,
                    true_outcome=_clean_outcome(true_out),
                    false_outcome=negative_outcome or f"未触发「{true_out}」条件",
                    checklist_items=[],
                    topic_keywords=_extract_keywords(
                        chunk.heading, chunk.section_path, metric_cell, true_out
                    ),
                    source_excerpt=f"{metric_cell} | {op} {val:g} {unit} => {true_out}",
                    confirmed=True,
                )
            )
    return rules


def _extract_checklist_from_chunk(chunk: ParsedChunk) -> list[ExtractedRule]:
    """提取材料/凭证/归档清单条款。"""

    if not _CHECKLIST_HINT_RE.search(chunk.heading) and not _CHECKLIST_HINT_RE.search(
        chunk.section_path
    ):
        return []

    items: list[str] = []
    for line in chunk.parent_content.splitlines():
        m = _BULLET_LINE_RE.match(line)
        if m:
            item_text = m.group(1).strip()
            if item_text:
                items.append(item_text)

    if len(items) < 2:
        return []

    keywords = _extract_keywords(
        chunk.heading, chunk.section_path, " ".join(items)
    )
    return [
        ExtractedRule(
            rule_id=f"rule_{uuid.uuid4().hex[:12]}",
            chunk_id=chunk.chunk_id,
            rule_type="checklist",
            clause_code=chunk.clause_code,
            section_path=chunk.section_path,
            subject=chunk.heading,
            metric_name="材料清单",
            unit="项",
            operator="list",
            threshold_value=float(len(items)),
            true_outcome=f"共 {len(items)} 项提交/复核材料",
            false_outcome="",
            checklist_items=items,
            topic_keywords=keywords,
            source_excerpt="；".join(items[:3]),
            confirmed=True,
        )
    ]


def extract_rules_from_document(doc: ParsedDocument) -> list[ExtractedRule]:
    """按唯一章节提取文档中的结构化阈值与材料清单规则。"""

    extracted: list[ExtractedRule] = []
    seen_sections: set[tuple[str, str]] = set()
    for chunk in doc.chunks:
        sec_key = (chunk.clause_code, chunk.section_path)
        if sec_key in seen_sections:
            continue
        seen_sections.add(sec_key)
        extracted.extend(_extract_threshold_from_chunk(chunk))
        extracted.extend(_extract_checklist_from_chunk(chunk))
    return extracted
