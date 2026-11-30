"""Q16 硬化片的验收面（J2/J3/J4/J5/J6/J7/J8）。

这一片的主题不是"能不能跑"，是 real **可不可信**：档位要真的发出去、成本要按真价算、
取消要真的断流、没价时不能假装预算被尊重了。所以每条测试都尽量去问**对面那一方**：

- J2 让假服务把它收到的请求体带回来（不是我们自称发了）；
- J5 让服务端数 `aborted`（客户端说"我关了"不算证据，服务端被掐断才算）；
- J3/J7 都配了**反例**：没价时成本必须不判、环境代理必须不被读。
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.contracts.api import RunBudget
from app.contracts.packs import CapabilityPack
from app.contracts.schemas import pack_schema_bodies
from app.core.config import Settings, load_settings
from app.packs.registry import PackRegistry
from app.parts.nodes.model import ModelConfig
from app.parts.tiers import PriceTable, resolve_tier
from app.providers.chat import HTTPChatProvider
from app.providers.usage import BudgetExceededError, UsageMeter
from scripts.fake_llm_server import fake_app, serve
from tests.unit.test_s15_real_provider import (
    client_for,
    events_of,
    real_settings,
    save_linear,
    start_real,
    wait_trace,
)

PACK_PRICE = CapabilityPack.model_validate(
    {
        "slug": "s16-priced",
        "label": "带价的包",
        "tools": [{"id": "echo", "schema_ref": "echo", "impl_ref": "echo"}],
        "model_profiles": {
            "cheap": {"model": "pack-model", "input_usd_per_1k": 0.01, "output_usd_per_1k": 0.03},
            "unpriced": {"model": "pack-model-free"},
        },
    }
)


def put_pack(client: TestClient, pack: CapabilityPack = PACK_PRICE) -> None:
    response = client.put(f"/api/packs/{pack.slug}", json=pack.model_dump(mode="json"))
    assert response.status_code == 200, response.text


def linear_with(client: TestClient, graph_id: str, node_config: dict[str, Any]) -> None:
    """建一张 linear 图并把 `agent` 节点的 config 换成给定值（档位来自这里，D170）。"""
    created = client.post("/api/graphs", json={"template": "linear", "graph_id": graph_id})
    assert created.status_code == 200, created.text
    doc = client.get(f"/api/graphs/{graph_id}").json()["document"]
    for node in doc["nodes"]:
        if node["part"] == "model":
            node["config"] = node_config
    doc["packs"] = [PACK_PRICE.slug]
    saved = client.put(f"/api/graphs/{graph_id}", json={"document": doc, "base_revision": 1})
    assert saved.status_code == 200, saved.text


# ---------------------------------------------------------------------- J2
def test_real_request_carries_node_tier(tmp_path: Path) -> None:
    """J2（退出条件）：节点写的 temperature/max_tokens 与包档位的 model 真的发出去了。"""
    captured: dict[str, Any] = {}
    stats: dict[str, int] = {}
    with serve(fake_app(capture=captured, stats=stats)) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            put_pack(client)
            linear_with(
                client,
                "s16-tier",
                {"model_profile": "cheap", "temperature": 0.2, "max_tokens": 333},
            )
            record = start_real(client, "s16-tier")
            wait_trace(client, record["run_id"])

    body = captured["body"]
    # 档位里的 model 赢过 Settings（Settings 是"没档位时"的默认，不是压过包的值）
    assert body["model"] == "pack-model", body
    assert body["temperature"] == 0.2, body
    assert body["max_tokens"] == 333, body
    assert stats.get("completed") == 1, stats


def test_model_profile_now_passes_l1(tmp_path: Path) -> None:
    """D170 让 `model_profile` 第一次**可解析**：校验层继续一律拒就等于新功能是死的。"""
    data_dir = tmp_path / "data"
    # db_path 必须一起给：Settings 的默认是 ./data/index.sqlite（相对 cwd），
    # 忘传就直接写进 backend/data —— 同一个坑 S15/S16 各咬过一次（已作为问题上交）
    client = client_for(Settings(data_dir=data_dir, db_path=data_dir / "index.sqlite"))
    with client:
        put_pack(client)
        linear_with(client, "s16-l1", {"model_profile": "cheap"})
        result = client.post(
            "/api/graphs/s16-l1/run", json={"mode": "mock", "input": {"task": "档位校验"}}
        )
        assert result.status_code == 200, result.text
        # 写一个包里**没有**的档位名，仍要被抓出来（可解析 ≠ 放行）
        linear_with(client, "s16-bad", {"model_profile": "not-in-pack"})
        refused = client.post("/api/graphs/s16-bad/run", json={"mode": "mock", "input": {}})
        assert refused.status_code == 400, refused.text
        assert "config.model_profile" in json.dumps(refused.json(), ensure_ascii=False)


def test_resolve_tier_prefers_explicit_node_value() -> None:
    """档位 merge 的判据是"节点显式写过"，不是"值不等于默认"（否则包永远让位给 1024）。"""
    packs = PackRegistry([PACK_PRICE])
    written = ModelConfig.model_validate(
        {"model_profile": "cheap", "max_tokens": 5}
    )
    tier = resolve_tier(written, packs=packs, default_price=None)
    assert tier.max_tokens == 5 and tier.priced_by == "pack", tier
    assert tier.model == "pack-model"

    untouched = ModelConfig.model_validate({"model_profile": "cheap"})
    defaulted = resolve_tier(untouched, packs=packs, default_price=None)
    assert defaulted.max_tokens == untouched.max_tokens  # 零件默认值，不是档位值

    # 档位没价时落到 Settings 兜底；两边都没有 → 没有价（不拿 0 假装算得出）
    free = resolve_tier(
        ModelConfig.model_validate({"model_profile": "unpriced"}),
        packs=packs,
        default_price=PriceTable(0.02, 0.04),
    )
    assert free.priced_by == "settings" and free.price == PriceTable(0.02, 0.04), free
    no_pack = resolve_tier(
        ModelConfig.model_validate({}), packs=PackRegistry([]), default_price=None
    )
    assert no_pack.price is None and no_pack.priced_by == "none", no_pack


def test_legacy_model_profile_string_still_reads() -> None:
    """D172 值类型变了但旧包体不能读不进来（与 D154 的 schemas 同一条兼容路子）。"""
    pack = CapabilityPack.model_validate({"slug": "s16-legacy", "label": "旧包",
                                         "model_profiles": {"fast": "gpt-old"}})
    entry = pack.model_profiles["fast"]
    assert entry.model == "gpt-old" and entry.input_usd_per_1k is None, entry


# ---------------------------------------------------------------------- J3
def test_pack_price_makes_cost_real(tmp_path: Path) -> None:
    """J3（退出条件）：成本按包档位价算出来（11 in / 7 out × 0.01/0.03 每 1k）。"""
    with serve(fake_app()) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            put_pack(client)
            linear_with(client, "s16-cost", {"model_profile": "cheap"})
            record = start_real(client, "s16-cost")
            trace = wait_trace(client, record["run_id"])
    usage = events_of(trace, "run_end")[-1]["payload"]["usage"]
    assert usage["priced"] is True, usage
    assert usage["cost_usd"] == round(11 / 1000 * 0.01 + 7 / 1000 * 0.03, 8), usage


def test_unpriced_disables_cost_budget_but_not_token_budget(tmp_path: Path) -> None:
    """J3 反面：没价时 `max_cost_usd` **不生效并说一句话**，`max_tokens` 照常终止。"""
    with serve(fake_app()) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            put_pack(client)
            # unpriced 档位有 model 没价，Settings 也没配兜底价 → 成本算不出
            linear_with(client, "s16-nocost", {"model_profile": "unpriced"})
            record = start_real(
                client, "s16-nocost", budget={"max_cost_usd": 0.0000001}
            )
            detail = wait_trace(client, record["run_id"])
            status = client.get(f"/api/runs/{record['run_id']}").json()["status"]
            assert status == "completed", detail
            warnings = [
                item for item in events_of(detail, "log") if item.get("status") == "warning"
            ]
            assert any("成本预算本次不生效" in item["payload"]["message"] for item in warnings), (
                warnings
            )

            # 同一份没价配置下，token 上限仍然拦得住
            over = start_real(client, "s16-nocost", budget={"max_tokens": 1})
            wait_trace(client, over["run_id"])
            assert client.get(f"/api/runs/{over['run_id']}").json()["status"] == "failed"


def test_price_table_math_is_per_1k() -> None:
    """每 1k 计价（D172），不是每 token——单位错一个数量级，预算判定就全反了。"""
    price = PriceTable(1.0, 2.0)
    assert price.cost_usd(1000, 1000) == 3.0
    assert price.cost_usd(0, 0) == 0.0
    meter = UsageMeter()
    meter.add(prompt_tokens=1000, completion_tokens=0, price=price)
    with pytest.raises(BudgetExceededError):
        meter.check(RunBudget(max_cost_usd=0.5))


# ---------------------------------------------------------------------- J4
def test_long_reply_trace_is_one_aggregated_token(tmp_path: Path) -> None:
    """J4：长回答在 trace 里是**一条**聚合（全文在里面），live 仍是逐字多块。"""
    long_reply = json.dumps({"action": "final", "text": "啊" * 800}, ensure_ascii=False)
    with serve(fake_app(reply=long_reply, chunk_size=16)) as base_url:
        settings = real_settings(tmp_path, base_url)
        client = client_for(settings)
        with client:
            save_linear(client, "s16-long")
            record = start_real(client, "s16-long")
            run_id = str(record["run_id"])
            trace = wait_trace(client, run_id)
            handle = client.app.state.container.runner.handle(run_id)
            live = [e for e in handle.bus.events_after(0) if e.event == "token"]
    tokens = events_of(trace, "token")
    assert len(tokens) == 1, len(tokens)
    assert tokens[0]["payload"]["text"] == long_reply
    assert len(live) > 40, len(live)  # 800 字按 16 字一块
    assert "".join(str(e.payload.get("text") or "") for e in live) == long_reply


def test_aggregation_flushes_without_node_end(tmp_path: Path) -> None:
    """J4 的另一半：取消/异常收口时没有 node_end，攒着的 token 仍要落 trace（close 时 flush）。"""
    with serve(fake_app(chunk_size=8, delay_ms=120)) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            save_linear(client, "s16-flush")
            record = start_real(client, "s16-flush")
            run_id = str(record["run_id"])
            _wait_tokens(client, run_id)
            assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
            time.sleep(0.5)
            rows = events_of(_trace_dicts(client, run_id), "token")
    assert rows, "取消的运行也该在 trace 里留下已经吐出来的那段输出"
    assert rows[0]["payload"]["text"], rows


# ---------------------------------------------------------------------- J5
def test_cancel_closes_the_http_stream(tmp_path: Path) -> None:
    """J5（退出条件）：取消真的把 httpx 流断了——由**服务端**数到 aborted 来证明。"""
    stats: dict[str, int] = {}
    with serve(fake_app(chunk_size=8, delay_ms=150, stats=stats)) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            save_linear(client, "s15-cancel")
            record = start_real(client, "s15-cancel")
            run_id = str(record["run_id"])
            _wait_tokens(client, run_id)  # 确认流已经开始吐字

            assert client.post(f"/api/runs/{run_id}/cancel").status_code == 200
            detail = _wait_status(client, run_id, {"cancelled"})
            handle = client.app.state.container.runner.handle(run_id)
            chat = handle.bundle.chat
            assert isinstance(chat, HTTPChatProvider)
            assert chat.open_streams == 0, "取消后不该还挂着在飞的流"
    assert detail["status"] == "cancelled", detail
    assert stats.get("aborted", 0) >= 1, stats  # 服务端确实被掐断，不是只改了状态字段


# ---------------------------------------------------------------------- J6
def test_delete_scenario_round_trip(client: TestClient) -> None:
    """J6：PUT → DELETE → GET 404 → 再 DELETE 404（幂等意图由路由给结论，存储给事实）。"""
    body = {"input": {"task": "要删掉的场景"}, "mock_script": {"faults": []}}
    assert client.put("/api/scenarios/s16-del", json=body).status_code == 200
    listed = client.get("/api/scenarios").json()
    assert any(item["scenario_id"] == "s16-del" for item in listed["scenarios"]), listed

    removed = client.delete("/api/scenarios/s16-del")
    assert removed.status_code == 200, removed.text
    assert removed.json() == {"scenario_id": "s16-del", "status": "deleted"}
    assert client.get("/api/scenarios/s16-del").status_code == 404
    assert client.delete("/api/scenarios/s16-del").status_code == 404
    mocks_dir = client.app.state.container.settings.mocks_dir
    assert not (mocks_dir / "s16-del.json").exists()


def test_delete_scenario_validates_id_shape(client: TestClient) -> None:
    """非法 id 走同一条 pattern（DELETE 也是写操作，不能成为路径边界的新洞）。"""
    assert client.delete("/api/scenarios/Bad-Id").status_code == 422


def test_run_with_deleted_scenario_is_rejected(client: TestClient) -> None:
    """删掉的配方不该被"当作空脚本"跑出去——那是另一种静默降级。"""
    created = client.post("/api/graphs", json={"template": "react", "graph_id": "s16-del-run"})
    assert created.status_code == 200, created.text
    assert client.put(
        "/api/scenarios/s16-gone", json={"input": {"task": "x"}, "mock_script": {"faults": []}}
    ).status_code == 200
    assert client.delete("/api/scenarios/s16-gone").status_code == 200
    refused = client.post(
        "/api/graphs/s16-del-run/run", json={"mode": "mock", "scenario_id": "s16-gone"}
    )
    assert refused.status_code == 404, refused.text


# ---------------------------------------------------------------------- J7
def test_llm_proxy_is_used_but_env_proxy_is_not(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """J7：显式 `LLM_PROXY` 真的走它（配个不通的代理就该失败），环境 `HTTP_PROXY` 真的不读。"""
    with serve(fake_app()) as base_url:
        # 1) 环境里塞一个坏代理：请求照样成功 → 说明 trust_env=False 生效，没被继承
        monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
        monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:1")
        good = client_for(real_settings(tmp_path, base_url))
        with good:
            save_linear(good, "s17-envproxy")
            record = start_real(good, "s17-envproxy")
            assert _wait_status(good, str(record["run_id"]), {"completed"})["status"] == "completed"

        # 2) 显式指一个坏代理：请求必须失败 → 说明这一项**真的**被用上了
        data_dir = tmp_path / "proxy"
        explicit = Settings(
            data_dir=data_dir,
            db_path=data_dir / "index.sqlite",
            llm_base_url=base_url,
            llm_model="test-model",
            llm_api_key="sk-test",
            llm_proxy="http://127.0.0.1:1",
            llm_timeout_s=5,
        )
        bad = client_for(explicit)
        with bad:
            save_linear(bad, "s17-explicit")
            record = start_real(bad, "s17-explicit")
            detail = _wait_status(bad, str(record["run_id"]), {"failed", "completed"})
            assert detail["status"] == "failed", detail


def test_llm_proxy_and_prices_load_from_env() -> None:
    """配置面：LLM_PROXY / LLM_INPUT_USD_PER_1K / LLM_OUTPUT_USD_PER_1K 读得到（价缺省是 None）。"""
    loaded = load_settings(
        {
            "LLM_PROXY": "http://127.0.0.1:8080",
            "LLM_INPUT_USD_PER_1K": "0.01",
            "LLM_OUTPUT_USD_PER_1K": "0.03",
        }
    )
    assert loaded.llm_proxy == "http://127.0.0.1:8080"
    assert loaded.llm_input_usd_per_1k == 0.01 and loaded.llm_output_usd_per_1k == 0.03
    empty = load_settings({})
    assert empty.llm_input_usd_per_1k is None, "没配价必须是 None，不是 0"


# ---------------------------------------------------------------------- J8
def test_slow_fault_does_not_sleep_the_wall_clock(tmp_path: Path) -> None:
    """J8（D178）：注入 5 秒 slow，运行仍然秒级完成——延迟只落在事件时钟上，不睡墙钟。"""
    from tests.unit.test_s6_route import react_doc, run_doc

    doc = react_doc("s16-slow-no-sleep")
    started = time.perf_counter()
    slow_script = {"faults": [{"target": "agent", "mode": "slow", "delay_ms": 5000}]}
    _, _, trace, status = run_doc(tmp_path, doc, mock_script=slow_script)
    elapsed = time.perf_counter() - started
    assert status == "completed", status
    assert elapsed < 2.0, f"slow 不该睡墙钟，这次跑了 {elapsed:.2f}s"

    starts = [
        item for item in trace if item["event"] == "node_start" and item["node_id"] == "agent"
    ]
    following = next(item for item in trace if item["seq"] > starts[0]["seq"])
    gap_ms = (
        datetime.fromisoformat(following["ts"]) - datetime.fromisoformat(starts[0]["ts"])
    ).total_seconds() * 1000
    assert gap_ms >= 5000, (gap_ms, following)  # 时钟被推了 5 秒，而墙上只过了几毫秒
    assert "注入 slow 生效" in following["payload"]["message"]


def test_pack_schema_bodies_still_serialize_profile_free() -> None:
    """包体多带 model_profiles 不该动 schema 本体的键计算（D154 那条路仍然通）。"""
    bodies = pack_schema_bodies({PACK_PRICE.slug: PACK_PRICE})
    assert bodies == {}, bodies  # 这个包只带档位不带 schema，别混进 schema 命名空间


def _wait_tokens(client: TestClient, run_id: str, *, timeout: float = 10.0) -> int:
    """等到 live 通道真的开始吐字（证明"还在流"），输出：已吐的块数。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        handle = client.app.state.container.runner.handle(run_id)
        if handle is not None:
            count = len([e for e in handle.bus.events_after(0) if e.event == "token"])
            if count >= 2:
                return count
        time.sleep(0.05)
    raise AssertionError("没等到 token 事件，取消测试的窗口不存在")


def _wait_status(
    client: TestClient, run_id: str, wanted: set[str], *, timeout: float = 20.0
) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = client.get(f"/api/runs/{run_id}").json()
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.05)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}：{body.get('status')}")


def _trace_dicts(client: TestClient, run_id: str) -> list[dict[str, Any]]:
    response = client.get(f"/api/runs/{run_id}/trace")
    assert response.status_code == 200, response.text
    return [json.loads(line) for line in response.text.splitlines() if line.strip()]
