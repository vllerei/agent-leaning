"""`terminal` 零件（Q3 §3.3 配置面 + Q6 执行）。

写 `status="completed"`：修掉「成功运行后 status 仍停在默认 pending」的缺口（Q3-5）。
`include_warnings` 在 S5 只影响 `log` 事件（不新增未声明的通道写入）——
是否让 terminal 额外输出 `messages` 属下一轮裁决。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class TerminalConfig(BaseModel):
    """最终输出节点配置；不设输出模板字段（插值属表达式，Q1 §1.4 禁止）。"""

    model_config = ConfigDict(extra="forbid")

    include_warnings: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "switch",
                "order": 10,
                "group": "basic",
                "help": "是否在最终输出中附带 warnings 通道内容",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    """构造期占位工厂；真正的 factory 由 `@register_node` 装饰器绑定。"""
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="terminal",
        version=1,
        title="最终输出",
        description="写出运行终态；必须是图的终态节点，无出边",
        inputs={"answer": "string"},
        outputs={"status": "string"},
        optional_inputs={"warnings": "list"},
        config_model=TerminalConfig,
        capabilities=frozenset({"terminal"}),
        emits=(UIProjection(event="node_end", fields=("status",), mode="replace"),),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_terminal(config: TerminalConfig, runtime: Runtime) -> NodeFn:
    """实例化终态节点：写 `status=completed`，可选把 warnings 汇总成一条 log 事件。"""

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        warnings = list(state.get("warnings") or [])
        if config.include_warnings and warnings:
            runtime.events.publish(
                "log",
                status="warning",
                payload={"level": "warning", "message": f"本次运行共 {len(warnings)} 条 warning"},
            )
        if not state.get("answer"):
            runtime.events.publish(
                "log",
                status="warning",
                payload={
                    "level": "warning",
                    "message": "terminal 运行时 answer 通道为空；L3（S9）应把它拦在运行前",
                },
            )
        return {"status": "completed"}

    return node_fn
