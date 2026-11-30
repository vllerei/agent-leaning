"""生效配置与来源（Q1 §13.7 / D29，S13）。

三级优先级 `node.config > pack 默认 > schema default`；`sources` 枚举冻结 `default | pack | node`。
显示口径由前端负责（未设置 = "未设置（默认 X）"），这里只把**事实**算出来：
每个字段最终是什么值、这个值是谁给的。

pack 这一级（D155）读 `CapabilityPack.node_defaults[零件 id][字段]`：包作者写明给哪个零件的哪个
字段兜底，`validate_pack` 拒绝写错零件名/字段名——写错不会运行期炸，只会永远不生效，
那种静默失效最难查。没有包、或包没写这个字段，才落到 schema 默认。
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any, Literal

from pydantic.fields import PydanticUndefined

from app.contracts.graph_document import GraphDocument, NodeInstance
from app.contracts.packs import CapabilityPack
from app.parts.registry import Registry

ConfigSource = Literal["default", "pack", "node"]


def _schema_default(config_model: Any, name: str) -> tuple[bool, Any]:
    """输出：(有没有默认值, 默认值)。必填且无默认的字段返回 (False, None)。"""
    field = config_model.model_fields.get(name)
    if field is None:
        return False, None
    if field.default is not PydanticUndefined:
        return True, field.default
    if field.default_factory is not None:  # type: ignore[comparison-overlap]
        return True, field.get_default(call_default_factory=True)
    return False, None


def _pack_default(
    node: NodeInstance, name: str, packs: Mapping[str, CapabilityPack]
) -> tuple[bool, Any]:
    """输出：(包给了兜底值吗, 值)。D155：兜底来自 `pack.node_defaults[零件][字段]`。

    两个已装包给同一个零件同一个字段**不同的值**时不猜——退回 schema 默认，
    这种歧义该由包作者消掉，而不是让编译器按字典序挑一个。
    """
    if not packs:
        return False, None
    distinct: set[str] = set()
    for pack in packs.values():
        defaults = (pack.node_defaults or {}).get(node.part) or {}
        if name in defaults:
            distinct.add(json.dumps(defaults[name], sort_keys=True, ensure_ascii=False))
    if len(distinct) != 1:
        return False, None
    return True, json.loads(distinct.pop())


def effective_configs(
    doc: GraphDocument,
    registry: Registry,
    packs: Mapping[str, CapabilityPack] | None = None,
) -> dict[str, dict[str, Any]]:
    """输出：`{node_id: {"config": {...}, "sources": {...}}}`（Q1 §13.7 冻结形状）。"""
    installed = packs or {}
    out: dict[str, dict[str, Any]] = {}
    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        config_model = registry.node(node.part, node.version).config_model
        if config_model is None:
            continue
        declared: dict[str, Any] = dict(node.config or {})
        config: dict[str, Any] = {}
        sources: dict[str, ConfigSource] = {}
        for name in config_model.model_fields:
            if name in declared:
                config[name] = declared[name]
                sources[name] = "node"
                continue
            has_pack, pack_value = _pack_default(node, name, installed)
            if has_pack:
                config[name] = pack_value
                sources[name] = "pack"
                continue
            has_default, default = _schema_default(config_model, name)
            if has_default:
                config[name] = default
                sources[name] = "default"
        out[node.id] = {"config": config, "sources": sources}
    return out
