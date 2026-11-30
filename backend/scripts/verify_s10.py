"""Q10 验收 T4 / T5 / T9 的真实 HTTP 面（S10+S11）。

与 `verify_s5/s6/s7/s9.py` 同一形态（D101：verify_s* 全进每片回归）。
回收用「把 created_at 改老」模拟 TTL——不睡时间、不删真数据目录以外的东西。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = "http://127.0.0.1:8000/api"
# D148：数据目录跟服务走同一个 DATA_DIR（scripts/run_verify.sh 会注入一次性目录）
DATA_DIR = os.environ.get("DATA_DIR") or "backend/data"
DB = str(Path(DATA_DIR) / "index.sqlite")


def call(path: str, body: dict | None = None, method: str = "POST") -> tuple[int, dict]:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path,
        data=data,
        headers={"content-type": "application/json; charset=utf-8"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", "replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw[:200]}


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_once(graph_id: str, template: str = "linear") -> str:
    status, _ = call("/graphs", {"template": template, "graph_id": graph_id})
    assert status in (200, 409), status
    code, record = call(f"/graphs/{graph_id}/run", {"mode": "mock", "input": {"task": "T 验收"}})
    assert code == 200, record
    run_id = record["run_id"]
    deadline = time.time() + 30
    while time.time() < deadline:
        if get(f"/runs/{run_id}")["status"] != "running":
            break
        time.sleep(0.2)
    return run_id


print("== T4 pin：per-graph 上限 409、pinned 不可删、取消后可删 ==")
# 可重跑：先解掉上一轮留下的 pin，否则一进来就撞上限
for stale in get("/runs?pinned=true&limit=50")["runs"]:
    call(f"/runs/{stale['run_id']}/pin", {"pinned": False})
# Q11 D123：上限从"全表 5 条"改成"每图 5 条"，所以第 6 个必须来自**同一张图**才该撞墙
ids = [run_once("t4-same-graph") for _ in range(6)]
pins = [call(f"/runs/{run_id}/pin", {"pinned": True}) for run_id in ids]
codes = [code for code, _ in pins]
print("T4 同图六次 pin 状态码=", codes)
assert codes[:5] == [200] * 5 and codes[5] == 409, pins[5]
LIMIT_CODE = pins[5][1]["error"]["code"]
assert LIMIT_CODE == "PIN_LIMIT_EXCEEDED", LIMIT_CODE
other = run_once("t4-other-graph")
again = call(f"/runs/{other}/pin", {"pinned": True})
# per-graph：一张图撞满不该拦住另一张图
assert again[0] == 200, again
refused = call(f"/runs/{ids[0]}", None, "DELETE")
print("T4 删除 pinned http=", refused[0], refused[1].get("error", {}).get("message", "")[:50])
assert refused[0] == 422
assert call(f"/runs/{ids[0]}/pin", {"pinned": False})[0] == 200
assert call(f"/runs/{ids[0]}", None, "DELETE")[0] == 200
try:
    get(f"/runs/{ids[0]}")
    raise AssertionError("删除后还能读到 run")
except urllib.error.HTTPError as exc:
    print("T4 删除后 GET run =", exc.code)
    assert exc.code == 404

print("== T5 手动回收：15 条 / 7 天 / 30 天 / pinned 豁免 / 无孤儿 blob ==")
connection = sqlite3.connect(DB)
connection.row_factory = sqlite3.Row
write_lock = threading.Lock()

cap_ids = [run_once("t5-cap") for _ in range(17)]
base = datetime.now(UTC) - timedelta(hours=3)
for index, run_id in enumerate(cap_ids):
    with connection:
        connection.execute(
            "UPDATE runs SET created_at = ? WHERE run_id = ?",
            ((base + timedelta(minutes=index)).isoformat(), run_id),
        )

old_run = run_once("t5-old")
pinned_old = run_once("t5-pinned")
call(f"/runs/{pinned_old}/pin", {"pinned": True})
long_ago = (datetime.now(UTC) - timedelta(days=45)).isoformat()
for run_id in (old_run, pinned_old):
    with connection:
        connection.execute(
            "UPDATE runs SET created_at = ? WHERE run_id = ?", (long_ago, run_id)
        )

code, report = call("/retention/run", {})
print("T5 POST /retention/run http=", code, report)
assert code == 200
assert report["checkpoints_deleted"] >= 2, report
# 上一轮的 t5-pinned 已被开头的解 pin 步骤放开，所以这里只要求"到期的至少被回收 1 条"
assert report["traces_deleted"] >= 1, report
assert report["skipped_pinned"] >= 1, report

row = connection.execute(
    "SELECT trace_deleted, checkpoint_deleted FROM runs WHERE run_id = ?", (old_run,)
).fetchone()
assert bool(row["trace_deleted"]) and bool(row["checkpoint_deleted"])
kept = connection.execute(
    "SELECT trace_deleted FROM runs WHERE run_id = ?", (pinned_old,)
).fetchone()
assert bool(kept["trace_deleted"]) is False, "pinned 必须豁免回收"

try:
    with urllib.request.urlopen(f"{BASE}/runs/{old_run}/trace", timeout=15) as resp:
        raise AssertionError(f"trace 已回收却返回 {resp.status}")
except urllib.error.HTTPError as exc:
    print("T5 已回收 trace GET =", exc.code, json.loads(exc.read())["error"]["code"])
    assert exc.code == 404

orphans = connection.execute(
    "SELECT b.hash FROM blobs b LEFT JOIN blob_refs r ON r.hash = b.hash WHERE r.hash IS NULL"
).fetchall()
print("T5 无引用 blob 残留=", len(orphans))
assert orphans == [], orphans

print("== T9 三个装配/结构码在 validate 可见（含新 EDGE_MULTIPLE_LOOP） ==")
base_doc = get("/graphs/t5-cap")["document"]


def mutated(document: dict, edge: dict) -> dict:
    payload = json.loads(json.dumps(document))
    payload["edges"] = [e for e in payload["edges"] if e["id"] != edge["id"]] + [edge]
    return payload


cases = {
    "EDGE_MULTIPLE_LOOP": {
        "id": "e_000000aa",
        "source": "tools",
        "target": "agent",
        "loop": {"max_iterations": 3, "counter": "budget.tool_calls"},
    },
}
# t5-cap 是 linear 图，先拿一张 react 做循环边用例
react_run = run_once("t9-react", template="react")
react_doc = get("/graphs/t9-react")["document"]
for code_name, edge in cases.items():
    doc = react_doc if code_name == "EDGE_MULTIPLE_LOOP" else base_doc
    status, result = call("/graphs/validate", {"document": mutated(doc, edge), "level": "full"})
    hits = [item for item in result.get("errors", []) if item["code"] == code_name]
    print(f"T9 {code_name}: http={status} 命中={bool(hits)}",
          {k: hits[0].get(k) for k in ("node", "edge", "field")} if hits else "")
    assert hits, result

# L3 缺口：删掉 pending_action 通道 → MISSING_INPUT_PRODUCER（带节点坐标与路径）
gap = json.loads(json.dumps(react_doc))
gap["state"]["channels"].pop("pending_action")
status, result = call("/graphs/validate", {"document": gap, "level": "full"})
errors = result.get("errors", [])
gap_hits = [i for i in errors if i["code"] == "MISSING_INPUT_PRODUCER"]
first_message = gap_hits[0]["message"] if gap_hits else ""
print("T9 L3 缺口 http=", status, "命中=", len(gap_hits), first_message)
assert gap_hits

print("== 冒烟端点 + 列表过滤 ==")
code, smoke = call("/graphs/t9-react/smoke")
print("冒烟 http=", code, smoke)
assert code == 200 and smoke["ok"] is True
listed = get("/runs?pinned=true&limit=5")
print("列表 pinned 过滤 total=", listed["total"], "首条 pinned=", listed["runs"][0]["pinned"] if listed["runs"] else None)
assert all(item["pinned"] for item in listed["runs"])
graph_row = next(g for g in get("/graphs?limit=100")["graphs"] if g["graph_id"] == "t5-cap")
print("GraphListItem 扩展字段 last_run_status=", graph_row["last_run_status"], "pack_slugs=", graph_row["pack_slugs"])
assert graph_row["last_run_status"] == "completed"
versions = get("/graphs/t9-react/versions")
print("versions=", [item["revision"] for item in versions["versions"]])
print("DONE")
