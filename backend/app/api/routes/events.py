"""SSE 事件流（Q1 §8.3 / Q6 §4.4）。

- 帧格式：`event: <类型>` / `id: <seq>` / `data: <json 事件>`，注释行 `: ping` 作心跳；
- `after_seq` 支持断线重连补发：先补内存缓冲里 `seq > after_seq` 的事件，再挂订阅队列；
- run 已结束：直接从 trace 回放后关闭（与实时流同源，**先写 trace 再广播** 保证一致）；
- 心跳超时 `SSE_HEARTBEAT_S`（Q1 定 15s），前端侧 20s 无消息判心跳超时（Q1 §13.6）。
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse

from app.api.deps import get_container
from app.contracts.events import RunEvent
from app.core.errors import AppError, ErrorCode
from app.runtime.runner import RunnerError

router = APIRouter(tags=["events"])

SSE_HEARTBEAT_S = 15.0


def frame(event: RunEvent) -> str:
    """输出：一帧 SSE 文本（含尾随空行）。"""
    return (
        f"id: {event.seq}\n"
        f"event: {event.event}\n"
        f"data: {json.dumps(event.model_dump(mode='json'), sort_keys=True)}\n\n"
    )


def ping_frame() -> str:
    """输出：心跳注释帧（客户端忽略，但保活并可供超时判定）。"""
    return ": ping\n\n"


@router.get("/runs/{run_id}/events")
async def stream_events(
    request: Request,
    run_id: str,
    after_seq: int = Query(default=0, ge=0),
) -> StreamingResponse:
    """SSE 事件流；异常：run 不在进程内且无 trace → 404。"""
    container = get_container(request)
    handle = container.runner.handle(run_id)
    if handle is None:
        try:
            events = await container.runner.replay(run_id)
        except RunnerError as exc:
            raise AppError(ErrorCode.NOT_FOUND, str(exc), {"run_id": run_id}) from exc

        async def from_trace() -> AsyncIterator[str]:
            for event in events:
                if event.seq > after_seq:
                    yield frame(event)

        return StreamingResponse(
            from_trace(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    token, queue = handle.bus.subscribe()

    async def live() -> AsyncIterator[str]:
        try:
            for event in handle.bus.events_after(after_seq):
                yield frame(event)
            while True:
                try:
                    item = await asyncio.wait_for(queue.get(), timeout=SSE_HEARTBEAT_S)
                except TimeoutError:
                    yield ping_frame()
                    continue
                if item is None:
                    break
                if item.seq > after_seq:
                    yield frame(item)
        finally:
            handle.bus.unsubscribe(token)

    return StreamingResponse(
        live(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
