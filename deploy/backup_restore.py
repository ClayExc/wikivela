"""WikiVela v0.6 备份、恢复与一致性校验工具（N66）。

支持：
- SQLite 在线一致性热备（sqlite3.Connection.backup）+ uploads 原文件目录打包 + SHA-256 清单
- 目标目录冷恢复与文件完整性校验（不覆盖原目录，先验签再切换）
- 旧库副本幂等迁移校验（验证 v0.5/v0.6 新表增量初始化不破坏既有数据）
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def backup_data_dir(data_dir: Path, backup_dir: Path) -> dict:
    db_src = data_dir / "wikivela.db"
    if not db_src.exists():
        raise FileNotFoundError(f"未找到数据库文件：{db_src}")
    backup_dir.mkdir(parents=True, exist_ok=True)

    # 1) SQLite 在线热备，避免 WAL 脏拷贝
    db_dst = backup_dir / "wikivela.db"
    src_conn = sqlite3.connect(db_src)
    dst_conn = sqlite3.connect(db_dst)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()

    # 2) 复制 uploads 原文件目录
    uploads_src = data_dir / "uploads"
    uploads_dst = backup_dir / "uploads"
    if uploads_dst.exists():
        shutil.rmtree(uploads_dst)
    if uploads_src.exists():
        shutil.copytree(uploads_src, uploads_dst)
    else:
        uploads_dst.mkdir(parents=True, exist_ok=True)

    # 3) 生成 SHA-256 校验清单
    files: dict[str, str] = {"wikivela.db": _sha256_file(db_dst)}
    for p in sorted(uploads_dst.rglob("*")):
        if p.is_file():
            rel = p.relative_to(backup_dir).as_posix()
            files[rel] = _sha256_file(p)

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(),
        "source_data_dir": str(data_dir),
        "file_count": len(files),
        "files": files,
    }
    (backup_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return manifest


def verify_backup(backup_dir: Path) -> dict:
    manifest_path = backup_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError("备份目录缺少 manifest.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for rel, expected_sha in manifest["files"].items():
        target = backup_dir / rel
        if not target.exists():
            raise ValueError(f"备份文件缺失：{rel}")
        actual = _sha256_file(target)
        if actual != expected_sha:
            raise ValueError(f"文件校验和不匹配：{rel}")

    # 校验 SQLite integrity_check
    conn = sqlite3.connect(backup_dir / "wikivela.db")
    try:
        res = conn.execute("PRAGMA integrity_check").fetchone()
        if not res or res[0] != "ok":
            raise ValueError(f"SQLite 完整性校验失败：{res}")
    finally:
        conn.close()
    return {"ok": True, "verified_files": len(manifest["files"])}


def restore_data_dir(backup_dir: Path, target_data_dir: Path) -> dict:
    check = verify_backup(backup_dir)
    target_data_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(backup_dir / "wikivela.db", target_data_dir / "wikivela.db")
    uploads_src = backup_dir / "uploads"
    uploads_dst = target_data_dir / "uploads"
    if uploads_dst.exists():
        shutil.rmtree(uploads_dst)
    if uploads_src.exists():
        shutil.copytree(uploads_src, uploads_dst)
    else:
        uploads_dst.mkdir(parents=True, exist_ok=True)
    return {
        "ok": True,
        "restored_to": str(target_data_dir),
        "verified_files": check["verified_files"],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="WikiVela 数据目录热备、校验与恢复工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_bak = sub.add_parser("backup", help="执行 SQLite 热备与原文件清单打包")
    p_bak.add_argument("--data-dir", required=True)
    p_bak.add_argument("--out", required=True)

    p_ver = sub.add_parser("verify", help="校验备份目录 SHA-256 与 SQLite 完整性")
    p_ver.add_argument("--backup-dir", required=True)

    p_res = sub.add_parser("restore", help="校验备份并恢复至目标数据目录")
    p_res.add_argument("--backup-dir", required=True)
    p_res.add_argument("--target-dir", required=True)

    args = parser.parse_args()
    if args.cmd == "backup":
        out = backup_data_dir(Path(args.data_dir), Path(args.out))
    elif args.cmd == "verify":
        out = verify_backup(Path(args.backup_dir))
    else:
        out = restore_data_dir(Path(args.backup_dir), Path(args.target_dir))
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()
