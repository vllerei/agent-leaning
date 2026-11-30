"""schema -> 确定性样例（Q1 §9.2）。

随机性**只来自 seed 派生的 `random.Random`**，禁止使用全局 random；递归深度上限 6，
超出或关键字白名单之外一律 ``MockMissingError``（运行期 `MOCK_MISSING`），
绝不静默去调真实模型（Q1 §10.6 沙箱安全底线）。
"""

from __future__ import annotations

import random
import string
from typing import Any

from app.contracts.errors import RunErrorCode

MAX_DEPTH = 6
_WORD_CHARS = string.ascii_lowercase

_MISSING_HINT = (
    "Mock 生成器无法从该 schema 产出样例：请补 mock_script.nodes[node]、"
    "检查 schema 是否在白名单关键字内，或改用已声明的输出 schema"
)


class MockMissingError(RuntimeError):
    """缺 Mock 数据；携带运行期错误码 `MOCK_MISSING`。"""

    code = RunErrorCode.MOCK_MISSING

    def __init__(self, message: str) -> None:
        super().__init__(f"{message}（{_MISSING_HINT}）")


def rng_for(*, scenario_hash: str, node_id: str, input_hash: str, attempt: int) -> random.Random:
    """输出：由 seed 派生的随机源；异常：无（seed 公式见 Q1 §10.1）。"""
    from app.compiler.document import mock_seed

    seed = mock_seed(
        scenario_hash_value=scenario_hash,
        node_id=node_id,
        input_hash_value=input_hash,
        attempt=attempt,
    )
    return random.Random(seed)


def _word(rng: random.Random, *, prefix: str = "sample", size: int = 8) -> str:
    return f"{prefix}-{''.join(rng.choice(_WORD_CHARS) for _ in range(size))}"


def _resolve(schema: Any, defs: dict[str, Any]) -> dict[str, Any]:
    """把 `$ref` 解引用成定义本体；未知引用报 ``MockMissingError``。"""
    if not isinstance(schema, dict):
        raise MockMissingError(f"schema 节点不是 mapping：{schema!r}")
    ref = schema.get("$ref")
    if isinstance(ref, str):
        name = ref.rsplit("/", 1)[-1]
        target = defs.get(name)
        if not isinstance(target, dict):
            raise MockMissingError(f"$ref 指向不存在的定义：{ref}")
        merged = dict(target)
        merged.update({key: value for key, value in schema.items() if key != "$ref"})
        return merged
    return schema


def generate(
    schema: Any,
    rng: random.Random,
    *,
    defs: dict[str, Any] | None = None,
    depth: int = 0,
) -> Any:
    """按 schema 产确定性样例；异常：无法生成抛 ``MockMissingError``。"""
    if depth > MAX_DEPTH:
        raise MockMissingError(f"schema 递归超过深度上限 {MAX_DEPTH}")
    if schema is True:
        return _word(rng)
    if schema is False or schema == {"not": {}}:
        raise MockMissingError("schema 为 False，无法构造任何样例")
    if not isinstance(schema, dict):
        raise MockMissingError(f"schema 节点类型不支持：{schema!r}")

    known_defs = dict(schema.get("$defs") or {})
    known_defs.update(defs or {})
    node = _resolve(schema, known_defs)

    enum = node.get("enum")
    if isinstance(enum, list) and enum:
        return enum[rng.randrange(len(enum))]
    if "const" in node:
        return node["const"]

    for keyword in ("oneOf", "anyOf"):
        branches = node.get(keyword)
        if isinstance(branches, list) and branches:
            picked = branches[rng.randrange(len(branches))]
            return generate(picked, rng, defs=known_defs, depth=depth + 1)

    all_of = node.get("allOf")
    if isinstance(all_of, list) and all_of:
        merged: dict[str, Any] = {}
        for branch in all_of:
            value = generate(branch, rng, defs=known_defs, depth=depth + 1)
            if isinstance(value, dict):
                merged.update(value)
        return merged

    types = node.get("type")
    if isinstance(types, str):
        types = [types]
    if isinstance(types, list) and len(types) > 1:
        nullable = [item for item in types if item != "null"]
        picked = nullable[rng.randrange(len(nullable))] if nullable else types[0]
        return generate({**node, "type": picked}, rng, defs=known_defs, depth=depth + 1)
    if types is None:
        raise MockMissingError("schema 既没有 type 也没有 enum/const/$ref")

    kind = types[0] if isinstance(types, list) else types
    if kind == "null":
        return None
    if kind == "boolean":
        return rng.random() < 0.5
    if kind == "integer":
        int_low = int(node.get("minimum", 0))
        int_high = int(node.get("maximum", int_low + 8))
        return rng.randint(int_low, max(int_low, int_high))
    if kind == "number":
        num_low = float(node.get("minimum", 0.0))
        num_high = float(node.get("maximum", num_low + 1.0))
        return round(rng.uniform(num_low, max(num_low, num_high)), 3)
    if kind == "string":
        size = min(int(node.get("maxLength", 8)), 24)
        return _word(rng, size=max(4, size or 8))
    if kind == "array":
        items = node.get("items")
        if items is None:
            return []
        count = int(node.get("minItems", 1) or 1)
        return [generate(items, rng, defs=known_defs, depth=depth + 1) for _ in range(count)]
    if kind == "object":
        properties = node.get("properties") or {}
        required = set(node.get("required") or properties.keys())
        if not properties:
            return {}
        result: dict[str, Any] = {}
        for name, sub in properties.items():
            if name not in required and rng.random() < 0.35:
                continue
            result[name] = generate(sub, rng, defs=known_defs, depth=depth + 1)
        return result
    raise MockMissingError(f"不支持的 schema type：{kind!r}")
