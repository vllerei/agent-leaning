"""注册表测试（Q1 D26 / D34 / D39）。"""

from __future__ import annotations

from types import MappingProxyType
from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeSpec, RetryPolicy, RouterSpec, UIProjection
from app.parts import registry as registry_module
from app.parts.registry import (
    DuplicatePartError,
    Registry,
    RegistryError,
    RegistrySealedError,
    UnknownPartError,
)
from app.parts.spec import register_node
from tests.conftest import fake_spec

SPECS: list[NodeSpec] = []


class MissingUiConfig(BaseModel):
    """缺 x-ui 声明的配置模型（D34 必须拒绝）。"""

    model_config = ConfigDict(extra="forbid")

    answer: str = "x"


class _SpecConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_s: int = Field(
        default=20,
        json_schema_extra={"x-ui": {"mode": "advanced", "widget": "slider", "order": 20}},
    )


def _spec_with(
    part_id: str,
    config_model: type[BaseModel],
    inputs: dict[str, Any] | None = None,
) -> NodeSpec:
    return NodeSpec(
        id=part_id,
        version=1,
        title=part_id,
        description="",
        inputs=inputs or {"messages": "messages"},
        outputs={},
        optional_inputs={},
        config_model=config_model,
        capabilities=frozenset({"generation"}),
        emits=(UIProjection(event="node_end"),),
        side_effects=frozenset({"llm"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(),
        factory=lambda config, runtime: fake_node_fn,
    )


async def fake_node_fn(state: Any, config: Any) -> dict[str, Any]:
    return {}


@register_node(_spec_with("collected", _SpecConfig))
async def collected_factory(config: Any, runtime: Any) -> dict[str, Any]:
    return {}


def test_registry_lists_a_fake_part(registry: Registry) -> None:
    """B0/S2 前置验收：注册表能列出零件。"""
    assert {spec.id for spec in registry.list_nodes()} == {
        "agent",
        "agent_team",
        "browser",
        "command",
        "file",
        "git",
        "goal_loop",
        "guard",
        "human",
        "mcp_tool",
        "memory_read",
        "memory_search",
        "memory_write",
        "model",
        "skill",
        "subagent",
        "terminal",
        "tool_executor",
    }
    assert registry.has_node("model", 1)


def test_three_registries_are_independent() -> None:
    """D26 验收：连续三个实例各自 replay，互不污染。"""
    instances = [Registry() for _ in range(3)]
    for instance in instances:
        instance.load_builtins()
    assert all(len(instance.list_reducers()) == 8 for instance in instances)

    instances[0].seal()
    assert instances[0].is_sealed and not instances[1].is_sealed
    instances[1].register_node(fake_spec("only_here"))
    assert instances[1].has_node("only_here")
    assert not instances[2].has_node("only_here")
    with pytest.raises(RegistrySealedError):
        instances[0].register_node(fake_spec("late"))


def test_load_builtins_is_idempotent() -> None:
    instance = Registry()
    first = instance.load_builtins()
    second = instance.load_builtins()
    assert first == second == {"nodes": 18, "routers": 4, "reducers": 8}


def test_builtin_parts_are_the_real_specs(registry: Registry) -> None:
    """Q3 落地后，内置目录里是真零件而不是夹具。"""
    # S12（Q11）加了 human 零件与 approval_decision 条件边
    assert {spec.id for spec in registry.list_nodes()} == {
        "agent",
        "agent_team",
        "browser",
        "command",
        "file",
        "git",
        "goal_loop",
        "guard",
        "human",
        "mcp_tool",
        "memory_read",
        "memory_search",
        "memory_write",
        "model",
        "skill",
        "subagent",
        "terminal",
        "tool_executor",
    }
    assert {spec.id for spec in registry.list_routers()} == {
        "approval_decision",
        "command_result",
        "next_action",
        "rule_result",
    }
    assert registry.node("model").title == "模型决策"


def test_duplicate_registration_fails(registry: Registry) -> None:
    with pytest.raises(DuplicatePartError):
        registry.register_node(fake_spec("model"))
    with pytest.raises(DuplicatePartError):
        registry.register_reducer(_reducer_spec("append"))
    with pytest.raises(DuplicatePartError):
        registry.register_router(_router_spec("next_action"))


def _reducer_spec(reducer_id: str):  # type: ignore[no-unannotated-returns]
    from app.contracts.parts import ReducerSpec

    return ReducerSpec(id=reducer_id, accepts=frozenset({"list"}), fn=lambda old, new: new)


def _router_spec(router_id: str) -> RouterSpec:
    from tests.conftest import fake_router_spec

    return fake_router_spec(router_id)


def test_version_resolution(registry: Registry) -> None:
    registry.register_node(fake_spec("model", 3))
    assert registry.node("model").version == 3
    assert registry.node("model", 1).version == 1
    with pytest.raises(UnknownPartError):
        registry.node("model", 99)
    with pytest.raises(UnknownPartError):
        registry.node("ghost")
    assert registry.versions("node", "model") == [1, 3]
    assert registry.versions("router", "next_action") == [1]
    with pytest.raises(UnknownPartError):
        registry.versions("reducer", "append")
    with pytest.raises(UnknownPartError):
        registry.versions("widget", "append")


def test_seal_blocks_all_registrations(registry: Registry) -> None:
    registry.seal()
    with pytest.raises(RegistrySealedError):
        registry.register_node(fake_spec("guard", 1))
    with pytest.raises(RegistrySealedError):
        registry.register_router(_router_spec("approval_decision"))
    with pytest.raises(RegistrySealedError):
        registry.register_reducer(_reducer_spec("tmp_reducer"))


def test_decorator_requires_matching_factory(registry: Registry) -> None:
    """D27 恢复的被删测试；D26 下语义为「装饰器必须把被装饰函数绑成 factory」。"""
    assert len(SPECS) == 1
    collected = SPECS[0]
    assert collected.id == "collected"
    assert collected.factory is collected_factory
    assert isinstance(collected.inputs, MappingProxyType)
    assert collected.inputs["messages"] == "messages"
    with pytest.raises(TypeError):
        collected.inputs["task"] = "string"  # type: ignore[index]

    registry.register_node(collected)
    assert registry.node("collected").factory is collected_factory


def test_missing_x_ui_is_rejected() -> None:
    with pytest.raises(RegistryError):

        @register_node(_spec_with("no_ui", MissingUiConfig))
        async def bad_factory(config: Any, runtime: Any) -> dict[str, Any]:
            return {}


def test_no_test_backdoor_in_production_module() -> None:
    """D26：生产模块不得留 reset_for_tests 后门。"""
    assert not hasattr(registry_module, "reset_for_tests")
    assert not hasattr(Registry, "reset_for_tests")
