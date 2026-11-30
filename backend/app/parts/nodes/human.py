"""`human` 零件：LangGraph interrupt 的人工审批闸（Q11 §2.1，S12）。

首次执行时 `interrupt(payload)` 抛 `GraphInterrupt`，运行停在 `awaiting_input`；
`POST /api/runs/{id}/resume` 用 `Command(resume=...)` 续跑，同一次调用返回审批结果，
本节点把它写进 `approval` 通道供 `approval_decision` 路由。

`request_schema` / `decision_schema` 只是**名字**：payload 与 resume 都按注册表里的
schema 现场校验（Q11 D118 的实体校验在 L1，运行时这里也不放过）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langgraph.types import interrupt
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.contracts.schemas import (
    is_unresolved,
    resolve_schema,
    unresolved_message,
    validate_instance,
)
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class HumanConfig(BaseModel):
    """审批节点配置：两个 schema 名 + 是否允许拒绝。"""

    model_config = ConfigDict(extra="forbid")

    request_schema: str = Field(
        default="approval_request",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "中断载荷的 schema 名（内置注册表或能力包 schemas）",
            }
        },
    )
    decision_schema: str = Field(
        default="approval_decision",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "审批回执的 schema 名；resume 载荷按它严格校验",
            }
        },
    )
    allow_reject: bool = Field(
        default=True,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "switch",
                "order": 30,
                "group": "basic",
                "help": "关掉后审批人只能同意（少一个分支，图仍要有 approved 出边）",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    """构造期占位工厂；真正的 factory 由 `@register_node` 装饰器绑定。"""
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="human",
        version=1,
        title="人工审批",
        description="在此暂停运行等待人工批准/拒绝；resume 后把决定写进 approval 通道",
        inputs={"pending_action": "object"},
        outputs={"approval": "object"},
        optional_inputs={"task": "string"},
        config_model=HumanConfig,
        capabilities=frozenset({"human", "interrupt"}),
        emits=(
            UIProjection(event="interrupt"),
            UIProjection(event="resume"),
            UIProjection(event="node_end", fields=("approval",), mode="replace"),
        ),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_human(config: HumanConfig, runtime: Runtime) -> NodeFn:
    """实例化审批节点。"""

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        action = state.get("pending_action") if isinstance(state, Mapping) else None
        payload: dict[str, Any] = {
            "question": "允许执行这一步？",
            "task": state.get("task"),
            "pending_action": dict(action or {}),
            "decision_options": ["approved", "rejected"] if config.allow_reject else ["approved"],
        }
        # D154：`runtime.pack_schemas` 带的是已装包里的 schema **本体**（`<slug>.<name>`），
        # 所以包声明的 schema 在这里解析得到，不再只能靠内置注册表。
        request_schema = resolve_schema(config.request_schema, dict(runtime.pack_schemas))
        if request_schema is None:
            raise ValueError(f"request_schema 无法解析：{config.request_schema}")
        # D158：占位本体形状合法但内容空头——拿它校验等于不校验，fail closed 不放行
        if is_unresolved(request_schema):
            raise ValueError(unresolved_message(config.request_schema))
        broken = validate_instance(request_schema, payload)
        if broken:
            raise ValueError("审批载荷不符合 schema：" + "；".join(broken))

        # 首次执行时这里抛 GraphInterrupt，运行停在 awaiting_input；
        # resume 后同一次调用直接返回 Command(resume=...) 携带的审批结果。
        decision = interrupt(payload)

        decision_schema = resolve_schema(config.decision_schema, dict(runtime.pack_schemas))
        if decision_schema is None:
            raise ValueError(f"decision_schema 无法解析：{config.decision_schema}")
        if is_unresolved(decision_schema):
            raise ValueError(unresolved_message(config.decision_schema))
        if not isinstance(decision, dict):
            raise ValueError(f"审批回执必须是对象，收到 {type(decision).__name__}")
        rejected = validate_instance(decision_schema, decision)
        if rejected:
            raise ValueError("审批回执不符合 schema：" + "；".join(rejected))
        if decision.get("decision") == "rejected" and not config.allow_reject:
            raise ValueError("该审批节点不允许 rejected")
        return {"approval": dict(decision)}

    return node_fn


__all__ = ["HumanConfig", "make_human"]
