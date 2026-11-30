"""可注入时钟（Q1 D25：`now()` 无副作用，`tick()` 显式推进）。"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Protocol


class Clock(Protocol):
    """时间来源协议；所有时间必须是 UTC，且 `now()` 无副作用（Q2 D25）。"""

    def now(self) -> datetime:
        """输出：当前 UTC 时间，不改变内部状态。"""
        ...

    def tick(self, ms: int | None = None) -> datetime:
        """输出：推进一次后的时间；EventBus 在分配 seq 时调用一次（D25）。"""
        ...


class SystemClock:
    """真实模式时钟，也用于 `created_at` / `updated_at`。"""

    def now(self) -> datetime:
        """输出：``datetime.now(UTC)``。"""
        return datetime.now(UTC)

    def tick(self, ms: int | None = None) -> datetime:
        """输出：墙上时间不受步长控制，忽略 `ms` 直接返回当前值。"""
        del ms
        return self.now()


class FrozenClock:
    """Mock 事件时钟：`ts = start + seq * step`，只由事件序号决定。"""

    def __init__(self, start: datetime, step: timedelta = timedelta(milliseconds=1)) -> None:
        if start.tzinfo is None:
            raise ValueError("FrozenClock.start 必须带时区（UTC）")
        self._start = start
        self._step = step
        self._current = start

    @property
    def start(self) -> datetime:
        """固定起点。"""
        return self._start

    def now(self) -> datetime:
        """输出：当前值；无副作用（Q1 D25）。"""
        return self._current

    def tick(self, ms: int | None = None) -> datetime:
        """推进一个步长后返回新值；输入：毫秒（默认构造步长）；输出：推进后的时间。"""
        delta = self._step if ms is None else timedelta(milliseconds=ms)
        self._current = self._current + delta
        return self._current

    def reset(self) -> None:
        """回到固定起点，供同一 scenario 重跑。"""
        self._current = self._start


def utc_now() -> datetime:
    """输出：UTC 当前时间，供不依赖注入时钟的场景（如启动日志）使用。"""
    return datetime.now(UTC)
