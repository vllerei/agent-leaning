"""`goal_loop`：面向目标的子图循环，带进度持久化。

每轮调用子图，把 `{iteration, last_answer}` 写入长期记忆；下一次运行同一
resume_key 会从未完成处继续。它不是后台守护进程，自动唤醒仍由定时任务负责。
"""

from __future__ import annotations

import hashlib
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import require_approval
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class GoalLoopConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    graph_id: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "每轮执行的子图 graph_id",
            }
        },
    )
    objective: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 20,
                "group": "basic",
                "help": "目标；留空用 task",
            }
        },
    )
    max_iterations: int = Field(
        default=5,
        ge=1,
        le=32,
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 30,
                "group": "limits",
                "help": "最多循环多少轮",
            }
        },
    )
    stop_when: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 40,
                "group": "basic",
                "help": "子图 answer 包含该文本时停止",
            }
        },
    )
    resume_key: str = Field(
        default="default",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 50,
                "group": "basic",
                "help": "进度持久化 key；同一 key 会从上轮继续",
            }
        },
    )
    requires_approval: bool = Field(
        default=False,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "switch",
                "order": 60,
                "group": "policy",
                "help": "启动目标循环前需要审批",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="goal_loop",
        version=1,
        title="目标循环",
        description="反复运行子图直到目标满足或达到上限；进度写入长期记忆",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=GoalLoopConfig,
        capabilities=frozenset({"agent", "subagent", "goal"}),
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
def make_goal_loop(config: GoalLoopConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        require_approval(state, config.requires_approval, "目标循环", runtime=runtime)
        if not config.graph_id.strip():
            raise ValueError("goal_loop 需要 graph_id")
        if runtime.subagent is None:
            raise ValueError("当前运行没有子 Agent 执行器")
        objective = config.objective.strip() or str(state.get("task") or "").strip()
        digest = hashlib.sha1(objective.encode("utf-8")).hexdigest()[:10]
        key = f"goal:{config.resume_key}:{config.graph_id}:{digest}"
        saved = await runtime.memory.read(key, runtime)
        iteration = int(saved.get("iteration", 0)) if isinstance(saved, dict) else 0
        last_answer = str(saved.get("last_answer", "")) if isinstance(saved, dict) else ""
        history = list(saved.get("history") or []) if isinstance(saved, dict) else []
        while iteration < config.max_iterations:
            task = objective
            if last_answer:
                task = f"{objective}\n\n上一轮结果：\n{last_answer}"
            depth = int(runtime.subgraph_depth) + 1
            result = await runtime.subagent(config.graph_id.strip(), task, runtime.mode, depth)
            last_answer = str(result.get("answer") or "")
            iteration += 1
            history.append(last_answer)
            await runtime.memory.write(
                key,
                {
                    "iteration": iteration,
                    "last_answer": last_answer,
                    "history": history,
                    "status": "running",
                },
                runtime,
            )
            runtime.events.publish(
                "log",
                payload={
                    "level": "info",
                    "message": f"目标第 {iteration} 轮：{last_answer[:80]}",
                    "child_run_id": result.get("run_id"),
                    "child_graph_id": config.graph_id,
                    "child_status": result.get("status"),
                },
            )
            if config.stop_when and config.stop_when in last_answer:
                break
        await runtime.memory.write(
            key,
            {
                "iteration": iteration,
                "last_answer": last_answer,
                "history": history,
                "status": "done",
            },
            runtime,
        )
        return {
            "messages": [
                {
                    "role": "user",
                    "content": f"目标循环完成（{iteration}/{config.max_iterations} 轮）：\n{last_answer}",
                }
            ]
        }

    return node_fn


__all__ = ["GoalLoopConfig", "make_goal_loop"]
