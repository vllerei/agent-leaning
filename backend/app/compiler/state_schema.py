"""白名单 state -> 动态 TypedDict（Q1 §5.2 / build-plan §3.3）。

只接受白名单类型与注册表里的 reducer；结果按 `state_schema_hash` 缓存。
动态构造失败时回退到"固定超集 State + 配置选子集"，**必须**记 `state_fallback=true`
日志（Q1 §5.2），且回退后仍由 Q1 D40 的 reducer 运行期断言兜底。
"""

from __future__ import annotations

import logging
import re
import threading
from dataclasses import dataclass
from typing import Annotated, Any, TypedDict

from app.compiler.document import state_schema_hash
from app.contracts.graph_document import CORE_CHANNEL_SPECS, GraphDocument, StateTypeName
from app.parts.registry import Registry

logger = logging.getLogger("app.compiler.state_schema")

RESOLVED_TYPES: dict[StateTypeName, Any] = {
    "string": str,
    "number": float,
    "boolean": bool,
    "object": dict[str, Any],
    "list": list[Any],
    "messages": list[Any],
}

_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


class StateSchemaUnsupported(RuntimeError):
    """schema 完全无法构造（既不能动态构造也不能回退）。"""


@dataclass(frozen=True)
class StateSchemaBuild:
    """构造结果：TypedDict + 是否回退 + 参与通道名。"""

    schema: Any
    state_fallback: bool
    channels: tuple[str, ...]
    reason: str | None = None


_cache: dict[str, StateSchemaBuild] = {}
_lock = threading.Lock()


def resolve_type(name: StateTypeName) -> Any:
    """输出：白名单 Python 类型；异常：未知类型名抛 ``StateSchemaUnsupported``。"""
    try:
        return RESOLVED_TYPES[name]
    except KeyError as exc:
        raise StateSchemaUnsupported(f"state 类型不在白名单：{name!r}") from exc


def _annotations(
    channels: dict[str, Any], registry: Registry
) -> dict[str, Any]:
    """把 ChannelSpec 映射成 `Annotated[类型, reducer]`；异常：reducer 未注册向上抛。"""
    return {
        name: Annotated[resolve_type(spec.type), registry.reducer(spec.reducer).fn]
        for name, spec in sorted(channels.items())
    }


def _make_typeddict(name: str, annotations: dict[str, Any]) -> Any:
    # 运行时 typing.TypedDict 是可调用工厂；mypy 把它当特殊形式，故此处定向忽略
    return TypedDict(name, annotations, total=False)  # type: ignore[operator]


def build_state_schema(doc: GraphDocument, registry: Registry) -> StateSchemaBuild:
    """构造（或取缓存）state schema；异常：不可构造时抛 ``StateSchemaUnsupported``。"""
    digest = state_schema_hash(doc)
    with _lock:
        cached = _cache.get(digest)
    if cached is not None:
        return cached

    declared = doc.state.channels
    invalid = sorted(name for name in declared if not _IDENTIFIER.match(name))
    build: StateSchemaBuild | None = None

    if not invalid:
        try:
            typed_dict = _make_typeddict(
                f"{doc.graph_id.replace('-', '_')}_State", _annotations(declared, registry)
            )
            build = StateSchemaBuild(
                schema=typed_dict,
                state_fallback=False,
                channels=tuple(sorted(declared)),
            )
        except (TypeError, ValueError) as exc:
            build = None
            fallback_reason = str(exc)
        else:
            fallback_reason = ""
    else:
        fallback_reason = f"通道名不是合法 Python 标识符：{invalid}"

    if build is None:
        logger.warning(
            "动态 TypedDict 不可用，回退到固定超集 State",
            extra={
                "event": "state_schema",
                "state_fallback": True,
                "code": "STATE_TYPE_UNSUPPORTED",
                "graph_id": doc.graph_id,
            },
        )
        superset: dict[str, Any] = {**CORE_CHANNEL_SPECS}
        superset.update({name: spec for name, spec in declared.items() if _IDENTIFIER.match(name)})
        try:
            typed_dict = _make_typeddict("AgentBuilderSuperState", _annotations(superset, registry))
        except (TypeError, ValueError) as exc:  # pragma: no cover - 白名单内不应发生
            raise StateSchemaUnsupported(f"回退超集也无法构造：{exc}") from exc
        build = StateSchemaBuild(
            schema=typed_dict,
            state_fallback=True,
            channels=tuple(sorted(superset)),
            reason=fallback_reason,
        )

    with _lock:
        _cache[digest] = build
    return build


def cached_count() -> int:
    """输出：当前缓存条目数（测试用）。"""
    with _lock:
        return len(_cache)


def clear_cache() -> None:
    """清空缓存（仅测试使用）。"""
    with _lock:
        _cache.clear()
