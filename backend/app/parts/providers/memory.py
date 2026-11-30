"""记忆 provider：协议 + S5 的纯内存实现（Q1 §6.4 / Q6 D79）。

长期记忆属 MVP 外；`InMemoryMemoryProvider` 只在进程内有效，按 run_id 分桶，不落盘。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.parts.runtime import Runtime


class MemoryProvider(Protocol):
    """记忆读写协议；实现可以是内存、文件或数据库。"""

    async def read(self, key: str, ctx: Runtime) -> Any:
        """输入：key 与 Runtime；输出：已存值，未命中返回 None。"""
        ...

    async def write(self, key: str, value: Any, ctx: Runtime) -> None:
        """输入：key、value 与 Runtime；输出：None。"""
        ...


class InMemoryMemoryProvider:
    """进程内字典记忆（S5 唯一实现）。"""

    def __init__(self) -> None:
        self._store: dict[str, dict[str, Any]] = {}

    def _bucket(self, ctx: Runtime) -> dict[str, Any]:
        return self._store.setdefault(ctx.run_id, {})

    async def read(self, key: str, ctx: Runtime) -> Any:
        """输出：该 run 下的值；未命中返回 None。"""
        return self._bucket(ctx).get(key)

    async def write(self, key: str, value: Any, ctx: Runtime) -> None:
        """写入当前 run 的命名空间。"""
        self._bucket(ctx)[key] = value

    def snapshot(self, run_id: str) -> dict[str, Any]:
        """输出：某次运行记忆的副本（测试与调试用）。"""
        return dict(self._store.get(run_id, {}))


class SqliteMemoryProvider:
    """长期记忆：SQLite 单表，跨 run 持久；值按 JSON 存。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS memory_entries ("
                "key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL, expires_at TEXT)"
            )
            try:
                connection.execute("ALTER TABLE memory_entries ADD COLUMN expires_at TEXT")
            except sqlite3.OperationalError:
                pass

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, check_same_thread=False)
        connection.row_factory = sqlite3.Row
        return connection

    async def read(self, key: str, ctx: Runtime) -> Any:
        from app.core.clock import SystemClock

        now = SystemClock().now().isoformat()
        with self._lock, self._connect() as connection:
            row = connection.execute(
                "SELECT value, expires_at FROM memory_entries WHERE key = ?", (key,)
            ).fetchone()
            if row is not None and row["expires_at"] and str(row["expires_at"]) <= now:
                connection.execute("DELETE FROM memory_entries WHERE key = ?", (key,))
                return None
        return None if row is None else json.loads(row["value"])

    async def write(self, key: str, value: Any, ctx: Runtime) -> None:
        await self.write_ttl(key, value, ctx, ttl_days=0)

    async def write_ttl(self, key: str, value: Any, ctx: Runtime, ttl_days: int = 0) -> None:
        from datetime import timedelta

        from app.core.clock import SystemClock

        payload = json.dumps(value, ensure_ascii=False, default=str)
        now = SystemClock().now()
        expires = (now + timedelta(days=ttl_days)).isoformat() if ttl_days > 0 else None
        with self._lock, self._connect() as connection:
            connection.execute(
                "INSERT INTO memory_entries(key, value, updated_at, expires_at) VALUES(?, ?, ?, ?)"
                " ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, expires_at=excluded.expires_at",
                (key, payload, now.isoformat(), expires),
            )

    async def delete(self, key: str) -> int:
        """删除一条记忆；输出受影响行数。"""
        with self._lock, self._connect() as connection:
            cursor = connection.execute("DELETE FROM memory_entries WHERE key = ?", (key,))
        return int(cursor.rowcount)

    async def search(self, query: str, ctx: Runtime, limit: int = 5) -> list[dict[str, Any]]:
        """LIKE 检索 key/value；空 query 返回最近写入。"""
        from app.core.clock import SystemClock

        now = SystemClock().now().isoformat()
        pattern = f"%{query}%"
        with self._lock, self._connect() as connection:
            rows = connection.execute(
                "SELECT key, value, updated_at FROM memory_entries"
                " WHERE (expires_at IS NULL OR expires_at > ?)"
                " AND (? = '' OR key LIKE ? OR value LIKE ?)"
                " ORDER BY updated_at DESC LIMIT ?",
                (now, query, pattern, pattern, max(1, min(50, limit))),
            ).fetchall()
        return [
            {
                "key": row["key"],
                "value": json.loads(row["value"]),
                "updated_at": row["updated_at"],
            }
            for row in rows
        ]


__all__ = ["MemoryProvider", "InMemoryMemoryProvider", "SqliteMemoryProvider"]
