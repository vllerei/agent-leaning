"""GraphDocument 及子结构（Q1 §5.1，字段冻结）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.contracts.limits import PlatformLimits

StateTypeName = Literal["string", "number", "boolean", "object", "list", "messages"]
ReducerId = Literal[
    "replace",
    "append",
    "add_messages",
    "merge",
    "max",
    "min",
    "sum",
    "last_non_none",
]

CORE_CHANNELS: tuple[str, ...] = ("messages", "task", "thread_id", "status", "warnings")


class ChannelSpec(BaseModel):
    """状态通道：白名单类型 + 白名单 reducer + scope + 是否公开。"""

    model_config = ConfigDict(extra="forbid")

    type: StateTypeName
    reducer: ReducerId
    scope: Literal["run", "thread"] = "run"
    public: bool = False
    default: Any = None


class ContextPolicy(BaseModel):
    """上下文截断策略引用（Q1 D2）；策略实体来自能力包。"""

    model_config = ConfigDict(extra="forbid")

    pack_ref: str | None = None
    max_chars: int | None = Field(default=None, ge=1)
    note: str | None = None


class NodeInstance(BaseModel):
    """节点实例：引用注册表里的零件。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    part: str
    version: int | None = None
    config: dict[str, Any] = Field(default_factory=dict)
    title: str | None = None


class LoopSpec(BaseModel):
    """有界环声明；`counter` 形如 `budget.<key>`。"""

    model_config = ConfigDict(extra="forbid")

    max_iterations: int = Field(ge=1, le=32)
    counter: str


class EdgeSpec(BaseModel):
    """静态 / 条件 / 循环边；`id` 必填且文档内唯一（Q1 D30）。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^e_[0-9a-f]{8}$")
    source: str
    target: str | None = None
    router: str | None = None
    routes: dict[str, str] | None = None
    loop: LoopSpec | None = None


class InterruptSpec(BaseModel):
    """中断声明；字典 key = node_id（Q1 D31）。"""

    model_config = ConfigDict(extra="forbid")

    payload_schema: str
    resume_schema: str


class RunLimits(BaseModel):
    """运行限额；上限引用 PlatformLimits，不写字面值（Q1 D24）。"""

    model_config = ConfigDict(extra="forbid")

    max_steps: int = Field(default=24, ge=1, le=PlatformLimits.MAX_STEPS)
    node_timeout_s: int = Field(default=60, ge=1, le=PlatformLimits.NODE_TIMEOUT_S)
    max_nodes: int = Field(default=32, ge=1, le=PlatformLimits.MAX_NODES)
    max_parallel: int = Field(default=4, ge=1, le=PlatformLimits.MAX_PARALLEL)
    max_tool_calls: int = Field(default=8, ge=1, le=PlatformLimits.MAX_TOOL_CALLS)


class RetrySpec(BaseModel):
    """可靠性档案里的重试参数；范围与零件 RetryPolicy 一致。"""

    model_config = ConfigDict(extra="forbid")

    max_attempts: int = Field(default=1, ge=1, le=4)
    backoff_ms: int = Field(default=0, ge=0, le=10_000)


class NodeReliability(BaseModel):
    """按节点覆盖的可靠性参数；未设置时回落 profile / 零件默认。"""

    model_config = ConfigDict(extra="forbid")

    timeout_s: int | None = Field(default=None, ge=1, le=PlatformLimits.NODE_TIMEOUT_S)
    retry: RetrySpec | None = None


class ReliabilityProfile(BaseModel):
    """图级可靠性档案；只放运行策略，不重复 limits/预算。"""

    model_config = ConfigDict(extra="forbid")

    profile: Literal["dev", "standard", "ops_high_risk", "batch"] = "standard"
    retry: RetrySpec | None = None
    idempotency: Literal["off", "preferred", "required"] = "preferred"
    approval_required_for: list[str] = Field(default_factory=list)
    redact: list[str] = Field(default_factory=list)
    node_overrides: dict[str, NodeReliability] = Field(default_factory=dict)


class StateSpec(BaseModel):
    """状态声明。"""

    model_config = ConfigDict(extra="forbid")

    channels: dict[str, ChannelSpec]


class UISpec(BaseModel):
    """画布投影；整个 `ui` 都不参与 config_hash（Q1 D4）。"""

    model_config = ConfigDict(extra="forbid")

    layout: dict[str, tuple[float, float]] = Field(default_factory=dict)
    template_id: str | None = None


class GraphDocument(BaseModel):
    """一张图的完整定义，自包含、可序列化。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    graph_id: str = Field(pattern=r"^[a-z][a-z0-9-]{0,63}$")
    revision: int = Field(ge=1)
    label: str = Field(min_length=1, max_length=120)

    state: StateSpec
    context: dict[str, ContextPolicy] = Field(default_factory=dict)
    nodes: list[NodeInstance]
    edges: list[EdgeSpec]
    interrupts: dict[str, InterruptSpec] = Field(default_factory=dict)
    packs: list[str] = Field(default_factory=list)
    requires_output_guard: bool = False
    ui: UISpec = Field(default_factory=UISpec)
    limits: RunLimits = Field(default_factory=RunLimits)
    reliability: ReliabilityProfile = Field(default_factory=ReliabilityProfile)

    @model_validator(mode="after")
    def _state_keys_must_not_collide_with_nodes(self) -> GraphDocument:
        """LangGraph 不允许节点 id 与状态键同名，提前给出可操作错误。"""
        channel_names = set(self.state.channels)
        conflicts = sorted(channel_names.intersection(node.id for node in self.nodes))
        if conflicts:
            names = "、".join(conflicts)
            raise ValueError(
                f"状态键与节点 id 重名：{names}。LangGraph 不允许同名；"
                f"请改状态键（例如 {conflicts[0]}_text）或节点 id。"
            )
        return self


CORE_CHANNEL_SPECS: dict[str, ChannelSpec] = {
    "messages": ChannelSpec(
        type="messages", reducer="add_messages", scope="thread", public=True
    ),
    "task": ChannelSpec(type="string", reducer="last_non_none", scope="run", public=True),
    "thread_id": ChannelSpec(
        type="string", reducer="last_non_none", scope="thread", public=False
    ),
    "status": ChannelSpec(
        type="string", reducer="replace", scope="run", public=True, default="pending"
    ),
    "warnings": ChannelSpec(
        type="list", reducer="append", scope="run", public=True, default=[]
    ),
}
