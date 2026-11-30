"""Q14 S14：包 schema 本体进运行期（F4）+ node_defaults 的校验（D155）。

D154 之前包里的 schema 只是引用，运行期解析不到就 **fail closed**（G11：宁可 422 也不
放行没校验过的审批回执）。本体入库后那条拒绝应该自己消失——这条测试就是盯这件事：
如果哪天包体又退化成引用，表单会重新变成"永远 422"，这里会先红。
"""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from app.contracts.packs import CapabilityPack, ToolDef
from app.contracts.schemas import APPROVAL_DECISION_SCHEMA, pack_schema_bodies, resolve_schema
from app.generators.template import instantiate

REQUEST_BODY = {
    "type": "object",
    "additionalProperties": False,
    "required": ["question"],
    # human 零件的载荷固定带这四样（问题/任务/待审动作/可选项），包体要容得下它，
    # 否则这条测试测的就不是"包 schema 能否解析"，而是零件自己把自己的载荷判死了。
    "properties": {
        "question": {"type": "string"},
        "task": {"type": ["string", "null"]},
        "pending_action": {"type": ["object", "null"]},
        "decision_options": {"type": "array", "items": {"type": "string"}},
    },
}
# `approval_decision` 路由的 labels 是冻结的（approved/rejected，Q11 §2.1），
# 所以包体能改的是"还要什么"，不能改"决定叫什么"。这条本体就多要一个 reason：
# 内置 schema 不要求它 —— 422 里出现 reason 才证明校验用的是包体而不是内置表。
DECISION_BODY = {
    "type": "object",
    "additionalProperties": False,
    "required": ["decision", "reason"],
    "properties": {
        "decision": {"enum": ["approved", "rejected"]},
        "reason": {"type": "string"},
        "note": {"type": ["string", "null"]},
    },
}

PACK = CapabilityPack(
    slug="s14-pack",
    label="S14 包",
    tools=[ToolDef(id="echo", schema_ref="echo", impl_ref="echo")],
    schemas={"approval_request": REQUEST_BODY, "approval_decision": DECISION_BODY},
    node_defaults={"model": {"temperature": 0.3}},
)


def put_pack(client: TestClient) -> None:
    response = client.put(f"/api/packs/{PACK.slug}", json=PACK.model_dump(mode="json"))
    assert response.status_code == 200, response.text


def wait_status(
    client: TestClient, run_id: str, wanted: set[str], *, timeout: float = 10.0
) -> dict:
    import time

    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.02)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}：{body.get('status')}")


def approval_with_pack_schemas(graph_id: str) -> dict[str, Any]:
    doc = instantiate("approval", graph_id=graph_id, label="包 schema 审批").model_dump(mode="json")
    doc["packs"] = [PACK.slug]
    doc["interrupts"]["approve"] = {
        "payload_schema": f"{PACK.slug}.approval_request",
        "resume_schema": f"{PACK.slug}.approval_decision",
    }
    return doc


def test_pack_schema_bodies_are_keyed_by_slug_dot_name() -> None:
    """`pack_schema_bodies` 的键必须是引用写法本身（`<slug>.<name>`），否则永远解析不到。"""
    bodies = pack_schema_bodies({PACK.slug: PACK})
    assert set(bodies) == {f"{PACK.slug}.approval_request", f"{PACK.slug}.approval_decision"}
    assert resolve_schema(f"{PACK.slug}.approval_decision", bodies) == DECISION_BODY
    # 不带包前缀的名字仍然走内置注册表：包本体不该把内置名顶掉
    assert resolve_schema("approval_decision", bodies) == APPROVAL_DECISION_SCHEMA
    assert resolve_schema("nope.there", bodies) is None


