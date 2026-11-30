"""reducer 白名单与语义测试（Q1 D1 / D7）。"""

from __future__ import annotations

import importlib

import pytest
from langchain_core.messages import HumanMessage, RemoveMessage

from app.contracts.graph_document import StateTypeName
from app.parts.reducers.builtin import ALL_STATE_TYPES, ReducerTypeError
from app.parts.registry import Registry, UnknownPartError

EXPECTED_ACCEPTS: dict[str, frozenset[StateTypeName]] = {
    "replace": ALL_STATE_TYPES,
    "last_non_none": ALL_STATE_TYPES,
    "append": frozenset({"list"}),
    "add_messages": frozenset({"messages"}),
    "merge": frozenset({"object"}),
    "max": frozenset({"number"}),
    "min": frozenset({"number"}),
    "sum": frozenset({"number"}),
}


def test_builtin_reducers_are_the_single_source_of_truth(registry: Registry) -> None:
    listed = {spec.id: spec.accepts for spec in registry.list_reducers()}
    assert listed == EXPECTED_ACCEPTS
    assert len(listed) == 8
    assert registry.accepts("append") == frozenset({"list"})


def test_bypass_whitelist_table_is_gone() -> None:
    """D1：旁路表与 is_allowed() 已删除，模块不应再存在。"""
    with pytest.raises(ModuleNotFoundError):
        importlib.import_module("app.parts.reducers.registry")


@pytest.mark.parametrize(
    ("name", "old", "new", "expected"),
    [
        ("replace", "a", "b", "b"),
        ("replace", {"x": 1}, {"y": 2}, {"y": 2}),
        ("replace", [1], None, None),
        ("last_non_none", "a", None, "a"),
        ("last_non_none", None, "b", "b"),
    ],
)
def test_replace_and_last_non_none(
    registry: Registry, name: str, old: object, new: object, expected: object
) -> None:
    assert registry.reducer(name).fn(old, new) == expected


def test_append_only_accepts_lists(registry: Registry) -> None:
    append = registry.reducer("append").fn
    assert append([], [1, 2]) == [1, 2]
    assert append([1], [2, 3]) == [1, 2, 3]
    assert append(None, ["x"]) == ["x"]
    assert append([1], None) == [1]
    with pytest.raises(ReducerTypeError):
        append([1], 2)
    with pytest.raises(ReducerTypeError):
        append("scalar", [1])


def test_append_no_longer_accepts_messages(registry: Registry) -> None:
    """D7 / P1-8：messages 只能由 add_messages 写。"""
    assert "messages" not in registry.reducer("append").accepts


def test_add_messages_delegates_to_langgraph(registry: Registry) -> None:
    add_messages = registry.reducer("add_messages").fn
    merged = add_messages(
        [HumanMessage(id="m1", content="a")],
        [HumanMessage(id="m1", content="b"), HumanMessage(id="m2", content="c")],
    )
    assert [message.content for message in merged] == ["b", "c"]

    removed = add_messages(merged, [RemoveMessage(id="m2")])
    assert [message.id for message in removed] == ["m1"]


def test_merge_is_shallow(registry: Registry) -> None:
    merge = registry.reducer("merge").fn
    assert merge({"a": 1, "b": {"c": 1}}, {"b": {"d": 2}}) == {"a": 1, "b": {"d": 2}}
    assert merge(None, {"a": 1}) == {"a": 1}
    with pytest.raises(ReducerTypeError):
        merge({"a": 1}, ["not-a-mapping"])


def test_numeric_reducers(registry: Registry) -> None:
    assert registry.reducer("max").fn(3, 7) == 7
    assert registry.reducer("max").fn(None, 7) == 7
    assert registry.reducer("min").fn(3, 7) == 3
    assert registry.reducer("sum").fn(1, 2) == 3
    assert registry.reducer("sum").fn(1, None) == 1


def test_unknown_reducer_lookup_fails(registry: Registry) -> None:
    with pytest.raises(UnknownPartError):
        registry.reducer("custom_reducer")
    with pytest.raises(UnknownPartError):
        registry.accepts("custom_reducer")
