"""Q11 验收 S4 / S5 / S6 / S7 + 回收后不可恢复的真实 HTTP 面（S12）。

与 `verify_s5/s6/s7/s9/s10.py` 同一形态（D101：verify_s* 全进每片回归）。
先跑法：`uv run uvicorn app.main:app --port 8000` 起真服务，再 `python scripts/verify_s12.py`。
每个用例占一张自己的图——等待审批的运行会把这张图的运行位占住，串行复用必然撞 409。
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

BASE = "http://127.0.0.1:8000/api"
# D148：一次性 DATA_DIR（run_verify.sh 注入）；手动跑时仍是 backend/data
DATA_DIR = Path(os.environ.get("DATA_DIR") or "backend/data")
DB = str(DATA_DIR / "index.sqlite")
CHECKPOINTS = str(DATA_DIR / "checkpoints.sqlite")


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


def trace(run_id: str) -> list[dict]:
    with urllib.request.urlopen(f"{BASE}/runs/{run_id}/trace", timeout=20) as resp:
        text = resp.read().decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def sql(statement: str, params: tuple = ()) -> list[tuple]:
    connection = sqlite3.connect(DB)
    try:
        return list(connection.execute(statement, params))
    finally:
        connection.close()


def wait_state(run_id: str, wanted: set[str], *, timeout: float = 30.0) -> dict:
    deadline = time.time() + timeout
    body: dict = {}
    while time.time() < deadline:
        body = get(f"/runs/{run_id}")
        if str(body["status"]) in wanted:
            return body
        time.sleep(0.2)
    raise AssertionError(f"运行 {run_id} 没进入 {wanted}：{body.get('status')}")


def pause(graph_id: str) -> tuple[str, dict]:
    """建 approval 图并跑到停在 human 节点；输出：(run_id, GET run 详情)。

    等审批的运行会占住这张图的运行位，所以先清掉上一轮留下的 awaiting——脚本要能反复跑。
    """
    status, _ = call("/graphs", {"template": "approval", "graph_id": graph_id})
    assert status in (200, 409), status
    for row in get(f"/runs?graph_id={graph_id}&status=awaiting_input&limit=50")["runs"]:
        call(f"/runs/{row['run_id']}/cancel")
    code, record = call(f"/graphs/{graph_id}/run", {"mode": "mock", "input": {"task": "S12 验收"}})
    assert code == 200, record
    run_id = str(record["run_id"])
    return run_id, wait_state(run_id, {"awaiting_input"})


print("== S2 停在 human：pending_interrupt 说清载荷、schema 与 schema 本体 ==")
run_id, detail = pause("s12-shape")
pending = detail["pending_interrupt"]
assert pending["node_id"] == "approve", pending
assert pending["schema"] == "approval_decision", pending
assert "decision" in pending["schema_definition"]["properties"], pending
assert pending["payload"]["decision_options"] == ["approved", "rejected"], pending
events = trace(run_id)
assert any(item["event"] == "interrupt" for item in events), events
assert not any(item["event"] == "run_end" for item in events), "停在审批不是终态"
print("   ok：", pending["interrupt_id"], "· trace", len(events), "条且无 run_end")

print("== S3 resume 继续原运行：一次 run_start、interrupt/resume 成对、序号接着排 ==")
code, resumed = call(f"/runs/{run_id}/resume", {"interrupt_id": pending["interrupt_id"], "decision": "approved"})
assert code == 200, resumed
final = wait_state(run_id, {"completed"})
assert final["pending_interrupt"] is None, final
events = trace(run_id)
kinds = [item["event"] for item in events]
assert kinds.count("run_start") == 1 and kinds.count("run_end") == 1, kinds
assert "resume" in kinds and kinds.count("interrupt") == 1, kinds
assert [item["seq"] for item in events] == sorted(item["seq"] for item in events), events
started = {item["node_id"] for item in events if item["event"] == "node_start"}
assert "finish" in started and "denied" not in started, started
print("   ok：同一条 run", run_id, "· 事件", len(events), "· 走过", sorted(started))

print("== S4 非法回执 422，run 仍在 awaiting（枚举越界 / 未声明字段 / 缺必填） ==")
run_id, _ = pause("s12-422")
cases = [
    ({"decision": "maybe"}, "decision"),
    ({"decision": "approved", "sudo": True}, "sudo"),
    ({"note": "没有 decision"}, "decision"),
]
for body, needle in cases:
    code, bad = call(f"/runs/{run_id}/resume", body)
    errors = bad.get("error", {}).get("details", {}).get("errors", [])
    assert code == 422, (body, bad)
    assert bad["error"]["code"] == "VALIDATION_FAILED", bad
    assert any(needle in item for item in errors), (body, errors)
    assert get(f"/runs/{run_id}")["status"] == "awaiting_input", body
    print("   422 ✓", needle, "→", errors[0])
code, ok = call(f"/runs/{run_id}/resume", {"decision": "approved"})
assert code == 200, ok
wait_state(run_id, {"completed"})
print("   ok：422 没吃掉现场，改正后照样跑完")

print("== S5 改过图之后 resume → 409 INCOMPATIBLE_SNAPSHOT ==")
graph_id = "s12-409"
run_id, _ = pause(graph_id)
document = get(f"/graphs/{graph_id}")["document"]
human = document["nodes"][1]["config"]
# 取反而不是写死 False：脚本要反复跑，第二次再赋同一个值就没有"图改过"可言
human["allow_reject"] = not bool(human.get("allow_reject", True))
code, saved = call(
    f"/graphs/{graph_id}",
    {"document": document, "base_revision": document["revision"]},
    method="PUT",
)
assert code == 200, saved
code, refused = call(f"/runs/{run_id}/resume", {"decision": "approved"})
assert code == 409, (code, refused)
assert refused["error"]["code"] == "INCOMPATIBLE_SNAPSHOT", refused
assert get(f"/runs/{run_id}")["status"] == "awaiting_input", "不兼容不该把运行写成终态"
print("   ok：", refused["error"]["message"])
call(f"/runs/{run_id}/cancel")

print("== S6 等待审批时取消 → cancelled，存档删掉，再 resume 只能 409 ==")
run_id, _ = pause("s12-cancel")
code, cancelled = call(f"/runs/{run_id}/cancel")
assert code == 200, cancelled
assert cancelled["status"] == "cancelled", cancelled
assert get(f"/runs/{run_id}")["pending_interrupt"] is None
rows = sql("SELECT COUNT(*) FROM runs WHERE run_id = ?", (run_id,))
assert rows[0][0] == 1, "回收/取消都该保留 runs 行（D121）"
thread = sqlite3.connect(CHECKPOINTS).execute(
    "SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (run_id,)
).fetchone()[0]
assert thread == 0, f"取消后 checkpoint thread 必须删干净，还剩 {thread}"
code, refused = call(f"/runs/{run_id}/resume", {"decision": "approved"})
assert code == 409, (code, refused)
print("   ok：cancelled 且 thread 已清（0 行）")

print("== S7 pin 上限是 per-graph：同图第 6 个 409，另一张图照样能 pin ==")


def run_batch(graph_id: str, count: int) -> list[str]:
    status, _ = call("/graphs", {"template": "linear", "graph_id": graph_id})
    assert status in (200, 409), status
    ids: list[str] = []
    for _ in range(count):
        code, record = call(f"/graphs/{graph_id}/run", {"mode": "mock", "input": {"task": "pin 上限"}})
        assert code == 200, record
        ids.append(str(record["run_id"]))
        wait_state(ids[-1], {"completed", "failed"})
    return ids


def unpin_all(graph_id: str) -> None:
    for row in sql("SELECT run_id FROM runs WHERE graph_id = ? AND pinned = 1", (graph_id,)):
        call(f"/runs/{row[0]}/pin", {"pinned": False})


a_ids = run_batch("s12-pin-a", 6)
unpin_all("s12-pin-a")
codes = [call(f"/runs/{one}/pin", {"pinned": True}) for one in a_ids]
assert [code for code, _ in codes] == [200] * 5 + [409], codes
assert codes[-1][1]["error"]["code"] == "PIN_LIMIT_EXCEEDED", codes[-1]
print("   s12-pin-a 第 6 个 →", codes[-1][0], codes[-1][1]["error"]["code"], "· 已 pin",
      sql("SELECT COUNT(*) FROM runs WHERE graph_id = 's12-pin-a' AND pinned = 1")[0][0], "条")

b_ids = run_batch("s12-pin-b", 1)
unpin_all("s12-pin-b")
code, body = call(f"/runs/{b_ids[0]}/pin", {"pinned": True})
assert code == 200, (code, body)
print("   s12-pin-b 在 a 撞满的情况下 pin → 200（per-graph，D123）")

print("== 回收阶段①删的确实是 checkpoint：老 run 扫过后 thread 消失、行与标志还在 ==")
old_run = sql("SELECT run_id FROM runs WHERE graph_id = 's12-pin-a' AND pinned = 0 LIMIT 1")
assert old_run, "需要一个非 pinned 的运行来模拟到期"
run_id = old_run[0][0]
aged = (datetime.now(UTC) - timedelta(days=120)).isoformat()
connection = sqlite3.connect(DB)
with connection:
    connection.execute("UPDATE runs SET created_at = ? WHERE run_id = ?", (aged, run_id))
connection.close()
code, report = call("/retention/run", {})
assert code == 200, report
print("   回收报告：", report)
thread = sqlite3.connect(CHECKPOINTS).execute(
    "SELECT COUNT(*) FROM checkpoints WHERE thread_id = ?", (run_id,)
).fetchone()[0]
flags = sql("SELECT checkpoint_deleted, trace_deleted FROM runs WHERE run_id = ?", (run_id,))[0]
assert thread == 0, f"阶段①该删掉这条 thread，还剩 {thread} 行"
assert flags[0] == 1, f"到期运行的 checkpoint_deleted 该置 1，实际 {flags}"
print("   ok：thread 已删且保留 runs 行（标志 =", flags, "）")

print("\nS12 全部通过：pending_interrupt / resume / 422 / 409 / cancel / per-graph pin / 回收删 thread")
