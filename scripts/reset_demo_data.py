"""安全重置 WikiVela 新建演示数据脚本。

硬性安全护栏：
1. 仅允许操作位于当前 WikiVela 仓库根目录内的 ``data`` 目录；
2. 目标目录若非空，必须存在合法的 ``demo_marker.json``（``project == "WikiVela"`` 且 ``demo_data == true``）；
3. 严禁触碰原项目 ``personal-kb-qa-system`` 或任意外部目录。
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from backend.core.config import Settings
from backend.core.deps import build_container
from scripts.seed_demo import seed_demo_data


def verify_safe_demo_dir(data_dir: Path, *, repo_root: Path = ROOT_DIR) -> None:
    """确认目标目录严格处于 WikiVela 仓库内且标记为演示数据。"""

    resolved_data = data_dir.resolve()
    resolved_root = repo_root.resolve()
    try:
        resolved_data.relative_to(resolved_root)
    except ValueError as exc:
        raise RuntimeError(
            f"安全拦截：拒绝重置 WikiVela 仓库外的目录: {resolved_data}"
        ) from exc

    if resolved_data == resolved_root:
        raise RuntimeError("安全拦截：拒绝重置仓库根目录本身")

    if not resolved_data.exists():
        return

    entries = list(resolved_data.iterdir())
    if not entries:
        return

    marker_path = resolved_data / "demo_marker.json"
    if not marker_path.exists():
        raise RuntimeError(
            f"安全拦截：目录 {resolved_data} 缺少 demo_marker.json，拒绝重置非演示数据"
        )
    try:
        marker = json.loads(marker_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise RuntimeError("安全拦截：demo_marker.json 解析失败，拒绝重置") from exc
    if marker.get("project") != "WikiVela" or marker.get("demo_data") is not True:
        raise RuntimeError("安全拦截：demo_marker.json 校验未通过，拒绝重置")


def reset_demo_data(
    settings: Settings | None = None,
    *,
    repo_root: Path = ROOT_DIR,
    with_failed_v2: bool = False,
) -> dict:
    cfg = settings or Settings()
    data_dir = cfg.data_path
    verify_safe_demo_dir(data_dir, repo_root=repo_root)

    if data_dir.exists():
        for name in ("wikivela.db", "wikivela.db-wal", "wikivela.db-shm"):
            target = data_dir / name
            if target.exists():
                target.unlink()
        uploads = data_dir / "uploads"
        if uploads.exists():
            shutil.rmtree(uploads)

    container = build_container(cfg)
    return seed_demo_data(container, with_failed_v2=with_failed_v2)


def main() -> None:
    parser = argparse.ArgumentParser(description="安全重置 WikiVela 演示数据")
    parser.add_argument(
        "--with-failed-v2",
        action="store_true",
        help="重置后以失败版 v2.0 初始化，便于演示 U1 故障与重试流程",
    )
    args = parser.parse_args()
    summary = reset_demo_data(with_failed_v2=args.with_failed_v2)
    print(json.dumps({"reset": True, **summary}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
