"""MCP server 注册、导入与工具探测端点。

导入只接受 UTF-8 `.py`，保存到 `backend/mcp_servers/`；这是本地单用户工作台，
导入的 server 会在被节点调用时以 Python 子进程运行。内置 demo 不需要导入。
"""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field

from app.core.errors import AppError, ErrorCode
from app.parts.mcp import (
    McpError,
    call_tool,
    import_server,
    list_servers,
    list_tools,
    server_script,
)

router = APIRouter(tags=["mcp"])


class McpImportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(min_length=1, max_length=200)
    content: str = Field(min_length=1, max_length=1_000_000)


class McpTestRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, max_length=120)
    arguments: dict[str, Any] = Field(default_factory=dict)
    timeout_s: int = Field(default=20, ge=1, le=60)


@router.get("/mcp/servers")
def read_mcp_servers() -> dict[str, Any]:
    """输出：内置 + 已导入的 MCP server 列表。"""
    return {"servers": list_servers()}


@router.post("/mcp/servers/import")
def upload_mcp_server(body: McpImportRequest) -> dict[str, Any]:
    """导入一个 .py MCP server；前端读取文本后以 JSON 提交，避免 multipart 依赖。"""
    try:
        return import_server(body.filename, body.content.encode("utf-8"))
    except McpError as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, str(exc)) from exc


@router.get("/mcp/servers/{server}/tools")
async def read_mcp_tools(server: str) -> dict[str, Any]:
    """探测 server 的 tools/list。"""
    if server_script(server) is None:
        raise AppError(ErrorCode.NOT_FOUND, f"MCP server 不存在：{server}")
    try:
        tools = await asyncio.wait_for(list_tools(server), timeout=20)
    except (TimeoutError, McpError) as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"MCP 工具列表失败：{exc}") from exc
    return {"server": server, "tools": tools}


@router.post("/mcp/servers/{server}/test")
async def test_mcp_tool(server: str, body: McpTestRequest) -> dict[str, Any]:
    """显式调用一次 MCP 工具，供节点配置面板的“测试”按钮使用。"""
    if server_script(server) is None:
        raise AppError(ErrorCode.NOT_FOUND, f"MCP server 不存在：{server}")
    try:
        result = await asyncio.wait_for(
            call_tool(server, body.tool, body.arguments, timeout_s=body.timeout_s),
            timeout=body.timeout_s + 2,
        )
    except (TimeoutError, McpError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": True, "text": result.get("text") or "", "raw": result.get("raw")}
