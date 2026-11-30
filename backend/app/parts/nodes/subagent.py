"""`subagent` 零件：把任务交给另一张图运行，并把子运行结果写回 messages。

子图是独立的 Run：有自己的 trace/预算/终态；父图只拿到 answer 与 child_run_id。
最大嵌套深度 3，避免图互相调用形成无界递归。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import require_approval
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class SubagentConfig(BaseModel):
    """子 Agent 配置。"""

    model_config = ConfigDict(extra="forbid")

    graph_id: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "子图 graph_id；必须已经保存到本工作区",
            }
        },
    )
    requires_approval: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 20,
                "group": "policy",
                "help": "开启后需要先有 approval=approved",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="subagent",
        version=1,
        title="子 Agent",
        description="把任务交给另一张图运行，返回子运行的 answer 与 run_id",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=SubagentConfig,
        capabilities=frozenset({"subagent", "agent"}),
        emits=(
            UIProjection(event="log", fields=(), mode="append"),
            UIProjection(event="node_end", fields=("messages",), mode="append"),
        ),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_subagent(config: SubagentConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        require_approval(
            state,
            config.requires_approval,
            f"子 Agent {config.graph_id}",
            runtime=runtime,
        )
        if not config.graph_id.strip():
            raise ValueError("subagent 需要 graph_id")
        if runtime.subagent is None:
            raise ValueError("当前运行没有子 Agent 执行器")
        task = str(state.get("task") or "").strip()
        depth = int(runtime.subgraph_depth) + 1
        result = await runtime.subagent(config.graph_id.strip(), task, runtime.mode, depth)
        answer = str(result.get("answer") or "")
        runtime.events.publish(
            "log",
            payload={
                "level": "info",
                "message": f"子 Agent {result.get('graph_id')} {result.get('status')} · {result.get('run_id')}",
                "child_run_id": result.get("run_id"),
                "child_graph_id": result.get("graph_id"),
                "child_status": result.get("status"),
            },
        )
        return {
            "messages": [
                {
                    "role": "user",
                    "content": (
                        f"子 Agent {result.get('graph_id')} 返回（{result.get('status')}，run={result.get('run_id')}）：\n"
                        f"{answer or '（无 answer）'}"
                    ),
                }
            ]
        }

    return node_fn


__all__ = ["SubagentConfig", "make_subagent"]
