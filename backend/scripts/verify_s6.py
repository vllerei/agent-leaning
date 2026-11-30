"""Q7 验收 W2/W3/W5/W6：对真实 uvicorn(127.0.0.1:8000) 打真实 HTTP。

S6 = 条件边 + 有界循环；与 `verify_s5.py`（Z2–Z7 回归，D89）同一形态，可重跑。
临时脚本：不属于 §3 交付物，可随时删除。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def post(path: str, body: dict, *, timeout: float = 15.0) -> tuple[int, dict]:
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
    with urllib.request.urlopen(BASE + path, timeout=15) as resp:
        return json.loads(resp.read().decode("utf-8"))


def trace(run_id: str) -> list[dict]:
    with urllib.request.urlopen(f"{BASE}/runs/{run_id}/trace", timeout=20) as resp:
        return [json.loads(line) for line in resp.read().decode("utf-8").splitlines() if line.strip()]


def wait_done(run_id: str, *, limit: float = 30.0) -> dict:
    deadline = time.time() + limit
    while time.time() < deadline:
        record = get_json(f"/runs/{run_id}")
        if record["status"] != "running":
            return record
        time.sleep(0.2)
    return get_json(f"/runs/{run_id}")


def new_graph(template: str) -> str:
    status, body = post("/graphs", {"template": template})
    assert status == 200, (status, body)
    return str(body["graph_id"])


print("== W2 react 真实走出两支 ==")
graph = new_graph("react")
status, record = post(f"/graphs/{graph}/run", {"mode": "mock", "input": {"task": "S6 分支验证"}})
run_id = record["run_id"]
print("POST http=", status, "status=", record["status"])
done = wait_done(run_id)
events = trace(run_id)
decisions = [e for e in events if e["event"] == "route_decision"]
labels = [d["payload"]["label"] for d in decisions]
print("事件数=", len(events), "route_decision=", len(decisions), "labels=", labels)
print("W2 两支都走到=", {"tool", "final"} <= set(labels), "收口在 final=", labels[-1] == "final")
first = decisions[0]["payload"]
print("W2 payload 键=", sorted(first.keys()))
print("W2 router/reason/alternatives=", first["router"], "|", first["reason"], "|", first["alternatives"])

print("== W3 循环停在 max_iterations + budget writer=compiler:loop ==")
budget_deltas = [
    e for e in events if e["event"] == "state_delta" and "budget" in (e["payload"]["changes"] or {})
]
writers = {(e["payload"]["changes"]["budget"] or {}).get("writer") for e in budget_deltas}
counts = [
    (e["payload"]["changes"]["budget"] or {}).get("after", {}).get("tool_calls") for e in budget_deltas
]
print("W3 budget writers=", writers, "递增序列=", counts)
print("W3 终态=", done["status"], "trace_hash=", (done["trace_hash"] or "")[:16])
agent_iterations = [e["iteration"] for e in events if e["event"] == "node_start" and e["node_id"] == "agent"]
print("W3 agent iteration=", agent_iterations)

print("== W3b 强制一直调工具：边界拦截，不静默死循环 ==")
graph2 = new_graph("react")
forced = {"nodes": {"agent": {"action": "tool", "tool": "echo"}}}
_, rec2 = post(
    f"/graphs/{graph2}/run",
    {"mode": "mock", "input": {"task": "越界探针"}, "mock_script": forced},
)
done2 = wait_done(rec2["run_id"])
events2 = trace(rec2["run_id"])
tools_runs = [e for e in events2 if e["event"] == "node_start" and e["node_id"] == "tools"]
errors = [e for e in events2 if e["event"] == "node_error"]
budget2 = [
    (e["payload"]["changes"]["budget"] or {}).get("after", {}).get("tool_calls")
    for e in events2
    if e["event"] == "state_delta" and "budget" in (e["payload"]["changes"] or {})
]
print("W3b 终态=", done2["status"], "tools 执行次数=", len(tools_runs), "(max_iterations=8 → 9 次判定)")
print("W3b budget 序列=", budget2)
print("W3b node_error=", [(e["payload"].get("error_code"), str(e["payload"].get("message"))[:48]) for e in errors])

print("== W5 pacing_ms=200 时并发 POST run 稳定 409 ==")
graph3 = new_graph("react")
_, slow = post(
    f"/graphs/{graph3}/run",
    {"mode": "mock", "input": {"task": "节奏探针"}, "mock_script": {"pacing_ms": 200}},
)
codes = [
    post(f"/graphs/{graph3}/run", {"mode": "mock", "input": {"task": f"抢跑{i}"}}) for i in range(3)
]
print("W5 并发结果=", [(code, body.get("error", {}).get("code") if isinstance(body, dict) else None) for code, body in codes])
print("W5 首跑状态=", get_json(f"/runs/{slow['run_id']}")["status"])

print("== W6 真实取消 ==")
_, running = post(
    f"/graphs/{new_graph('react')}/run",
    {"mode": "mock", "input": {"task": "取消探针"}, "mock_script": {"pacing_ms": 400}},
)
time.sleep(0.6)
code, cancelled = post(f"/runs/{running['run_id']}/cancel", {})
print("POST cancel http=", code, "status=", cancelled.get("status"))
final = wait_done(running["run_id"])
last = trace(running["run_id"])[-1]
print("W6 终态=", final["status"], "末事件=", last["event"], last["payload"].get("status"))
print("W6 已终态再取消=", post(f"/runs/{running['run_id']}/cancel", {})[0])
print("DONE")
