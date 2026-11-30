"""工具目录与工具测试端点（M4 Tool Manifest）。

只暴露注册名、manifest 与显式测试；实现体留在进程内，凭据值永不出现在响应里。
"""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

from fastapi import APIRouter, Request

from app.api.deps import get_container
from app.contracts.api import ToolDetail, ToolList, ToolSummary, ToolTestRequest, ToolTestResult
from app.core.errors import AppError, ErrorCode

router = APIRouter(tags=["tools"])

MAX_TEST_ARGS_BYTES = 8000


def _summary(tool: Any) -> ToolSummary:
    return ToolSummary(
        id=tool.name,
        version=tool.version,
        title=tool.title or tool.name,
        description=tool.description,
        hints=dict(tool.arg_hints),
        input_schema=dict(tool.input_schema or {}),
        side_effect=tool.side_effect,
        idempotent=tool.idempotent,
        timeout_s=tool.timeout_s,
        auth_required=tool.auth_required,
        implemented=True,
    )


def _detail(tool: Any) -> ToolDetail:
    return ToolDetail(
        **_summary(tool).model_dump(),
        output_schema=dict(tool.output_schema) if tool.output_schema else None,
        auth_name=tool.auth_name,
        network=list(tool.network),
        methods=list(tool.methods),
        fixtures=list(tool.fixtures),
        health_check=tool.health_check,
    )


@router.get("/tools", response_model=ToolList)
def list_tools(request: Request) -> ToolList:
    """输出：已注册工具的 manifest 列表。"""
    registry = get_container(request).tool_registry
    return ToolList(tools=[_summary(tool) for tool in registry.all()])


@router.get("/tools/{tool_id}", response_model=ToolDetail)
def read_tool(request: Request, tool_id: str) -> ToolDetail:
    """输出：单个工具 manifest；异常：未注册 404。"""
    registry = get_container(request).tool_registry
    tool = registry.get(tool_id)
    if tool is None:
        raise AppError(ErrorCode.NOT_FOUND, "工具未注册", {"tool_id": tool_id})
    return _detail(tool)


@router.post("/tools/{tool_id}/test", response_model=ToolTestResult)
async def test_tool(request: Request, tool_id: str, body: ToolTestRequest) -> ToolTestResult:
    """显式执行一次工具实现；异常：未注册 404、参数过大 422。

    这是“用户点了测试”的显式动作，不经过运行图/审批；副作用工具会真实执行，
    因此响应里带 `side_effect` 供前端提示。
    """
    registry = get_container(request).tool_registry
    tool = registry.get(tool_id)
    if tool is None:
        raise AppError(ErrorCode.NOT_FOUND, "工具未注册", {"tool_id": tool_id})
    try:
        encoded = json.dumps(body.args, ensure_ascii=False, default=str)
    except (TypeError, ValueError) as exc:
        raise AppError(ErrorCode.VALIDATION_FAILED, f"args 无法序列化：{exc}") from exc
    if len(encoded.encode("utf-8")) > MAX_TEST_ARGS_BYTES:
        raise AppError(
            ErrorCode.VALIDATION_FAILED,
            f"args 超过 {MAX_TEST_ARGS_BYTES} 字节",
            {"tool_id": tool_id},
        )
    timeout = min(body.timeout_s or tool.timeout_s or 20, 60)
    started = time.perf_counter()
    try:
        result = await asyncio.wait_for(tool.impl(dict(body.args)), timeout=timeout)
    except TimeoutError:
        return ToolTestResult(
            ok=False,
            error=f"工具执行超时（>{timeout}s）",
            error_type="TimeoutError",
            duration_ms=int((time.perf_counter() - started) * 1000),
            side_effect=tool.side_effect,
        )
    except Exception as exc:  # noqa: BLE001 - 工具失败原样返回给测试者
        return ToolTestResult(
            ok=False,
            error=str(exc)[:400],
            error_type=type(exc).__name__,
            duration_ms=int((time.perf_counter() - started) * 1000),
            side_effect=tool.side_effect,
        )
    return ToolTestResult(
        ok=True,
        result=result,
        duration_ms=int((time.perf_counter() - started) * 1000),
        side_effect=tool.side_effect,
    )
