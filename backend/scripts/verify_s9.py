"""Q9 验收 U2/U3/U4/U5 + L5 冒烟端点：对真实 uvicorn(127.0.0.1:8000) 打真实 HTTP。

与 `verify_s5.py` / `verify_s6.py` / `verify_s7.py` 同一形态（D101：verify_s* 全进每片回归）。
"""

from __future__ import annotations

import copy
import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def post(path: str, body: dict | None = None, *, timeout: float = 25.0) -> tuple[int, dict]:
    data = json.dumps(body or {}, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"content-type": "application/json; charset=utf-8"}, method="POST",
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


def wait_done(run_id: str, *, limit: float = 30.0) -> dict:
    deadline = time.time() + limit
    while time.time() < deadline:
        record = get_json(f"/runs/{run_id}")
        if record["status"] != "running":
            return record
        time.sleep(0.2)
    return get_json(f"/runs/{run_id}")


def ensure_graph(graph_id: str, template: str = "react") -> dict:
    status, _ = post("/graphs", {"template": template, "graph_id": graph_id})
    assert status in (200, 409), status
    return get_json(f"/graphs/{graph_id}")["document"]


def run(graph_id: str, script: dict | None, task: str) -> tuple[str, dict, list[dict]]:
    body: dict = {"mode": "mock", "input": {"task": task}}
    if script:
        body["mock_script"] = script
    status, record = post(f"/graphs/{graph_id}/run", body)
    assert status == 200, record
    done = wait_done(record["run_id"])
    return record["run_id"], done, trace(record["run_id"])


print("== U2 注入 raise → 真实 attempt>1 嵌套重试 ==")
ensure_graph("s9-retry")
run_id, done, events = run("s9-retry", {"faults": [{"target": "agent", "mode": "raise", "error": "上游炸了"}]}, "重试证据")
agent_starts = [e for e in events if e["event"] == "node_start" and e["node_id"] == "agent"]
errors = [e for e in events if e["event"] == "node_error"]
print("U2 run_id=", run_id, "终态=", done["status"])
print("U2 agent node_start attempts=", [e["attempt"] for e in agent_starts][:4])
print("U2 node_error=", [(e["attempt"], e["payload"].get("error_code")) for e in errors][:3])
print("U2 事件顺序=", [e["event"] for e in events][:8])
assert 2 in [e["attempt"] for e in agent_starts], "attempt=2 必须真实出现"
assert errors and errors[0]["payload"]["error_code"] == "MOCK_MISSING"
assert "上游炸了" in errors[0]["payload"]["message"]
assert done["status"] == "completed", done

print("== U3 timeout / empty / malformed / partial 各走各的路径 ==")
cases = {
    "timeout": ("s9-timeout", {"faults": [{"target": "agent", "mode": "timeout"}]}, "NODE_TIMEOUT"),
    "empty": ("s9-empty", {"faults": [{"target": "agent", "mode": "empty"}]}, None),
    "malformed": ("s9-malformed", {"faults": [{"target": "agent", "mode": "malformed"}]}, None),
    "partial": ("s9-partial", {"faults": [{"target": "agent", "mode": "partial", "answers": ["第一段"]}]}, None),
}
for mode, (graph_id, script, expect_code) in cases.items():
    ensure_graph(graph_id)
    _, outcome, items = run(graph_id, script, f"{mode} 路径")
    codes = [e["payload"].get("error_code") for e in items if e["event"] == "node_error"]
    warnings = [e for e in items if e["event"] == "log" and "注入" in str(e["payload"])]
    answers = [
        (e["payload"]["changes"].get("answer") or {}).get("after")
        for e in items
        if e["event"] == "state_delta" and "answer" in (e["payload"].get("changes") or {})
    ]
    print(f"U3 {mode}: 终态={outcome['status']} node_error码={codes[:2]} 留痕={len(warnings)} answer={answers[:1]}")
    if expect_code:
        assert expect_code in codes, (mode, codes)
    if mode in ("empty", "malformed"):
        assert codes and warnings, (mode, codes, len(warnings))  # 路由解析失败 + 注入留痕
        assert outcome["status"] == "failed", (mode, outcome)
    if mode == "partial":
        assert "第一段" in answers, answers

print("== U4 real 模式：运行被拒（S15），故障注入不在真实模式生效 ==")
status, body = post("/graphs/s9-retry/run", {"mode": "real", "input": {"task": "真模型"}, "mock_script": {"faults": []}})
print("U4 POST mode=real http=", status, body.get("error", {}).get("message", "")[:60])
assert status == 422, status

print("== U5 坏图 validate(full) 带坐标诊断 ==")
react_base = ensure_graph("s9-clean")
linear_base = ensure_graph("s9-clean-linear", template="linear")


def with_edge(doc: dict, edge: dict) -> dict:
    payload = copy.deepcopy(doc)
    payload["edges"] = [e for e in payload["edges"] if e["id"] != edge["id"]] + [edge]
    return payload


def with_channel(doc: dict, name: str, spec: dict | None) -> dict:
    payload = copy.deepcopy(doc)
    channels = payload["state"]["channels"]
    if spec is None:
        channels.pop(name, None)
    else:
        channels[name] = spec
    return payload


u5_cases: list[tuple[str, dict]] = [
    (
        "MISSING_INPUT_PRODUCER",
        with_channel(react_base, "pending_action", None),
    ),
    (
        "TYPE_MISMATCH",
        with_channel(
            react_base,
            "pending_action",
            {"type": "string", "reducer": "replace", "scope": "run", "public": True},
        ),
    ),
    (
        "EDGE_MULTIPLE_ROUTER",
        with_edge(
            react_base,
            {"id": "e_00000009", "source": "agent", "router": "next_action",
             "routes": {"tool": "finish", "final": "finish"}},
        ),
    ),
    ("UNBOUNDED_LOOP", with_edge(linear_base, {"id": "e_00000009", "source": "finish", "target": "agent"})),
    (
        "LOOP_MULTIPLE_FALLBACK",
        with_edge(react_base, {"id": "e_00000009", "source": "tools", "target": "guard"}),
    ),
]

guard_doc = copy.deepcopy(react_base)
guard_doc["nodes"].append(
    {"id": "guard", "part": "terminal", "version": 1, "config": {}, "title": "守卫"}
)
# tools 已经有 finish 这条非循环出边，再加一条 guard → 边界收口目标不唯一
guard_doc = with_edge(guard_doc, {"id": "e_00000009", "source": "tools", "target": "guard"})

for code, doc in u5_cases:
    payload = guard_doc if code == "LOOP_MULTIPLE_FALLBACK" else doc
    status, result = post("/graphs/validate", {"document": payload, "level": "full"})
    hits = [item for item in result.get("errors", []) if item.get("code") == code]
    coords = {key: hits[0].get(key) for key in ("node", "edge", "field")} if hits else {}
    print(f"U5 {code}: http={status} 命中={bool(hits)} 坐标={coords}")
    assert hits, (code, result)

print("== 运行闸门：坏图 compile 被 400 拒绝并带诊断 ==")
status, created = post("/graphs", {"template": "blank", "graph_id": "s9-blank"})
assert status in (200, 409), status
status, refused = post("/graphs/s9-blank/run", {"mode": "mock", "input": {"task": "闸门"}})
codes = sorted({item["code"] for item in refused.get("error", {}).get("details", {}).get("diagnostics", [])})
print("U5c POST run(坏图) http=", status, "codes=", codes)
assert status == 400 and "MISSING_INPUT_PRODUCER" in codes, refused
print("DONE")
