"""SQLite checkpoint 存储（Q11 §2.1，S12）。

interrupt 能跨请求/跨进程恢复的前提是**持久化 checkpointer**：内存 saver 一重启就没了。
一个进程共用一个连接，`thread_id = run_id` 天然隔离每条运行。

两套 saver 各有各的用途：图跑在 `ainvoke` 上，必须用 `AsyncSqliteSaver`（`SqliteSaver`
明确不支持异步）；回收和 resume 前置检查是同步代码（跑在 threadpool 线程里），用
`SqliteSaver` 的 `get_tuple` / `delete_thread`。两者打开的是同一个 WAL 库，读得到彼此提交。

回收阶段①要删的"checkpoint"就是这里某个 thread 的存档（Q10 §3.1 / D121）：
删完仍保留 runs 行，只置 `checkpoint_deleted`，回放照旧能看。
"""

from __future__ import annotations

import asyncio
import sqlite3
import threading
from pathlib import Path

import aiosqlite
from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver

CHECKPOINT_FILE = "checkpoints.sqlite"

_lock = threading.Lock()
_savers: dict[Path, SqliteSaver] = {}
_async_savers: dict[tuple[Path, int], AsyncSqliteSaver] = {}


def checkpoint_path(data_dir: Path) -> Path:
    return Path(data_dir) / CHECKPOINT_FILE


def saver_for(data_dir: Path) -> SqliteSaver:
    """输出：该数据目录对应的同步 saver（懒创建、进程内复用）。"""
    path = checkpoint_path(data_dir)
    with _lock:
        saver = _savers.get(path)
        if saver is None:
            path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(str(path), check_same_thread=False)
            connection.execute("PRAGMA journal_mode=WAL")
            saver = SqliteSaver(connection)
            _savers[path] = saver
        return saver


async def async_saver_for(data_dir: Path) -> AsyncSqliteSaver:
    """输出：跑图用的异步 saver（按「数据目录 + 事件循环」复用连接）。

    键里带 loop id：L5 冒烟在自己的临时目录里跑图，将来即使换循环也不会拿到死连接。

    D136 的根因就在这儿：`aiosqlite.Connection` 是**非守护**线程，只要有一个连接没
    `close()`，解释器退出时 `threading._shutdown` 就永远 join 它——测试全过了、进程却不退出，
    看起来像"check.sh 挂住"。所以连接一建就标成守护（收尾仍由 close_* 正常做，不靠它兜底）。
    """
    path = checkpoint_path(data_dir)
    key = (path, id(asyncio.get_running_loop()))
    saver = _async_savers.get(key)
    if saver is None:
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = aiosqlite.connect(str(path))
        pending.daemon = True  # 必须在 start（await）之前设，Thread 启动后改不了
        connection = await pending
        await connection.execute("PRAGMA journal_mode=WAL")
        saver = AsyncSqliteSaver(connection)
        await saver.setup()
        _async_savers[key] = saver
    return saver


async def close_async_saver(data_dir: Path) -> None:
    """释放当前循环里该目录的异步连接（冒烟用完就还，不把线程留在进程里）。"""
    key = (checkpoint_path(data_dir), id(asyncio.get_running_loop()))
    saver = _async_savers.pop(key, None)
    if saver is not None:
        await saver.conn.close()


async def close_all_async_savers() -> int:
    """释放本循环内缓存的全部连接；输出：关掉的个数（测试与会话收尾用，不留野线程）。"""
    key_loop = id(asyncio.get_running_loop())
    keys = [key for key in _async_savers if key[1] == key_loop]
    for key in keys:
        saver = _async_savers.pop(key)
        await saver.conn.close()
    return len(keys)


def drop_thread(data_dir: Path, thread_id: str) -> int:
    """删掉某条运行的 checkpoint；输出：是否真有存档被删。
    从没跑过的 thread 返回 0，回收方据此区分"没存档"与"已回收"。
    """
    path = checkpoint_path(data_dir)
    if not path.exists():
        return 0
    saver = saver_for(data_dir)
    existing = saver.get_tuple({"configurable": {"thread_id": thread_id}})
    if existing is None:  # 从没跑过 ≠ 已回收，别把两者混成一个计数
        return 0
    saver.delete_thread(thread_id)
    return 1


def has_thread(data_dir: Path, thread_id: str) -> bool:
    """判断某个 run 是否还有可恢复的 checkpoint（resume 前置检查）。"""
    if not checkpoint_path(data_dir).exists():
        return False
    return saver_for(data_dir).get_tuple({"configurable": {"thread_id": thread_id}}) is not None


__all__ = [
    "CHECKPOINT_FILE",
    "async_saver_for",
    "checkpoint_path",
    "close_all_async_savers",
    "close_async_saver",
    "drop_thread",
    "has_thread",
    "saver_for",
]
