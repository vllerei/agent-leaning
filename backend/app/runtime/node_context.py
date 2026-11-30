"""运行期节点上下文（Q6 §3.4 / §4.4 的实现机制）。

`ChatProvider.complete` 的签名（Q1 §6.4）里没有 node_id，但 Mock 的脚本查找与
seed 派生（Q1 §10.1：`sha256(scenario_hash + node_id + input_hash + attempt)`）都需要它。
节点包装器在执行零件前用 ContextVar 写入当前节点身份，Mock provider 只读取不改写，
因此契约签名不动。
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

_current: ContextVar[NodeContext | None] = ContextVar("agent_builder_node", default=None)


@dataclass(frozen=True)
class NodeContext:
    """当前正在执行的节点身份与序号。"""

    node_id: str
    part_id: str
    part_version: int
    attempt: int = 1
    iteration: int = 1
    revision_round: int = 1


def current() -> NodeContext:
    """输出：当前节点上下文；异常：不在节点包装器内调用时抛 ``RuntimeError``。"""
    context = _current.get()
    if context is None:
        raise RuntimeError("NodeContext 只能在 wrap_node 内部使用（零件外没有节点身份）")
    return context


def current_or_none() -> NodeContext | None:
    """输出：当前节点上下文；不在节点执行期间返回 None。"""
    return _current.get()


@contextmanager
def use(
    node_id: str,
    part_id: str,
    part_version: int,
    *,
    attempt: int = 1,
    iteration: int = 1,
    revision_round: int = 1,
) -> Iterator[NodeContext]:
    """在作用域内绑定节点身份；输出：NodeContext；异常：无。"""
    context = NodeContext(
        node_id=node_id,
        part_id=part_id,
        part_version=part_version,
        attempt=attempt,
        iteration=iteration,
        revision_round=revision_round,
    )
    token = _current.set(context)
    try:
        yield context
    finally:
        _current.reset(token)
