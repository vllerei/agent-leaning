"""`skill` 零件：把可挂载 Skill 包注入成 system 消息。

Skill 是纯数据包（提示词 + 推荐工具），不是 MCP，也不执行代码。
后续 model 节点会看到这条 system 消息；需要工具时仍由 tool_executor/MCP 节点执行。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.runtime import Runtime
from app.parts.spec import register_node
from app.skills import load_skills

SPECS: list[NodeSpec] = []


class SkillConfig(BaseModel):
    """Skill 挂载配置。"""

    model_config = ConfigDict(extra="forbid")

    skill_id: str = Field(
        default="generalist",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "skills/ 目录里的 skill id，例如 generalist / coding",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="skill",
        version=1,
        title="策略包",
        description="挂载一个可复用策略包，把策略提示词注入 messages；不执行代码",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=SkillConfig,
        capabilities=frozenset({"skill"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_skill(config: SkillConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        skill = load_skills().get(config.skill_id)
        if skill is None:
            raise ValueError(f"Skill 不存在：{config.skill_id}")
        return {
            "messages": [
                {
                    "role": "system",
                    "content": f"[Skill: {skill.label}]\n{skill.prompt}",
                }
            ]
        }

    return node_fn


__all__ = ["SkillConfig", "make_skill"]
