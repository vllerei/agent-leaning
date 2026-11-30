"""故障注入运行期测试（Q9 D102 的七种 mode，Q15 D167 补齐 slow/resume）。

真实 curl 面在 `backend/scripts/verify_s9.py` 与 `verify_s15.py`：这里证明各 mode 的分支可达，
以及"注入 raise 会产生 attempt>1 的**真实**重试"（不再只有 vitest 夹具）。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.contracts.mocks import MockScript
from app.mock.faults import FaultBoard, FaultInjectedError, FaultTimeoutError
from tests.unit.test_s6_route import events_of, react_doc, run_doc
from tests.unit.test_s12_interrupt import _until, create_graph, trace


def fault_script(mode: str, *, target: str = "agent", **extra: Any) -> dict[str, Any]:
    spec: dict[str, Any] = {"target": target, "mode": mode}
    spec.update(extra)
    return {"faults": [spec]}


def attempts(trace: list[dict[str, Any]], node_id: str) -> list[int]:
    return [
        item["attempt"]
        for item in events_of(trace, "node_start")
        if item["node_id"] == node_id
    ]


def test_raise_fault_retries_for_real(tmp_path: Path) -> None:
    """U2：注入 raise → 第 1 次尝试失败 → RetryPolicy 真实重试 → attempt=2 成功。"""
    doc = react_doc("s9-retry")
    _, _, trace, status = run_doc(
        tmp_path, doc, mock_script=fault_script("raise", error="模型炸了")
    )

    seq = attempts(trace, "agent")
    assert 2 in seq, seq  # attempt=2 的 node_start 只可能来自真实重试
    errors = events_of(trace, "node_error")
    assert errors, trace
    assert errors[0]["attempt"] == 1
    assert errors[0]["payload"]["error_code"] == "MOCK_MISSING"
    assert "模型炸了" in errors[0]["payload"]["message"]
    assert status == "completed", trace
    # 重试信封：attempt=2 的那条 node_start 之后有 node_end(ok)
    ends = [item for item in events_of(trace, "node_end") if item["node_id"] == "agent"]
    assert any(item["attempt"] == 2 and item["status"] == "ok" for item in ends)


def test_timeout_fault_takes_timeout_branch(tmp_path: Path) -> None:
    """U3：timeout 不睡墙钟，走超时错误码分支。"""
    doc = react_doc("s9-timeout")
    _, _, trace, status = run_doc(tmp_path, doc, mock_script=fault_script("timeout"))
    codes = [item["payload"]["error_code"] for item in events_of(trace, "node_error")]
    assert "NODE_TIMEOUT" in codes, codes
    assert status == "completed", trace


def test_empty_and_malformed_faults_reach_the_router(tmp_path: Path) -> None:
    """U3：empty / malformed 产出降级值 → 条件边解析失败路径可达（不静默兜底成 final）。"""
    for mode, expect in (("empty", "未知 action"), ("malformed", "not_a_valid_action")):
        doc = react_doc(f"s9-{mode}")
        _, _, trace, status = run_doc(tmp_path, doc, mock_script=fault_script(mode))
        assert status == "failed", (mode, status)
        errors = events_of(trace, "node_error")
        assert errors, mode
        assert expect in str(errors[-1]["payload"]["message"]), (mode, errors[-1])
        warnings = [item for item in events_of(trace, "log") if "注入" in str(item["payload"])]
        assert warnings, f"{mode} 必须留一条 warning 痕"


def test_partial_fault_cycles_answers(tmp_path: Path) -> None:
    """U3：partial 按 answers 给出部分回答，运行优雅收口。"""
    doc = react_doc("s9-partial")
    _, _, trace, status = run_doc(
        tmp_path,
        doc,
        mock_script=fault_script("partial", answers=["第一段", "第二段"]),
    )
    assert status == "completed", trace
    answers = [
        (item["payload"].get("changes") or {}).get("answer", {}).get("after")
        for item in events_of(trace, "state_delta")
        if "answer" in (item["payload"].get("changes") or {})
    ]
    assert "第一段" in answers, answers   # at_call=1 命中 → 第 1 个 answer 收口


def test_tool_side_fault_stays_in_tool_result(tmp_path: Path) -> None:
    """U3：工具侧故障不抛异常（provider 契约），错误进 tool_result 与通道。"""
    doc = react_doc("s9-toolfault")
    _, _, trace, status = run_doc(
        tmp_path, doc, mock_script=fault_script("raise", target="echo", error="工具炸了")
    )
    results = events_of(trace, "tool_result")
    assert results, trace
    assert results[0]["payload"]["ok"] is False
    assert "工具炸了" in results[0]["payload"]["error"]
    assert status == "completed", trace


def test_at_call_only_faults_that_call(tmp_path: Path) -> None:
    """命中规则：`at_call=2` 只让第二次调用出事，第一次照常。"""
    doc = react_doc("s9-atcall")
    script = {"faults": [{"target": "echo", "mode": "raise", "at_call": 2, "error": "第二次才炸"}]}
    _, _, trace, _ = run_doc(tmp_path, doc, mock_script=script)
    results = events_of(trace, "tool_result")
    oks = [item["payload"]["ok"] for item in results]
    assert oks[0] is True and oks[1] is False, oks


def test_partial_answers_cycle_by_call_index() -> None:
    """answers 按调用序号循环取用（同目标多条故障各管一次调用）。"""
    board = FaultBoard(
        MockScript.model_validate(
            {
                "faults": [
                    {"target": "agent", "mode": "partial", "at_call": 1, "answers": ["甲", "乙"]},
                    {"target": "agent", "mode": "partial", "at_call": 2, "answers": ["甲", "乙"]},
                ]
            }
        )
    )
    first, second = board.match("agent"), board.match("agent")
    assert (first.answer, second.answer) == ("甲", "乙")


def test_real_mode_ignores_faults_with_warning() -> None:
    """U4：real 模式忽略全部注入故障并出 warning（Q1 §10.5）。"""
    script = MockScript.model_validate(fault_script("raise", error="不该生效"))
    board = FaultBoard(script, mock=False)
    assert board.match("agent") is None
    notices = board.take_notices()
    assert any("real 模式忽略注入故障" in text for text in notices), notices


def test_slow_hits_at_call_time_and_resume_arms_at_wakeup() -> None:
    """D167：`slow` 在调用时命中但只延迟不改产出；`resume` 不在调用时命中，只在唤醒时武装。"""
    slow = FaultBoard(
        MockScript.model_validate(fault_script("slow", delay_ms=120)), mock=True
    )
    hit = slow.match("agent")
    assert hit is not None and hit.is_delay and hit.delay_ms == 120, hit

    resume = FaultBoard(MockScript.model_validate(fault_script("resume", at_call=1)), mock=True)
    assert resume.match("agent") is None  # 调用时不炸：它说的是"唤醒那一次"
    assert resume.arm_resume("agent") is not None
    with pytest.raises(FaultInjectedError) as caught:
        resume.raise_armed("agent")
    assert "注入 resume" in str(caught.value)
    resume.raise_armed("agent")  # 一次性：第二次调用安静通过，不会连着炸
    assert resume.arm_resume("agent") is None  # at_call=2 没登记故障


def test_slow_and_resume_are_ignored_in_real_mode(tmp_path: Path) -> None:
    """real 仍然忽略全部注入（D167 后半）：延迟与唤醒注入都不能伪装成真实模型行为。"""
    slow = FaultBoard(MockScript.model_validate(fault_script("slow", delay_ms=120)), mock=False)
    assert slow.match("agent") is None
    assert slow.arm_resume("agent") is None
    assert any("real 模式忽略注入故障" in text for text in slow.take_notices())


def test_fault_exception_types_carry_run_error_codes() -> None:
    """注入异常自带运行期错误码，包装层不再靠 isinstance 猜。"""
    assert FaultInjectedError.code.value == "MOCK_MISSING"
    assert issubclass(FaultTimeoutError, TimeoutError)
    assert FaultTimeoutError.code.value == "NODE_TIMEOUT"


def test_slow_fault_widens_event_time_but_still_reports_no_duration(
    tmp_path: Path,
) -> None:
    """H6：注入 slow 之后 trace 的事件间隔真的变宽，但 Mock 的耗时仍然一律不报（D84）。"""
    doc = react_doc("s15-slow-run")
    _, _, trace_rows, status = run_doc(
        tmp_path, doc, mock_script=fault_script("slow", delay_ms=250)
    )
    assert status == "completed", status

    starts = [item for item in trace_rows if item["event"] == "node_start"
              and item["node_id"] == "agent"]
    assert starts, trace_rows
    first = starts[0]
    following = next(item for item in trace_rows if item["seq"] > first["seq"])
    gap_ms = (
        datetime.fromisoformat(following["ts"]) - datetime.fromisoformat(first["ts"])
    ).total_seconds() * 1000
    assert gap_ms >= 250, (gap_ms, following)
    assert following["event"] == "log" and "注入 slow 生效" in following["payload"]["message"]
    ends = events_of(trace_rows, "node_end")
    assert ends and all(item["payload"]["duration_ms"] is None for item in ends), ends


def test_resume_fault_fails_the_woken_node(client: TestClient) -> None:
    """H6：`mode=resume` 的注入炸在**唤醒之后**，走真实 error_policy，而不是只写一行日志。"""
    create_graph(client, "s15-resume-fault")
    response = client.post(
        "/api/graphs/s15-resume-fault/run",
        json={
            "mode": "mock",
            "input": {"task": "审批之后就炸"},
            "mock_script": {
                "faults": [
                    {"target": "approve", "mode": "resume", "at_call": 1, "error": "唤醒后注入"}
                ]
            },
        },
    )
    assert response.status_code == 200, response.text
    run_id = str(response.json()["run_id"])
    assert _until(client, run_id, {"awaiting_input"})["status"] == "awaiting_input"

    resumed = client.post(f"/api/runs/{run_id}/resume", json={"decision": "approved"})
    assert resumed.status_code == 200, resumed.text
    assert _until(client, run_id, {"failed"})["status"] == "failed"

    rows = trace(client, run_id)
    errors = [item for item in rows if item["event"] == "node_error"]
    assert errors, rows
    assert errors[-1]["payload"]["error_code"] == "MOCK_MISSING", errors[-1]
    assert "注入 resume" in errors[-1]["payload"]["message"], errors[-1]
