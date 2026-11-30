"""零件契约（Q1 §5.2、D3/D39）。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.events import EventType
from app.contracts.graph_document import StateTypeName as StateType

if TYPE_CHECKING:
    from langchain_core.runnables import RunnableConfig

    from app.parts.runtime import Runtime

type NodeFn = Callable[[Mapping[str, Any], "RunnableConfig"], Awaitable[dict[str, Any]]]
# Q6 D76：首参是 Any——工厂按零件自己的 config 模型签名（Q1 §6.1 的写法），
# 具体性由 `config_model.model_validate` 在装配期负责，不靠这层类型收窄。
type NodeFactory = Callable[[Any, "Runtime"], NodeFn]

ErrorPolicyName = Literal["raise", "fallback", "degrade", "skip"]


class UIProjection(BaseModel):
    """零件对外声明的事件投影；`event` 必须是已冻结的事件类型（Q1 D39）。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    event: EventType
    fields: tuple[str, ...] = ()
    mode: Literal["replace", "append", "delta"] = "replace"


class ErrorPolicy(BaseModel):
    """错误策略（Q1 D3）：不承载重试。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    policy: ErrorPolicyName = "raise"
    fallback_node: str | None = None
    fallback_value: Any = None


class RetryPolicy(BaseModel):
    """重试策略（Q1 D3）：驱动 `RunEvent.attempt`。"""

    model_config = ConfigDict(extra="forbid", frozen=True)

    max_attempts: int = Field(default=1, ge=1, le=4)
    backoff_ms: int = Field(default=0, ge=0, le=10_000)


@dataclass(frozen=True)
class NodeSpec:
    """一个零件对外的机器可读契约。"""

    id: str
    version: int
    title: str
    description: str
    inputs: Mapping[str, StateType]
    outputs: Mapping[str, StateType]
    optional_inputs: Mapping[str, StateType]
    config_model: type[BaseModel]
    capabilities: frozenset[str]
    emits: tuple[UIProjection, ...]
    side_effects: frozenset[str]
    error_policy: ErrorPolicy
    retry_policy: RetryPolicy
    factory: NodeFactory


@dataclass(frozen=True)
class RouterSpec:
    """条件边函数契约；`title` / `description` 由零件自己声明（Q2-2），投影层不再造数据。"""

    id: str
    version: int
    title: str
    description: str
    labels: frozenset[str]
    config_model: type[BaseModel] | None
    fn: Callable[[Mapping[str, Any], Any], str]


@dataclass(frozen=True)
class ReducerSpec:
    """白名单 reducer 契约；`accepts` 是唯一的类型白名单（Q1 D1）。"""

    id: str
    accepts: frozenset[StateType]
    fn: Callable[[Any, Any], Any]


__all__ = [
    "ErrorPolicy",
    "ErrorPolicyName",
    "NodeFactory",
    "NodeFn",
    "NodeSpec",
    "ReducerSpec",
    "RetryPolicy",
    "RouterSpec",
    "StateType",
    "UIProjection",
]
