"""离线重建所有当前可用片段。默认只检查，显式 --apply 后才写入。"""
import argparse
from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile

import numpy as np

from backend.core.config import Settings
from backend.ingestion.embeddings import build_embedder, encoder_id
from backend.storage.db import Database


def rebuild(db: Database, embedder, backup: Path):
    """独立暂存全部新向量，校验后单事务替换。保留旧数据库快照。"""
    with tempfile.TemporaryDirectory() as tmp, db.connect() as conn:
        before = conn.execute("PRAGMA data_version").fetchone()[0]
        with backup.open("xb"):
            pass
        with closing(sqlite3.connect(backup)) as snapshot:
            conn.backup(snapshot)
            if snapshot.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("备份校验失败")
        conn.execute("ATTACH DATABASE ? AS staged", (str(Path(tmp)/"vectors.db"),))
        try:
            conn.execute("CREATE TABLE staged.vectors(id TEXT PRIMARY KEY, data BLOB NOT NULL)")
            rows = conn.execute("""
                SELECT c.chunk_id, d.policy_code, d.title, c.section_path, c.clause_code, c.content
                FROM chunks c JOIN document_versions v ON c.version_id=v.version_id
                JOIN documents d ON c.doc_id=d.doc_id
                WHERE v.index_status='ready' AND v.is_active=1
            """)
            total = 0
            dimension = None
            while batch := rows.fetchmany(32):
                texts = [f"{r[1]} {r[2]} {r[3]} {r[4]}\n{r[5]}" for r in batch]
                vectors = embedder.embed_texts(texts)
                for row, vector in zip(batch, vectors, strict=True):
                    vector = np.asarray(vector, dtype=np.float32)
                    dimension = dimension or vector.size
                    if vector.ndim != 1 or vector.size != dimension or not dimension or not np.isfinite(vector).all():
                        raise ValueError("向量无效或维度不一致")
                    conn.execute("INSERT INTO staged.vectors VALUES(?,?)",(row[0],vector.tobytes()))
                    total += 1
            conn.commit()
            conn.execute("BEGIN IMMEDIATE")
            if conn.execute("PRAGMA main.data_version").fetchone()[0] != before:
                raise RuntimeError("原库发生并发更新，已取消重建")
            changed = conn.execute("""
                UPDATE chunks SET vector_blob=(SELECT data FROM staged.vectors WHERE id=chunk_id),
                    embedding_backend=? WHERE chunk_id IN (SELECT id FROM staged.vectors)
            """, (encoder_id(embedder),)).rowcount
            if changed != total:
                raise RuntimeError("写入数量不一致")
            conn.commit()
            return total
        finally:
            conn.rollback()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="停止服务后重建")
    parser.add_argument("--backup", type=Path, help="不存在的本地备份文件")
    parser.add_argument("--allow-remote", action="store_true", help="允许向部署的远程向量服务发送资料")
    args = parser.parse_args()
    cfg = Settings()
    if not cfg.db_path.is_file():
        parser.error("请检查数据目录，未找到数据库")
    db = Database(cfg.db_path)
    embedder = build_embedder(cfg)
    with db.connect() as conn:
        count = conn.execute("""SELECT count(*) FROM chunks c JOIN document_versions v
            ON c.version_id=v.version_id WHERE v.index_status='ready' AND v.is_active=1""").fetchone()[0]
    print(f"当前可用片段 {count}，目标编码器 {encoder_id(embedder)}")
    if args.apply:
        if not args.backup or args.backup.exists():
            parser.error("请指定新的 --backup 文件路径")
        if cfg.embedding_backend == "openai_compatible" and not args.allow_remote:
            parser.error("远程编码需显式 --allow-remote")
        print("已更新", rebuild(db, embedder, args.backup), "个片段")
