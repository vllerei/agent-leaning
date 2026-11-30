"""白名单 reducer 实现（Q1 §6.3、D1/D7）。

`SPECS` 是唯一真相源：`accepts` 表达允许的状态类型，不再有旁路白名单表。
`append` 只接受 list；`add_messages` 委托 LangGraph 官方实现。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from langgraph.graph.message import add_messages as _langgraph_add_messages

from app.contracts.graph_document import StateTypeName
from app.contracts.parts import ReducerSpec

ALL_STATE_TYPES: frozenset[StateTypeName] = frozenset(
    {"string", "number", "boolean", "object", "list", "messages"}
)
NUMERIC: frozenset[StateTypeName] = frozenset({"number"})


class ReducerTypeError(TypeError):
    """reducer 收到不符合 accepts 的值（Q1 D40 的 `REDUCER_TYPE_MISMATCH` 来源）。"""


def replace(old: Any, new: Any) -> Any:
    """新值覆盖。"""
    return new


def append(old: Any, new: Any) -> list[Any]:
    """list 追加；标量输入抛 ``ReducerTypeError``（Q1 D7）。"""
    if old is not None and not isinstance(old, list):
        raise ReducerTypeError(f"append 的 old 必须是 list，收到 {type(old).__name__}")
    if new is None:
        return list(old) if old else []
    if not isinstance(new, list):
        raise ReducerTypeError(f"append 的 new 必须是 list，收到 {type(new).__name__}")
    return list(old or []) + list(new)


def add_messages(old: Any, new: Any) -> list[Any]:
    """messages 追加，委托 LangGraph 官方实现（含按 id 去重与 RemoveMessage）。"""
    return list(_langgraph_add_messages(list(old or []), list(new or [])))


def merge(old: Any, new: Any) -> dict[str, Any]:
    """dict 浅合并，只允许 object。"""
    result: dict[str, Any] = dict(old) if isinstance(old, Mapping) else {}
    if isinstance(new, Mapping):
        result.update(new)
    elif new is not None:
        raise ReducerTypeError(f"merge 只接受 mapping，收到 {type(new).__name__}")
    return result


def maximum(old: Any, new: Any) -> Any:
    """数值取极大。"""
    if old is None:
        return new
    if new is None:
        return old
    return max(old, new)


def minimum(old: Any, new: Any) -> Any:
    """数值取极小。"""
    if old is None:
        return new
    if new is None:
        return old
    return min(old, new)


def sum_values(old: Any, new: Any) -> Any:
    """数值累加。"""
    if old is None:
        return new
    if new is None:
        return old
    return old + new


def last_non_none(old: Any, new: Any) -> Any:
    """新值非 None 才覆盖。"""
    return old if new is None else new


SPECS: list[ReducerSpec] = [
    ReducerSpec(id="replace", accepts=ALL_STATE_TYPES, fn=replace),
    ReducerSpec(id="last_non_none", accepts=ALL_STATE_TYPES, fn=last_non_none),
    ReducerSpec(id="append", accepts=frozenset({"list"}), fn=append),
    ReducerSpec(id="add_messages", accepts=frozenset({"messages"}), fn=add_messages),
    ReducerSpec(id="merge", accepts=frozenset({"object"}), fn=merge),
    ReducerSpec(id="max", accepts=NUMERIC, fn=maximum),
    ReducerSpec(id="min", accepts=NUMERIC, fn=minimum),
    ReducerSpec(id="sum", accepts=NUMERIC, fn=sum_values),
]
