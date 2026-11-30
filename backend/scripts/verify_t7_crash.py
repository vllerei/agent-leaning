"""Q10 T7：崩溃恢复的真实进程验证（Q1 D19）。

流程：起 uvicorn 子进程 → 提交一个带 pacing 的运行 → **SIGKILL 掉进程**（模拟崩溃，
不走 lifespan 的优雅关闭）→ 重新起进程 → 该 run 必须从 `running` 变成 `interrupted`。

这是 `verify_s*` 之外的一次性脚本，但可重跑：每次用新的 graph_id。
"""

from __future__ import annotations

import json
import os
import signal
import subprocess
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # backend/
BASE = "http://127.0.0.1:8000/api"
STAMP = int(time.time())
GRAPH_ID = f"t7-crash-{STAMP}"


def start_server() -> subprocess.Popen[bytes]:
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    process = subprocess.Popen(  # noqa: S603
        ["uv", "run", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000",
         "--no-access-log"],
        cwd=ROOT,
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(80):
        try:
            with urllib.request.urlopen(f"{BASE}/health", timeout=2) as resp:
                if resp.status == 200:
                    return process
        except (urllib.error.URLError, OSError):
            time.sleep(0.25)
    raise RuntimeError("后端没起来")


def call(path: str, body: dict | None = None) -> dict:
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={"content-type": "application/json; charset=utf-8"},
        method="POST" if body is not None or path.endswith("/run") else "GET",
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get(path: str) -> dict:
    with urllib.request.urlopen(BASE + path, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


server = start_server()
try:
    call("/graphs", {"template": "react", "graph_id": GRAPH_ID})
    record = call(
        f"/graphs/{GRAPH_ID}/run",
        {"mode": "mock", "input": {"task": "崩溃恢复探针"}, "mock_script": {"pacing_ms": 700}},
    )
    run_id = record["run_id"]
    print("T7 已提交运行", run_id, "状态", record["status"])
    time.sleep(1.2)  # 让它真的在跑
    before = get(f"/runs/{run_id}")
    print("T7 kill 前状态=", before["status"])
    assert before["status"] == "running", before
finally:
    print("T7 硬杀进程（SIGKILL，不走 lifespan）pid=", server.pid)
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(server.pid), "/F", "/T"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        os.kill(server.pid, signal.SIGKILL)
    server.wait(timeout=20)

time.sleep(1.0)
try:
    urllib.request.urlopen(f"{BASE}/health", timeout=2).read()
    raise AssertionError("端口还能响应，说明进程没被杀掉")
except (urllib.error.URLError, OSError):
    print("T7 确认服务已死")

server2 = start_server()
try:
    after = get(f"/runs/{run_id}")
    print("T7 重启后状态=", after["status"])
    assert after["status"] == "interrupted", after
    events = [
        json.loads(line)
        for line in urllib.request.urlopen(f"{BASE}/runs/{run_id}/trace", timeout=20)
        .read()
        .decode("utf-8")
        .splitlines()
        if line.strip()
    ]
    tail = events[-1]["event"]
    print("T7 trace 末事件=", tail, "总事件=", len(events))
    assert tail != "run_end", "崩溃的 run 不该有 run_end"
    listed = get("/runs?status=interrupted&limit=5")["runs"]
    assert any(item["run_id"] == run_id for item in listed), "工作区要能过滤出 interrupted"
    print("T7 列表过滤 interrupted 命中=", len(listed), "条")
    print("DONE")
finally:
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(server2.pid), "/F", "/T"], check=False,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    else:
        os.kill(server2.pid, signal.SIGKILL)
