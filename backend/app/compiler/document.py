"""图文档解析、规范化与身份 hash（Q1 §8.10、D4/D17/D18/D41/D42）。

编译器不 import 全局注册表单例：版本解析一律接收显式 `registry` 参数。
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from app.contracts.events import RunEvent
from app.contracts.graph_document import GraphDocument
from app.core.config import APP_VERSION, CATALOG_VERSION

if TYPE_CHECKING:
    from app.parts.registry import Registry

SEMANTIC_FIELDS: tuple[str, ...] = (
    "schema_version",
    "graph_id",
    "state",
    "context",
    "nodes",
    "edges",
    "interrupts",
    "packs",
    "requires_output_guard",
    "limits",
    "reliability",
)

NON_SEMANTIC_FIELDS: tuple[str, ...] = ("revision", "label", "ui")

TRACE_VOLATILE_FIELDS: frozenset[str] = frozenset({"ts", "duration_ms", "run_id", "span_id"})


def load_document(data: Mapping[str, Any] | str | bytes) -> GraphDocument:
    """解析图文档；异常：结构非法时抛 ``pydantic.ValidationError``。"""
    if isinstance(data, (str, bytes)):
        return GraphDocument.model_validate_json(data)
    return GraphDocument.model_validate(dict(data))


def dump_document(doc: GraphDocument, *, indent: int | None = 2) -> str:
    """输出：键排序的全量文档 JSON（存储/审阅用）。"""
    return json.dumps(
        doc.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, indent=indent
    )


def canonical_json(value: Any) -> str:
    """输出：键排序、无空白的 JSON 文本；异常：不可序列化对象抛 ``TypeError``。"""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def semantic_projection(doc: GraphDocument) -> dict[str, Any]:
    """输出：只含 `SEMANTIC_FIELDS` 的投影（config_hash 的唯一输入）。

    `reliability` 是增量字段：只有非默认值才进投影，避免升级后所有旧图的
    config_hash 一起变化、把旧 run 误判成不兼容。
    """
    data: dict[str, Any] = doc.model_dump(mode="json")
    projection = {name: data[name] for name in SEMANTIC_FIELDS}
    if not doc.reliability.model_dump(exclude_defaults=True):
        projection.pop("reliability", None)
    return projection


def document_projection(doc: GraphDocument) -> dict[str, Any]:
    """输出：去掉 `ui` 的全量文档投影，仅用于存储去重。"""
    data: dict[str, Any] = doc.model_dump(mode="json")
    data.pop("ui", None)
    return data


def part_versions(doc: GraphDocument, registry: Registry) -> dict[str, str]:
    """解析每个节点引用的零件版本，输出 `{node_id: "part@version"}`。

    未注册零件写确定性占位符 `<part>@?`，本函数永不抛异常（Q1 D41）。
    """
    resolved: dict[str, str] = {}
    for instance in doc.nodes:
        try:
            spec = registry.node(instance.part, instance.version)
        except LookupError:
            resolved[instance.id] = f"{instance.part}@?"
            continue
        resolved[instance.id] = f"{spec.id}@{spec.version}"
    return resolved


def config_hash(
    doc: GraphDocument,
    registry: Registry,
    *,
    catalog_version: str = CATALOG_VERSION,
    app_version: str = APP_VERSION,
    pack_hashes: Mapping[str, str] | None = None,
) -> str:
    """`sha256(语义投影 + catalog_version + part_versions + app_version + pack_hashes)`。

    Q13 D145：包体是**语义输入**（生效配置的 pack 层、工具超时都从包来），所以包的内容摘要
    必须进 hash。不进的话包被 PUT 覆盖后 `config_hash` 不变 → 编译缓存继续用旧包，
    `effective_configs` 说的却是新包，两句话互相打脸。
    """
    envelope = {
        "semantic": semantic_projection(doc),
        "catalog_version": catalog_version,
        "part_versions": part_versions(doc, registry),
        "app_version": app_version,
        "pack_hashes": dict(sorted((pack_hashes or {}).items())),
    }
    return hashlib.sha256(canonical_json(envelope).encode("utf-8")).hexdigest()


def document_hash(doc: GraphDocument) -> str:
    """`sha256(全量文档去 ui)`，只用于存储去重，不用于快照兼容判定。"""
    return hashlib.sha256(canonical_json(document_projection(doc)).encode("utf-8")).hexdigest()


def state_schema_hash(doc: GraphDocument) -> str:
    """`sha256(sorted(name, type, reducer, scope))`；只作 TypedDict 缓存键（Q1 D18）。"""
    rows = sorted(
        [name, spec.type, spec.reducer, spec.scope]
        for name, spec in doc.state.channels.items()
    )
    return hashlib.sha256(canonical_json(rows).encode("utf-8")).hexdigest()


def input_hash(value: Any) -> str:
    """`sha256(canonical_json(input))`（Q1 D17）。"""
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def scenario_hash(
    *, input: Any, mock_script: Any | None = None, scenario_id: str | None = None
) -> str:
    """`sha256(canonical_json({input, mock_script, scenario_id}))`（Q1 D17）。"""
    envelope = {
        "input": input,
        "mock_script": mock_script if mock_script is not None else {},
        "scenario_id": scenario_id or "default",
    }
    return hashlib.sha256(canonical_json(envelope).encode("utf-8")).hexdigest()


def mock_seed(
    *, scenario_hash_value: str, node_id: str, input_hash_value: str, attempt: int
) -> str:
    """Mock 生成 seed（Q1 §10.1）；输出：十六进制串，供 `random.Random(seed)` 使用。"""
    return hashlib.sha256(
        f"{scenario_hash_value}:{node_id}:{input_hash_value}:{attempt}".encode()
    ).hexdigest()


def strip_volatile(value: Any) -> Any:
    """递归剔除 `TRACE_VOLATILE_FIELDS`；异常：无。"""
    if isinstance(value, Mapping):
        return {
            key: strip_volatile(item)
            for key, item in value.items()
            if key not in TRACE_VOLATILE_FIELDS
        }
    if isinstance(value, (list, tuple)):
        return [strip_volatile(item) for item in value]
    return value


def trace_hash(events: Sequence[RunEvent | dict[str, Any]]) -> str:
    """按 `seq` 排序、剔除易变字段后的事件序列 hash（Q1 D17）。"""
    dumps: list[dict[str, Any]] = []
    for event in events:
        if isinstance(event, RunEvent):
            dumps.append(event.model_dump(mode="json"))
        else:
            dumps.append(dict(event))
    ordered = sorted(dumps, key=lambda item: int(item.get("seq", 0)))
    stripped = [strip_volatile(item) for item in ordered]
    return hashlib.sha256(canonical_json(stripped).encode("utf-8")).hexdigest()


def snapshot_identity(
    *,
    config_hash: str,
    mode: str,
    scenario_hash: str,
    trace_hash: str,
) -> str:
    """快照身份四元组；`trace_hash` 必填，只在 run 终态调用（Q1 D42 + Q2 §3.5）。

    异常：任一参数为 None 或空串时抛 ``TypeError``——类型标注拦不住从 DB 透传的 None。
    """
    for name, value in (
        ("config_hash", config_hash),
        ("mode", mode),
        ("scenario_hash", scenario_hash),
        ("trace_hash", trace_hash),
    ):
        if not isinstance(value, str) or not value:
            raise TypeError(f"snapshot_identity 的 {name} 必须是非空 str，收到 {value!r}")
    envelope = {
        "config_hash": config_hash,
        "mode": mode,
        "scenario_hash": scenario_hash,
        "trace_hash": trace_hash,
    }
    return hashlib.sha256(canonical_json(envelope).encode("utf-8")).hexdigest()
