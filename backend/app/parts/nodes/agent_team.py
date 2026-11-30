"""`agent_team` 零件：把同一任务交给多个子图，汇总结果。

当前是顺序执行的最小 Team：没有角色任务板/并发调度；每个子图仍是独立 run。
"""

from __future__ import annotations

import asyncio
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import require_approval
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class AgentTeamConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    graph_ids: list[str] = Field(
        default_factory=list,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "json",
                "order": 10,
                "group": "basic",
                "help": "参与 Team 的子图 graph_id 列表",
            }
        },
    )
    concurrency: int = Field(
        default=2,
        ge=1,
        le=8,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 15,
                "group": "limits",
                "help": "同时运行多少个成员；默认 2",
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
                "help": "启动 Team 前需要审批",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="agent_team",
        version=1,
        title="Agent Team",
        description="把同一任务交给多个子图，汇总 answer；当前顺序执行",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=AgentTeamConfig,
        capabilities=frozenset({"team", "subagent", "agent"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_agent_team(config: AgentTeamConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        require_approval(state, config.requires_approval, "Agent Team", runtime=runtime)
        graph_ids = [str(item).strip() for item in config.graph_ids if str(item).strip()]
        if not graph_ids:
            raise ValueError("agent_team 需要 graph_ids")
        if runtime.subagent is None:
            raise ValueError("当前运行没有子 Agent 执行器")
        subagent = runtime.subagent
        task = str(state.get("task") or "").strip()
        semaphore = asyncio.Semaphore(max(1, min(8, config.concurrency)))

        async def run_member(graph_id: str) -> dict[str, Any]:
            async with semaphore:
                depth = int(runtime.subgraph_depth) + 1
                return await subagent(graph_id, task, runtime.mode, depth)

        results = await asyncio.gather(*(run_member(graph_id) for graph_id in graph_ids))
        for graph_id, result in zip(graph_ids, results, strict=True):
            runtime.events.publish(
                "log",
                payload={
                    "level": "info",
                    "message": f"Team 成员 {graph_id} {result.get('status')} · {result.get('run_id')}",
                    "child_run_id": result.get("run_id"),
                    "child_graph_id": graph_id,
                    "child_status": result.get("status"),
                },
            )
        lines = [
            f"[{result.get('graph_id')}] {result.get('answer') or '（无 answer）'}"
            for result in results
        ]
        return {
            "messages": [
                {"role": "user", "content": "Agent Team 汇总：\n" + "\n\n".join(lines)}
            ]
        }

    return node_fn


__all__ = ["AgentTeamConfig", "make_agent_team"]
