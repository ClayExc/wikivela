"""E1.4 财务与统计表格结构化元数据提取（保留多级表头、单位、脚注，区分单季与累计及归母口径）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

_UNIT_RE = re.compile(
    r"(?:单位|金额单位|口径单位)\s*[:：]\s*([^\n|;；，,]{1,24})"
)
_FOOTNOTE_LINE_RE = re.compile(
    r"^\s*(?:注\s*[0-9一二三四五六七八九十]*\s*[:：.]|脚注\s*[:：]|口径说明\s*[:：]|\*{1,2}\s*[^\s*])"
)
_SINGLE_QUARTER_RE = re.compile(
    r"(?:单季|单季度|Q[1-4]\s*单季|第[一二三四1-4]季度单季|三季度单季|二季度单季|四季度单季|10-12月|7-9月|4-6月)"
)
_YTD_RE = re.compile(
    r"(?:累计|前三季度|前两季度|上半年|年初至报告期末|1-9月|1-6月|1-3月|YTD|H1)"
)
_ANNUAL_RE = re.compile(r"(?:全年|年度报告|年报|FY\d{2,4})")
_DEDUCTED_RE = re.compile(r"(?:扣非归母|扣除非经常性损益|扣非后归母|扣非净利润)")
_PARENT_NET_RE = re.compile(r"(?:归母净利润|归属于上市公司股东的净利润|归母)")
_CONSOL_CHANGE_RE = re.compile(
    r"(?:合并范围(?:变更|变化|调整)|新增并表|不再纳入合并|追溯调整|同一控制下企业合并|口径调整)"
)


@dataclass(frozen=True)
class TableChunkMeta:
    has_table: bool = False
    table_headers: tuple[str, ...] = ()
    unit: str = ""
    footnotes: tuple[str, ...] = ()
    period_type: str = "unknown"  # single_quarter | ytd_cumulative | annual | mixed | unknown
    metric_scope: str = "general"  # non_gaap_deducted | parent_net_profit | consolidated | general
    consolidation_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "has_table": self.has_table,
            "table_headers": list(self.table_headers),
            "unit": self.unit,
            "footnotes": list(self.footnotes),
            "period_type": self.period_type,
            "metric_scope": self.metric_scope,
            "consolidation_note": self.consolidation_note,
        }


def extract_table_metadata(text: str, surrounding_text: str = "") -> TableChunkMeta:
    """从表格块及相邻上下文中提取多级表头、单位、脚注、单季/累计口径与合并范围提示。"""
    combined = f"{surrounding_text}\n{text}" if surrounding_text else text
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    table_lines = [ln for ln in lines if ln.startswith("|") and ln.endswith("|")]
    has_table = len(table_lines) >= 2

    headers: list[str] = []
    if table_lines:
        raw_h = [c.strip() for c in table_lines[0].strip("|").split("|") if c.strip()]
        headers = raw_h[:20]

    unit_m = _UNIT_RE.search(combined)
    unit = unit_m.group(1).strip() if unit_m else ""

    footnotes: list[str] = []
    for ln in combined.splitlines():
        s = ln.strip()
        if _FOOTNOTE_LINE_RE.match(s):
            if s not in footnotes:
                footnotes.append(s[:200])

    has_sq = bool(_SINGLE_QUARTER_RE.search(combined))
    has_ytd = bool(_YTD_RE.search(combined))
    has_ann = bool(_ANNUAL_RE.search(combined))
    if has_sq and has_ytd:
        period_type = "mixed"
    elif has_sq:
        period_type = "single_quarter"
    elif has_ytd:
        period_type = "ytd_cumulative"
    elif has_ann:
        period_type = "annual"
    else:
        period_type = "unknown"

    if _DEDUCTED_RE.search(combined):
        metric_scope = "non_gaap_deducted"
    elif _PARENT_NET_RE.search(combined):
        metric_scope = "parent_net_profit"
    elif "合并" in combined:
        metric_scope = "consolidated"
    else:
        metric_scope = "general"

    consol_m = _CONSOL_CHANGE_RE.search(combined)
    consol_note = ""
    if consol_m:
        for ln in combined.splitlines():
            if consol_m.group(0) in ln:
                consol_note = ln.strip()[:180]
                break

    return TableChunkMeta(
        has_table=has_table,
        table_headers=tuple(headers),
        unit=unit,
        footnotes=tuple(footnotes[:5]),
        period_type=period_type,
        metric_scope=metric_scope,
        consolidation_note=consol_note,
    )


def format_table_meta_annotation(meta: TableChunkMeta) -> str:
    """生成紧凑可检索的表格口径标注行，确保拆表后的每个分块都不丢失单位、口径与脚注。"""
    parts: list[str] = []
    if meta.unit:
        parts.append(f"单位：{meta.unit}")
    period_labels = {
        "single_quarter": "口径：单季数据",
        "ytd_cumulative": "口径：累计数据",
        "annual": "口径：全年数据",
        "mixed": "口径：含单季与累计（请分列核对）",
    }
    if meta.period_type in period_labels:
        parts.append(period_labels[meta.period_type])
    scope_labels = {
        "non_gaap_deducted": "指标：含扣非归母口径",
        "parent_net_profit": "指标：含归母口径",
    }
    if meta.metric_scope in scope_labels:
        parts.append(scope_labels[meta.metric_scope])
    if meta.consolidation_note:
        parts.append(f"合并口径提示：{meta.consolidation_note}")

    lines: list[str] = []
    if parts:
        lines.append("【表格口径】" + " ｜ ".join(parts))
    for fn in meta.footnotes:
        lines.append(fn)
    return "\n".join(lines)


def merge_multilevel_headers(rows: Sequence[Sequence[str]]) -> tuple[list[str], int]:
    """检测 Excel/表格顶部 1–2 行多级表头并展开为 `一级 > 二级` 扁平表头，返回 (headers, data_start_idx)。"""
    if not rows:
        return [], 0
    if len(rows) == 1:
        return [str(c).strip() for c in rows[0]], 1

    r0 = [str(c).strip() for c in rows[0]]
    r1 = [str(c).strip() for c in rows[1]]
    # 判断第 2 行是否为二级子表头（包含典型子表头词且基本无纯数值）
    sub_header_tokens = ("单季", "累计", "同比", "环比", "金额", "增速", "占比", "归母", "扣非", "预测", "实际")
    num_re = re.compile(r"^-?\d+(?:[.,]\d+)?%?$")
    r1_non_empty = [c for c in r1 if c]
    r1_num_cnt = sum(1 for c in r1_non_empty if num_re.match(c.replace(",", "")))
    r1_sub_hits = sum(1 for c in r1_non_empty if any(t in c for t in sub_header_tokens))
    is_two_level = bool(r1_non_empty) and r1_num_cnt == 0 and (
        r1_sub_hits >= 1 or any(c == "" for c in r0[1:])
    )
    if not is_two_level:
        return r0, 1

    width = max(len(r0), len(r1))
    merged: list[str] = []
    last_top = ""
    for i in range(width):
        top = r0[i] if i < len(r0) else ""
        if top:
            last_top = top
        else:
            top = last_top
        sub = r1[i] if i < len(r1) else ""
        if top and sub and top != sub:
            merged.append(f"{top} > {sub}")
        else:
            merged.append(sub or top or f"列{i + 1}")
    return merged, 2


def detect_table_scope_conflicts(texts: Sequence[str]) -> list[str]:
    """检测多份召回片段之间是否存在单季/累计混杂、归母/扣非并存或合并范围变更，提示分列原值。"""
    metas = [extract_table_metadata(t) for t in texts]
    warnings: list[str] = []
    periods = {m.period_type for m in metas if m.period_type != "unknown"}
    if ("single_quarter" in periods and "ytd_cumulative" in periods) or "mixed" in periods:
        warnings.append("检索片段同时包含「单季」与「累计」数据，请分列原值，切勿混算。")
    scopes = {m.metric_scope for m in metas if m.metric_scope in {"parent_net_profit", "non_gaap_deducted"}}
    if len(scopes) == 2:
        warnings.append("检索片段同时涉及「归母净利润」与「扣非归母净利润」，请按口径分别核对。")
    consol_notes = [m.consolidation_note for m in metas if m.consolidation_note]
    if consol_notes:
        warnings.append(f"存在合并范围或口径调整提示（{consol_notes[0]}），跨期比较时请分列原值。")
    return warnings
