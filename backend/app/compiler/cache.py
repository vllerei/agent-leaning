"""编译缓存：`config_hash -> Blueprint`，LRU 32 + 同 key 单飞锁（Q1 §7.10 / §12.4）。

缓存的是**可跨 run 复用的编译信息**（state schema、零件版本），不是 LangGraph 图本身：
`Runtime` 携带 run_id / EventBus / FrozenClock，把 per-run 依赖编进图会让第二个 run 串台。
"""

from __future__ import annotations

import threading
from collections import OrderedDict
from typing import Any

CACHE_SIZE = 32


class CompileCache:
    """按 `config_hash` 的 LRU 缓存与单飞锁表。"""

    def __init__(self, size: int = CACHE_SIZE) -> None:
        self._size = size
        self._items: OrderedDict[str, Any] = OrderedDict()
        self._lock = threading.Lock()
        self._building: dict[str, threading.Lock] = {}

    def get(self, config_hash: str) -> Any | None:
        """输出：缓存命中项（移到最近使用），未命中返回 None。"""
        with self._lock:
            hit = self._items.get(config_hash)
            if hit is not None:
                self._items.move_to_end(config_hash)
        return hit

    def put(self, config_hash: str, build: Any) -> None:
        """写入缓存并按 LRU 淘汰超量项。"""
        with self._lock:
            self._items[config_hash] = build
            self._items.move_to_end(config_hash)
            while len(self._items) > self._size:
                self._items.popitem(last=False)

    def acquire_build_lock(self, config_hash: str) -> threading.Lock:
        """取得并**锁住**该 hash 的单飞锁（调用方在 finally 里 release_build_lock）。"""
        with self._lock:
            lock = self._building.get(config_hash)
            if lock is None:
                lock = threading.Lock()
                self._building[config_hash] = lock
        lock.acquire()
        return lock

    def release_build_lock(self, config_hash: str, lock: threading.Lock) -> None:
        """释放锁并在无人持有时回收锁对象；异常：未持有时释放抛 ``RuntimeError``。"""
        lock.release()
        with self._lock:
            if not lock.locked():
                self._building.pop(config_hash, None)

    def clear(self) -> None:
        """清空缓存（仅测试使用）。"""
        with self._lock:
            self._items.clear()
            self._building.clear()

    def __len__(self) -> int:
        """输出：当前缓存条目数。"""
        with self._lock:
            return len(self._items)
