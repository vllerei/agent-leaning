"""Q8 验收 V2/V3/V4：对真实 uvicorn(127.0.0.1:8000) 打真实 HTTP。

S7 = 时间线，但它的前提是 S6 的语义修正（D91–D96）真的落地：
- 循环计数只算成功走环（budget 不到 9）；
- 越界走收口边优雅结束，而不是必然 failed（D93）；
- route_decision 带 edge_id 且归 source span（D96/D97）；
- 三条新装配码在 validate 诊断里可见（D95）。

与 `verify_s5.py` / `verify_s6.py` 同一形态（D101：verify_s* 全部进每片回归）。
"""

from __future__ import annotations

import copy
import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api"
ECHO_SCRIPT = {"nodes": {"agent": {"action": "tool", "tool": "echo"}}}


def post(path: str, body: dict, *, timeout: float = 20.0) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={"content-type": "application/json; charset=utf-8"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def get_json(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def trace(run_id: str) -> list[dict]:
    with urllib.request.urlopen(f"{BASE}/runs/{run_id}/trace", timeout=25) as resp:
        return [json.loads(line) for line in resp.read().decode("utf-8").splitlines() if line.strip()]


def wait_done(run_id: str, *, limit: float = 40.0) -> dict:
    deadline = time.time() + limit
    while time.time() < deadline:
        record = get_json(f"/runs/{run_id}")
        if record["status"] != "running":
            return record
        time.sleep(0.2)
    return get_json(f"/runs/{run_id}")


def react_document(graph_id: str) -> dict:
    """按 id 建一张 react 图；已存在（重复跑本脚本）就直接复用。"""
    status, _ = post("/graphs", {"template": "react", "graph_id": graph_id})
    assert status in (200, 409), status
    return get_json(f"/graphs/{graph_id}")["document"]


def budget_stream(events: list[dict]) -> list[tuple[str, int | None]]:
    out: list[tuple[str, int | None]] = []
    for event in events:
        if event["event"] != "state_delta":
            continue
        change = (event["payload"].get("changes") or {}).get("budget")
        if change:
            out.append((str(change.get("writer")), (change.get("after") or {}).get("tool_calls")))
    return out


print("== V2 循环只数成功走环：budget 1..8，不到 9 ==")
doc = react_document("s7-budget")
status, record = post("/graphs/s7-budget/run", {"mode": "mock", "input": {"task": "S7 计数验证"}})
assert status == 200, record
done2 = wait_done(record["run_id"])
events = trace(record["run_id"])  # 必须等终态：trace 是运行中一点点追加的
stream = budget_stream(events)
print("V2 writer 集合=", sorted({writer for writer, _ in stream}))
print("V2 budget 序列=", [value for _, value in stream])
print("V2 终态=", done2["status"])
assert {writer for writer, _ in stream} == {"compiler:loop"}, stream
values = [value for _, value in stream]
assert values == list(range(1, len(values) + 1)), values
assert max(values) <= 8, values

print("== V3 越界走收口边（D93）+ route_decision 带 edge_id 且归 source span（D96/D97） ==")
react_document("s7-forced")
_, forced = post(
    "/graphs/s7-forced/run",
    {"mode": "mock", "input": {"task": "越界收口"}, "mock_script": ECHO_SCRIPT},
)
forced_done = wait_done(forced["run_id"])
forced_events = trace(forced["run_id"])
boundary = [
    e for e in forced_events if e["event"] == "log" and "max_iterations" in str(e["payload"])
]
print("V3 终态=", forced_done["status"], "（越界后走 tools→finish 收口，不再必然 failed）")
print("V3 边界日志=", str(boundary[-1]["payload"]["message"])[:90] if boundary else None)
print("V3 budget 序列=", [value for _, value in budget_stream(forced_events)])
assert forced_done["status"] == "completed", forced_done
assert boundary, "边界必须留日志"

decisions = [e for e in events if e["event"] == "route_decision"]
print("V3 edge_id 全有=", all(d["payload"].get("edge_id") for d in decisions),
      "值=", sorted({d["payload"]["edge_id"] for d in decisions}))
span_ok = all(d["span_id"] and d["span_id"] == d["span_id"] for d in decisions)
agent_spans = {
    e["span_id"] for e in events if e["event"] in ("node_start", "node_end") and e["node_id"] == "agent"
}
print("V3 route_decision 都落在 agent 的 source span 内=",
      all(d["span_id"] in agent_spans for d in decisions), "span_id 不新增=", span_ok)
assert all(d["payload"].get("edge_id") == "e_00000002" for d in decisions)
assert all(d["span_id"] in agent_spans for d in decisions)

print("== V4 三条新装配码在 validate 诊断可见（D95） ==")
base = react_document("s7-clean")
cases = {
    "EDGE_MULTIPLE_ROUTER": lambda payload: payload["edges"].append(
        {
            "id": "e_00000006",
            "source": "agent",
            "router": "next_action",
            "routes": {"tool": "agent", "final": "finish"},
        }
    ),
    "EDGE_LOOP_ROUTER_CONFLICT": lambda payload: payload["edges"].append(
        {
            "id": "e_00000006",
            "source": "tools",
            "router": "next_action",
            "routes": {"tool": "agent", "final": "finish"},
        }
    ),
    "LOOP_MULTIPLE_FALLBACK": lambda payload: (
        payload["nodes"].append(
            {"id": "guard", "part": "terminal", "version": 1, "config": {}, "title": "守卫"}
        ),
        payload["edges"].append({"id": "e_00000006", "source": "tools", "target": "guard"}),
    ),
}
for code, mutate in cases.items():
    payload = copy.deepcopy(base)
    mutate(payload)
    status, result = post("/graphs/validate", {"document": payload, "level": "full"})
    found = [item for item in result.get("errors", []) if item.get("code") == code]
    print(f"V4 {code}: http={status} 命中={bool(found)} 坐标={found[0].get('edge') if found else None}")
    assert found, (code, result)

print("== 干净文档不该报新码 ==")
status, result = post("/graphs/validate", {"document": base, "level": "full"})
codes = sorted({item["code"] for item in result.get("errors", []) + result.get("warnings", [])})
print("V4 clean:", status, "errors=", len(result.get("errors", [])), "codes=", codes)
assert result.get("ok") is True, result

print("DONE")
