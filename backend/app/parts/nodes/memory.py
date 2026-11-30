"""长期记忆节点：memory_write / memory_read。

值存 SQLite（`data/memory.sqlite`），跨 run 持久；namespace + key 组成最终键。
写入值优先 config.value，其次 state.answer，最后 task。读取结果写进 messages。
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.parts import ErrorPolicy, NodeFn, NodeSpec, RetryPolicy, UIProjection
from app.parts.approval import is_smoke
from app.parts.runtime import Runtime
from app.parts.spec import register_node

SPECS: list[NodeSpec] = []


class MemoryWriteConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(
        default="global",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "记忆命名空间",
            }
        },
    )
    key: str = Field(
        default="last",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "记忆键",
            }
        },
    )
    value: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "textarea",
                "order": 30,
                "group": "basic",
                "help": "固定写入值；留空则写 answer/task",
            }
        },
    )
    ttl_days: int = Field(
        default=0,
        ge=0,
        le=3650,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 40,
                "group": "basic",
                "help": "过期天数；0 表示不过期",
            }
        },
    )


class MemoryReadConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(
        default="global",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "记忆命名空间",
            }
        },
    )
    key: str = Field(
        default="last",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "记忆键",
            }
        },
    )
    default: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 30,
                "group": "basic",
                "help": "未命中时的默认值",
            }
        },
    )


def _unbound_factory(config: Any, runtime: Runtime) -> Any:
    raise NotImplementedError("_unbound_factory 不应被调用")


@register_node(
    NodeSpec(
        id="memory_write",
        version=1,
        title="记忆写入",
        description="把 answer/task 或固定值写入长期记忆（SQLite）",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={"answer": "string"},
        config_model=MemoryWriteConfig,
        capabilities=frozenset({"memory", "write"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset({"write"}),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_memory_write(config: MemoryWriteConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        value = config.value or state.get("answer") or state.get("task") or ""
        key = f"{config.namespace}:{config.key}"
        if not is_smoke(runtime):
            if hasattr(runtime.memory, "write_ttl"):
                await runtime.memory.write_ttl(key, value, runtime, config.ttl_days)
            else:
                await runtime.memory.write(key, value, runtime)
        return {"messages": [{"role": "user", "content": f"已写入记忆 {key}：\n{value}"}]}

    return node_fn


@register_node(
    NodeSpec(
        id="memory_read",
        version=1,
        title="记忆读取",
        description="从长期记忆读取 key，并把结果写进 messages",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=MemoryReadConfig,
        capabilities=frozenset({"memory", "read"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_memory_read(config: MemoryReadConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        key = f"{config.namespace}:{config.key}"
        value = await runtime.memory.read(key, runtime)
        if value is None:
            value = config.default
        return {"messages": [{"role": "user", "content": f"记忆 {key}：\n{value or '（空）'}"}]}

    return node_fn


class MemorySearchConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 10,
                "group": "basic",
                "help": "只搜该命名空间；留空搜全部",
            }
        },
    )
    query: str = Field(
        default="",
        json_schema_extra={
            "x-ui": {
                "mode": "simple",
                "widget": "input",
                "order": 20,
                "group": "basic",
                "help": "LIKE 关键词；留空返回最近写入",
            }
        },
    )
    top_k: int = Field(
        default=5,
        ge=1,
        le=20,
        json_schema_extra={
            "x-ui": {
                "mode": "advanced",
                "widget": "input",
                "order": 30,
                "group": "basic",
                "help": "最多返回几条",
            }
        },
    )


@register_node(
    NodeSpec(
        id="memory_search",
        version=1,
        title="记忆检索",
        description="按关键词检索长期记忆，结果写进 messages",
        inputs={"messages": "messages"},
        outputs={"messages": "messages"},
        optional_inputs={},
        config_model=MemorySearchConfig,
        capabilities=frozenset({"memory", "read"}),
        emits=(UIProjection(event="node_end", fields=("messages",), mode="append"),),
        side_effects=frozenset(),
        error_policy=ErrorPolicy(),
        retry_policy=RetryPolicy(max_attempts=1, backoff_ms=0),
        factory=_unbound_factory,
    )
)
def make_memory_search(config: MemorySearchConfig, runtime: Runtime) -> NodeFn:
    async def node_fn(state: Any, run_config: Any) -> dict[str, Any]:
        if not hasattr(runtime.memory, "search"):
            raise ValueError("当前记忆 provider 不支持检索")
        query = config.query or str(state.get("task") or "")
        rows = await runtime.memory.search(query, runtime, config.top_k)
        if config.namespace:
            rows = [row for row in rows if str(row["key"]).startswith(f"{config.namespace}:")]
        text = chr(10).join(f"{row['key']} = {row['value']}" for row in rows) or "（无命中）"
        return {
            "messages": [
                {
                    "role": "user",
                    "content": f"记忆检索 {query or '最近'}：" + chr(10) + text,
                }
            ]
        }

    return node_fn


__all__ = [
    "MemoryReadConfig",
    "MemorySearchConfig",
    "MemoryWriteConfig",
    "make_memory_read",
    "make_memory_search",
    "make_memory_write",
]
