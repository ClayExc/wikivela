"""E2.2 输出级逐项结论-出处核验器（Claim-Level Citation Verification）。

职责：
1. 生成答复前确保仅绑定经权限与时点过滤的授权原文片段；
2. 输出时将答复拆分为可核验的独立结论项，逐条核对数值、实体与引用片段 `[n]`；
3. 显式标记 `supported` / `missing_evidence` / `conflicting`，对缺少原文依据的内容在最终文本中明示，杜绝无依据结论静默混入对外答复。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Sequence

_CIT_NUM_RE = re.compile(r"\[(\d+)\]")
_NUM_RE = re.compile(r"\d+(?:\.\d+)?%?")
_CN_TOKEN_RE = re.compile(r"[\u4e00-\u9fff]{2,}|[A-Za-z0-9][A-Za-z0-9._-]{1,}")
_SKIP_LINE_RE = re.compile(
    r"^(?:#{1,4}\s|>\s*来源|[-*]\s*\[ \]|【表格口径】|\*\*检索到的相关内容\*\*|\*\*附出处材料清单\*\*|已按复合问题拆分)"
)


@dataclass(frozen=True)
class ClaimCheck:
    claim_index: int
    claim_text: str
    status: str  # supported | missing_evidence | conflicting
    citation_indices: tuple[int, ...] = ()
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_index": self.claim_index,
            "claim_text": self.claim_text,
            "status": self.status,
            "citation_indices": list(self.citation_indices),
            "reason": self.reason,
        }


@dataclass(frozen=True)
class VerificationReport:
    verified_answer: str
    claims: tuple[ClaimCheck, ...]
    supported_count: int
    missing_evidence_count: int
    conflicting_count: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "claims": [c.to_dict() for c in self.claims],
            "supported_count": self.supported_count,
            "missing_evidence_count": self.missing_evidence_count,
            "conflicting_count": self.conflicting_count,
        }


def _split_claims(answer: str) -> list[str]:
    """将答复拆分为可独立核验的句子或要点。"""
    claims: list[str] = []
    for raw_line in answer.splitlines():
        ln = raw_line.strip()
        if not ln or len(ln) < 6 or _SKIP_LINE_RE.match(ln):
            continue
        # 去除列表前缀符号
        cleaned = re.sub(r"^(?:[-*•]\s+|\d+\.\s+)", "", ln).strip()
        if not cleaned or len(cleaned) < 6:
            continue
        # 按句号/分号拆分长段落，但保留引用标记
        parts = [p.strip() for p in re.split(r"(?<=[。！？；])\s*", cleaned) if p.strip()]
        for p in parts:
            if len(p) >= 6:
                claims.append(p)
    return claims


def _normalize_num(n: str) -> str:
    s = n.strip().rstrip("%")
    try:
        v = float(s)
        return f"{v:g}" + ("%" if n.endswith("%") else "")
    except ValueError:
        return n


def verify_answer_claims(
    *,
    answer: str,
    citations: Sequence[dict[str, Any]],
    source_texts_by_index: dict[int, str] | None = None,
    annotate_missing: bool = True,
) -> VerificationReport:
    """逐项核对回答中的每条结论与授权原文片段，标明缺少依据或存在数值冲突的内容。"""
    if not answer.strip():
        return VerificationReport(
            verified_answer=answer,
            claims=(),
            supported_count=0,
            missing_evidence_count=0,
            conflicting_count=0,
        )

    cit_map: dict[int, str] = {}
    for c in citations:
        idx = int(c.get("citation_index", 0))
        if idx > 0:
            full_t = (source_texts_by_index or {}).get(idx) or ""
            excerpt = str(c.get("excerpt") or "")
            title = str(c.get("doc_title") or "")
            cit_map[idx] = f"{title}\n{full_t}\n{excerpt}"

    all_source_blob = "\n".join(cit_map.values()).lower()
    raw_claims = _split_claims(answer)
    checks: list[ClaimCheck] = []
    missing_texts: list[str] = []

    for i, claim in enumerate(raw_claims, start=1):
        # 显式拒答/缺依据提示句本身不再二次判为无依据
        if any(
            kw in claim
            for kw in ("未找到", "证据不足", "缺少依据", "暂无最新点评", "请先补充", "请先指定", "权限不足", "已撤回")
        ):
            checks.append(
                ClaimCheck(
                    claim_index=i,
                    claim_text=claim,
                    status="supported",
                    citation_indices=(),
                    reason="诚实边界声明或拒答提示",
                )
            )
            continue

        cited_idxs = [
            int(m.group(1))
            for m in _CIT_NUM_RE.finditer(claim)
            if int(m.group(1)) in cit_map
        ]
        # 提取该结论中的关键数字（排除行号、版本号如 v1.0、引用序号 [1]）
        claim_no_ref = re.sub(r"\[\d+\]|第\s*\d+(?:-\d+)?\s*[行页段]|v\d+(?:\.\d+)*", "", claim, flags=re.I)
        claim_nums = [_normalize_num(n) for n in _NUM_RE.findall(claim_no_ref)]

        if cited_idxs:
            ref_blob = "\n".join(cit_map[idx] for idx in cited_idxs).lower()
            ref_nums = {_normalize_num(n) for n in _NUM_RE.findall(ref_blob)}
            # 检查关键数值是否在引用片段中出现
            unmatched_nums = [
                n for n in claim_nums if n not in ref_nums and n.rstrip("%") not in ref_nums
            ]
            # 语义词重合校验
            toks = [t.lower() for t in _CN_TOKEN_RE.findall(claim_no_ref) if len(t) >= 2]
            tok_hits = sum(1 for t in toks if t in ref_blob)
            if unmatched_nums and len(unmatched_nums) >= max(1, len(claim_nums)):
                checks.append(
                    ClaimCheck(
                        claim_index=i,
                        claim_text=claim,
                        status="conflicting",
                        citation_indices=tuple(cited_idxs),
                        reason=f"结论中的数值 {', '.join(unmatched_nums[:3])} 未在引用出处 [{','.join(map(str, cited_idxs))}] 中找到一致记录",
                    )
                )
                missing_texts.append(claim)
            elif toks and tok_hits == 0:
                checks.append(
                    ClaimCheck(
                        claim_index=i,
                        claim_text=claim,
                        status="missing_evidence",
                        citation_indices=tuple(cited_idxs),
                        reason="引用片段与该结论核心实体/内容缺少直接重合",
                    )
                )
                missing_texts.append(claim)
            else:
                checks.append(
                    ClaimCheck(
                        claim_index=i,
                        claim_text=claim,
                        status="supported",
                        citation_indices=tuple(cited_idxs),
                        reason="已与授权原文片段核验一致",
                    )
                )
        else:
            # 无显式 [n] 时检查是否能与授权来源匹配；若包含断言性数字或无来源支撑则标为 missing_evidence
            if not cit_map:
                checks.append(
                    ClaimCheck(
                        claim_index=i,
                        claim_text=claim,
                        status="missing_evidence",
                        citation_indices=(),
                        reason="当前无任何授权原文片段支撑该结论",
                    )
                )
                missing_texts.append(claim)
                continue

            all_nums = {_normalize_num(n) for n in _NUM_RE.findall(all_source_blob)}
            toks = [t.lower() for t in _CN_TOKEN_RE.findall(claim_no_ref) if len(t) >= 2]
            tok_hits = sum(1 for t in toks if t in all_source_blob)
            nums_ok = all(
                (n in all_nums or n.rstrip("%") in all_nums) for n in claim_nums
            )
            if (toks and tok_hits / max(1, len(toks)) >= 0.4) and nums_ok:
                # 找到最匹配的引用编号
                best_idx = max(
                    cit_map.keys(),
                    key=lambda idx: sum(1 for t in toks if t in cit_map[idx].lower()),
                )
                checks.append(
                    ClaimCheck(
                        claim_index=i,
                        claim_text=claim,
                        status="supported",
                        citation_indices=(best_idx,),
                        reason=f"已对齐授权原文 [{best_idx}]",
                    )
                )
            else:
                checks.append(
                    ClaimCheck(
                        claim_index=i,
                        claim_text=claim,
                        status="missing_evidence",
                        citation_indices=(),
                        reason="未附出处且在授权原文片段中缺少直接依据",
                    )
                )
                missing_texts.append(claim)

    supported_cnt = sum(1 for c in checks if c.status == "supported")
    missing_cnt = sum(1 for c in checks if c.status == "missing_evidence")
    conflict_cnt = sum(1 for c in checks if c.status == "conflicting")

    verified_answer = answer
    if annotate_missing and (missing_cnt > 0 or conflict_cnt > 0):
        notes: list[str] = []
        for c in checks:
            if c.status == "missing_evidence":
                notes.append(f"- 【缺少依据】{c.claim_text[:80]}（{c.reason}）")
            elif c.status == "conflicting":
                notes.append(f"- 【出处待核对】{c.claim_text[:80]}（{c.reason}）")
        if notes:
            verified_answer = (
                answer.rstrip()
                + "\n\n> **引用逐项核验提示（以下结论缺少充分原文依据，请人工复核）**：\n"
                + "\n".join(notes)
            )

    return VerificationReport(
        verified_answer=verified_answer,
        claims=tuple(checks),
        supported_count=supported_cnt,
        missing_evidence_count=missing_cnt,
        conflicting_count=conflict_cnt,
    )
