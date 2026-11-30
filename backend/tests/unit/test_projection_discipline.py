"""投影层纪律测试（Q2 §2.1 纪律 2 / V8）。

反证方式：构造只在 `title` / `description` 上有差异的 spec，断言投影结果随之变化。
若投影层用常量填充（旧实现 `title=spec.id` / `description=""`），这些测试必然失败。
"""

from __future__ import annotations

from app.contracts.api import (
    ReducerSummary,
    build_catalog,
    node_summary,
    reducer_summary,
    router_summary,
)
from app.parts.registry import Registry
from tests.conftest import fake_router_spec, fake_spec


def test_router_projection_follows_spec_fields() -> None:
    first = fake_router_spec("router_a", title="标题甲", description="说明甲")
    second = fake_router_spec("router_b", title="标题乙", description="说明乙")

    summary_first = router_summary(first)
    summary_second = router_summary(second)

    assert (summary_first.title, summary_second.title) == ("标题甲", "标题乙")
    assert summary_first.description != summary_second.description
    assert summary_first.title != first.id, "投影层不得用 id 冒充 title"
    assert summary_first.description, "投影层不得用空串冒充 description"


def test_node_projection_follows_spec_fields() -> None:
    first = fake_spec("node_a", title="模型甲", description="说明甲")
    second = fake_spec("node_b", title="模型乙", description="说明乙")

    assert node_summary(first).title == "模型甲"
    assert node_summary(second).title == "模型乙"
    assert node_summary(first).description != node_summary(second).description


def test_reducer_projection_has_no_invented_version() -> None:
    """Q2-3：reducer 无版本维度，目录项也不许出现 version 字段。"""
    registry = Registry()
    registry.load_builtins()
    summary = reducer_summary(registry.reducer("append"))
    assert "version" not in ReducerSummary.model_fields
    assert summary.model_dump() == {"kind": "reducer", "id": "append", "accepts": ["list"]}


def test_catalog_is_pure_projection_of_registry() -> None:
    registry = Registry()
    registry.register_node(fake_spec("catalog_node"))
    registry.register_router(fake_router_spec("catalog_router"))

    catalog = build_catalog(registry)
    assert [node.id for node in catalog.nodes] == ["catalog_node"]
    assert [router.id for router in catalog.routers] == ["catalog_router"]
    assert catalog.routers[0].title == "临时路由"
    assert catalog.reducers == []


def test_builtin_catalog_projection_uses_real_specs() -> None:
    registry = Registry()
    registry.load_builtins()

    catalog = build_catalog(registry)
    assert [node.title for node in catalog.nodes] == [
        "Agent 运行时",
        "Agent Team",
        "浏览器 / HTTP",
        "命令 / CLI",
        "文件",
        "Git",
        "目标循环",
        "输出守卫",
        "人工审批",
        "MCP 工具",
        "记忆读取",
        "记忆检索",
        "记忆写入",
        "模型决策",
        "策略包",
        "子 Agent",
        "最终输出",
        "工具执行",
    ]
    assert next(r for r in catalog.routers if r.id == "next_action").labels == [
        "final",
        "tool",
    ]
    assert len(catalog.reducers) == 8
