"""运行结束 Webhook Hooks。

Hook 只支持 `run_end` 事件；URL 在创建时校验 http(s)，分发时还要在
`HOOK_ALLOWED_HOSTS` 里（默认拒绝），避免图配置变成任意内网请求。
"""

from __future__ import annotations

import uuid
from typing import Any
from urllib.parse import urlparse

import httpx
from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import get_container
from app.core.clock import SystemClock
from app.core.errors import AppError, ErrorCode
from app.core.hooks import allowed_hosts, external_configured, host_allowed

router = APIRouter(tags=["hooks"])


class HookCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2000)
    event: str = Field(default="run_end", pattern="^(run_start|run_end|node_start|node_end)$")
    node_id: str | None = Field(default=None, max_length=120)


@router.get("/graphs/{graph_id}/hooks")
def list_hooks(request: Request, graph_id: str) -> dict[str, Any]:
    rows = (
        get_container(request)
        .connection.execute(
            "SELECT id, graph_id, event, node_id, url, enabled, created_at FROM hooks WHERE graph_id = ? ORDER BY created_at",
            (graph_id,),
        )
        .fetchall()
    )
    return {"hooks": [dict(row) for row in rows]}


@router.post("/graphs/{graph_id}/hooks")
def create_hook(request: Request, graph_id: str, body: HookCreate) -> dict[str, Any]:
    parsed = urlparse(body.url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError(ErrorCode.VALIDATION_FAILED, "hook url 必须是 http(s)")
    container = get_container(request)
    hook_id = f"hook_{uuid.uuid4().hex[:12]}"
    now = SystemClock().now().isoformat()
    with container.write_lock:
        with container.connection:
            container.connection.execute(
                "INSERT INTO hooks(id, graph_id, event, node_id, url, enabled, created_at) VALUES(?, ?, ?, ?, ?, 1, ?)",
                (hook_id, graph_id, body.event, body.node_id, body.url, now),
            )
    return {
        "id": hook_id,
        "graph_id": graph_id,
        "event": body.event,
        "node_id": body.node_id,
        "url": body.url,
        "enabled": 1,
        "created_at": now,
    }


class HookTest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1, max_length=2000)
    event: str = Field(default="run_end", pattern="^(run_start|run_end|node_start|node_end)$")
    node_id: str | None = Field(default=None, max_length=120)


@router.get("/hooks/policy")
def hook_policy() -> dict[str, Any]:
    """给前端看的投递策略：本机默认可用，外网域名需显式放行。"""
    allowed = allowed_hosts()
    external = external_configured()
    return {
        "configured": True,
        "local_only": not external,
        "allowed_hosts": list(allowed),
        "hint": (
            "默认允许本机 localhost / 127.0.0.1 / ::1；外部域名请在 backend/.env.local 设置 HOOK_ALLOWED_HOSTS"
            if not external
            else "只有 HOOK_ALLOWED_HOSTS 里的域名会收到通知；支持 *.example.com"
        ),
    }


@router.post("/graphs/{graph_id}/hooks/test")
async def test_hook(request: Request, graph_id: str, body: HookTest) -> dict[str, Any]:
    """按真实投递策略发一条示例通知，让用户先验证接收端。"""
    parsed = urlparse(body.url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppError(ErrorCode.VALIDATION_FAILED, "hook url 必须是 http(s)")
    if not host_allowed(body.url):
        host = (parsed.hostname or "").lower().rstrip(".")
        return {
            "ok": False,
            "error": f"域名不在允许列表：{host}",
            "hint": "本机默认允许 localhost / 127.0.0.1 / ::1；外部域名请设置 HOOK_ALLOWED_HOSTS",
        }
    payload = {
        "event": body.event,
        "status": "test",
        "graph_id": graph_id,
        "node_id": body.node_id,
        "run_id": "hook_test",
        "revision": 0,
        "trace_hash": "",
        "test": True,
    }
    try:
        async with httpx.AsyncClient(timeout=5, follow_redirects=False, trust_env=False) as client:
            response = await client.post(body.url, json=payload)
        return {
            "ok": response.status_code < 400,
            "status_code": response.status_code,
            "error": (
                None
                if response.status_code < 400
                else f"接收端返回 HTTP {response.status_code}"
            ),
        }
    except httpx.HTTPError as exc:
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


@router.delete("/graphs/{graph_id}/hooks/{hook_id}")
def delete_hook(request: Request, graph_id: str, hook_id: str) -> dict[str, Any]:
    container = get_container(request)
    with container.write_lock:
        with container.connection:
            cursor = container.connection.execute(
                "DELETE FROM hooks WHERE graph_id = ? AND id = ?", (graph_id, hook_id)
            )
    return {"deleted": cursor.rowcount}
