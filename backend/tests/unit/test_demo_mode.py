"""公开部署的只读演示模式。"""

from __future__ import annotations

from dataclasses import replace

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.parts.registry import Registry


def test_demo_mode_blocks_mutations_but_allows_reads(tmp_path) -> None:
    data_dir = tmp_path / "data"
    settings = Settings(
        data_dir=data_dir,
        db_path=data_dir / "index.sqlite",
        workspace_dir=tmp_path / "workspace",
        demo_mode=True,
    )
    registry = Registry()
    registry.load_builtins()
    with TestClient(create_app(settings, registry=registry)) as client:
        assert client.get("/api/graphs").status_code == 200
        assert client.get("/api/runs").status_code == 403
        assert client.get("/api/workspace/files").status_code == 403
        denied = client.post(
            "/api/graphs", json={"template": "blank", "graph_id": "guest"}
        )
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "DEMO_READONLY"
        assert client.delete("/api/graphs/workbench").status_code == 403


def test_demo_mode_can_allow_run_but_still_block_edits(tmp_path) -> None:
    data_dir = tmp_path / "data"
    settings = Settings(
        data_dir=data_dir,
        db_path=data_dir / "index.sqlite",
        workspace_dir=tmp_path / "workspace",
        demo_mode=True,
        demo_allow_run=True,
    )
    registry = Registry()
    registry.load_builtins()
    with TestClient(create_app(settings, registry=registry)) as client:
        # 运行请求通过了中间件，但图不存在，所以是 404 而不是 403。
        started = client.post("/api/graphs/nope/run", json={"mode": "mock"})
        assert started.status_code == 404, started.text
        assert client.post("/api/graphs", json={"template": "blank"}).status_code == 403


def test_demo_run_rejects_command_node(client: TestClient, settings, registry) -> None:
    created = client.post(
        "/api/graphs",
        json={"template": "command_workflow", "graph_id": "demo-danger"},
    )
    assert created.status_code == 200, created.text
    demo = TestClient(
        create_app(
            replace(settings, demo_mode=True, demo_allow_run=True),
            registry=registry,
        )
    )
    with demo:
        started = demo.post(
            "/api/graphs/demo-danger/run",
            json={"mode": "mock", "input": {"task": "x"}},
        )
        assert started.status_code == 422, started.text
        assert "危险节点" in started.json()["error"]["message"]
        assert started.json()["error"]["details"]["unsafe_nodes"]


def test_demo_run_rejects_skill_mounted_tool(client: TestClient, settings, registry) -> None:
    """闸门得按运行期真实的工具白名单判。

    `tool_allowlist` 写空不等于没工具：`skill_ids` 挂载的 skill 会把自己的 tools 并进来
    （tool_executor.py:105-108），所以只查 `run_command` 这一个名字的旧闸门会放行
    "空名单 + coding skill"这张图，而 coding 里是有 `write_file` 的。
    """
    created = client.post(
        "/api/graphs",
        json={"template": "default_agent", "graph_id": "demo-skill"},
    )
    assert created.status_code == 200, created.text
    document = client.get("/api/graphs/demo-skill").json()["document"]
    tool_node = next(node for node in document["nodes"] if node["part"] == "tool_executor")
    tool_node["config"] = {"tool_allowlist": [], "skill_ids": ["coding"]}
    saved = client.put(
        "/api/graphs/demo-skill",
        json={"document": document, "base_revision": document["revision"]},
    )
    assert saved.status_code == 200, saved.text

    demo = TestClient(
        create_app(
            replace(settings, demo_mode=True, demo_allow_run=True),
            registry=registry,
        )
    )
    with demo:
        started = demo.post(
            "/api/graphs/demo-skill/run",
            json={"mode": "mock", "input": {"task": "x"}},
        )
        assert started.status_code == 422, started.text
        details = started.json()["error"]["details"]["unsafe_nodes"]
        assert any("write_file" in item["reason"] for item in details), details


def test_demo_run_allows_harmless_tools(client: TestClient, settings, registry) -> None:
    """反向控制：无副作用的工具不该被闸门误伤，否则演示图没法跑。"""
    created = client.post(
        "/api/graphs",
        json={"template": "default_agent", "graph_id": "demo-safe"},
    )
    assert created.status_code == 200, created.text
    document = client.get("/api/graphs/demo-safe").json()["document"]
    tool_node = next(node for node in document["nodes"] if node["part"] == "tool_executor")
    tool_node["config"] = {"tool_allowlist": ["echo", "calc"], "skill_ids": []}
    saved = client.put(
        "/api/graphs/demo-safe",
        json={"document": document, "base_revision": document["revision"]},
    )
    assert saved.status_code == 200, saved.text

    demo = TestClient(
        create_app(
            replace(settings, demo_mode=True, demo_allow_run=True),
            registry=registry,
        )
    )
    with demo:
        started = demo.post(
            "/api/graphs/demo-safe/run",
            json={"mode": "mock", "input": {"task": "x"}},
        )
        assert started.status_code == 200, started.text


def test_demo_rate_limit_ignores_spoofed_xff_from_untrusted_client(tmp_path) -> None:
    data_dir = tmp_path / "data"
    settings = Settings(
        data_dir=data_dir,
        db_path=data_dir / "index.sqlite",
        workspace_dir=tmp_path / "workspace",
        demo_mode=True,
        demo_allow_run=True,
        demo_max_runs_per_hour=1,
    )
    registry = Registry()
    registry.load_builtins()
    with TestClient(create_app(settings, registry=registry)) as client:
        first = client.post(
            "/api/graphs/nope/run",
            json={"mode": "mock"},
            headers={"X-Forwarded-For": "1.2.3.4"},
        )
        assert first.status_code == 404, first.text
        second = client.post(
            "/api/graphs/nope/run",
            json={"mode": "mock"},
            headers={"X-Forwarded-For": "5.6.7.8"},
        )
        assert second.status_code == 429, second.text
