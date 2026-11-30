"""`guard` 零件：把领域规则从提示词里拆出来，作为独立可测试的图节点（M5）。

输入 answer；输出原样 answer + `answer_check`。`rule_result` 路由按
`answer_check.ok` 走 pass / fail。规则表达式是白名单 AST，求值器不执行任意代码。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.rules import evaluate_rules
from app.parts.runtime import Runtime
from app.parts.spec import register_node
from app.runtime import node_context

SPECS: list[NodeSpec] = []


class GuardConfig(BaseModel):
    """守卫节点配置：引用规则 id 列表。"""

    model_config = ConfigDict(extra="forbid")

    rules: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "json",
                "order": 10,
                "group": "basic",
                "help": "规则 id 列表（内置规则或能力包 rules）；空 = 全部放行",
            }
        },
    )
    warn_only: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 20,
                "group": "policy",
                "help": "开启后失败只记 issues，不切 fail 分支",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="guard",
        version=1,
        title="输出守卫",
        description="按规则检查 answer；失败可路由到修订/收口，规则来自内置库或能力包",
        inputs={"answer": "string"},
        outputs={"answer": "string", "answer_check": "object"},
        optional_inputs={},
        config_model=GuardConfig,
        capabilities=frozenset({"guard", "rules"}),
        emits=(
            UIProjection(event="guard_result"),
            UIProjection(event="node_end", fields=("answer", "answer_check"), mode="replace"),
        ),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_guard(config: GuardConfig, runtime: Runtime) -> NodeFn:
    """实例化守卫节点；异常：引用了不存在的规则 id。"""

    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        data = dict(state) if isinstance(state, Mapping) else {}
        answer = str(data.get("answer") or "")
        catalog = runtime.pack_rules
        selected = []
        for rule_id in config.rules:
            rule = catalog.get(rule_id)
            if rule is None:
                raise ValueError(f"规则未找到：{rule_id}")
            selected.append(rule)
        checks = evaluate_rules(selected, data)
        issues = [
            {
                "rule": check.rule_id,
                "message": check.reason,
                "error": check.error,
            }
            for check in checks
            if not check.ok
        ]
        ok = not issues or config.warn_only
        answer_check = {
            "ok": ok,
            "issues": issues,
            "rules": [rule.id for rule in selected],
            "checked": len(checks),
            "warn_only": config.warn_only,
        }
        context = node_context.current()
        runtime.events.publish(
            "guard_result",
            node_id=context.node_id,
            part_id=context.part_id,
            part_version=context.part_version,
            attempt=context.attempt,
            iteration=context.iteration,
            status="ok" if ok else "warning",
            payload={
                "ok": ok,
                "issues": issues,
                "revision": 0,
                "max_revisions": 0,
                "rules": answer_check["rules"],
            },
        )
        return {"answer": answer, "answer_check": answer_check}

    return node_fn
