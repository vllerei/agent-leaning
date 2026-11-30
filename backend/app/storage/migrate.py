"""编号迁移执行器（Q1 D8：stdlib sqlite3 + `PRAGMA user_version`）。

每个迁移在单个事务内执行；迁移前必须备份成功（Q2 §3.4：备份落 `data/backups/`，
文件名 `index-v{from_version}-{utc_timestamp}.sqlite`，按 mtime 只保留最近 3 份）。
004 的 `graphs.packs` 回填需要读 blob 文件，读不到则保持 `'[]'` 并记 warning。
"""

from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

logger = logging.getLogger("app.storage.migrate")

MIGRATIONS_DIR = Path(__file__).with_name("migrations")
BACKUP_KEEP = 3
BACKUP_GLOB = "index-v*.sqlite"


def _statements(sql: str) -> list[str]:
    """切分 SQL 脚本为语句列表，丢弃 `--` 注释行。"""
    body = "\n".join(line for line in sql.splitlines() if not line.strip().startswith("--"))
    return [chunk.strip() for chunk in body.split(";") if chunk.strip()]


def current_version(connection: sqlite3.Connection) -> int:
    """输出：`PRAGMA user_version` 当前值。"""
    row = connection.execute("PRAGMA user_version").fetchone()
    return int(row[0]) if row else 0


def migration_files() -> list[Path]:
    """输出：按版本号排序的迁移脚本。"""
    return sorted(MIGRATIONS_DIR.glob("*.sql"))


def backup_name(from_version: int, moment: datetime) -> str:
    """输出：备份文件名 `index-v{from}-{YYYYmmddTHHMMSSZ}.sqlite`。"""
    return f"index-v{from_version}-{moment.strftime('%Y%m%dT%H%M%SZ')}.sqlite"


def prune_backups(backups_dir: Path, keep: int = BACKUP_KEEP) -> int:
    """按 mtime 保留最近 `keep` 份备份；输出：删除份数；异常：删除失败抛 ``OSError``。"""
    files = sorted(
        backups_dir.glob(BACKUP_GLOB),
        key=lambda path: (path.stat().st_mtime, path.name),
    )
    stale = files[: len(files) - keep] if len(files) > keep else []
    for path in stale:
        path.unlink()
    return len(stale)


def backup_database(
    db_path: Path,
    backups_dir: Path,
    *,
    from_version: int,
    moment: datetime | None = None,
) -> Path:
    """复制当前库到备份目录并回收旧备份。

    输入：库路径、备份目录、迁移起始版本、可选时间戳（测试注入）；
    输出：备份文件路径；异常：目录不可写时抛 ``OSError``（此时迁移不执行）。
    """
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = moment.astimezone(UTC) if moment else datetime.now(UTC)
    target = backups_dir / backup_name(from_version, stamp)
    shutil.copy2(db_path, target)
    prune_backups(backups_dir)
    return target


def migrate(
    connection: sqlite3.Connection,
    *,
    db_path: Path,
    blobs_dir: Path,
    backups_dir: Path,
) -> int:
    """按序执行未应用的迁移；输出：最终 `user_version`；异常：SQL 失败时回滚并抛出。"""
    version = current_version(connection)
    files = migration_files()
    if version >= len(files):
        return version
    if db_path.exists():
        backup_database(db_path, backups_dir, from_version=version)

    previous_isolation = connection.isolation_level
    connection.isolation_level = None
    try:
        for target, path in enumerate(files, start=1):
            if target <= version:
                continue
            connection.execute("BEGIN")
            try:
                for statement in _statements(path.read_text(encoding="utf-8")):
                    connection.execute(statement)
                if path.name.startswith("004"):
                    _backfill_graph_packs(connection, blobs_dir)
                connection.execute(f"PRAGMA user_version = {target}")
            except Exception:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
    finally:
        connection.isolation_level = previous_isolation
    return current_version(connection)


def _backfill_graph_packs(connection: sqlite3.Connection, blobs_dir: Path) -> None:
    """从 blob 文件回填 `graphs.packs`；异常：无（单行失败只记 warning）。"""
    rows = connection.execute(
        "SELECT graph_id, revision, blob_hash FROM graphs WHERE packs = '[]'"
    ).fetchall()
    for row in rows:
        path = blobs_dir / f"{row['blob_hash']}.json"
        if not path.exists():
            logger.warning(
                "blob 缺失，packs 保持空数组",
                extra={
                    "event": "migration_backfill",
                    "code": "BLOB_MISSING",
                    "graph_id": row["graph_id"],
                },
            )
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            logger.warning(
                "blob 读取失败，packs 保持空数组",
                extra={
                    "event": "migration_backfill",
                    "code": "BLOB_UNREADABLE",
                    "graph_id": row["graph_id"],
                },
            )
            continue
        packs = data.get("packs") if isinstance(data, dict) else None
        if isinstance(packs, list):
            connection.execute(
                "UPDATE graphs SET packs = ? WHERE graph_id = ? AND revision = ?",
                (json.dumps(packs, ensure_ascii=False), row["graph_id"], row["revision"]),
            )
