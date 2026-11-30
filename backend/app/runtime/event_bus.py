"""EventBus：seq / span_id / ts 分配 + trace 先写 + 内存订阅广播（Q1 §8.2/§8.3、Q6 §4.4）。

分配口径（全部确定性，Z4/Z5 依赖）：
- `seq`：per-run 计数器，从 1 单调；
- `span_id`：`node_start` 分配 `sp_{counter:012x}`（每 run 从 1 递增），同节点后续事件继承；
  `run_start` / `run_end` 无 span；
- `ts`：分配 seq 时 `clock.tick()` 一次 → `ts = start + seq * step`（Q2 D25）；
- **先写 trace 再广播**，保证回放与实时一致；
- 慢消费者：队列满则丢弃并单独投递一条 `log` 事件标记 dropped（Q1 §12.4）。
"""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path
from typing import Any

from app.contracts.events import EVENT_TYPES, EventType, RunEvent
from app.core.clock import Clock
from app.runtime import trace

logger = logging.getLogger("app.runtime.event_bus")

MEMORY_EVENT_LIMIT = 20_000
SUBSCRIBER_QUEUE_LIMIT = 2_000


class EventFlowError(RuntimeError):
    """事件信封使用错误（未知事件类型、seq 断裂等）。"""


class EventBus:
    """一个 run 的事件总线；Runtime.events 指向它。"""

    def __init__(
        self,
        *,
        run_id: str,
        mode: str,
        clock: Clock,
        traces_dir: Path,
        memory_limit: int = MEMORY_EVENT_LIMIT,
    ) -> None:
        self.run_id = run_id
        self.mock = mode == "mock"
        self._clock = clock
        self._path = trace.touch(traces_dir, run_id)
        self._seq = 0
        self._span_counter = 0
        self._span_by_node: dict[str, str] = {}
        self._parent_span_by_node: dict[str, str | None] = {}
        self._events: list[RunEvent] = []
        self._memory_limit = memory_limit
        self._subscribers: dict[int, asyncio.Queue[RunEvent]] = {}
        self._next_token = 0
        self._closed = False
        # D174：token 的 live 与 trace 分家——逐字块进内存/广播（看流式），
        # trace 每个节点只落**一条聚合**（长回答不再吃满 MEMORY_EVENT_LIMIT / 文件体积）
        self._token_chunks: dict[str, list[str]] = {}
        self._token_meta: dict[str, dict[str, Any]] = {}

    @property
    def last_seq(self) -> int:
        """输出：已分配的最大 seq。"""
        return self._seq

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
        mock: bool | None = None,
        payload: dict[str, Any] | None = None,
    ) -> RunEvent:
        """分配 seq/span/ts → 落 trace → 广播；输出：完整 RunEvent。

        异常：未知事件类型抛 ``EventFlowError``；trace 写失败直接抛出（宁可 run 失败也不丢事件）。
        """
        if event not in EVENT_TYPES:
            raise EventFlowError(f"未知事件类型：{event!r}")

        if event == "token":
            live = self._new_event(
                "token",
                node_id=node_id,
                part_id=part_id,
                part_version=part_version,
                attempt=attempt,
                iteration=iteration,
                revision_round=revision_round,
                status=status,
                mock=mock,
                payload=payload,
            )
            self._remember(live)
            self._broadcast(live)
            self._collect_token(live, str(node_id or ""))
            return live

        # 节点收口前把它攒的 token 聚合成一条落 trace：trace 的顺序因此是 …token(全文), node_end
        if event in ("node_end", "node_error"):
            self._flush_tokens(str(node_id or ""))

        run_event = self._new_event(
            event,
            node_id=node_id,
            part_id=part_id,
            part_version=part_version,
            attempt=attempt,
            iteration=iteration,
            revision_round=revision_round,
            status=status,
            mock=mock,
            payload=payload,
        )
        trace.append_event(self._path, run_event)
        self._remember(run_event)
        self._broadcast(run_event)
        return run_event

    def _new_event(self, event: EventType, **kwargs: Any) -> RunEvent:
        """分配 seq/ts/span 并构造事件（不落盘、不广播——由调用方决定去哪个通道）。"""
        node_id = kwargs.get("node_id")
        parent_span_id = kwargs.get("parent_span_id")
        self._seq += 1
        self._clock.tick()
        span_id = self._span_for(event, node_id, parent_span_id=parent_span_id)
        mock = kwargs.get("mock")
        return RunEvent(
            run_id=self.run_id,
            seq=self._seq,
            ts=self._clock.now(),
            span_id=span_id,
            node_id=node_id,
            part_id=kwargs.get("part_id"),
            part_version=kwargs.get("part_version"),
            attempt=kwargs.get("attempt", 1),
            iteration=kwargs.get("iteration", 1),
            revision_round=kwargs.get("revision_round", 1),
            parent_span_id=self._parent_span_by_node.get(node_id) if node_id else None,
            event=event,
            status=kwargs.get("status"),
            mock=self.mock if mock is None else mock,
            payload=dict(kwargs.get("payload") or {}),
        )

    def _collect_token(self, event: RunEvent, key: str) -> None:
        self._token_chunks.setdefault(key, []).append(str(event.payload.get("text") or ""))
        if key not in self._token_meta:
            self._token_meta[key] = {
                "node_id": event.node_id,
                "part_id": event.part_id,
                "part_version": event.part_version,
                "attempt": event.attempt,
                "iteration": event.iteration,
                "revision_round": event.revision_round,
            }

    def _flush_tokens(self, key: str) -> None:
        """把这个节点攒下的 token 合成**一条**写进 trace；没有攒到就什么都不做。"""
        chunks = self._token_chunks.pop(key, None)
        meta = self._token_meta.pop(key, None)
        if not chunks or meta is None:
            return
        aggregated = self._new_event(
            "token",
            node_id=meta["node_id"],
            part_id=meta["part_id"],
            part_version=meta["part_version"],
            attempt=meta["attempt"],
            iteration=meta["iteration"],
            revision_round=meta["revision_round"],
            payload={"text": "".join(chunks)},
        )
        # 只进 trace：live 客户端已经逐字收过了，再广播一遍就是把同一句话在时间线上说两次
        trace.append_event(self._path, aggregated)

    def _span_for(
        self, event: EventType, node_id: str | None, *, parent_span_id: str | None
    ) -> str | None:
        if node_id is None:
            return None
        if event == "node_start" or node_id not in self._span_by_node:
            self._span_counter += 1
            span_id = f"sp_{self._span_counter:012x}"
            self._span_by_node[node_id] = span_id
            self._parent_span_by_node[node_id] = parent_span_id
            return span_id
        return self._span_by_node[node_id]

    def _remember(self, event: RunEvent) -> None:
        self._events.append(event)
        if len(self._events) > self._memory_limit:
            dropped = len(self._events) - self._memory_limit
            del self._events[:dropped]
            logger.warning(
                "内存事件超限，丢弃最旧",
                extra={"event": "event_buffer", "code": "MEMORY_TRIMMED", "run_id": self.run_id},
            )

    def _broadcast(self, event: RunEvent) -> None:
        for queue in list(self._subscribers.values()):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                logger.warning(
                    "订阅者队列已满，丢弃事件",
                    extra={
                        "event": "event_drop",
                        "code": "SUBSCRIBER_DROPPED",
                        "run_id": self.run_id,
                    },
                )

    def subscribe(self) -> tuple[int, asyncio.Queue[RunEvent]]:
        """输出：`(token, queue)`；run 已结束时立刻投哨兵，避免订阅者永挂。"""
        self._next_token += 1
        token = self._next_token
        queue: asyncio.Queue[RunEvent] = asyncio.Queue(maxsize=SUBSCRIBER_QUEUE_LIMIT)
        self._subscribers[token] = queue
        if self._closed:
            queue.put_nowait(_SENTINEL)  # type: ignore[arg-type]
        return token, queue

    def unsubscribe(self, token: int) -> None:
        """移除订阅者；异常：无（幂等）。"""
        self._subscribers.pop(token, None)

    def events_after(self, after_seq: int) -> list[RunEvent]:
        """输出：内存缓冲里 `seq > after_seq` 的事件（断线重连补发用）。"""
        return [event for event in self._events if event.seq > after_seq]

    def trace_events(self) -> list[RunEvent]:
        """输出：从 trace 文件读回的事件（回放用，不依赖内存）。"""
        return trace.read_events(self._path)

    def trace_hash(self) -> str:
        """输出：该 run 的 trace_hash（Q1 D17）。"""
        return trace.hash_events(self.trace_events())

    def path(self) -> Path:
        """输出：trace 文件路径。"""
        return self._path

    def close(self) -> None:
        """结束广播；已订阅的队列投哨兵 `None` 让 SSE 收流。

        先把还攒着的 token 落进 trace：取消/异常收口的运行没有 `node_end`，
        不 flush 的话那段输出就只活在内存里、trace 里查不到——回放页会显示成"模型没说话"。
        """
        for key in list(self._token_chunks):
            self._flush_tokens(key)
        self._closed = True
        for queue in list(self._subscribers.values()):
            queue.put_nowait(_SENTINEL)  # type: ignore[arg-type]

    @property
    def closed(self) -> bool:
        """输出：总线是否已关闭（run 是否终态）。"""
        return self._closed


_SENTINEL: Any = None
