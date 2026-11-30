"""内置 schema 注册表与最小实例校验（Q11 §2.1，S12）。

`InterruptSpec.payload_schema` / `resume_schema` 只是**名字**；S12 起它必须能解析到
一个真实 schema：能力包的 `schemas` 或这里的内置表（Q9 D118 推到的那一层）。

实例校验不引第三方 jsonschema：审批表单只用得到 object/required/enum/基本类型/
`additionalProperties:false` 这一小撮语义，手写反而能给出**字段级**中文错误，
422 直接可用（Q11 §2.1「拒绝未声明字段→422」）。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.contracts.channels import REACT_STEP_SCHEMA

APPROVAL_REQUEST_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["question", "decision_options"],
    "properties": {
        "question": {"type": "string", "maxLength": 500},
        "task": {"type": ["string", "null"], "maxLength": 2000},
        "pending_action": {"type": ["object", "null"]},
        "decision_options": {"type": "array", "items": {"enum": ["approved", "rejected"]}},
        "reason_hint": {"type": ["string", "null"], "maxLength": 500},
    },
}

APPROVAL_DECISION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decision"],
    "properties": {
        "decision": {"enum": ["approved", "rejected"]},
        "note": {"type": ["string", "null"], "maxLength": 500},
    },
}

BUILTIN_SCHEMAS: dict[str, dict[str, Any]] = {
    "react_step": REACT_STEP_SCHEMA,
    "approval_request": APPROVAL_REQUEST_SCHEMA,
    "approval_decision": APPROVAL_DECISION_SCHEMA,
}

_TYPE_CHECKS: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "object": (dict,),
    "array": (list,),
    "null": (type(None),),
}


def pack_schema_bodies(packs: Mapping[str, Any] | None) -> dict[str, Any]:
    """输出：`{"<slug>.<name>": 本体}`（D154：包里存的就是本体，运行期与表单直接用它）。

    D131 时代这里只能给"引用+占位"，运行期解析不到就走 fail closed（G11）。
    本体入库后那条拒绝路径自然解除——不用再保守拒绝一个其实能校验的回执。
    """
    bodies: dict[str, Any] = {}
    for slug, pack in (packs or {}).items():
        for name, definition in (getattr(pack, "schemas", None) or {}).items():
            if hasattr(definition, "model_dump"):
                definition = definition.model_dump(mode="json", by_alias=True, exclude_none=True)
            bodies[f"{slug}.{name}"] = definition
    return bodies


def resolve_schema(name: str | None, pack_schemas: dict[str, Any] | None = None) -> dict | None:
    """输出：schema 本体；解析不到返回 None（调用方出 REF_NOT_FOUND，不静默放行）。"""
    if not name:
        return None
    if name in BUILTIN_SCHEMAS:
        return BUILTIN_SCHEMAS[name]
    pack_entry = (pack_schemas or {}).get(name)
    if isinstance(pack_entry, dict):
        return pack_entry
    return None


def is_unresolved(schema: Any) -> bool:
    """输出：这份"本体"其实是旧引用迁移来的占位（D158）？

    占位本体形状合法（`{"type":"object"}`），拿它去校验等于不校验——所以能读、能导出，
    但**不能**当成"已经校验过"。判定看 `x-unresolved` 而不是看内容空不空：包作者自己写的
    空对象 schema 是他的选择，占位不是。

    两种拼法都要认：`pack_schema_bodies`/导出按别名（`x-unresolved`）落，
    而 `GET /api/packs/{slug}` 直接 `model_dump` 出来是 Python 名（`x_unresolved`）。
    只认一种的话，界面上"其实没有本体"这件事就会在某一路上悄悄消失。
    """
    if schema is None:
        return False
    if isinstance(schema, Mapping):
        return bool(schema.get("x-unresolved") or schema.get("x_unresolved"))
    return bool(getattr(schema, "x_unresolved", False))


def unresolved_message(name: str) -> str:
    """输出：给 422 / node_error 的固定说法，点名"引用形式没有本体"。"""
    return (
        f"schema「{name}」来自旧引用形式，包内没有本体（x-unresolved），"
        "拒绝用它校验审批回执；请在新包里写 JSON Schema 本体"
    )


def validate_instance(schema: dict[str, Any], value: Any) -> list[str]:
    """输出：字段级错误列表（空列表即通过）。路径形如 `note`、`decision_options[0]`。"""
    errors: list[str] = []
    _check(schema, value, "", errors)
    return errors


def _type_name(types: Any) -> str:
    if isinstance(types, str):
        return types
    return "/".join(str(item) for item in (types or []))


def _check(node: dict[str, Any], value: Any, path: str, errors: list[str]) -> None:
    # 路径相对载荷本身：根层字段就是 `decision`，前端据此把错误贴回对应输入框；
    # 只有"整个载荷"这一级没有名字，报出来写作「载荷」。
    display = path or "载荷"
    expected = node.get("type")
    if expected is not None:
        names = expected if isinstance(expected, list) else [expected]
        if not any(isinstance(value, _TYPE_CHECKS.get(str(name), (object,))) for name in names):
            errors.append(f"{display} 类型应为 {_type_name(names)}，实际是 {type(value).__name__}")
            return

    allowed = node.get("enum")
    if allowed is not None and value not in allowed:
        errors.append(f"{display} 只能是 {list(allowed)} 之一，收到 {value!r}")
        return

    if isinstance(value, dict):
        properties: dict[str, Any] = dict(node.get("properties") or {})
        at = lambda key: f"{path}.{key}" if path else key  # noqa: E731 - 三处共用一条路径规则
        for required in node.get("required") or []:
            if required not in value or value[required] is None:
                errors.append(f"{at(required)} 必填")
        if node.get("additionalProperties") is False:
            for key in value:
                if key not in properties:
                    errors.append(f"{at(key)} 未在该 schema 中声明（不接受额外字段）")
        for key, sub_schema in properties.items():
            if key in value and value[key] is not None and isinstance(sub_schema, dict):
                _check(sub_schema, value[key], at(key), errors)
        return

    if isinstance(value, list):
        items = node.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(value):
                _check(items, item, f"{display}[{index}]", errors)


__all__ = [
    "APPROVAL_DECISION_SCHEMA",
    "APPROVAL_REQUEST_SCHEMA",
    "BUILTIN_SCHEMAS",
    "pack_schema_bodies",
    "resolve_schema",
    "validate_instance",
]