def test_l1_accepts_pack_schema_reference_when_installed(client: TestClient) -> None:
    put_pack(client)
    doc = approval_with_pack_schemas("s14-l1")
    created = client.post("/api/graphs", json={"template": "approval", "graph_id": "s14-l1"})
    assert created.status_code == 200
    saved = client.put("/api/graphs/s14-l1", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200, saved.text
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    stray = [item for item in result["errors"] if "approval_request" in item["message"]]
    assert not stray, stray


def test_l1_still_rejects_missing_pack_or_schema(client: TestClient) -> None:
    doc = approval_with_pack_schemas("s14-ghost")
    doc["packs"] = ["never-installed"]
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    assert result["ok"] is False
    assert any("approval_request" in item["message"] for item in result["errors"]), result["errors"]


def test_approval_form_resolves_pack_schema_and_validates_against_it(
    client: TestClient
) -> None:
    """F4：现场里的 schema 就是包本体；回执按包本体校验（不再有"无法解析"那条 422）。"""
    put_pack(client)
    created = client.post("/api/graphs", json={"template": "approval", "graph_id": "s14-form"})
    assert created.status_code == 200
    doc = approval_with_pack_schemas("s14-form")
    assert client.put(
        "/api/graphs/s14-form", json={"document": doc, "base_revision": 1}
    ).status_code == 200

    started = client.post(
        "/api/graphs/s14-form/run", json={"mode": "mock", "input": {"task": "包 schema 审批"}}
    )
    assert started.status_code == 200, started.text
    run_id = started.json()["run_id"]
    detail = wait_status(client, run_id, {"awaiting_input"})

    pending = detail["pending_interrupt"]
    assert pending["schema"] == f"{PACK.slug}.approval_decision", pending
    assert pending["schema_definition"] == DECISION_BODY, pending

    # 包本体多要一个 reason：内置那套（decision 就够）在这里必须 422
    missing_reason = client.post(f"/api/runs/{run_id}/resume", json={"decision": "approved"})
    assert missing_reason.status_code == 422, missing_reason.text
    assert any("reason" in item for item in missing_reason.json()["error"]["details"]["errors"])
    assert client.get(f"/api/runs/{run_id}").json()["status"] == "awaiting_input"

    ok = client.post(
        f"/api/runs/{run_id}/resume", json={"decision": "approved", "reason": "包本体要求理由"}
    )
    assert ok.status_code == 200, ok.text
    wait_status(client, run_id, {"completed"})


def test_node_defaults_reject_unknown_part_and_field(client: TestClient) -> None:
    """D155：包默认值写错零件或字段名必须 422——写错不会炸运行，只会永远不生效。"""
    bad_part = PACK.model_copy(
        update={"node_defaults": {"no_such_part": {"timeout_s": 1}}}, deep=True
    )
    response = client.put(f"/api/packs/{PACK.slug}", json=bad_part.model_dump(mode="json"))
    assert response.status_code == 422, response.text
    assert "no_such_part" in response.json()["error"]["message"]

    bad_field = PACK.model_copy(
        update={"node_defaults": {"tool_executor": {"not_a_field": 1}}}, deep=True
    )
    second = client.put(f"/api/packs/{PACK.slug}", json=bad_field.model_dump(mode="json"))
    assert second.status_code == 422, second.text
    assert "not_a_field" in second.json()["error"]["message"]


def test_pack_node_defaults_are_the_third_level(client: TestClient) -> None:
    """三级完整：pack 兜底生效 → 节点写了就赢（F3 的后端口径）。"""
    put_pack(client)
    doc = instantiate("linear", graph_id="s14-defaults", label="包兜底").model_dump(mode="json")
    doc["packs"] = [PACK.slug]
    body = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    agent = next(
        item
        for item in body["effective_configs"].values()
        if item["sources"].get("temperature") == "pack"
    )
    assert agent["config"]["temperature"] == 0.3, agent

    doc["nodes"][0]["config"]["temperature"] = 0.9
    changed = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    entry = next(
        item for item in changed["effective_configs"].values() if "temperature" in item["sources"]
    )
    assert entry["sources"]["temperature"] == "node" and entry["config"]["temperature"] == 0.9


def test_legacy_string_schema_reference_is_normalized_on_read() -> None:
    """旧包体把 schemas 写成引用串：读进来必须还是合法模型，且不假装知道本体内容。"""
    legacy = CapabilityPack.model_validate(
        {"slug": "old", "label": "旧包", "schemas": {"thing": "thing_schema_ref"}}
    )
    body = legacy.schemas["thing"]
    dumped = body.model_dump(mode="json", by_alias=True, exclude_none=True)
    assert dumped["type"] == "object"
    assert "thing_schema_ref" in (dumped["description"] or "")


def test_two_packs_disagreeing_about_a_default_fall_back_to_schema_default(
    client: TestClient
) -> None:
    """两个包给同一个零件同一个字段不同值：不猜，退回 schema 默认。

    按 slug 字典序挑一个看着"确定"，其实把包的安装顺序当成了语义，那种隐性优先级最难查。
    """
    first = PACK.model_copy(
        update={"slug": "s14-a", "node_defaults": {"model": {"temperature": 0.1}}}, deep=True
    )
    second = PACK.model_copy(
        update={"slug": "s14-b", "node_defaults": {"model": {"temperature": 0.9}}}, deep=True
    )
    for pack in (first, second):
        response = client.put(f"/api/packs/{pack.slug}", json=pack.model_dump(mode="json"))
        assert response.status_code == 200, response.text

    doc = instantiate("linear", graph_id="s14-ambig", label="两包打架").model_dump(mode="json")
    doc["packs"] = ["s14-a", "s14-b"]
    body = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    sources = [item["sources"] for item in body["effective_configs"].values()]
    assert any(item.get("temperature") == "default" for item in sources), sources
