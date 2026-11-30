"""领域规则契约（M5 Rule Part）。

规则是**数据**：表达式是白名单 AST，不是 Python 字符串；求值器只认固定函数集。
这样规则可测试、可版本化、可导出，也不会变成任意代码执行入口。
"""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RuleKind = Literal["input", "route", "tool", "output", "approval", "budget"]
RuleExpect = Literal["pass", "fail"]


class RuleFixture(BaseModel):
    """一条规则用例：给定 state，期望 pass/fail（或期望的 route label）。"""

    model_config = ConfigDict(extra="forbid")

    name: str
    state: dict[str, Any] = Field(default_factory=dict)
    expect: RuleExpect | str = "pass"
    note: str = ""


class RuleDef(BaseModel):
    """一条可执行规则；`expr` 是白名单 AST。"""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    version: int = Field(default=1, ge=1)
    kind: RuleKind = "output"
    title: str = ""
    description: str = ""
    expr: dict[str, Any] = Field(default_factory=dict)
    on_fail: Literal["route", "revise", "block", "warn"] = "block"
    message: str = ""
    fixtures: list[RuleFixture] = Field(default_factory=list)
