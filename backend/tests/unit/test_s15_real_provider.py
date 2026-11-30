"""S15 real provider 测试（Q15 §4.2 的 H2/H3/H4/H5/H9）。

假 base_url 是**本地起的真 HTTP 服务**（uvicorn 在随机端口，SSE 流式返回），
不是 httpx 的 MockTransport：real 这条路径要验的就是"真的发了一次请求、真的按流式解析、
真的把 usage 累计成成本"。把 transport 换掉等于把被测代码绕过去（D163 允许假 base_url，
不允许假 HTTP）。

真凭据不在这里出现（D162）：`sk-fake-*` 只用于证明"凭据会被发出去但不会落到包里"。
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.contracts.channels import REACT_STEP_SCHEMA
from app.core.config import Settings
from app.main import create_app
from app.parts.registry import Registry
from app.parts.tools_registry import build_builtin_tools
from app.providers.chat import (
    HTTPChatProvider,
    RealConfigMissingError,
    _merge_tool_calls,
    _read_stream_line,
    missing_real_config,
    require_real_config,
)
from app.providers.usage import BudgetExceededError, UsageMeter
from scripts.fake_llm_server import TOOL_REPLY, fake_app, serve
from tests.unit.test_s5_run import wait_trace

FAKE_KEY = "sk-fake-should-never-be-exported"


def real_settings(tmp_path: Path, base_url: str) -> Settings:
    """输出：指向假服务的 Settings（凭据齐三项，D162 的形状）。"""
    data_dir = tmp_path / "data"
    return Settings(
        data_dir=data_dir,
        db_path=data_dir / "index.sqlite",
        workspace_dir=tmp_path / "workspace",
        llm_base_url=base_url,
        llm_model="test-model",
        llm_api_key=FAKE_KEY,
    )


def client_for(settings: Settings) -> TestClient:
    registry = Registry()
    registry.load_builtins()
    return TestClient(create_app(settings, registry=registry))


def start_real(client: TestClient, graph_id: str, **extra: Any) -> dict[str, Any]:
    response = client.post(
        f"/api/graphs/{graph_id}/run",
        json={"mode": "real", "input": {"task": "真跑一次"}, **extra},
    )
    assert response.status_code == 200, response.text
    return response.json()


def save_linear(client: TestClient, graph_id: str) -> None:
    """用 HTTP 建一张 linear 图（真 revision 链路，不绕存储）。"""
    response = client.post("/api/graphs", json={"template": "linear", "graph_id": graph_id})
    assert response.status_code == 200, response.text


def events_of(trace: list[dict[str, Any]], name: str) -> list[dict[str, Any]]:
    return [item for item in trace if item["event"] == name]


def live_tokens(client: TestClient, run_id: str) -> list[str]:
    """输出：**live 通道**里的 token 文本（进程内总线缓冲，SSE 断线重连补发的就是它）。

    J4 要看的是"live 逐字、trace 聚合"两件事同时成立——只看 trace 会以为逐字丢了，
    只看 live 又证不了 trace 的体积。
    """
    handle = client.app.state.container.runner.handle(run_id)
    assert handle is not None, "run 句柄应该还在进程内"
    return [
        str(event.payload.get("text") or "")
        for event in handle.bus.events_after(0)
        if event.event == "token"
    ]


# ---------------------------------------------------------------------- H3 / J4
def test_native_tool_calls_are_mapped_to_model_output(tmp_path: Path) -> None:
    """P1：OpenAI 原生 tool_calls 不再要求模型输出 JSON 动作。"""
    provider = HTTPChatProvider(
        settings=real_settings(tmp_path, "http://127.0.0.1:9/v1"),
        tools=build_builtin_tools(),
        usage=UsageMeter(),
    )
    output = provider._to_output(
        "",
        schema=REACT_STEP_SCHEMA,
        available=["create_dir"],
        tool_calls=[
            {
                "id": "call_1",
                "function": {
                    "name": "create_dir",
                    "arguments": '{"path": "demo/a"}',
                },
            }
        ],
        native=True,
    )
    assert output.structured["action"] == "tool"
    assert output.tool_calls == [
        {"name": "create_dir", "args": {"path": "demo/a"}, "id": "call_1"}
    ]


def test_streamed_native_tool_call_deltas_are_merged() -> None:
    """OpenAI 流式 tool_calls 是分片来的：name 一次、arguments 多片。"""
    first = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,"id":"call_1",'
        '"function":{"name":"write_file","arguments":"{\\"path\\":"}}]}}]}'
    )
    second = (
        'data: {"choices":[{"delta":{"tool_calls":[{"index":0,'
        '"function":{"arguments":"\\"a.txt\\",\\"content\\":\\"hi\\"}"}}]}}]}'
    )
    _, _, one = _read_stream_line(first)
    _, _, two = _read_stream_line(second)
    calls: dict[int, dict[str, Any]] = {}
    _merge_tool_calls(calls, one)
    _merge_tool_calls(calls, two)
    assert calls[0]["function"]["name"] == "write_file"
    assert json.loads(calls[0]["function"]["arguments"]) == {
        "path": "a.txt",
        "content": "hi",
    }


def test_real_run_streams_tokens_with_real_duration(tmp_path: Path) -> None:
    """H3+J4：real 跑通（真耗时/真 usage），且 **live 逐字、trace 一条聚合**。"""
    captured: dict[str, Any] = {}
    app = fake_app(
        usage={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        capture=captured,
    )
    with serve(app) as base_url:
        settings = real_settings(tmp_path, base_url)
        client = client_for(settings)
        with client:
            save_linear(client, "s15-real")
            record = start_real(client, "s15-real")
            run_id = str(record["run_id"])
            trace = wait_trace(client, run_id)
            live = live_tokens(client, run_id)

    assert record["mode"] == "real"
    final = events_of(trace, "run_end")[-1]["payload"]
    assert final["status"] == "completed", final
    # D163：real 报真墙钟；Mock 那条口径（None）不许顺手带过来
    assert isinstance(final["duration_ms"], int) and final["duration_ms"] >= 0, final
    assert final["usage"]["total_tokens"] == 18, final
    # D172：这一档没价（pack 与 Settings 都没给）→ 成本是 None，不是 0
    assert final["usage"]["priced"] is False, final
    assert final["usage"]["cost_usd"] is None, final

    # D174：trace 每节点一条聚合，全文在里面；live 仍是逐字多块
    tokens = events_of(trace, "token")
    assert len(tokens) == 1, tokens
    assert tokens[0]["payload"]["text"] == TOOL_REPLY, tokens
    assert {"run_id", "seq", "ts", "event", "payload"} <= set(tokens[0])  # 信封没动
    assert len(live) > 1, live
    assert "".join(live) == TOOL_REPLY
    assert all(item["mock"] is False for item in tokens)
    node_ends = events_of(trace, "node_end")
    assert all(isinstance(item["payload"]["duration_ms"], int) for item in node_ends), node_ends
    # 真实工具执行也报真耗时（与 Mock 的 None 形成对照，H3 的另一半）
    results = events_of(trace, "tool_result")
    assert results and all(isinstance(item["payload"]["duration_ms"], int) for item in results)

    # 请求真的出去了，形状是 OpenAI 兼容的：凭据在 header，不在 body
    assert captured["auth"] == f"Bearer {FAKE_KEY}"
    assert captured["body"]["model"] == "test-model"
    assert FAKE_KEY not in json.dumps(captured["body"])
    # G1/G2：真实请求体真的带上了默认 system prompt 和用户 task
    contents = [str(item.get("content") or "") for item in captured["body"]["messages"]]
    assert any("可视化工作流" in item for item in contents)
    assert "真跑一次" in contents
    assert any("工具参数提示" in item for item in contents)


def test_real_run_without_streaming_still_emits_tokens(tmp_path: Path) -> None:
    """非流式响应也要有 token 事件：D165 的逐字呈现不取决于供应商支不支持流式。"""
    app = fake_app(
        stream=False,
        usage={"prompt_tokens": 3, "completion_tokens": 4, "total_tokens": 7},
    )
    with serve(app) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            save_linear(client, "s15-real-json")
            record = start_real(client, "s15-real-json")
            run_id = str(record["run_id"])
            trace = wait_trace(client, run_id)
            live = live_tokens(client, run_id)
    # 供应商整段返回时我们自己切片：live 仍是多块，trace 仍是一条聚合（D174）
    assert len(live) > 1, live
    assert "".join(live) == TOOL_REPLY
    tokens = events_of(trace, "token")
    assert len(tokens) == 1, tokens
    assert tokens[0]["payload"]["text"] == TOOL_REPLY
    assert events_of(trace, "run_end")[-1]["payload"]["usage"]["total_tokens"] == 7


# ---------------------------------------------------------------------- H2
def test_real_without_config_is_rejected_by_name(tmp_path: Path) -> None:
    """H2（退出条件）：缺配置 → 422 且**逐项点名**，不降级、也不留下半条 running 记录。"""
    data_dir = tmp_path / "data"
    settings = Settings(data_dir=data_dir, db_path=data_dir / "index.sqlite")
    client = client_for(settings)
    with client:
        save_linear(client, "s15-nocfg")
        response = client.post(
            "/api/graphs/s15-nocfg/run", json={"mode": "real", "input": {"task": "真跑"}}
        )
        assert response.status_code == 422, response.text
        error = response.json()["error"]
        for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
            assert name in error["message"], error
            assert name in error["details"]["missing"], error
        listed = client.get("/api/runs", params={"graph_id": "s15-nocfg", "mode": "real"}).json()
        assert listed["total"] == 0, listed  # 没跑的运行不该占一条记录

    # 部分缺失时只点名缺的那几项（挤牙膏式报错会让人改一轮还报一轮）
    partial = Settings(data_dir=data_dir, llm_base_url="http://127.0.0.1:9/v1")
    assert missing_real_config(partial) == ["LLM_MODEL", "LLM_API_KEY"]
    with pytest.raises(RealConfigMissingError) as caught:
        require_real_config(partial)
    assert "LLM_MODEL" in str(caught.value)


def test_mock_run_ignores_budget_out_loud(tmp_path: Path) -> None:
    """D166：预算在 Mock 下不生效，但必须在 trace 里说一句，不静默。"""
    data_dir = tmp_path / "data"
    client = client_for(Settings(data_dir=data_dir, db_path=data_dir / "index.sqlite"))
    with client:
        save_linear(client, "s15-budget-mock")
        response = client.post(
            "/api/graphs/s15-budget-mock/run",
            json={
                "mode": "mock",
                "input": {"task": "看看预算"},
                "budget": {"max_tokens": 10, "max_cost_usd": 0.1},
            },
        )
        assert response.status_code == 200, response.text
        trace = wait_trace(client, response.json()["run_id"])
    warnings = [
        item
        for item in events_of(trace, "log")
        if item.get("status") == "warning" and "预算" in item["payload"]["message"]
    ]
    assert warnings, trace
    # Mock 不产生成本，所以 run_end 里连 usage 键都不该有（给 0 会被读成"真的没花钱"）
    assert "usage" not in events_of(trace, "run_end")[-1]["payload"], trace


# ---------------------------------------------------------------------- H4
def test_budget_exceeded_stops_the_run(tmp_path: Path) -> None:
    """H4：real 超预算 → 当次终止 + `BUDGET_EXCEEDED`，不把超支的那几步继续跑完。"""
    app = fake_app(
        reply='{"action": "final", "text": "很贵的一段回答"}',
        usage={"prompt_tokens": 900, "completion_tokens": 900, "total_tokens": 1800},
    )
    with serve(app) as base_url:
        client = client_for(real_settings(tmp_path, base_url))
        with client:
            save_linear(client, "s15-over")
            record = start_real(client, "s15-over", budget={"max_tokens": 100})
            trace = wait_trace(client, record["run_id"])
    end = events_of(trace, "run_end")[-1]["payload"]
    assert end["status"] == "failed", end
    errors = [item for item in trace if item["event"] == "log" and item.get("status") == "error"]
    assert errors and errors[-1]["payload"]["error_code"] == "BUDGET_EXCEEDED", errors
    assert "BUDGET_EXCEEDED" not in json.dumps(
        [item["payload"] for item in events_of(trace, "tool_call")]
    )


# ---------------------------------------------------------------------- H5
def test_credentials_never_reach_the_export(tmp_path: Path) -> None:
    """H5（退出条件）：真实凭据绝不进导出包（D162）——manifest / report / packs 逐个扫。"""
    with serve(fake_app()) as base_url:
        settings = real_settings(tmp_path, base_url)
        client = client_for(settings)
        with client:
            save_linear(client, "s15-leak")
            exported = client.post("/api/graphs/s15-leak/export")
            assert exported.status_code == 200, exported.text
            root = Path(exported.json()["path"])
    hits = [
        str(path.relative_to(root))
        for path in root.rglob("*")
        if path.is_file() and FAKE_KEY in path.read_text(encoding="utf-8", errors="replace")
    ]
    assert hits == [], f"凭据漏进导出包：{hits}"
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    report = (root / "report.md").read_text(encoding="utf-8")
    assert "llm_api_key" not in json.dumps(manifest) + report


# ---------------------------------------------------------------------- H9
def test_real_and_mock_share_pin_retention_and_checkpoint(tmp_path: Path) -> None:
    """H9（D166）：pin / 两阶段回收 / checkpoint 不因模式分叉——模式只是 run 身份的一部分。

    ttl 设 0 天，好让"过期"这件事在同一次测试里真发生：真等到 7 天不是这里的价值。
    """
    with serve(fake_app()) as base_url:
        settings = real_settings(tmp_path, base_url)
        cheap = Settings(
            **{
                **{key: getattr(settings, key) for key in (
                    "data_dir", "db_path", "llm_base_url", "llm_model", "llm_api_key"
                )},
                "snapshot_ttl_days": 0,
                "trace_ttl_days": 0,
            }
        )
        client = client_for(cheap)
        with client:
            save_linear(client, "s15-retain")
            real = start_real(client, "s15-retain")
            real_id = str(real["run_id"])
            wait_trace(client, real_id)

            mock = client.post(
                "/api/graphs/s15-retain/run", json={"mode": "mock", "input": {"task": "对照"}}
            )
            assert mock.status_code == 200, mock.text
            mock_id = str(mock.json()["run_id"])
            wait_trace(client, mock_id)

            for run_id in (real_id, mock_id):
                pinned = client.post(f"/api/runs/{run_id}/pin", json={"pinned": True})
                assert pinned.status_code == 200, pinned.text
            report = client.post("/api/retention/run", json={}).json()
            assert report["skipped_pinned"] == 2, report  # 两条都被 pin 保住，不分模式

            for run_id in (real_id, mock_id):
                assert client.post(
                    f"/api/runs/{run_id}/pin", json={"pinned": False}
                ).status_code == 200
            expired = client.post("/api/retention/run", json={}).json()
            assert expired["runs_expired"] == 2, expired

            for run_id in (real_id, mock_id):
                detail = client.get(f"/api/runs/{run_id}").json()
                assert detail["trace_deleted"] is True, detail
                assert detail["checkpoint_deleted"] is True, detail


# ---------------------------------------------------------------------- 单元口径
def test_usage_meter_checks_limits_at_add_time() -> None:
    """token 预算永远生效；成本预算**只在算得出成本时**生效（D172）。等于上限放行，超过才终止。"""
    from app.contracts.api import RunBudget
    from app.parts.tiers import PriceTable

    meter = UsageMeter()
    meter.add(prompt_tokens=60, completion_tokens=40)  # 没价 → priced=False
    assert meter.total_tokens == 100
    assert meter.as_payload()["cost_usd"] is None, "没价时报 None，不是 0"
    meter.check(RunBudget(max_tokens=100))
    with pytest.raises(BudgetExceededError):
        meter.check(RunBudget(max_tokens=99))
    # 没价时成本上限**不判**：拿假价判超，报出来的"没超预算"是骗人的
    meter.check(RunBudget(max_cost_usd=0.0))

    priced = UsageMeter()
    priced.add(prompt_tokens=1000, completion_tokens=1000, price=PriceTable(0.01, 0.03))
    assert priced.priced is True
    assert priced.cost_usd == 0.04, priced.cost_usd
    with pytest.raises(BudgetExceededError):
        priced.check(RunBudget(max_cost_usd=0.01))


def test_final_text_falls_back_to_args() -> None:
    """真实模型常把长答案塞进 args.code；不能因此在 UI 里只剩“给出最终回答”。"""
    from app.providers.chat import _final_text

    assert _final_text({"text": "顶层回答", "args": {"code": "ignored"}}) == "顶层回答"
    text = _final_text(
        {
            "action": "final",
            "text": "",
            "args": {"description": "单链表实现", "code": "class Node:\n    pass"},
        }
    )
    assert "单链表实现" in text
    assert "class Node:" in text
    assert "```" in text
    assert _final_text({"action": "final", "args": {"code": "print(1)"}}) == "```\nprint(1)\n```"


def test_tool_action_tolerates_nested_tool_name() -> None:
    """真实模型偶尔把 tool 放进 args；应按 calc 执行，而不是报“选了空工具”。"""
    from app.providers.chat import HTTPChatProvider

    output = HTTPChatProvider._react_output(
        None,  # type: ignore[arg-type]
        {
            "action": "tool",
            "args": {"tool": "calc", "text": "123*456"},
        },
        available=["calc", "echo"],
    )
    assert output.structured["tool"] == "calc"
    assert output.structured["args"] == {"expression": "123*456"}
    assert output.tool_calls == [{"name": "calc", "args": {"expression": "123*456"}}]


def test_tool_action_infers_tool_from_args_key(tmp_path: Path) -> None:
    """模型写成 {"args":{"calc":"1+1"}} 时，按工具名和参数提示还原成 expression。"""
    from app.parts.tools_registry import build_builtin_tools
    from app.providers.chat import HTTPChatProvider
    from app.providers.usage import UsageMeter

    provider = HTTPChatProvider(
        settings=Settings(data_dir=tmp_path),
        tools=build_builtin_tools(),
        usage=UsageMeter(),
    )
    output = provider._react_output(
        {"action": "tool", "args": {"calc": "1+1"}},
        available=["calc", "echo"],
    )
    assert output.structured["tool"] == "calc"
    assert output.structured["args"] == {"expression": "1+1"}


def test_parse_json_object_ignores_extra_data() -> None:
    """模型先写 tool 再写 final 时，不能因为 Extra data 把整条运行判失败。"""
    from app.providers.chat import _parse_json_object

    parsed = _parse_json_object(
        '{"action": "tool", "args": {"tool": "calc"}}\n'
        '{"action": "final", "text": "56088"}'
    )
    assert parsed == {"action": "tool", "args": {"tool": "calc"}}


def test_react_output_preserves_thought() -> None:
    """thought 是过程可见性的数据源，结构化输出时不能被丢掉。"""
    from app.providers.chat import HTTPChatProvider

    output = HTTPChatProvider._react_output(
        None,  # type: ignore[arg-type]
        {"thought": "先判断是否需要计算", "action": "final", "text": "2"},
        available=[],
    )
    assert output.structured["thought"] == "先判断是否需要计算"
    assert output.structured["text"] == "2"
