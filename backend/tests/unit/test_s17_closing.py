"""收尾片的三项必修。

这一轮不加功能，只把"能运行"缺的三块闭掉：

- **D180**：包里明明有 prompt/schema，节点写了引用却必 400（KI-4）。运行期一直认这些引用，
  是校验层把它们堵死了——所以修法在 L1，不在零件。
- **D181**：`Settings.db_path` 默认相对 cwd，漏传就把数据写进 `backend/data`（KI-6）。
  派生自 `data_dir` 之后，"忘了传"不再等于"污染了一个不该存在的目录"。
- **D182**：门禁红绿灯混过环境红（KI-5）。这里钉住配置口径（`retries: 0`、放宽的 timeout、
  分类脚本存在），确保以后没人拿 retries 把真红洗绿。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import DEFAULT_DB_NAME, Settings, load_settings

PACK_A = {
    "slug": "s17-pack-a",
    "label": "A 包",
    "tools": [{"id": "echo", "schema_ref": "echo", "impl_ref": "echo"}],
    "prompts": {"decide": "做个决定"},
    # 这份本体是 react_step 形状的：`output_schema_ref` 指向它时，图的条件边才真的能读到
    # action=tool/final。用一份与图不匹配的 schema 来验"run 200"是自欺欺人（会卡在路由上）。
    "schemas": {
        "decision": {
            "type": "object",
            "required": ["action"],
            "properties": {
                "action": {"enum": ["tool", "final"]},
                "answer": {"type": "string"},
            },
        }
    },
    "context_policies": {"recent": {"max_chars": 2000, "note": "留给 D180 的容器"}},
    "model_profiles": {"cheap": {"model": "m-a"}},
}
# 同名容器：裸名引用在这里必须报**歧义**，而不是让校验层替用户挑一个包
PACK_B = {
    "slug": "s17-pack-b",
    "label": "B 包",
    "prompts": {"decide": "另一个决定"},
    "schemas": {"decision": {"type": "object", "properties": {"x": {"type": "string"}}}},
}


def put_pack(client: TestClient, body: dict[str, Any]) -> None:
    response = client.put(f"/api/packs/{body['slug']}", json=body)
    assert response.status_code == 200, response.text


def graph_with(client: TestClient, graph_id: str, node_config: dict[str, Any], slugs: list[str]):
    """建一张 react 图，把 model 节点配置与挂包换成给定值；输出：文档。"""
    created = client.post("/api/graphs", json={"template": "react", "graph_id": graph_id})
    assert created.status_code == 200, created.text
    doc = client.get(f"/api/graphs/{graph_id}").json()["document"]
    doc["packs"] = slugs
    for node in doc["nodes"]:
        if node["part"] == "model":
            node["config"] = node_config
    saved = client.put(f"/api/graphs/{graph_id}", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200, saved.text
    return doc


def ref_errors(result: dict[str, Any]) -> list[str]:
    return [
        item["message"]
        for item in result["errors"]
        if item["code"] == "REF_NOT_FOUND"
    ]


# ---------------------------------------------------------------------- D180
def test_refs_to_installed_pack_no_longer_blocked(client: TestClient) -> None:
    """KI-4 闭：包里有 prompt/schema/context_policy，写了引用就不该再被判不存在。"""
    put_pack(client, PACK_A)
    doc = graph_with(
        client,
        "s17-refs-ok",
        {"pack": PACK_A["slug"], "prompt_ref": "decide", "output_schema_ref": "decision"},
        [PACK_A["slug"]],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    assert ref_errors(result) == [], result["errors"]

    started = client.post(
        "/api/graphs/s17-refs-ok/run", json={"mode": "mock", "input": {"task": "带引用跑一次"}}
    )
    # 这条断言是本轮的核心：以前这里必然是 400（校验闸门堵死运行期认的引用）
    assert started.status_code == 200, started.text


def test_slug_dot_name_form_resolves(client: TestClient) -> None:
    """D180：`<slug>.<name>` 形式来源唯一，不存在歧义也不要求节点再写 pack。"""
    put_pack(client, PACK_A)
    put_pack(client, PACK_B)
    doc = graph_with(
        client,
        "s17-refs-slug",
        {"output_schema_ref": f"{PACK_A['slug']}.decision"},
        [PACK_A["slug"], PACK_B["slug"]],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    assert ref_errors(result) == [], result["errors"]


def test_bare_name_in_two_packs_names_the_ambiguity(client: TestClient) -> None:
    """两个包都供着同名 `decision`：不猜，点名歧义并要求写 slug。"""
    put_pack(client, PACK_A)
    put_pack(client, PACK_B)
    doc = graph_with(
        client, "s17-refs-ambiguous", {"output_schema_ref": "decision"},
        [PACK_A["slug"], PACK_B["slug"]],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    messages = ref_errors(result)
    assert messages, result["errors"]
    assert "多个已挂包里都有" in messages[0], messages
    assert PACK_A["slug"] in messages[0] and PACK_B["slug"] in messages[0], messages
    assert "<slug>.decision" in messages[0], "要给出可写的无歧义形式（<slug>.<name>）"


def test_unresolved_placeholder_still_not_a_real_schema(client: TestClient) -> None:
    """D158 延伸：旧引用形式迁来的占位本体不算"包里有这份 schema"（照着它生成等于瞎编）。"""
    legacy = dict(PACK_A, slug="s17-pack-legacy", schemas={"decision": "old_ref_name"})
    put_pack(client, legacy)
    doc = graph_with(
        client,
        "s17-refs-unresolved",
        {"output_schema_ref": "s17-pack-legacy.decision"},
        ["s17-pack-legacy"],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    messages = ref_errors(result)
    assert messages, result["errors"]
    assert "s17-pack-legacy.decision" in messages[0], messages


def test_missing_name_still_refused(client: TestClient) -> None:
    """放宽只放宽"真的存在"的那批：写个包里有的名字之外，仍旧 REF_NOT_FOUND。"""
    put_pack(client, PACK_A)
    doc = graph_with(
        client,
        "s17-refs-missing",
        {"pack": PACK_A["slug"], "prompt_ref": "not_in_pack"},
        [PACK_A["slug"]],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    messages = ref_errors(result)
    assert messages and "not_in_pack" in messages[0], messages


def test_explicit_pack_narrows_the_search(client: TestClient) -> None:
    """节点显式写了 `pack=A` 而 prompt 只在 B 里：运行期拿不到它（model.py 只读那个包），
    所以校验层也不许因为"B 里有"就放行。"""
    put_pack(client, PACK_A)
    other = dict(PACK_B, slug="s17-pack-c", prompts={"only_here": "x"})
    put_pack(client, other)
    doc = graph_with(
        client,
        "s17-refs-narrow",
        {"pack": PACK_A["slug"], "prompt_ref": "only_here"},
        [PACK_A["slug"], other["slug"]],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    messages = ref_errors(result)
    assert messages and "only_here" in messages[0], messages


def test_context_ref_resolves(client: TestClient) -> None:
    """`context_ref` 走同一条容器规则（pack.context_policies）。"""
    put_pack(client, PACK_A)
    doc = graph_with(
        client,
        "s17-refs-context",
        {"context_ref": f"{PACK_A['slug']}.recent"},
        [PACK_A["slug"]],
    )
    result = client.post("/api/graphs/validate", json={"document": doc, "level": "full"}).json()
    assert all("context_ref" not in item["message"] for item in result["errors"]), result["errors"]


def create_app_for(data_dir: Path) -> Any:
    """用**只给 data_dir**的 Settings 起 app（正是过去会污染 cwd 的那种构造）。"""
    from app.main import create_app
    from app.parts.registry import Registry

    settings = Settings(data_dir=data_dir)  # 故意不传 db_path
    registry = Registry()
    registry.load_builtins()
    return create_app(settings, registry=registry)


# ---------------------------------------------------------------------- D181
def test_db_path_derives_from_data_dir(tmp_path: Path) -> None:
    """只给 data_dir 时索引库落在它下面——漏传不再等于污染 cwd。"""
    data_dir = tmp_path / "sandbox"
    settings = Settings(data_dir=data_dir)
    assert settings.db_path == data_dir / DEFAULT_DB_NAME, settings.db_path

    explicit = Settings(data_dir=data_dir, db_path=tmp_path / "elsewhere.sqlite")
    assert explicit.db_path == tmp_path / "elsewhere.sqlite"

    from_env = load_settings({"DATA_DIR": str(tmp_path / "from-env")})
    assert from_env.db_path == tmp_path / "from-env" / DEFAULT_DB_NAME
    both = load_settings(
        {"DATA_DIR": str(tmp_path / "a"), "DB_PATH": str(tmp_path / "b.sqlite")}
    )
    assert both.db_path == tmp_path / "b.sqlite", "显式 DB_PATH 必须仍然优先"


def test_constructing_settings_does_not_touch_cwd(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """把 cwd 换到一个空目录，真跑一次运行：除 data_dir 外不该多出任何目录。"""
    untouched = tmp_path / "cwd"
    untouched.mkdir()
    monkeypatch.chdir(untouched)
    data_dir = tmp_path / "data"
    client = TestClient(create_app_for(data_dir))
    with client:
        created = client.post("/api/graphs", json={"template": "linear", "graph_id": "s17-cwd"})
        assert created.status_code == 200, created.text
        run = client.post(
            "/api/graphs/s17-cwd/run", json={"mode": "mock", "input": {"task": "别写到我脚下"}}
        )
        assert run.status_code == 200, run.text
    assert not (untouched / "data").exists(), "又往 cwd 里写了一个 data/ —— D181 没生效"
    assert (data_dir / DEFAULT_DB_NAME).exists()



# ---------------------------------------------------------------------- D182
def test_gate_config_has_no_retry_masking_and_wider_timeouts() -> None:
    """口径钉住：`retries: 0`（不拿重试洗红）+ 覆盖冷编译的超时。写反了这里就红。"""
    config = Path(__file__).resolve().parents[3] / "frontend" / "playwright.config.ts"
    text = config.read_text(encoding="utf-8")
    assert "retries: 0" in text, "retries 被改回非 0：环境红会被洗成绿"
    assert "timeout: 90_000" in text, text[:400]


def test_check_e2e_separates_infra_from_assertion_reds() -> None:
    """分类脚本必须在：环境红 → exit 2（本轮无门禁结论），断言红 → exit 1。"""
    script = Path(__file__).resolve().parents[3] / "check-e2e.sh"
    text = script.read_text(encoding="utf-8")
    assert "断言红" in text and "环境红" in text, "分类口径没了：红绿灯又会把环境问题算成产品缺陷"
    assert "exit 2" in text
    assert ":8000 已被监听进程占用" in text or "已被监听进程占用" in text, "端口预探被删了"


def test_pack_body_round_trips_containers(client: TestClient) -> None:
    """包体读写仍带着 prompts/schemas/context_policies（D180 的解析靠它们在场）。"""
    put_pack(client, PACK_A)
    body = client.get(f"/api/packs/{PACK_A['slug']}").json()
    assert "decide" in json.dumps(body["prompts"]), body
    assert "decision" in json.dumps(body["schemas"]), body
    assert "recent" in json.dumps(body["context_policies"]), body
