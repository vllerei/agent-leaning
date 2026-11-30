"""事件出口协议（Q1 §6.2：节点不直接写 SSE）。

Q6 §4.4 定了身份分配口径：**seq / span_id / ts 由 EventBus 分配**，所以零件与包装器
只提交"事件草稿"（没有 seq/ts/span_id），不自己造序号。Runtime.events 就是这份协议。
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable

from app.contracts.events import EventType, RunEvent


@runtime_checkable
class EventSink(Protocol):
    """事件发射的唯一入口；返回已分配 seq/span/ts 的完整事件。"""

    def publish(
        self,
        event: EventType,
        *,
        node_id: str | None = None,
        part_id: str | None = None,
        part_version: int | None = None,
        attempt: int = 1,
        iteration: int = 1,
        revision_round: int = 1,
        parent_span_id: str | None = None,
        status: str | None = None,
        mock: bool = False,
        payload: dict[str, Any] | None = None,
    ) -> RunEvent:
        """输入：事件类型与信封字段；输出：已落 trace 并广播出去的 RunEvent。"""
        ...
