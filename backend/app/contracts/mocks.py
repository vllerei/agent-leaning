"""Mock 契约（Q1 §5.7、D43）。"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

MockSource = Literal["generated", "scripted", "recorded"]


class MockNodeAction(BaseModel):
    """指定某个 model 节点这次的分支。"""

    model_config = ConfigDict(extra="forbid")

    action: Literal["tool", "final", "text"]
    tool: str | None = None
    args: dict[str, Any] = Field(default_factory=dict)
    text: str | None = None


class FaultSpec(BaseModel):
    """故障注入声明；非法组合在 API 边界即 422（Q1 D43）。"""

    model_config = ConfigDict(extra="forbid")

    target: str
    mode: Literal["raise", "timeout", "empty", "malformed", "partial", "slow", "resume"]
    at_call: int = Field(default=1, ge=1)
    error: str | None = None
    answers: list[Any] | None = None
    delay_ms: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _require_mode_fields(self) -> FaultSpec:
        """校验 mode 与必填参数配对；异常：缺必填时抛 ``ValueError``。"""
        if self.mode == "raise" and not self.error:
            raise ValueError("fault mode=raise 必须提供 error")
        if self.mode == "partial" and not self.answers:
            raise ValueError("fault mode=partial 必须提供 answers")
        if self.mode == "slow" and self.delay_ms is None:
            raise ValueError("fault mode=slow 必须提供 delay_ms")
        return self


class MockScript(BaseModel):
    """一次运行的 Mock 覆盖。"""

    model_config = ConfigDict(extra="forbid")

    nodes: dict[str, MockNodeAction] = Field(default_factory=dict)
    tools: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    faults: list[FaultSpec] = Field(default_factory=list)
    context_overrides: dict[str, Any] = Field(default_factory=dict)
    pacing_ms: int = Field(default=0, ge=0, le=5000)
