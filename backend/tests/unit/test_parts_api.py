"""`GET /api/parts` 与版本端点契约测试（Q1 D9 + Q2 §2.5/§2.7 + Q3 §4.6）。"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

EXPECTED_NODE_KEYS = {
    "kind",
    "id",
    "version",
    "title",
    "description",
    "inputs",
    "outputs",
    "optional_inputs",
    "capabilities",
    "emits",
    "side_effects",
    "config_schema",
}


def test_parts_returns_three_real_arrays(client: TestClient) -> None:
    """Y8 / W10：三数组来自内置真零件，standard_channels 七项随目录一起下发。"""
    body: dict[str, Any] = client.get("/api/parts").json()
    assert set(body) == {
        "nodes",
        "routers",
        "reducers",
        "standard_channels",
        "core_channels",
    }
    assert [node["id"] for node in body["nodes"]] == [
        "agent",
        "agent_team",
        "browser",
        "command",
        "file",
        "git",
        "goal_loop",
        "guard",
        "human",
        "mcp_tool",
        "memory_read",
        "memory_search",
        "memory_write",
        "model",
        "skill",
        "subagent",
        "terminal",
        "tool_executor",
    ]
    assert [router["id"] for router in body["routers"]] == [
        "approval_decision",
        "command_result",
        "next_action",
        "rule_result",
    ]
    assert len(body["reducers"]) == 8
    assert len(body["standard_channels"]) == 7
    assert body["standard_channels"]["tool_results"] == {
        "type": "list",
        "reducer": "append",
        "scope": "run",
        "public": True,
        "default": [],
    }


def test_node_summary_projects_the_real_spec(client: TestClient) -> None:
    model = next(node for node in client.get("/api/parts").json()["nodes"] if node["id"] == "model")
    assert set(model) == EXPECTED_NODE_KEYS
    assert model["kind"] == "node"
    assert model["version"] == 1
    assert model["title"] == "模型决策"
    assert model["capabilities"] == ["generation"]
    assert model["side_effects"] == ["llm"]
    assert model["inputs"] == {"messages": "messages", "task": "string"}
    assert model["optional_inputs"] == {"tool_results": "list"}
    assert [item["event"] for item in model["emits"]] == ["mock_generated", "token", "node_end"]
    assert model["emits"][2]["fields"] == ["pending_action", "answer"]

    ui = model["config_schema"]["properties"]["pack"]["x-ui"]
    assert ui == {
        "mode": "simple",
        "widget": "input",
        "order": 10,
        "group": "basic",
        "help": "能力包 slug；留空则用图的第一个包",
    }
    assert model["config_schema"]["properties"]["temperature"]["maximum"] == 2


def test_router_summary_uses_spec_fields_and_labels(client: TestClient) -> None:
    routers = client.get("/api/parts").json()["routers"]
    router = next(item for item in routers if item["id"] == "next_action")
    assert router["kind"] == "router"
    assert router["id"] == "next_action"
    assert router["title"] == "下一步动作"
    assert router["title"] != router["id"]
    assert router["description"].startswith("按 pending_action.action")
    assert router["labels"] == ["final", "tool"]
    assert router["config_schema"] is None


def test_reducer_summary_has_no_version(client: TestClient) -> None:
    reducers = {item["id"]: item for item in client.get("/api/parts").json()["reducers"]}
    assert reducers["append"] == {"kind": "reducer", "id": "append", "accepts": ["list"]}
    assert "version" not in reducers["append"]
    assert set(reducers["replace"]["accepts"]) == {
        "boolean",
        "list",
        "messages",
        "number",
        "object",
        "string",
    }


def test_versions_endpoint_ok_for_node_and_router(client: TestClient) -> None:
    """W12：`{kind,id,versions}` 三键齐全。"""
    assert client.get("/api/parts/node/model/versions").json() == {
        "kind": "node",
        "id": "model",
        "versions": [1],
    }
    assert client.get("/api/parts/router/next_action/versions").json() == {
        "kind": "router",
        "id": "next_action",
        "versions": [1],
    }


def test_versions_endpoint_status_code_dispatch(client: TestClient) -> None:
    """W13 / Q3 §4.6：未知 kind 422，reducer 404，未注册 id 404。"""
    bad_kind = client.get("/api/parts/widget/model/versions")
    assert bad_kind.status_code == 422
    assert bad_kind.json()["error"]["code"] == "VALIDATION_FAILED"
    assert bad_kind.json()["error"]["details"]["allowed"] == ["node", "reducer", "router"]

    reducer = client.get("/api/parts/reducer/append/versions")
    assert reducer.status_code == 404
    assert "不参与版本化" in reducer.json()["error"]["message"]

    unknown_id = client.get("/api/parts/node/ghost/versions")
    assert unknown_id.status_code == 404
    assert unknown_id.json()["error"]["code"] == "NOT_FOUND"
    assert unknown_id.json()["error"]["details"] == {"kind": "node", "id": "ghost"}
