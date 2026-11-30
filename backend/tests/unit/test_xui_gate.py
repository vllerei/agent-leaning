"""x-ui 注册期闸门测试（Q3 §2.3 / W2、W3）。"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeSpec, RetryPolicy, RouterSpec, UIProjection
from app.parts import spec as spec_module
from app.parts.registry import Registry, RegistryError
from app.parts.spec import register_node, register_router


class OrderIsString(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retry_s: int = Field(
        default=1,
        json_schema_extra={"x-ui": {"mode": "simple", "widget": "slider", "order": "10"}},
    )


class UnknownUiKey(BaseModel):
    model_config = ConfigDict(extra="forbid")

    retry_s: int = Field(
        default=1,
        json_schema_extra={
            "x-ui": {"mode": "simple", "widget": "slider", "order": 10, "foo": "bar"}
        },
    )


class LeafMissingUi(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = "a"


class NestedWithoutUi(BaseModel):
    model_config = ConfigDict(extra="forbid")

    leaf: LeafMissingUi = Field(
        default_factory=LeafMissingUi,
        json_schema_extra={"x-ui": {"mode": "advanced", "widget": "json", "order": 10}},
    )


class RouterConfigMissingUi(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: float = 0.5


class RouterConfigWithUi(BaseModel):
    model_config = ConfigDict(extra="forbid")

    threshold: float = Field(
        default=0.5,
        json_schema_extra={"x-ui": {"mode": "simple", "widget": "slider", "order": 10}},
    )


def _node_spec(part_id: str, config_model: type[BaseModel]) -> NodeSpec:
    return NodeSpec(
        id=part_id,
        version=1,
        title=part_id,
        description="",
        inputs={},
        outputs={},
        optional_inputs={},
        config_model=config_model,
        capabilities=frozenset(),
        emits=(UIProjection(event="node_end"),),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(),
        factory=_factory,
    )


def _factory(config: Any, runtime: Any) -> Any:
    return None


@pytest.mark.parametrize(
    ("part_id", "config_model", "needle"),
    [
        ("order_string", OrderIsString, "无法解析"),
        ("unknown_ui_key", UnknownUiKey, "无法解析"),
        ("nested_missing_ui", NestedWithoutUi, "leaf.code"),
    ],
)
def test_gate_rejects_bad_x_ui(
    part_id: str, config_model: type[BaseModel], needle: str
) -> None:
    """W2 前三例：order 类型错 / x-ui 未知键 / 嵌套子字段缺 x-ui，都在注册期失败。"""
    with pytest.raises(RegistryError) as caught:
        register_node(_node_spec(part_id, config_model))(_factory)
    assert needle in str(caught.value)


def test_gate_rejects_router_config_without_ui() -> None:
    """W2 第四例：`RouterSpec.config_model` 同样纳入校验（Q3-4）。"""
    router = RouterSpec(
        id="bad_router",
        version=1,
        title="坏路由",
        description="",
        labels=frozenset({"a"}),
        config_model=RouterConfigMissingUi,
        fn=lambda state, config: "a",
    )
    with pytest.raises(RegistryError):
        register_router(router)(lambda state, config: "a")


def test_gate_accepts_router_config_with_ui() -> None:
    router = RouterSpec(
        id="good_router",
        version=1,
        title="好路由",
        description="",
        labels=frozenset({"a"}),
        config_model=RouterConfigWithUi,
        fn=lambda state, config: "a",
    )
    register_router(router)(lambda state, config: "a")


def test_manual_enums_are_gone() -> None:
    """W3：手工枚举副本必须彻底删除（Q3-3）。"""
    assert not hasattr(spec_module, "X_UI_MODES")
    assert not hasattr(spec_module, "X_UI_WIDGETS")
    assert "X_UI_MODES" not in spec_module.__all__
    assert "X_UI_WIDGETS" not in spec_module.__all__


def test_builtin_parts_pass_the_gate() -> None:
    """真零件的 x-ui 全部合法，否则 load_builtins 会在导入期失败。"""
    registry = Registry()
    registry.load_builtins()
    assert registry.counts()["nodes"] == 18
