"""一次性定时运行：把 `{run_at, input}` 落到 schedules 表，由后台循环启动。"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_container
from app.core.clock import SystemClock
from app.core.cron import parse_cron
from app.core.errors import AppError, ErrorCode

router = APIRouter(tags=["schedules"])


class ScheduleCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    run_at: datetime
    input: dict[str, Any] = Field(default_factory=dict)
    mode: Literal["mock", "real"] = "mock"
    repeat_s: int = Field(default=0, ge=0, le=86_400)
    cron: str | None = Field(default=None, max_length=120)


@router.get("/graphs/{graph_id}/schedules")
def list_schedules(request: Request, graph_id: str) -> dict[str, Any]:
    rows = (
        get_container(request)
        .connection.execute(
            "SELECT id, graph_id, run_at, mode, input_json, status, run_id, repeat_s, cron, created_at FROM schedules WHERE graph_id = ? ORDER BY run_at",
            (graph_id,),
        )
        .fetchall()
    )
    items = []
    for row in rows:
        item = dict(row)
        try:
            item["input"] = json.loads(item.pop("input_json"))
        except json.JSONDecodeError:
            item["input"] = {}
        items.append(item)
    return {"schedules": items}


@router.post("/graphs/{graph_id}/schedules")
def create_schedule(request: Request, graph_id: str, body: ScheduleCreate) -> dict[str, Any]:
    container = get_container(request)
    existing = container.connection.execute(
        "SELECT 1 FROM graphs WHERE graph_id = ? LIMIT 1", (graph_id,)
    ).fetchone()
    if existing is None:
        raise AppError(ErrorCode.NOT_FOUND, "图不存在", {"graph_id": graph_id})
    if body.cron:
        try:
            parse_cron(body.cron)
        except ValueError as exc:
            raise AppError(ErrorCode.VALIDATION_FAILED, f"cron 非法：{exc}") from exc
    schedule_id = f"sched_{uuid.uuid4().hex[:12]}"
    now = SystemClock().now().isoformat()
    with container.write_lock:
        with container.connection:
            container.connection.execute(
                "INSERT INTO schedules(id, graph_id, run_at, mode, input_json, status, repeat_s, cron, created_at, updated_at)"
                " VALUES(?, ?, ?, ?, ?, 'pending', ?, ?, ?, ?)",
                (
                    schedule_id,
                    graph_id,
                    body.run_at.isoformat(),
                    body.mode,
                    json.dumps(body.input, ensure_ascii=False),
                    body.repeat_s,
                    body.cron,
                    now,
                    now,
                ),
            )
    return {
        "id": schedule_id,
        "graph_id": graph_id,
        "run_at": body.run_at.isoformat(),
        "mode": body.mode,
        "input": body.input,
        "status": "pending",
        "repeat_s": body.repeat_s,
        "cron": body.cron,
    }


@router.delete("/graphs/{graph_id}/schedules/{schedule_id}")
def delete_schedule(request: Request, graph_id: str, schedule_id: str) -> dict[str, Any]:
    container = get_container(request)
    with container.write_lock:
        with container.connection:
            cursor = container.connection.execute(
                "DELETE FROM schedules WHERE graph_id = ? AND id = ?", (graph_id, schedule_id)
            )
    return {"deleted": cursor.rowcount}
