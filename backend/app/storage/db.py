"""SQLite 连接（Q1 §9.11：WAL + busy_timeout）。"""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.core.config import Settings


def connect(db_path: Path) -> sqlite3.Connection:
    """打开 SQLite（WAL + busy_timeout）并创建父目录；异常：不可写时抛 OperationalError。"""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path), check_same_thread=False)
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA busy_timeout=5000")
    connection.row_factory = sqlite3.Row
    return connection


def ensure_data_dirs(settings: Settings) -> None:
    """创建 Q1 §3.3 的数据目录；异常：权限不足时抛 ``OSError``。"""
    for name in settings.subdirs:
        (settings.data_dir / name).mkdir(parents=True, exist_ok=True)
