"""通用结构化规则比较、多版本分歧判定、同日冲突检测与材料清单组装。

核心原则：绝不硬编码任何金额阈值或示例结论，所有比较均基于文档入库时提取并存储的
``PolicyRuleRow`` 执行确定性数值计算。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal

from backend.qa.query_understanding import QueryFeatures
from backend.storage.document_repo import PolicyRuleRow


@dataclass(frozen=True)
class ThresholdEvaluation:
    rule: PolicyRuleRow
    input_value: float
    unit: str
    triggered: bool
    outcome_text: str


@dataclass(frozen=True)
class ChecklistItem:
    text: str
    citation_index: int
    doc_title: str
    policy_code: str
    version_label: str
    clause_code: str
    chunk_id: str


@dataclass(frozen=True)
class RuleEvaluationSummary:
    evaluations: list[ThresholdEvaluation] = field(default_factory=list)
    needs_date_clarification: bool = False
    clarification_policy_title: str | None = None
    clarification_date_basis: str = "申请日"
    clarification_versions: list[dict] = field(default_factory=list)
    has_conflict: bool = False
    conflict_note: str | None = None


def compare_threshold(value: float, operator: str, threshold: float) -> bool:
    """使用 Decimal 执行精确数值边界比较，避免浮点精度误差。"""

    v = Decimal(str(value))
    t = Decimal(str(threshold))
    if operator == ">=":
        return v >= t
    if operator == ">":
        return v > t
    if operator == "<=":
        return v <= t
    if operator == "<":
        return v < t
    return False


def _rule_matches_query(rule: PolicyRuleRow, features: QueryFeatures) -> bool:
    """判断一条已确认阈值规则是否与当前问题的单位和主题相关。"""

    if rule.rule_type != "threshold" or rule.threshold_value is None:
        return False
    if features.numeric_value is None or features.numeric_unit is None:
        return False
    if rule.unit != features.numeric_unit:
        return False

    query_text = features.effective_query.lower()
    # 至少命中一个主题关键词或指标名，防止将住宿标准误用于无关数值问题
    if any(kw.lower() in query_text for kw in rule.topic_keywords if len(kw) >= 2):
        return True
    if rule.metric_name and rule.metric_name.lower() in query_text:
        return True
    return False


def evaluate_threshold_rules(
    *,
    features: QueryFeatures,
    rules: list[PolicyRuleRow],
    multi_version_policies: dict[tuple[str, str], list[dict]],
) -> RuleEvaluationSummary:
    """评估命中的结构化阈值规则，识别缺日期分歧（Q1-1）与同日冲突。"""

    matched_rules = [r for r in rules if _rule_matches_query(r, features)]
    if not matched_rules:
        return RuleEvaluationSummary()

    assert features.numeric_value is not None and features.numeric_unit is not None

    # 1) 若未提供申请日，检查同一制度多个版本在同一输入下是否得出相反结论（Q1-1）
    if features.apply_date is None and multi_version_policies:
        by_policy: dict[tuple[str, str], list[ThresholdEvaluation]] = {}
        for rule in matched_rules:
            triggered = compare_threshold(
                features.numeric_value, rule.operator, rule.threshold_value  # type: ignore[arg-type]
            )
            outcome = rule.true_outcome if triggered else rule.false_outcome
            by_policy.setdefault((rule.kb_id, rule.policy_code), []).append(
                ThresholdEvaluation(
                    rule=rule,
                    input_value=features.numeric_value,
                    unit=features.numeric_unit,
                    triggered=triggered,
                    outcome_text=outcome,
                )
            )
        for policy_key, evals in by_policy.items():
            if policy_key not in multi_version_policies:
                continue
            distinct_outcomes = {e.triggered for e in evals}
            distinct_thresholds = {e.rule.threshold_value for e in evals}
            if len(distinct_outcomes) > 1 or len(distinct_thresholds) > 1:
                ver_summaries = [
                    {
                        "version_label": e.rule.version_label,
                        "effective_from": e.rule.effective_from,
                        "effective_to": e.rule.effective_to,
                        "threshold_value": e.rule.threshold_value,
                        "unit": e.rule.unit,
                        "operator": e.rule.operator,
                        "outcome_text": e.outcome_text,
                    }
                    for e in sorted(
                        evals,
                        key=lambda item: item.rule.effective_from or "",
                    )
                ]
                return RuleEvaluationSummary(
                    evaluations=evals,
                    needs_date_clarification=True,
                    clarification_policy_title=evals[0].rule.doc_title,
                    clarification_date_basis=evals[0].rule.date_basis or "申请日",
                    clarification_versions=ver_summaries,
                )

    # 2) 按当前有效规则计算确定性结论
    evaluations: list[ThresholdEvaluation] = []
    seen_rule_keys: set[tuple[str, str, float]] = set()
    for rule in matched_rules:
        key = (rule.version_id, rule.clause_code, float(rule.threshold_value or 0.0))
        if key in seen_rule_keys:
            continue
        seen_rule_keys.add(key)
        triggered = compare_threshold(
            features.numeric_value, rule.operator, rule.threshold_value  # type: ignore[arg-type]
        )
        outcome = rule.true_outcome if triggered else rule.false_outcome
        evaluations.append(
            ThresholdEvaluation(
                rule=rule,
                input_value=features.numeric_value,
                unit=features.numeric_unit,
                triggered=triggered,
                outcome_text=outcome,
            )
        )

    # 3) 检测同申请日跨制度冲突（例如两份同时有效的已授权文件给出相反结论）
    distinct_triggers = {ev.triggered for ev in evaluations}
    if len(distinct_triggers) > 1:
        return RuleEvaluationSummary(
            evaluations=evaluations,
            has_conflict=True,
            conflict_note="同一申请日下存在多份有权查看的有效条款且审批结论存在分歧，以下列出各方原文请人工核定。",
        )

    return RuleEvaluationSummary(evaluations=evaluations)


def build_evidence_checklist(
    *,
    rules: list[PolicyRuleRow],
    chunk_to_citation_index: dict[str, int],
) -> list[ChecklistItem]:
    """仅基于已进入当前回答引用的授权条款，组装附出处的材料清单。"""

    items: list[ChecklistItem] = []
    seen_texts: set[str] = set()
    for rule in rules:
        if rule.rule_type != "checklist":
            continue
        cit_idx = chunk_to_citation_index.get(rule.chunk_id)
        if cit_idx is None:
            continue
        for raw_item in rule.checklist_items:
            cleaned = raw_item.strip()
            if not cleaned or cleaned in seen_texts:
                continue
            seen_texts.add(cleaned)
            items.append(
                ChecklistItem(
                    text=cleaned,
                    citation_index=cit_idx,
                    doc_title=rule.doc_title,
                    policy_code=rule.policy_code,
                    version_label=rule.version_label,
                    clause_code=rule.clause_code,
                    chunk_id=rule.chunk_id,
                )
            )
    return items
