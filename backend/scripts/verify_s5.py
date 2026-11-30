"""Q6 验收 Z2/Z3/Z4/Z5/Z6/Z7：对真实 uvicorn(127.0.0.1:8000) 打真实 HTTP。

临时脚本：本轮跑完由用户决定是否保留。
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request

BASE = "http://127.0.0.1:8000/api"


def post(path: str, body: dict, *, timeout: float = 10.0) -> tuple[int, dict]:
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
    with urllib.request.urlopen(BASE + path, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_lines(path: str) -> list[str]:
    with urllib.request.urlopen(BASE + path, timeout=15) as resp:
        return [line for line in resp.read().decode("utf-8").splitlines() if line.strip()]


def wait_done(run_id: str, *, limit: float = 20.0) -> dict:
    deadline = time.time() + limit
    while time.time() < deadline:
        record = get_json(f"/runs/{run_id}")
        if record["status"] != "running":
            return record
        time.sleep(0.2)
    return get_json(f"/runs/{run_id}")


def new_linear() -> str:
    status, body = post("/graphs", {"template": "linear"})
    assert status == 200, (status, body)
    return str(body["graph_id"])


def trace_events(run_id: str) -> list[dict]:
    return [json.loads(line) for line in get_lines(f"/runs/{run_id}/trace")]


def strip_volatile(events: list[dict]) -> list[str]:
    volatile = {"ts", "duration_ms", "run_id", "span_id"}
    out = []
    for event in events:
        clean = {k: v for k, v in event.items() if k not in volatile}
        payload = {k: v for k, v in (clean.get("payload") or {}).items() if k not in volatile}
        clean["payload"] = payload
        out.append(json.dumps(clean, sort_keys=True, ensure_ascii=False))
    return out


print("== Z2 启动 linear Mock 运行 ==")
graph = new_linear()
status, record = post(f"/graphs/{graph}/run", {"mode": "mock", "input": {"task": "curl 验证 S5 真实运行"}})
run_id = record.get("run_id")
print("POST http=", status, "status=", record.get("status"), "mode=", record.get("mode"))
assert status == 200 and record.get("status") == "running", record

print("== Z6 同 graph 并发 POST run ==")
codes = [post(f"/graphs/{graph}/run", {"mode": "mock", "input": {"task": "并发探针"}}) for _ in range(3)]
for code, body in codes:
    print("  http=", code, "code=", body.get("code"), "message=", str(body.get("message"))[:60])
done = wait_done(run_id)
print("首跑终态=", done["status"], "trace_hash=", done["trace_hash"])

print("== Z2 trace ==")
events = trace_events(run_id)
seqs = [e["seq"] for e in events]
print("events=", len(events), "seq 从 1 单调=", seqs == list(range(1, len(seqs) + 1)))
print("事件类型=", " ".join(sorted({e["event"] for e in events})))

print("== Z3 工具步（不再 TOOL_DENIED） ==")
calls = [e for e in events if e["event"] == "tool_call"]
results = [e for e in events if e["event"] == "tool_result"]
print("tool_call=", [e["payload"].get("tool") for e in calls])
print("tool_result=", [(e["payload"].get("tool"), e["payload"].get("status")) for e in results])
denied = [e for e in events if "TOOL_DENIED" in json.dumps(e, ensure_ascii=False)]
print("TOOL_DENIED 出现=", len(denied))
print("state_delta keys=", [sorted((e["payload"].get("changes") or {}).keys()) for e in events if e["event"] == "state_delta"])

print("== Z5 duration_ms 键存在且为 null / span_id 确定性 ==")
# ToolCallPayload 契约里没有 duration_ms 字段（Q1 §7 冻结），D78 只约束声明了该字段的 payload
declared = [e["payload"] for e in events if e["event"] in ("tool_result", "node_end", "run_end")]
print("duration_ms 键全存在=", all("duration_ms" in p for p in declared),
      "值全为 null=", all(p.get("duration_ms") is None for p in declared))
print("tool_results 通道内 duration_ms=", [
    item.get("duration_ms")
    for e in events if e["event"] == "state_delta"
    for item in (e["payload"].get("changes") or {}).get("tool_results", {}).get("value", [])
])
print("span_id 集合=", sorted({e["span_id"] for e in events if e["span_id"]}))
print("run_end payload=", [e["payload"] for e in events if e["event"] == "run_end"])

print("== Z7 SSE after_seq 断线重连（不丢不重） ==")
graph2 = new_linear()
_, rec = post(f"/graphs/{graph2}/run", {"mode": "mock", "input": {"task": "SSE 断线重连验证"}})
run2 = rec["run_id"]
head, rest = [], []
with urllib.request.urlopen(f"{BASE}/runs/{run2}/events?after_seq=0", timeout=20) as stream:
    current: dict[str, object] = {}
    for raw in stream:
        line = raw.decode("utf-8").rstrip("\n")
        if line.startswith("id: "):
            current["id"] = int(line[4:])
        elif line.startswith("data: "):
            payload = json.loads(line[6:])
            entry = (current["id"], payload["event"])
            (head if len(head) < 3 else rest).append(entry)
            if len(head) + len(rest) >= 5:
                break  # 人为断线
print("首连 seq=", [s for s, _ in head + rest])
print("中断后收到 seq=", [s for s, _ in rest])
tail: list[tuple[int, str]] = []
with urllib.request.urlopen(f"{BASE}/runs/{run2}/events?after_seq={(head + rest)[-1][0]}", timeout=20) as stream:
    for raw in stream:
        line = raw.decode("utf-8").rstrip("\n")
        if line.startswith("data: "):
            event = json.loads(line[6:])
            tail.append((event["seq"], event["event"]))
merged = sorted({s for s, _ in head + rest} | {s for s, _ in tail})
print("重连(after_seq=%d)补发 seq=" % (head + rest)[-1][0], [s for s, _ in tail])
print("合并后=", merged, "无缺口=", merged == list(range(1, merged[-1] + 1)), "无重复=", len(merged) == len(head + rest) + len(tail))
print("SSE 与 trace 同源=", [e for _, e in sorted(head + rest + tail, key=lambda t: t[0])]
      == [e["event"] for e in trace_events(run2)])

print("== Z4 同 scenario 两次运行，剔除易变字段后一致 ==")
graph3 = new_linear()
_, a = post(f"/graphs/{graph3}/run", {"mode": "mock", "input": {"task": "确定性双跑验证"}})
wait_done(a["run_id"])
_, b = post(f"/graphs/{graph3}/run", {"mode": "mock", "input": {"task": "确定性双跑验证"}})
wait_done(b["run_id"])
ta, tb = strip_volatile(trace_events(a["run_id"])), strip_volatile(trace_events(b["run_id"]))
print("事件数=", len(ta), len(tb), "trace 一致=", ta == tb)
print("trace_hash_a=", get_json(f"/runs/{a['run_id']}")["trace_hash"])
print("trace_hash_b=", get_json(f"/runs/{b['run_id']}")["trace_hash"])

print("== real 模式显式拒绝 / 非法 mock_script 422 ==")
print("real:", post(f"/graphs/{graph}/run", {"mode": "real", "input": {"task": "真模型"}})[0:1],
      post(f"/graphs/{graph}/run", {"mode": "real", "input": {"task": "真模型"}})[1].get("message", "")[:60])
bad = post(f"/graphs/{graph}/run", {"mode": "mock", "input": {"task": "x"},
                                    "mock_script": {"faults": [{"node_id": "agent", "kind": "not_a_kind"}]}})
print("bad mock_script http=", bad[0])
print("DONE")
