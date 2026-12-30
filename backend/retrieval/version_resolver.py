"""业务生效区间与索引就绪状态分离解析器。

核心契约：
1. 业务生效时间（effective_from / effective_to）与索引状态（ready / failed / parsing）严格分离。
2. 新版在目标申请日已到生效期但解析失败（或未就绪）时，绝不把失败版本当成可用版本，
   也绝不退回已过期或被替代的旧版冒充现行依据。
3. 未指定申请日时保留全部已就绪版本，并标注存在多版本分歧的制度文号供问答层追问日期。
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class VersionResolution:
    apply_date: str | None
    active_versions: list[dict] = field(default_factory=list)
    unavailable_versions: list[dict] = field(default_factory=list)
    expired_versions: list[dict] = field(default_factory=list)
    multi_version_policies: dict[tuple[str, str], list[dict]] = field(
        default_factory=dict
    )

    @property
    def active_version_ids(self) -> list[str]:
        return [v["version_id"] for v in self.active_versions]


def _covers_date(version: dict, target_date: str) -> bool:
    eff_from = version.get("effective_from")
    eff_to = version.get("effective_to")
    if eff_from and target_date < eff_from:
        return False
    if eff_to and target_date > eff_to:
        return False
    return True


def resolve_versions_for_date(
    versions: list[dict],
    apply_date: str | None,
) -> VersionResolution:
    """在已授权知识库的版本集合内，按申请日与索引就绪状态解析可用版本。"""

    grouped: dict[tuple[str, str], list[dict]] = {}
    for ver in versions:
        key = (ver["kb_id"], ver["policy_code"])
        grouped.setdefault(key, []).append(ver)

    active: list[dict] = []
    unavailable: list[dict] = []
    expired: list[dict] = []
    multi_version: dict[tuple[str, str], list[dict]] = {}

    for key, group in grouped.items():
        ready_versions = [v for v in group if v["index_status"] == "ready"]
        non_ready_versions = [
            v
            for v in group
            if v["index_status"] in {"queued", "parsing", "indexing", "failed"}
        ]

        if apply_date is None:
            active.extend(ready_versions)
            if len(ready_versions) >= 2:
                multi_version[key] = sorted(
                    ready_versions,
                    key=lambda v: (v.get("effective_from") or "", v["created_at"]),
                )
            elif len(ready_versions) == 1 and non_ready_versions:
                # 存在尚未就绪的待生效/失败新版本时，也纳入观察列表
                unavailable.extend(non_ready_versions)
            elif not ready_versions and non_ready_versions:
                unavailable.extend(non_ready_versions)
            continue

        # 指定了申请日：严格按生效区间 + 索引就绪态解析
        matching_ready = [v for v in ready_versions if _covers_date(v, apply_date)]
        non_matching_ready = [
            v for v in ready_versions if not _covers_date(v, apply_date)
        ]
        expired.extend(
            v
            for v in non_matching_ready
            if v.get("effective_to") and apply_date > v["effective_to"]
        )

        # 检查是否存在覆盖该申请日（或因日期解析失败导致缺少生效日且当前无就绪版本覆盖）的非就绪版本
        blocking_non_ready: list[dict] = []
        for nv in non_ready_versions:
            nv_from = nv.get("effective_from")
            nv_to = nv.get("effective_to")
            if nv_from:
                if _covers_date(nv, apply_date):
                    # 若已有更高/相等生效日的就绪版，则仅当非就绪版生效日更新或并列时阻断
                    latest_ready_from = max(
                        (v.get("effective_from") or "" for v in matching_ready),
                        default="",
                    )
                    if not matching_ready or nv_from >= latest_ready_from:
                        blocking_non_ready.append(nv)
            elif not matching_ready:
                # 元数据日期本身解析失败，且该申请日没有任何已就绪版本覆盖
                blocking_non_ready.append(nv)

        if blocking_non_ready:
            # 严禁将已过期或将被该失败新版替代的旧版冒充现行依据
            unavailable.extend(blocking_non_ready)
            continue

        if not matching_ready:
            continue

        # 若同一制度有多个生效区间重叠的就绪版本，选取 effective_from 最新的版本
        # 若存在两个同生效日的并列就绪版本，全部保留交由上层冲突检测
        latest_eff = max(v.get("effective_from") or "" for v in matching_ready)
        winners = [
            v
            for v in matching_ready
            if (v.get("effective_from") or "") == latest_eff
        ]
        active.extend(winners)

    return VersionResolution(
        apply_date=apply_date,
        active_versions=active,
        unavailable_versions=unavailable,
        expired_versions=expired,
        multi_version_policies=multi_version,
    )
