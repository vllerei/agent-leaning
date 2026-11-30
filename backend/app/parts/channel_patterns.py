"""Channel Pattern 目录（M4）。

只提供“状态通道组合”的推荐起点；前端选中后把 channels 合并进 GraphDocument。
所有 reducer / type 都在现有白名单内，不引入新的运行期语义。
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.channels import STANDARD_CHANNELS
from app.contracts.graph_document import CORE_CHANNEL_SPECS, ChannelSpec


class ChannelPattern(BaseModel):
    """一组可复用的状态通道。"""

    model_config = ConfigDict(extra="forbid")

    id: str
    label: str
    description: str
    channels: dict[str, ChannelSpec]
    recommended_inputs: list[str] = Field(default_factory=list)
    recommended_outputs: list[str] = Field(default_factory=list)


def _core() -> dict[str, ChannelSpec]:
    return {name: spec.model_copy() for name, spec in CORE_CHANNEL_SPECS.items()}


def _with(*extra: tuple[str, ChannelSpec]) -> dict[str, ChannelSpec]:
    channels = _core()
    for name, spec in extra:
        channels[name] = spec
    return channels


_PLAN = ChannelSpec(type="list", reducer="append", scope="run", public=True, default=[])
_STEP_RESULTS = ChannelSpec(
    type="list", reducer="append", scope="run", public=True, default=[]
)
_DOMAIN = ChannelSpec(type="object", reducer="replace", scope="run", public=True, default={})

CHANNEL_PATTERNS: dict[str, ChannelPattern] = {
    "conversation": ChannelPattern(
        id="conversation",
        label="对话问答",
        description="任务进、回答出；适合 FAQ / 客服 / 单轮问答。",
        channels=_with(("answer", STANDARD_CHANNELS["answer"])),
        recommended_inputs=["task", "messages"],
        recommended_outputs=["answer"],
    ),
    "task_steps": ChannelPattern(
        id="task_steps",
        label="多步任务",
        description="任务 → 计划 → 每步结果 → 汇总；适合需要拆解的执行型 Agent。",
        channels=_with(
            ("plan", _PLAN),
            ("step_results", _STEP_RESULTS),
            ("answer", STANDARD_CHANNELS["answer"]),
        ),
        recommended_inputs=["task"],
        recommended_outputs=["answer", "plan", "step_results"],
    ),
    "tool_loop": ChannelPattern(
        id="tool_loop",
        label="工具循环",
        description="模型决策 → 工具结果 → 回传模型；适合 ReAct / 多工具任务。",
        channels=_with(
            ("pending_action", STANDARD_CHANNELS["pending_action"]),
            ("tool_results", STANDARD_CHANNELS["tool_results"]),
            ("answer", STANDARD_CHANNELS["answer"]),
        ),
        recommended_inputs=["task", "messages"],
        recommended_outputs=["answer", "tool_results"],
    ),
    "approval": ChannelPattern(
        id="approval",
        label="审批型",
        description="待审批动作 → 审批结果 → 收口；适合有副作用的运维/发布流程。",
        channels=_with(
            ("pending_action", STANDARD_CHANNELS["pending_action"]),
            ("approval", STANDARD_CHANNELS["approval"]),
            ("answer", STANDARD_CHANNELS["answer"]),
        ),
        recommended_inputs=["task"],
        recommended_outputs=["answer", "approval"],
    ),
    "domain_object": ChannelPattern(
        id="domain_object",
        label="领域对象",
        description="用一个 `domain` object 承载领域数据，避免把字段塞进 messages。",
        channels=_with(
            ("domain", _DOMAIN),
            ("answer", STANDARD_CHANNELS["answer"]),
        ),
        recommended_inputs=["task", "domain"],
        recommended_outputs=["answer", "domain"],
    ),
    "budgeted": ChannelPattern(
        id="budgeted",
        label="预算约束",
        description="在核心通道之外带 budget / warnings，适合需要成本与步数约束的运行。",
        channels=_with(
            ("budget", STANDARD_CHANNELS["budget"]),
            ("answer", STANDARD_CHANNELS["answer"]),
        ),
        recommended_inputs=["task"],
        recommended_outputs=["answer", "budget"],
    ),
}


def list_patterns() -> list[ChannelPattern]:
    """输出：按固定顺序排列的模式目录。"""
    return list(CHANNEL_PATTERNS.values())
