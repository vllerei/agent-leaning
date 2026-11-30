"""Q15 片头：Mock 场景端点（D161）+ 占位本体 fail closed（D158）。

场景是"这次怎么跑"的配方：存进去的 `mock_script` 必须能在下一次运行时真的生效——
否则"场景"只是一个 JSON 文件，不是一个功能。

D158 的另一半：旧引用形式**读得进来、导得出去，但过不了校验**。这三条测试盯的就是
"兼容"没有被偷偷做成"放宽"：如果哪天有人把 x-unresolved 的判断删了，
这里会立刻变绿不了（未校验的审批回执会被放行）。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.contracts.json_schema import JsonSchema
from app.contracts.packs import CapabilityPack, normalize_schemas
from app.contracts.schemas import is_unresolved, unresolved_message
from app.storage.scenarios import ScenarioError, scenario_path
from tests.unit.test_s5_run import wait_trace
from tests.unit.test_s14_pack_schema import (
    PACK,
    approval_with_pack_schemas,
    put_pack,
    wait_status,
)

SCRIPT: dict[str, Any] = {
    "nodes": {"analyze": {"action": "final", "text": "钉死收口"}},
    "faults": [{"target": "echo", "mode": "raise", "at_call": 1, "error": "SCENARIO_FAULT"}],
    "pacing_ms": 0,
}


def read_error(response: Any) -> dict[str, Any]:
    return response.json()["error"]


# ---------------------------------------------------------------------- D161 存取
def test_scenario_put_get_and_list_round_trip(client: TestClient) -> None:
    """H7：PUT → GET → 列表 三处一致，且文件真落在 `data/mocks/` 下。"""
    written = client.put(
        "/api/scenarios/s15-demo", json={"input": {"task": "从场景来"}, "mock_script": SCRIPT}
    )
    assert written.status_code == 200, written.text
    body = written.json()
    assert body["scenario_id"] == "s15-demo"
    assert body["input"] == {"task": "从场景来"}
    assert body["mock_script"]["nodes"]["analyze"]["action"] == "final"
    assert body["mock_script"]["faults"][0]["error"] == "SCENARIO_FAULT"

    read = client.get("/api/scenarios/s15-demo")
    assert read.status_code == 200
    assert read.json() == body

    listed = client.get("/api/scenarios").json()
    assert listed["total"] == 1, listed
    item = listed["scenarios"][0]
    assert item == {
        "scenario_id": "s15-demo",
        "updated_at": item["updated_at"],
        "node_count": 1,
        "fault_count": 1,
        "pacing_ms": 0,
    }, item

    mocks_dir = client.app.state.container.settings.mocks_dir
    assert (mocks_dir / "s15-demo.json").exists()


def test_scenario_overwrite_is_total_and_missing_is_404(client: TestClient) -> None:
    """覆盖写就是整体覆盖（不留旧键）；读不存在的场景是 404，不是空配方。"""
    first = client.put(
        "/api/scenarios/s15-demo", json={"input": {"task": "一"}, "mock_script": SCRIPT}
    )
    assert first.status_code == 200
    second = client.put("/api/scenarios/s15-demo", json={"input": {"task": "二"}})
    assert second.status_code == 200
    body = second.json()
    assert body["input"] == {"task": "二"}
    assert body["mock_script"] is None  # 旧脚本不残留：整体覆盖，不 merge

    missing = client.get("/api/scenarios/never-saved")
    assert missing.status_code == 404, missing.text
    assert read_error(missing)["details"] == {"scenario_id": "never-saved"}


def test_scenario_body_is_validated_as_mock_script(client: TestClient) -> None:
    """`MockScript` 的 extra=forbid 在 API 边界生效：写错键要 422，不能被静默丢掉。"""
    bad = client.put(
        "/api/scenarios/s15-bad",
        json={"input": {}, "mock_script": {"nodes": {"analyze": {"action": "maybe"}}}},
    )
    assert bad.status_code == 422, bad.text

    stray = client.put(
        "/api/scenarios/s15-bad", json={"input": {}, "mock_script": {"script": SCRIPT}}
    )
    assert stray.status_code == 422, stray.text


def test_scenario_id_pattern_is_the_path_guard(tmp_path: Path) -> None:
    """id 的 pattern 同时是路径边界：不匹配就没有 `..`、没有斜杠、没有绝对路径。"""
    for bad in ("../evil", "a/b", "Bad-Id", "-lead", "", "x" * 65, "ok_id"):
        with pytest.raises(ScenarioError):
            scenario_path(tmp_path, bad)
    # 只允许小写字母开头、字母数字与连字符（与 graph_id 同规）
    assert scenario_path(tmp_path, "ok-id").name == "ok-id.json"


def test_run_loads_the_stored_scenario_when_only_id_is_given(client: TestClient) -> None:
    """D161 的复用面：只给 `scenario_id` 时按存下来的配方跑——钉 final 就不该走工具。"""
    created = client.post("/api/graphs", json={"template": "react", "graph_id": "s15-scenario"})
    assert created.status_code == 200, created.text
    pinned = {"nodes": {"agent": {"action": "final", "text": "从场景钉住"}}, "faults": []}
    assert client.put(
        "/api/scenarios/s15-run", json={"input": {"task": "用场景跑"}, "mock_script": pinned}
    ).status_code == 200

    started = client.post(
        "/api/graphs/s15-scenario/run", json={"mode": "mock", "scenario_id": "s15-run"}
    )
    assert started.status_code == 200, started.text
    trace = wait_trace(client, started.json()["run_id"])
    visited = {item["node_id"] for item in trace if item["event"] == "node_start"}
    assert "tools" not in visited, visited  # 路径真的被场景改变了
    assert any(
        item["event"] == "run_start" and "用场景跑" in item["payload"]["input_preview"]
        for item in trace
    ), trace


def test_run_with_missing_scenario_is_rejected_not_empty(client: TestClient) -> None:
    """场景不存在 → 404：不能静默按"空脚本"跑，那和"场景本来就是空的"分不开。"""
    created = client.post("/api/graphs", json={"template": "react", "graph_id": "s15-noscript"})
    assert created.status_code == 200, created.text
    response = client.post(
        "/api/graphs/s15-noscript/run", json={"mode": "mock", "scenario_id": "ghost"}
    )
    assert response.status_code == 404, response.text


def test_explicit_script_wins_over_stored_scenario(client: TestClient) -> None:
    """两处都给时显式 `mock_script` 优先：面板上刚改还没存的东西比存档更能代表意图。"""
    created = client.post("/api/graphs", json={"template": "react", "graph_id": "s15-both"})
    assert created.status_code == 200, created.text
    stored = {"nodes": {"agent": {"action": "final", "text": "存档"}}, "faults": []}
    given = {"nodes": {"agent": {"action": "tool", "tool": "echo", "args": {}}}, "faults": []}
    assert client.put(
        "/api/scenarios/s15-both", json={"input": {"task": "冲突"}, "mock_script": stored}
    ).status_code == 200

    started = client.post(
        "/api/graphs/s15-both/run",
        json={"mode": "mock", "scenario_id": "s15-both", "mock_script": given},
    )
    assert started.status_code == 200, started.text
    trace = wait_trace(client, started.json()["run_id"])
    visited = {item["node_id"] for item in trace if item["event"] == "node_start"}
    assert "tools" in visited, visited


# ---------------------------------------------------------------------- D158
def test_legacy_reference_becomes_marked_placeholder_not_a_real_schema() -> None:
    """G33 的兼容读取 + D158 的标记：形状合法，但明确写着"这里没有本体"。"""
    pack = CapabilityPack.model_validate(
        {"slug": "s15-legacy", "label": "旧包", "schemas": {"decision": "legacy_ref"}}
    )
    dumped = pack.model_dump(mode="json", by_alias=True, exclude_none=True)["schemas"]["decision"]
    assert dumped["x-unresolved"] is True, dumped
    assert "legacy_ref" in dumped["description"]
    assert is_unresolved(dumped) and is_unresolved(JsonSchema.model_validate(dumped))
    # 本体形式不该被误标
    real = normalize_schemas({"decision": {"type": "object", "properties": {}}})
    assert not is_unresolved(real["decision"])  # type: ignore[index]
    assert "x-unresolved" in unresolved_message("s15-legacy.decision")


def test_unresolved_placeholder_blocks_the_run(client: TestClient) -> None:
    """D158（H8）：审批引用占位本体时 L1 就拒绝——兼容的是数据，不是校验。"""
    put_pack(client)  # 让 payload_schema 那一路是通的，红的只能是因为占位本体
    pack = CapabilityPack.model_validate(
        {
            "slug": "s15-legacy-run",
            "label": "旧包",
            "schemas": {"approval_decision": "legacy_ref"},
        }
    )
    put = client.put(f"/api/packs/{pack.slug}", json=pack.model_dump(mode="json"))
    assert put.status_code == 200, put.text

    doc = approval_with_pack_schemas("s15-legacy-graph")
    doc["packs"] = [PACK.slug, pack.slug]
    doc["interrupts"]["approve"]["resume_schema"] = f"{pack.slug}.approval_decision"
    assert client.post(
        "/api/graphs", json={"template": "approval", "graph_id": "s15-legacy-graph"}
    ).status_code == 200
    validated = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    refusals = [item for item in validated["errors"] if item["code"] == "REF_NOT_FOUND"]
    assert refusals, validated["errors"]
    assert any(f"{pack.slug}.approval_decision" in json.dumps(item, ensure_ascii=False)
               for item in refusals), refusals

    saved = client.put(
        "/api/graphs/s15-legacy-graph", json={"document": doc, "base_revision": 1}
    )
    assert saved.status_code == 200, saved.text
    started = client.post(
        "/api/graphs/s15-legacy-graph/run", json={"mode": "mock", "input": {"task": "占位审批"}}
    )
    assert started.status_code == 400, started.text  # 运行闸门：不跑一张校验不过的图


def test_unresolved_marker_survives_storage_and_read_back(client: TestClient) -> None:
    """包里存的是标记本身，不是"其实有本体"：GET 回读仍看得见 x-unresolved。"""
    pack = CapabilityPack.model_validate(
        {"slug": "s15-legacy-read", "label": "旧包", "schemas": {"x": "legacy_ref"}}
    )
    assert client.put(
        f"/api/packs/{pack.slug}", json=pack.model_dump(mode="json")
    ).status_code == 200
    body = client.get(f"/api/packs/{pack.slug}").json()
    dumped = json.dumps(body["schemas"], ensure_ascii=False)
    # 这个 API 直接 `model_dump`，看到的是 Python 名 `x_unresolved`；导出侧是别名 `x-unresolved`。
    # 两种拼法都要被认出来（`is_unresolved` 两种都读），否则"没有本体"会在某一路静默消失。
    assert "unresolved" in dumped, body
    assert is_unresolved(body["schemas"]["x"])


def test_real_pack_schema_still_validates_after_d158(client: TestClient) -> None:
    """反向保底：新包写真本体，D158 不能把它一起拦掉（fail closed 只拦占位）。"""
    put_pack(client)
    doc = approval_with_pack_schemas("s15-real-schema")
    assert client.post(
        "/api/graphs", json={"template": "approval", "graph_id": "s15-real-schema"}
    ).status_code == 200
    assert client.put(
        "/api/graphs/s15-real-schema", json={"document": doc, "base_revision": 1}
    ).status_code == 200
    started = client.post(
        "/api/graphs/s15-real-schema/run", json={"mode": "mock", "input": {"task": "本体审批"}}
    )
    assert started.status_code == 200, started.text
    detail = wait_status(client, started.json()["run_id"], {"awaiting_input"})
    definition = detail["pending_interrupt"]["schema_definition"]
    assert definition.get("required") == ["decision", "reason"], definition
