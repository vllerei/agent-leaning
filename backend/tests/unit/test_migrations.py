"""迁移执行器测试（Q1 D8、Q2 §3.4、Q5 §2 / Y3）。"""

from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from app.storage.db import connect
from app.storage.migrate import (
    BACKUP_KEEP,
    _statements,
    backup_database,
    backup_name,
    current_version,
    migrate,
    migration_files,
    prune_backups,
)

LEGACY_ROW = ("legacy-graph", 1, "旧图", "cfg", "blobhash", "2026-01-01T00:00:00+00:00")
BASE_MOMENT = datetime(2026, 11, 22, 10, 15, 0, tzinfo=UTC)
MIGRATION_COUNT = len(list(migration_files()))


def _columns(connection: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in connection.execute(f"PRAGMA table_info({table})")}


def _run_scripts(connection: sqlite3.Connection, count: int) -> None:
    """把库造到「已应用前 count 个迁移」的状态。"""
    for path in migration_files()[:count]:
        for statement in _statements(path.read_text(encoding="utf-8")):
            connection.execute(statement)
    connection.execute(f"PRAGMA user_version = {count}")
    connection.commit()


def _migrate(connection: sqlite3.Connection, db_path: Path, blobs_dir: Path) -> int:
    return migrate(
        connection,
        db_path=db_path,
        blobs_dir=blobs_dir,
        backups_dir=db_path.parent / "backups",
    )


def test_migration_files_are_numbered_and_complete() -> None:
    """Y3 前置：005 存在，编号连续，`migrate` 的目标版本由脚本数决定。"""
    names = [path.name for path in migration_files()]
    assert names[-1] == "009_schedule_cron.sql"
    assert len(names) == 9 == MIGRATION_COUNT


def test_fresh_database_reaches_latest_version(tmp_path: Path) -> None:
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    try:
        assert _migrate(connection, db_path, tmp_path / "blobs") == MIGRATION_COUNT
        assert current_version(connection) == MIGRATION_COUNT
        assert _columns(connection, "graphs") == {
            "graph_id",
            "revision",
            "label",
            "config_hash",
            "content_hash",
            "packs",
            "created_at",
            "updated_at",
        }
        assert {"pending_interrupt", "checkpoint_deleted", "trace_deleted"} <= _columns(
            connection, "runs"
        )
    finally:
        connection.close()


def test_upgrade_from_001_preserves_rows(tmp_path: Path) -> None:
    """单独测「从 001 状态一路升到 005」，否则 NOT NULL 缺陷不会暴露（D8 验收）。"""
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    try:
        _run_scripts(connection, 1)
        connection.execute("INSERT INTO graphs VALUES (?, ?, ?, ?, ?, ?)", LEGACY_ROW)
        blobs = tmp_path / "blobs"
        blobs.mkdir()
        (blobs / "blobhash.json").write_text(
            json.dumps({"packs": ["research"]}), encoding="utf-8"
        )
        connection.commit()

        assert _migrate(connection, db_path, blobs) == MIGRATION_COUNT
        row = connection.execute("SELECT * FROM graphs").fetchone()
        assert row["label"] == "旧图"
        assert row["updated_at"] == LEGACY_ROW[5]
        assert json.loads(row["packs"]) == ["research"]
        assert "content_hash" in _columns(connection, "graphs")
    finally:
        connection.close()


