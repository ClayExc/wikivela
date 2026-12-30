"""WikiVela 演示样本幂等初始化脚本。

创建 3 个真实登录账号（管理员、财务专员、普通员工）、2 个隔离知识库空间，并通过真实文档
入库管线导入合成报销制度样本。所有操作仅作用于当前 WikiVela 数据目录。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.core.config import Settings
from backend.core.deps import AppContainer, build_container
from backend.core.exceptions import ConflictError
from backend.core.security import hash_password
from backend.storage.db import utc_now_iso


DEMO_ACCOUNTS = [
    {
        "user_id": "usr_admin",
        "username": "admin",
        "password": "Admin@WikiVela2026",
        "display_name": "周明（系统管理员）",
        "department": "知识治理与信息部",
        "system_role": "admin",
    },
    {
        "user_id": "usr_finance",
        "username": "finance",
        "password": "Finance@WikiVela2026",
        "display_name": "林敏（财务专员）",
        "department": "财务部",
        "system_role": "member",
    },
    {
        "user_id": "usr_employee",
        "username": "employee",
        "password": "Employee@WikiVela2026",
        "display_name": "陈浩（普通员工）",
        "department": "研发部",
        "system_role": "member",
    },
]


def seed_demo_data(
    container: AppContainer,
    *,
    samples_dir: Path | None = None,
    with_failed_v2: bool = False,
) -> dict:
    """幂等初始化演示账号、知识库与合成样本；可被 CLI 与自动化测试复用。"""

    samples_root = samples_dir or (ROOT_DIR / "samples")
    container.settings.ensure_directories()

    # 1) 创建真实账号（PBKDF2-SHA256 哈希）
    users = {}
    for acct in DEMO_ACCOUNTS:
        existing = container.auth_repo.get_by_username(acct["username"])
        if existing is None:
            existing = container.auth_repo.create_user(
                user_id=acct["user_id"],
                username=acct["username"],
                display_name=acct["display_name"],
                department=acct["department"],
                system_role=acct["system_role"],
                password_hash=hash_password(acct["password"]),
            )
        users[acct["username"]] = existing

    admin_user = users["admin"]
    finance_user = users["finance"]
    employee_user = users["employee"]

    # 2) 创建两个演示空间并配置初始授权
    public_kb = container.space_repo.get_kb("kb-public")
    if public_kb is None:
        public_kb = container.space_repo.create_kb(
            kb_id="kb-public",
            name="公共制度库",
            description="面向全体员工开放的公司通用差旅、报销与行政制度空间",
            visibility="public_org",
            created_by=admin_user.user_id,
        )
    container.space_repo.grant_membership(
        kb_id="kb-public",
        user_id=employee_user.user_id,
        role="reader",
        granted_by=admin_user.user_id,
    )
    container.space_repo.grant_membership(
        kb_id="kb-public",
        user_id=finance_user.user_id,
        role="reader",
        granted_by=admin_user.user_id,
    )

    finance_kb = container.space_repo.get_kb("kb-finance")
    if finance_kb is None:
        finance_kb = container.space_repo.create_kb(
            kb_id="kb-finance",
            name="财务专属库",
            description="仅限财务部与审计授权人员查阅的内部复核附件与抽检规则空间",
            visibility="restricted",
            created_by=admin_user.user_id,
        )
    container.space_repo.grant_membership(
        kb_id="kb-finance",
        user_id=finance_user.user_id,
        role="reader",
        granted_by=admin_user.user_id,
    )

    # 3) 通过真实文档服务上传合成样本
    uploads = [
        ("kb-public", samples_root / "public_reimbursement_v1.md"),
        (
            "kb-public",
            samples_root
            / (
                "public_reimbursement_v2_broken.md"
                if with_failed_v2
                else "public_reimbursement_v2.md"
            ),
        ),
        ("kb-finance", samples_root / "finance_audit_attachment.md"),
    ]
    imported_versions: list[dict] = []
    for kb_id, file_path in uploads:
        raw_bytes = file_path.read_bytes()
        try:
            ver = container.document_service.upload_document(
                actor=admin_user,
                kb_id=kb_id,
                filename=file_path.name,
                raw_bytes=raw_bytes,
            )
            imported_versions.append(ver)
        except ConflictError:
            # 已存在相同就绪版本，保持幂等
            pass

    # 4) 写入演示数据安全标记（供 reset_demo_data.py 校验边界）
    marker = {
        "project": "WikiVela",
        "demo_data": True,
        "seeded_at": utc_now_iso(),
        "with_failed_v2": with_failed_v2,
    }
    container.settings.demo_marker_path.write_text(
        json.dumps(marker, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return {
        "users": [a["username"] for a in DEMO_ACCOUNTS],
        "spaces": ["kb-public", "kb-finance"],
        "newly_imported_count": len(imported_versions),
        "data_dir": str(container.settings.data_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化 WikiVela 演示样本数据")
    parser.add_argument(
        "--with-failed-v2",
        action="store_true",
        help="导入解析失败的 v2.0 样本以直接演示 U1 场景",
    )
    args = parser.parse_args()
    container = build_container(Settings())
    summary = seed_demo_data(container, with_failed_v2=args.with_failed_v2)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
