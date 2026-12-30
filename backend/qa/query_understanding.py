"""通用问句理解：提取日期、数值指标、材料清单意图、主题词与授权追问上下文。

不包含任何特定制度金额或答案硬编码。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

import jieba


@dataclass(frozen=True)
class QueryFeatures:
    original_query: str
    effective_query: str
    apply_date: str | None
    date_source: str  # 'explicit' | 'query' | 'inferred_year' | 'history' | 'none'
    numeric_value: float | None
    numeric_unit: str | None
    wants_checklist: bool
    distinctive_terms: list[str] = field(default_factory=list)
    specific_benefit_terms: list[str] = field(default_factory=list)
    inherited_from_history: bool = False


_FULL_DATE_RE = re.compile(
    r"(20\d{2})\s*[-/年\.]\s*(\d{1,2})\s*[-/月\.]\s*(\d{1,2})\s*[日号]?"
)
_MONTH_DAY_RE = re.compile(r"(?<!\d)(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]")
_NUMERIC_RE = re.compile(
    r"(?<![-\d])(\d+(?:,\d{3})*(?:\.\d+)?)\s*(万元|万|元|块|天|工作日|日|小时)"
)
_CHECKLIST_QUERY_RE = re.compile(
    r"(材料|清单|凭证|单据|附件|留档|准备什么|提交什么|需要哪些|要交哪些|附带什么)"
)
_BENEFIT_COMPOUND_RE = re.compile(
    r"([\u4e00-\u9fff]{1,6}(?:补贴|津贴|补助|奖金|慰问金|福利|假期))"
)
_FOLLOWUP_HINT_RE = re.compile(
    r"^(那|如果|若是|假如|改成|换成|改为|换为|申请日|日期|如果是|那如果|再问|补充|还有|需要准备|要准备|材料呢)"
)

_GENERIC_TERMS = {
    "员工", "公司", "制度", "规定", "标准", "要求", "条件", "金额", "费用",
    "报销", "多少", "多少钱", "上限", "下限", "是否", "需要", "不要", "要不要",
    "可以", "能否", "应该", "怎么", "如何", "什么", "哪些", "请问", "提交",
    "申请", "申请日", "日期", "时间", "单笔", "一笔", "新版", "旧版", "版本",
    "当前", "现在", "目前", "分别", "以及", "或者", "如果", "的话", "一下",
    "说明", "依据", "准备", "具体", "刚才", "提到", "那个", "这个", "有没有",
    "换成", "改成", "改为", "换为",
}


def _safe_date(year: int, month: int, day: int) -> str | None:
    try:
        return date(year, month, day).isoformat()
    except ValueError:
        return None


def extract_date_from_text(
    text: str, *, fallback_year: int | None = None
) -> tuple[str | None, str]:
    """从自然语言提取 YYYY-MM-DD 日期，支持完整日期与基于制度年份的月日补全。"""

    m_full = _FULL_DATE_RE.search(text)
    if m_full:
        parsed = _safe_date(
            int(m_full.group(1)), int(m_full.group(2)), int(m_full.group(3))
        )
        if parsed:
            return parsed, "query"

    m_md = _MONTH_DAY_RE.search(text)
    if m_md and fallback_year is not None:
        parsed = _safe_date(
            fallback_year, int(m_md.group(1)), int(m_md.group(2))
        )
        if parsed:
            return parsed, "inferred_year"

    return None, "none"


def extract_numeric_metric(text: str) -> tuple[float | None, str | None]:
    """从问题中提取最关键的数值及标准化单位（忽略年份数字）。"""

    # 先移除日期串，避免将 2026 年 7 月 1 日的“1 日”误识别为天数
    scrubbed = _FULL_DATE_RE.sub(" ", text)
    scrubbed = _MONTH_DAY_RE.sub(" ", scrubbed)
    match = _NUMERIC_RE.search(scrubbed)
    if not match:
        return None, None
    raw_val = float(match.group(1).replace(",", ""))
    raw_unit = match.group(2)
    if raw_unit in {"万", "万元"}:
        return raw_val * 10_000.0, "元"
    if raw_unit == "块":
        return raw_val, "元"
    return raw_val, raw_unit


def extract_distinctive_terms(text: str) -> tuple[list[str], list[str]]:
    """提取用于判断证据覆盖度的业务主题词与具体津贴/补贴类复合词。"""

    scrubbed = _FULL_DATE_RE.sub(" ", text)
    scrubbed = _NUMERIC_RE.sub(" ", scrubbed)

    specific_benefits: list[str] = []
    for m in _BENEFIT_COMPOUND_RE.finditer(scrubbed):
        term = m.group(1)
        # 去掉前缀虚词（如“的”、“和”、“员工”）
        term = re.sub(r"^(?:员工|公司|个人|部门|的|和|与|及)+", "", term)
        if len(term) >= 3 and term not in specific_benefits:
            specific_benefits.append(term)

    distinctive: list[str] = []
    seen: set[str] = set()
    for tok in jieba.cut(scrubbed):
        tok = tok.strip()
        if (
            len(tok) < 2
            or tok in _GENERIC_TERMS
            or tok.isdigit()
            or not re.search(r"[\u4e00-\u9fffA-Za-z]", tok)
        ):
            continue
        low = tok.lower()
        if low not in seen:
            seen.add(low)
            distinctive.append(tok)
    return distinctive, specific_benefits


def infer_reference_year(versions: list[dict]) -> int | None:
    """从已授权版本生效日期推断唯一/最新的边界年份（用于解析“6月30日”这类无年份简写）。"""

    years: list[int] = []
    for v in versions:
        for field_name in ("effective_from", "effective_to"):
            val = v.get(field_name)
            if val and len(str(val)) >= 4 and str(val)[:4].isdigit():
                years.append(int(str(val)[:4]))
    return max(years) if years else None


_DOCUMENT_REFERENCE = re.compile(
    r"^(?:那(?:么)?|请问)?\s*(?:它(?!们)|这(?:个设备|款产品|份文档|篇文章)|该(?:设备|产品|文档))"
)


def followup_scope(
    query: str, turns: list[dict], versions: list[dict], document_ids: list[str]
) -> str | None:
    """None 表示普通问题，空串表示需要澄清，其他值为本轮的文档 ID。"""
    text = query.strip()
    if not _DOCUMENT_REFERENCE.match(text):
        return None
    if len(document_ids) == 1:
        return document_ids[0]
    titles = {v["doc_id"]: v["title"] for v in versions}
    if any(len(title) >= 2 and title in text for title in titles.values()):
        return None  # 本轮已点名资料，由常规检索处理
    if not turns:
        return ""
    last = turns[-1]
    sources = set(last["sources"])
    if len(sources) > 1:
        # 检索预览可能附带弱相关来源。只有上轮明确点名的唯一文档可消歧。
        sources = {doc for doc in sources if doc in titles and len(titles[doc]) >= 2
                   and titles[doc] in last["content"]}
    if len(sources) != 1:
        return ""
    doc = next(iter(sources))
    return doc if doc in titles else ""


def analyze_query(
    *,
    query: str,
    explicit_apply_date: str | None,
    authorized_history_turns: list[dict],
    authorized_versions: list[dict],
) -> QueryFeatures:
    """解析单轮或追问轮次的日期、数值、意图和检索问句。

    ``authorized_history_turns`` 仅包含当前仍有权访问的历史轮次；被撤权隐藏的
    历史助手消息绝不进入此处。
    """

    ref_year = infer_reference_year(authorized_versions)
    apply_date = explicit_apply_date
    date_source = "explicit" if explicit_apply_date else "none"
    if not apply_date:
        apply_date, date_source = extract_date_from_text(
            query, fallback_year=ref_year
        )

    num_val, num_unit = extract_numeric_metric(query)
    wants_checklist = bool(_CHECKLIST_QUERY_RE.search(query))
    distinctive, specific_benefits = extract_distinctive_terms(query)

    effective_query = query.strip()
    inherited = False

    # 追问上下文承接：仅当本轮是简短参数补充（如仅补日期/改金额/追问材料）时沿用最近一条授权用户问句
    is_short_param_followup = bool(
        authorized_history_turns
        and (
            (len(distinctive) <= 1 and (apply_date is not None or num_val is not None))
            or (
                _FOLLOWUP_HINT_RE.search(query.strip())
                and len(query.strip()) <= 28
                and not specific_benefits
            )
        )
    )
    if is_short_param_followup:
        # 向前寻找最近一条带有实际主题词或数值的授权提问，支持“补日期 -> 再换日期 -> 再改金额”连续追问
        anchor_query = authorized_history_turns[-1]["content"]
        for prior in reversed(authorized_history_turns):
            p_terms, _ = extract_distinctive_terms(prior["content"])
            p_num, _ = extract_numeric_metric(prior["content"])
            if p_terms or p_num is not None:
                anchor_query = prior["content"]
                if num_val is None and p_num is not None:
                    num_val, num_unit = extract_numeric_metric(prior["content"])
                break
        if apply_date is None:
            for prior in reversed(authorized_history_turns):
                if prior.get("apply_date"):
                    apply_date = prior["apply_date"]
                    date_source = "history"
                    break
        effective_query = f"{anchor_query} {query.strip()}".strip()
        distinctive, specific_benefits = extract_distinctive_terms(effective_query)
        wants_checklist = wants_checklist or bool(
            _CHECKLIST_QUERY_RE.search(query.strip())
        )
        inherited = True

    return QueryFeatures(
        original_query=query.strip(),
        effective_query=effective_query,
        apply_date=apply_date,
        date_source=date_source,
        numeric_value=num_val,
        numeric_unit=num_unit,
        wants_checklist=wants_checklist,
        distinctive_terms=distinctive,
        specific_benefit_terms=specific_benefits,
        inherited_from_history=inherited,
    )
