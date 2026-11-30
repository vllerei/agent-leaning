"""事件信封与 payload 形状（Q1 §5.4：15 字段顺序冻结）。"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.errors import RunErrorCode
from app.contracts.limits import PlatformLimits

EventType = Literal[
    "run_start",
    "run_end",
    "node_start",
    "node_end",
    "node_error",
    "token",
    "tool_call",
    "tool_result",
    "route_decision",
    "state_delta",
    "guard_result",
    "interrupt",
    "resume",
    "mock_generated",
    "log",
]

EVENT_TYPES: frozenset[str] = frozenset(
    {
        "run_start",
        "run_end",
        "node_start",
        "node_end",
        "node_error",
        "token",
        "tool_call",
        "tool_result",
        "route_decision",
        "state_delta",
        "guard_result",
        "interrupt",
        "resume",
        "mock_generated",
        "log",
    }
)

ENVELOPE_FIELDS: tuple[str, ...] = (
    "run_id",
    "seq",
    "ts",
    "span_id",
    "node_id",
    "part_id",
    "part_version",
    "attempt",
    "iteration",
    "revision_round",
    "parent_span_id",
    "event",
    "status",
    "mock",
    "payload",
)

PREVIEW_LIMIT_BYTES = PlatformLimits.PREVIEW_LIMIT_BYTES


class RunEvent(BaseModel):
    """一次运行内的事件；`seq` 每 run 从 1 单调递增。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    seq: int = Field(ge=1)
    ts: datetime
    span_id: str | None = None
    node_id: str | None = None
    part_id: str | None = None
    part_version: int | None = None
    attempt: int = Field(default=1, ge=1)
    iteration: int = Field(default=1, ge=1)
    revision_round: int = Field(default=1, ge=1)
    parent_span_id: str | None = None
    event: EventType
    status: str | None = None
    mock: bool = False
    payload: dict[str, Any] = Field(default_factory=dict)


class RunStartPayload(TypedDict):
    """`run_start`。"""

    mode: str
    graph_id: str
    revision: int
    input_preview: str


class NodeStartPayload(TypedDict):
    """`node_start`：inputs 预览，单字段按 PREVIEW_LIMIT_BYTES 截断。"""

    inputs: dict[str, str]


class StateDeltaChange(TypedDict):
    """`state_delta` 的单通道变化；`writer` 可为节点 id 或 `compiler:loop`。"""

    before: Any
    after: Any
    writer: str | None


class StateDeltaPayload(TypedDict):
    """`state_delta`。"""

    changes: dict[str, StateDeltaChange]
    truncated: bool


class RouteAlternative(TypedDict):
    """`route_decision` 的未走分支。"""

    label: str
    score: float | None


class RouteDecisionPayload(TypedDict):
    """`route_decision`。"""

    router: str
    label: str
    reason: str | None
    alternatives: list[RouteAlternative]


class ToolCallPayload(TypedDict):
    """`tool_call`。"""

    call_id: str
    tool: str
    args: dict[str, Any]


class ToolResultPayload(TypedDict):
    """`tool_result`：Mock 模式 `duration_ms` 恒为 None（Q1 D25）。"""

    call_id: str
    tool: str
    ok: bool
    result: Any
    error: str | None
    duration_ms: int | None


class GuardResultPayload(TypedDict):
    """`guard_result`。"""

    ok: bool
    issues: list[dict[str, str]]


class InterruptPayload(TypedDict):
    """`interrupt`：`node_id` 来自 GraphDocument.interrupts 的 key（Q1 D31）。"""

    interrupt_id: str
    node_id: str
    schema: dict[str, Any]
    payload: dict[str, Any]


class ResumePayload(TypedDict):
    """`resume`。"""

    interrupt_id: str
    payload: dict[str, Any]


class MockGeneratedPayload(TypedDict):
    """`mock_generated`。"""

    source: Literal["generated", "scripted", "recorded"]
    node_id: str
    seed: str


class NodeEndPayload(TypedDict):
    """`node_end`：Mock 模式 `duration_ms` 恒为 None。"""

    duration_ms: int | None
    outputs: dict[str, str]


class NodeErrorPayload(TypedDict):
    """`node_error`：`error_code` 取运行期码表。"""

    error_code: RunErrorCode
    error_type: str
    message: str
    error_policy: str


class TokenPayload(TypedDict):
    """`token`。"""

    text: str


class LogPayload(TypedDict):
    """`log`。"""

    level: str
    message: str


class RunEndPayload(TypedDict):
    """`run_end`：Mock 模式 `duration_ms` 恒为 None。

    `usage` 只在真实模式且运行器拿到了用量时出现；Mock 不产生 token 账单，
    所以用 `NotRequired`，不逼着 Mock 编一个 0 出来。
    """

    status: str
    duration_ms: int | None
    warning_count: int
    usage: NotRequired[dict[str, Any]]
