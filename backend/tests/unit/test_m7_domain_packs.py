"""M7：内置领域包与导出代码骨架。"""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.packs.installed import load_installed


def test_domain_packs_catalog_and_detail(client: TestClient) -> None:
    response = client.get("/api/domain-packs")
    assert response.status_code == 200, response.text
    packs = {item["slug"]: item for item in response.json()["packs"]}
    assert {"support", "docs", "ops"} <= set(packs)
    assert packs["docs"]["rule_count"] >= 1
    assert packs["support"]["guard_rules"]

    detail = client.get("/api/domain-packs/support")
    assert detail.status_code == 200, detail.text
    body = detail.json()
    assert body["slug"] == "support"
    assert body["node_defaults"]["guard"]["rules"]
    assert body["prompts"]["role_prompt"]
    assert client.get("/api/domain-packs/nope").status_code == 404


def test_builtin_pack_resolves_without_db_install(client: TestClient) -> None:
    container = client.app.state.container  # type: ignore[attr-defined]
    packs = load_installed(
        container.connection,
        container.settings.blobs_dir,
        ["support"],
    )
    assert packs["support"].label == "客服 / FAQ"
    assert "support_no_promise" in packs["support"].rules


def test_export_includes_code_scaffold(client: TestClient) -> None:
    created = client.post(
        "/api/graphs", json={"template": "agent_full", "graph_id": "m7-scaffold"}
    )
    assert created.status_code == 200, created.text
    exported = client.post("/api/graphs/m7-scaffold/export")
    assert exported.status_code == 200, exported.text
    includes = set(exported.json()["includes"])
    assert {
        "rules.json",
        "readiness.json",
        "scaffold/README.md",
        "scaffold/tool_adapter.py",
        "scaffold/rule_adapter.py",
        "scaffold/test_tool_contracts.py",
    } <= includes
