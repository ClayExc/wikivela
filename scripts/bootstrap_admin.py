"""WikiVela（维拉）空库首次初始化管理员命令行工具。

适用场景：希望在无演示样本的干净环境中直接创建首位管理员并开始自建知识库。
也可直接访问前端页面，在空库时通过界面完成初始化。
"""

from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.core.config import Settings
from backend.core.deps import build_container


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化 WikiVela（维拉）首个系统管理员")
    parser.add_argument("--username", required=True, help="管理员登录账号（2-64位）")
    parser.add_argument("--display-name", default="系统管理员", help="显示名称")
    parser.add_argument("--department", default="知识管理", help="所属部门")
    parser.add_argument(
        "--password",
        default=None,
        help="登录密码（至少 8 位；不传时安全交互输入）",
    )
    args = parser.parse_args()

    password = args.password or getpass.getpass("请输入管理员密码（至少 8 位）: ")
    container = build_container(Settings())
    _, _, user = container.auth_service.bootstrap_admin(
        username=args.username,
        password=password,
        display_name=args.display_name,
        department=args.department,
    )
    print(
        json.dumps(
            {
                "initialized": True,
                "user_id": user.user_id,
                "username": user.username,
                "display_name": user.display_name,
                "data_dir": str(container.settings.data_path),
            },
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
