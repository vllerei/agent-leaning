"""Q12 S13 后端验收（R5 的后端一半 + D130 + D133）。

三级来源用真 HTTP 的 `POST /api/graphs/validate` 走：那里才有容器里那份带"读已装包"回调的
编译器——临时 new 一个 Compiler 会把挂包图永远判成坏图（D130 修的就是这个）。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi.testclient import TestClient

from app.contracts.packs import CapabilityPack, ToolDef
from app.core.config import Settings
from app.generators.template import instantiate

PACK = CapabilityPack(
    slug="s13-pack",
    label="S13 包",
    tools=[ToolDef(id="echo", schema_ref="echo", impl_ref="echo", timeout_s=35)],
    # D155：pack 这一级兜底来自 node_defaults（不再是"工具 timeout_s"那条单例规则）
    node_defaults={"tool_executor": {"timeout_s": 35}},
)


def document(template: str, graph_id: str) -> dict[str, Any]:
    return instantiate(template, graph_id=graph_id, label=graph_id).model_dump(mode="json")


def validate(client: TestClient, doc: dict[str, Any]) -> dict[str, Any]:
    response = client.post("/api/graphs/validate", json={"document": doc, "level": "full"})
    assert response.status_code == 200, response.text
    return response.json()


def install_pack(client: TestClient) -> None:
    response = client.put(f"/api/packs/{PACK.slug}", json=PACK.model_dump(mode="json"))
    assert response.status_code == 200, response.text


def test_effective_configs_node_wins_over_default(client: TestClient) -> None:
    """没写 = `default`（值来自 schema），写了 = `node`（值就是写的那个）。"""
    doc = document("linear", "s13-defaults")
    body = validate(client, doc)
    tools_id = next(
        node_id
        for node_id, item in body["effective_configs"].items()
        if "timeout_s" in item["sources"]
    )
    entry = body["effective_configs"][tools_id]
    assert entry["sources"]["timeout_s"] == "default", entry
    assert entry["config"]["timeout_s"] == 20, entry

    doc["nodes"][1]["config"]["timeout_s"] = 30  # tools 节点显式覆盖
    changed = validate(client, doc)["effective_configs"][tools_id]
    assert changed["sources"]["timeout_s"] == "node", changed
    assert changed["config"]["timeout_s"] == 30, changed


def test_pack_default_is_a_real_source(client: TestClient) -> None:
    """D130/D29：包里工具的 timeout_s 是 pack 这一级；写了 node 值则仍然 node 赢。"""
    install_pack(client)
    doc = document("linear", "s13-pack-default")
    doc["packs"] = [PACK.slug]
    body = validate(client, doc)
    assert body["ok"] is True, body["errors"]
    tools_id = next(
        node_id
        for node_id, item in body["effective_configs"].items()
        if item["sources"].get("timeout_s") == "pack"
    )
    entry = body["effective_configs"][tools_id]
    assert entry["config"]["timeout_s"] == 35, entry

    doc["nodes"][1]["config"]["timeout_s"] = 12
    overridden = validate(client, doc)["effective_configs"][tools_id]
    assert overridden["sources"]["timeout_s"] == "node", overridden


def test_attached_pack_graph_runs(client: TestClient) -> None:
    """D130 的实际效果：挂了已装包的图**能跑**（以前一律 REF_NOT_FOUND 拦死）。"""
    install_pack(client)
    doc = document("linear", "s13-run-pack")
    doc["packs"] = [PACK.slug]
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "s13-run-pack"})
    assert created.status_code == 200, created.text
    saved = client.put("/api/graphs/s13-run-pack", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200, saved.text
    response = client.post(
        "/api/graphs/s13-run-pack/run", json={"mode": "mock", "input": {"task": "挂包跑一次"}}
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "running"


def test_pack_update_changes_config_hash(client: TestClient) -> None:
    """D145：包体是语义输入。换包后 `config_hash` 必须变，生效值必须跟着变成新包的值。

    以前包内容不进 hash：PUT 覆盖包之后 `config_hash` 不变 → 编译缓存继续用旧包，
    而 `effective_configs` 报的却是新包，同一个事实两种说法。
    """

    def pack_body(timeout_s: int) -> dict[str, Any]:
        return CapabilityPack(
            slug=PACK.slug,
            label=PACK.label,
            tools=[ToolDef(id="echo", schema_ref="echo", impl_ref="echo", timeout_s=20)],
            node_defaults={"tool_executor": {"timeout_s": timeout_s}},
        ).model_dump(mode="json")

    install_pack(client)  # 35
    doc = document("linear", "s13-hash")
    doc["packs"] = [PACK.slug]
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": "s13-hash"})
    assert created.status_code == 200
    saved = client.put("/api/graphs/s13-hash", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200, saved.text
    hash_before = client.get("/api/graphs/s13-hash").json()["config_hash"]
    tools_before = next(
        item
        for item in validate(client, doc)["effective_configs"].values()
        if item["sources"].get("timeout_s") == "pack"
    )
    assert tools_before["config"]["timeout_s"] == 35

    assert (
        client.put(f"/api/packs/{PACK.slug}", json=pack_body(40)).status_code == 200
    )
    hash_after = client.get("/api/graphs/s13-hash").json()["config_hash"]
    assert hash_after != hash_before, "包换了但 config_hash 没变：缓存会一直用旧包"
    tools_after = next(
        item
        for item in validate(client, doc)["effective_configs"].values()
        if item["sources"].get("timeout_s") == "pack"
    )
    assert tools_after["config"]["timeout_s"] == 40

    # 运行记录用的是新 hash：证明编译缓存也随包失效
    run = client.post(
        "/api/graphs/s13-hash/run", json={"mode": "mock", "input": {"task": "换包后"}}
    )
    assert run.status_code == 200, run.text
    assert run.json()["config_hash"] == hash_after


def test_missing_pack_still_errors(client: TestClient) -> None:
    """引用没装的包才是真错误：error + REF_NOT_FOUND + field=packs。"""
    doc = document("linear", "s13-ghost")
    doc["packs"] = ["not-installed"]
    body = validate(client, doc)
    assert body["ok"] is False
    issues = [item for item in body["errors"] if item["field"] == "packs"]
    assert issues and issues[0]["code"] == "REF_NOT_FOUND", issues


def test_resume_after_graph_file_deleted_is_refused(
    client: TestClient, settings: Settings
) -> None:
    """D133：当前图读不到时不退化成"按旧文档比"——显式拒绝。"""
    created = client.post("/api/graphs", json={"template": "approval", "graph_id": "s13-gone"})
    assert created.status_code == 200
    started = client.post(
        "/api/graphs/s13-gone/run", json={"mode": "mock", "input": {"task": "删图再看"}}
    )
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]

    for _ in range(200):
        if client.get(f"/api/runs/{run_id}").json()["status"] == "awaiting_input":
            break
    else:  # pragma: no cover - 没停住就是产品 bug，不该继续测下面
        raise AssertionError("运行没有停在审批上")

    # 图文件是真相源：删掉它，`_current_document` 就读不到当前定义了
    graph_dir = Path(settings.graphs_dir) / "s13-gone"
    for path in graph_dir.glob("*.json"):
        path.unlink()

    response = client.post(f"/api/runs/{run_id}/resume", json={"decision": "approved"})
    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert error["code"] == "INCOMPATIBLE_SNAPSHOT", error
    assert "当前图定义读不到" in error["message"], error
