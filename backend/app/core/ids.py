"""ID 生成（Q1 §5.1、D30）。"""

from __future__ import annotations

import re
import uuid

GRAPH_ID_PATTERN = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
NODE_ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]*$")
EDGE_ID_PATTERN = re.compile(r"^e_[0-9a-f]{8}$")


def _hex(length: int) -> str:
    return uuid.uuid4().hex[:length]


def new_run_id() -> str:
    """输出：形如 ``run_<20hex>`` 的运行 ID。"""
    return f"run_{_hex(20)}"


def new_graph_id(prefix: str = "graph") -> str:
    """输出：满足图 ID 约束的 ID；异常：前缀非法时抛 ``ValueError``。"""
    candidate = f"{prefix}-{_hex(8)}"
    if not GRAPH_ID_PATTERN.match(candidate):
        raise ValueError(f"graph_id 不符合 ^[a-z][a-z0-9-]{{0,63}}$：{candidate!r}")
    return candidate


def new_edge_id() -> str:
    """输出：新建边的稳定 id（Q1 D30）。"""
    return f"e_{_hex(8)}"


def is_node_id(value: str) -> bool:
    """判断节点 ID 是否满足 `^[a-z][a-z0-9_]*$`。"""
    return bool(NODE_ID_PATTERN.match(value))
