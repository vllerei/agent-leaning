"""`tool_executor` 零件（Q3 §3.2 配置面 + Q6 §3.2/§3.4 执行）。

allowlist 为空 = 拒绝全部（安全默认）；拒绝与未注册都由 provider 折算成
`ToolResult(ok=False, ...)`，本节点把它追加进 `tool_results` 让模型下一轮看见
（失败的 observation 也要展示，Q1 §12.4）。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.limits import PlatformLimits
from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.runtime import Runtime
from app.parts.spec import register_node
from app.skills import load_skills

SPECS: list[NodeSpec] = []


class ToolExecutorConfig(BaseModel):
    """工具执行节点配置。"""

    model_config = ConfigDict(extra="forbid")

    timeout_s: int = Field(
        default=20,
        ge=1,
        le=PlatformLimits.NODE_TIMEOUT_S,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "slider",
                "order": 10,
                "group": "basic",
                "help": "单次工具调用超时；默认 20 秒来自 ToolDef",
            }
        },
    )
    tool_allowlist: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "json",
                "order": 20,
                "group": "policy",
                "help": "允许执行的工具 id 列表；空表示全部拒绝",
            }
        },
    )
    skill_ids: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "json",
                "order": 30,
                "group": "policy",
                "help": "挂载 Skill 后自动并入其 tools；与 tool_allowlist 取并集",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    """构造期占位工厂；真正的 factory 由 `@register_node` 装饰器绑定。"""
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="tool_executor",
        version=1,
        title="工具执行",
        description="执行 allowlist 内的工具，受超时与错误策略约束",
        inputs={"pending_action": "object"},
        outputs={"tool_results": "list"},
        optional_inputs={},
        config_model=ToolExecutorConfig,
        capabilities=frozenset({"tool_call"}),
        emits=(
            UIProjection(event="tool_call", fields=(), mode="append"),
            UIProjection(event="tool_result", fields=(), mode="append"),
            UIProjection(event="node_end", fields=("tool_results",), mode="replace"),
        ),
        side_effects=frozenset({"http"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_tool_executor(config: ToolExecutorConfig, runtime: Runtime) -> NodeFn:
    """实例化工具执行节点；异常：缺 tool 时抛 ``ValueError``，由 error_policy 处置。"""

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        action = state.get("pending_action") or {}
        if not isinstance(action, dict) or not action.get("tool"):
            raise ValueError(f"pending_action 缺少 tool：{action!r}")

        allowlist = set(config.tool_allowlist)
        catalog = load_skills()
        for skill_id in config.skill_ids:
            skill = catalog.get(skill_id)
            if skill:
                allowlist.update(skill.tools)
        result = await runtime.tools.execute(
            tool=str(action["tool"]),
            args=dict(action.get("args") or {}),
            allowlist=allowlist,
            timeout_s=config.timeout_s,
            ctx=runtime,
        )
        entry = {
            "tool": action.get("tool"),
            "ok": result.ok,
            "result": result.result,
            "error": result.error,
            # D84：耗时由 provider 决定（Mock 下为 None），node 层只透传
            "duration_ms": result.duration_ms,
        }
        return {"tool_results": [entry]}

    return node_fn
