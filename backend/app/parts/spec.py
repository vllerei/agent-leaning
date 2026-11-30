"""收集期装饰器（Q1 D26 / D34 / D39 + Q3 §2.3）。

装饰器只做三件事：把被装饰对象绑进 spec、执行实例无关的校验、追加进**被装饰模块的
模块级 `SPECS` 列表**。真正的注册由 `Registry.load_builtins()` 显式 replay 完成。

x-ui 校验（Q3-3 / Q3-4）：把 config schema 交给 `JsonSchema.model_validate()`，
再递归检查每个可达 property 都带 `x-ui`。`mode`/`widget`/`order`/`group`/`help`
的类型与 `extra="forbid"` **全部由 `XUi` 模型承担**，本模块不再持有任何枚举副本。
"""

from __future__ import annotations

import dataclasses
import logging
import sys
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import Any

from pydantic import BaseModel, ValidationError

from app.contracts.graph_document import StateTypeName
from app.contracts.json_schema import JsonSchema
from app.contracts.parts import NodeFactory, NodeSpec, ReducerSpec, RouterSpec
from app.parts.registry import RegistryError

logger = logging.getLogger("app.parts.spec")

_SPECS_ATTR = "SPECS"


def _frozen_mapping(value: Mapping[str, StateTypeName]) -> Mapping[str, StateTypeName]:
    return MappingProxyType(dict(value))


def _ref_name(ref: str) -> str:
    """`#/$defs/Leaf` -> `Leaf`。"""
    return ref.rsplit("/", 1)[-1]


def _reachable_properties(schema: JsonSchema) -> list[tuple[str, JsonSchema]]:
    """递归收集需要 x-ui 的 property 节点（Q3-4）。

    覆盖嵌套 `properties`、`items`、`prefixItems`、作为 schema 的 `additionalProperties`、
    `oneOf`/`anyOf`/`allOf` 分支、`not`，以及被 `$ref` 实际引用到的 `$defs` 定义；
    `$defs` 中未被引用的定义跳过（Q3 §2.3 的边界说明），同一一定义只展开一次。
    """
    defs = schema.defs or {}
    found: list[tuple[str, JsonSchema]] = []
    expanded: set[str] = set()

    def resolve(node: JsonSchema) -> JsonSchema | None:
        if node.ref is None:
            return node
        name = _ref_name(node.ref)
        target = defs.get(name)
        if target is None:
            logger.debug("x-ui 校验跳过未定义的 $ref：%s", node.ref)
            return None
        if name in expanded:
            return None
        expanded.add(name)
        return target

    def walk(node: JsonSchema, path: str) -> None:
        prefix = f"{path}." if path else ""
        target = resolve(node)
        if target is None:
            return
        for name, sub in (target.properties or {}).items():
            child = f"{prefix}{name}"
            found.append((child, sub))
            walk(sub, child)
        if target.items is not None:
            walk(target.items, f"{prefix}<items>")
        for index, sub in enumerate(target.prefix_items or ()):
            walk(sub, f"{prefix}<items[{index}]>")
        if isinstance(target.additional_properties, JsonSchema):
            walk(target.additional_properties, f"{prefix}<additionalProperties>")
        for group in (target.one_of, target.any_of, target.all_of):
            for sub in group or ():
                walk(sub, path)
        if target.not_ is not None:
            walk(target.not_, path)

    walk(schema, "")
    return found


def _validate_x_ui(
    spec_id: str, version: int, config_model: type[BaseModel] | None
) -> None:
    """校验 config schema 结构与每个字段的 x-ui；异常：不合法抛 ``RegistryError``（Q3-3）。"""
    if config_model is None:
        return
    label = f"{spec_id}@{version}"
    try:
        schema = JsonSchema.model_validate(config_model.model_json_schema())
    except ValidationError as exc:
        raise RegistryError(f"零件 {label} 的 config schema 无法解析：{exc}") from exc
    for path, node in _reachable_properties(schema):
        if node.x_ui is None:
            raise RegistryError(f"零件 {label} 字段 {path} 缺少 x-ui 声明（Q3 §2.3）")


def _collect(spec: Any, target: Callable[..., Any]) -> None:
    """把 spec 追加到被装饰函数所属模块的 `SPECS`；异常：模块不可得时抛 ``RegistryError``。"""
    module = sys.modules.get(getattr(target, "__module__", ""))
    if module is None:
        raise RegistryError(f"无法定位收集模块：{getattr(target, '__module__', None)!r}")
    specs = getattr(module, _SPECS_ATTR, None)
    if specs is None:
        specs = []
        setattr(module, _SPECS_ATTR, specs)
    specs.append(spec)


def register_node(spec: NodeSpec) -> Callable[[NodeFactory], NodeFactory]:
    """收集节点零件工厂；输出：原工厂函数；异常：x-ui 不合法抛 ``RegistryError``。"""

    def decorator(factory: NodeFactory) -> NodeFactory:
        bound = dataclasses.replace(
            spec,
            factory=factory,
            inputs=_frozen_mapping(spec.inputs),
            outputs=_frozen_mapping(spec.outputs),
            optional_inputs=_frozen_mapping(spec.optional_inputs),
        )
        _validate_x_ui(bound.id, bound.version, bound.config_model)
        _collect(bound, factory)
        return factory

    return decorator


def register_router(spec: RouterSpec) -> Callable[[Any], Any]:
    """收集条件边函数；`config_model` 同样纳入 x-ui 校验（Q3-4）；异常：``RegistryError``。"""

    def decorator(fn: Any) -> Any:
        _validate_x_ui(spec.id, spec.version, spec.config_model)
        _collect(dataclasses.replace(spec, fn=fn), fn)
        return fn

    return decorator


def register_reducer(spec: ReducerSpec) -> Callable[[Any], Any]:
    """收集 reducer；异常：``RegistryError``（x-ui 不适用，仅做绑定）。"""

    def decorator(fn: Any) -> Any:
        _collect(dataclasses.replace(spec, fn=fn), fn)
        return fn

    return decorator


__all__ = [
    "NodeSpec",
    "ReducerSpec",
    "RouterSpec",
    "register_node",
    "register_reducer",
    "register_router",
]
