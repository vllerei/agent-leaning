"""运行限额策略：步数与工具调用上限（Q1 §6.3 limits / Q6 §4.2）。

`loop.counter` 写成 `budget.<key>`，因此这里既负责解析计数键，也负责把编译器递增
（`merge({"<key>": n})`）需要的载荷形状统一起来——零件不自己数步数。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.contracts.errors import RunErrorCode
from app.contracts.graph_document import RunLimits

BUDGET_CHANNEL = "budget"


class StepLimitExceeded(RuntimeError):
    """整次运行步数超限；携带 `BUDGET_EXCEEDED`。"""

    code = RunErrorCode.BUDGET_EXCEEDED

    def __init__(self, limit: int) -> None:
        super().__init__(f"已超过 max_steps={limit}，运行终止")
        self.limit = limit


class LoopLimitExceeded(RuntimeError):
    """循环边到达 `max_iterations` 且该节点没有可收口的非循环出边（Q7 §3.2）。"""

    code = RunErrorCode.BUDGET_EXCEEDED

    def __init__(self, edge_id: str, source: str, limit: int, *, detail: str) -> None:
        super().__init__(f"循环边 {edge_id}（{source} 出发）已达 max_iterations={limit}：{detail}")
        self.edge_id = edge_id
        self.source = source
        self.limit = limit


def split_counter(counter: str) -> tuple[str, str]:
    """`budget.tool_calls` -> `("budget", "tool_calls")`；异常：格式不符抛 ``ValueError``。"""
    channel, _, key = counter.partition(".")
    if not channel or not key:
        raise ValueError(f"loop.counter 必须形如 budget.<key>，收到 {counter!r}")
    return channel, key


def budget_value(state: Mapping[str, Any], counter: str) -> int:
    """输出：当前计数值；键缺失视为 0（Q6 §4.2）。"""
    channel, key = split_counter(counter)
    bucket = state.get(channel)
    if not isinstance(bucket, Mapping):
        return 0
    value = bucket.get(key, 0)
    return int(value) if isinstance(value, (int, float)) else 0


def bump_counter(counter: str, value: int) -> dict[str, Any]:
    """输出：给 `merge` reducer 的递增载荷 `{"budget": {"<key>": n}}`。"""
    channel, key = split_counter(counter)
    return {channel: {key: int(value)}}


def enforce_max_steps(steps_taken: int, limits: RunLimits) -> None:
    """超步数即抛 ``StepLimitExceeded``；未超返回 None。"""
    if steps_taken > limits.max_steps:
        raise StepLimitExceeded(limits.max_steps)


def tool_calls_allowed(state: Mapping[str, Any], limits: RunLimits, counter: str | None) -> bool:
    """判断还能不能再调工具；`counter` 为空时只看 `budget.tool_calls`。"""
    used = budget_value(state, counter or f"{BUDGET_CHANNEL}.tool_calls")
    return used < limits.max_tool_calls
