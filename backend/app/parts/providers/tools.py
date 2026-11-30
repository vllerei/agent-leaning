"""工具 provider 接口（backend-spec §6.4）。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    from app.parts.runtime import Runtime


@dataclass
class ToolResult:
    """一次工具执行结果。"""

    ok: bool
    result: Any = None
    error: str | None = None
    duration_ms: int | None = None
    extra: dict[str, Any] = field(default_factory=dict)


class ToolProvider(Protocol):
    """allowlist 与超时由调用方（tool_executor / 包装器）传入。"""

    async def execute(
        self,
        *,
        tool: str,
        args: dict,
        allowlist: set[str],
        timeout_s: int,
        ctx: Runtime,
    ) -> ToolResult:
        """输入：工具名、参数、allowlist、超时、Runtime；输出：ToolResult（错误进结果，不抛异常）。"""
        ...


__all__ = ["ToolProvider", "ToolResult"]
