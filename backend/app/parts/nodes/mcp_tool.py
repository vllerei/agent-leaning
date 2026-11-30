"""`mcp_tool` 零件：通过 stdio MCP 调用一个外部工具。

安全边界：server 只允许 `app.parts.mcp.SERVER_SCRIPTS` 里的内置 demo；节点不能传任意命令。
结果写进 messages，下游模型节点会看到；空 arguments 时把 task 作为 `{"text": task}`。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.limits import PlatformLimits
from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import is_smoke, require_approval
from app.parts.mcp import call_tool
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class McpToolConfig(BaseModel):
    """MCP 工具调用配置。"""

    model_config = ConfigDict(extra="forbid")

    server: str = Field(
        default="demo",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "MCP server id：内置 demo 或 backend/mcp_servers/ 中导入的 server",
            }
        },
    )
    tool: str = Field(
        default="echo",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "MCP 工具名，例如 echo / add",
            }
        },
    )
    arguments: dict[str, Any] = Field(
        default_factory=dict,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "json",
                "order": 30,
                "group": "inputs",
                "help": "工具参数 JSON；留空时用 {text: task}",
            }
        },
    )
    timeout_s: int = Field(
        default=20,
        ge=1,
        le=PlatformLimits.NODE_TIMEOUT_S,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 40,
                "group": "limits",
                "help": "单次 MCP 调用超时",
            }
        },
    )
    requires_approval: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 50,
                "group": "policy",
                "help": "开启后必须先经过人工审批（approval=approved）",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="mcp_tool",
        version=1,
        title="MCP 工具",
        description="通过 MCP stdio server 调用外部工具，结果写回 messages",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=McpToolConfig,
        capabilities=frozenset({"mcp", "tool_call", "external"}),
        emits=(
            UIProjection(event="tool_call", fields=(), mode="append"),
            UIProjection(event="tool_result", fields=(), mode="append"),
            UIProjection(event="node_end", fields=("messages",), mode="append"),
        ),
        side_effects=frozenset({"external"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_mcp_tool(config: McpToolConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        require_approval(
            state,
            config.requires_approval,
            f"MCP {config.server}/{config.tool}",
            runtime=runtime,
        )
        if is_smoke(runtime):
            return {"messages": [{"role": "user", "content": "[smoke] MCP 调用已跳过"}]}
        task = str(state.get("task") or "").strip()
        arguments = dict(config.arguments or {})
        if not arguments and task:
            arguments = {"text": task}
        result = await call_tool(config.server, config.tool, arguments, timeout_s=config.timeout_s)
        text = result.get("text") or ""
        return {
            "messages": [
                {
                    "role": "user",
                    "content": f"MCP 工具 {config.server}/{config.tool} 返回：\n{text}",
                }
            ]
        }

    return node_fn


__all__ = ["McpToolConfig", "make_mcp_tool"]
