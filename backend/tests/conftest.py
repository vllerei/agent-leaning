"""测试夹具（Q1 D26/D27/D34 + Q2 Q2-2 + Q3 §3：内置真零件）。"""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel, ConfigDict, Field

from app.contracts.graph_document import GraphDocument
from app.contracts.parts import ErrorPolicy, NodeSpec, RetryPolicy, RouterSpec, UIProjection
from app.core.config import Settings
from app.main import create_app
from app.parts.registry import Registry

FIXTURES = Path(__file__).parent / "fixtures"

BUILTIN_NODE_IDS: tuple[str, ...] = ("model", "terminal", "tool_executor")
BUILTIN_ROUTER_IDS: tuple[str, ...] = ("next_action",)


class FakeConfig(BaseModel):
    """满足 D34 的零件配置：每个字段都带合法 x-ui。"""

    model_config = ConfigDict(extra="forbid")

    mode: str = Field(
        default="auto",
        json_schema_extra={"x-ui": {"mode": "simple", "widget": "select", "order": 10}},
    )


async def fake_node_fn(state: Any, config: Any) -> dict[str, Any]:
    """假零件工厂产出的节点函数。"""
    return {}


def fake_factory(config: Any, runtime: Any) -> Any:
    """假零件工厂。"""
    return fake_node_fn


def fake_spec(part_id: str, version: int = 1, **overrides: Any) -> NodeSpec:
    """构造一个可注册的假 NodeSpec；`overrides` 只允许覆盖同名 spec 字段。"""
    fields: dict[str, Any] = {
        "id": part_id,
        "version": version,
        "title": f"假零件 {part_id}",
        "description": f"测试用假零件：{part_id}",
        "inputs": {},
        "outputs": {},
        "optional_inputs": {},
        "config_model": FakeConfig,
        "capabilities": frozenset(),
        "emits": (UIProjection(event="node_end"),),
        "side_effects": frozenset(),
        "error_policy": ErrorPolicy(),
        "retry_policy": RetryPolicy(),
        "factory": fake_factory,
    }
    fields.update(overrides)
    return NodeSpec(**fields)  # type: ignore[arg-type]


def fake_router_spec(
    router_id: str = "temp_router",
    version: int = 1,
    title: str = "临时路由",
    description: str = "仅用于投影与注册表测试",
) -> RouterSpec:
    """构造一个不与内置零件冲突的假 RouterSpec（Q2-2 起 title/description 必填）。"""
    return RouterSpec(
        id=router_id,
        version=version,
        title=title,
        description=description,
        labels=frozenset({"tool", "final"}),
        config_model=None,
        fn=lambda state, config: "final",
    )


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """临时数据目录下的 Settings。"""
    data_dir = tmp_path / "data"
    return Settings(
        data_dir=data_dir,
        db_path=data_dir / "index.sqlite",
        workspace_dir=tmp_path / "workspace",
    )


@pytest.fixture
def registry() -> Registry:
    """每个用例独立的 Registry，replay 内置真零件（3 节点 + 1 路由 + 8 reducer）。"""
    instance = Registry()
    instance.load_builtins()
    return instance


@pytest.fixture
def client(settings: Settings, registry: Registry) -> Iterator[TestClient]:
    """带 lifespan 的 TestClient，注入本用例的 Registry 实例。"""
    with TestClient(create_app(settings, registry=registry)) as test_client:
        yield test_client


@pytest.fixture
def sample_document() -> GraphDocument:
    """linear 样例图（model -> tool_executor -> terminal）。"""
    data: dict[str, Any] = json.loads((FIXTURES / "linear_document.json").read_text("utf-8"))
    return GraphDocument.model_validate(data)