def test_migration_005_drops_graph_blob_refs(tmp_path: Path) -> None:
    """Y3：005 之后 `graphs` 用 content_hash，且 blob_refs 不再有 graph 行。"""
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    try:
        _run_scripts(connection, 4)
        with connection:
            connection.execute(
                "INSERT INTO graphs (graph_id, revision, label, config_hash, blob_hash,"
                " packs, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?)",
                ("legacy", 1, "旧图", "cfg", "deadbeef", "[]", "t", "t"),
            )
            connection.execute(
                "INSERT INTO blob_refs (hash, owner_kind, owner_id) VALUES (?,?,?)",
                ("deadbeef", "graph", "legacy@1"),
            )
            connection.execute(
                "INSERT INTO blob_refs (hash, owner_kind, owner_id) VALUES (?,?,?)",
                ("cafebabe", "pack", "research"),
            )

        assert _migrate(connection, db_path, tmp_path / "blobs") == MIGRATION_COUNT
        kinds = {
            row["owner_kind"]
            for row in connection.execute("SELECT owner_kind FROM blob_refs")
        }
        assert kinds == {"pack"}, "owner_kind 收窄为 {run, pack}（Q5 D60）"
        row = connection.execute(
            "SELECT content_hash FROM graphs WHERE graph_id='legacy'"
        ).fetchone()
        assert row["content_hash"] == "deadbeef"
    finally:
        connection.close()


def test_missing_blob_backfills_empty_list(tmp_path: Path) -> None:
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    try:
        _run_scripts(connection, 1)
        connection.execute("INSERT INTO graphs VALUES (?, ?, ?, ?, ?, ?)", LEGACY_ROW)
        connection.commit()

        migrate(
            connection,
            db_path=db_path,
            blobs_dir=tmp_path / "nowhere",
            backups_dir=tmp_path / "backups",
        )
        row = connection.execute("SELECT packs FROM graphs").fetchone()
        assert json.loads(row["packs"]) == []
    finally:
        connection.close()


def test_migrate_is_idempotent(tmp_path: Path) -> None:
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    try:
        assert _migrate(connection, db_path, tmp_path / "blobs") == MIGRATION_COUNT
        assert _migrate(connection, db_path, tmp_path / "blobs") == MIGRATION_COUNT
        names = [
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")
        ]
        assert names.count("idx_graphs_updated") == 1
    finally:
        connection.close()


def test_backup_name_format() -> None:
    assert backup_name(3, BASE_MOMENT) == "index-v3-20261122T101500Z.sqlite"


def test_four_backups_keep_only_three(tmp_path: Path) -> None:
    """V13（Q2 §3.4）：连续 4 次备份只留最近 3 份。"""
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    backups = tmp_path / "backups"
    try:
        connection.execute("CREATE TABLE probe (id INTEGER PRIMARY KEY)")
        connection.commit()

        created = [
            backup_database(
                db_path,
                backups,
                from_version=version,
                moment=BASE_MOMENT + timedelta(seconds=version),
            )
            for version in range(1, 5)
        ]
        assert created[3].exists()
        remaining = sorted(path.name for path in backups.glob("index-v*.sqlite"))
        assert len(remaining) == BACKUP_KEEP
        assert remaining[-1].startswith("index-v4-")
        assert not any(name.endswith(".sqlite.bak") for name in remaining)
    finally:
        connection.close()


def test_prune_backups_keeps_newest_by_mtime(tmp_path: Path) -> None:
    backups = tmp_path / "backups"
    backups.mkdir()
    for index in range(1, 6):
        (backups / f"index-v1-20261122T10000{index}Z.sqlite").write_text("x", encoding="utf-8")
    assert prune_backups(backups) == 2
    assert len(list(backups.glob("index-v*.sqlite"))) == BACKUP_KEEP
    assert (backups / "index-v1-20261122T100005Z.sqlite").exists()


def test_backup_failure_blocks_migration(tmp_path: Path) -> None:
    """备份目录不可写时迁移拒绝执行（Q2 §3.4）。"""
    db_path = tmp_path / "index.sqlite"
    connection = connect(db_path)
    blocked = tmp_path / "blocked"
    blocked.write_text("not a directory", encoding="utf-8")
    try:
        with pytest.raises(OSError):
            migrate(
                connection,
                db_path=db_path,
                blobs_dir=tmp_path / "blobs",
                backups_dir=blocked / "backups",
            )
        assert current_version(connection) == 0
        assert connection.execute("SELECT name FROM sqlite_master").fetchall() == []
    finally:
        connection.close()
