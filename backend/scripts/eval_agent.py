"""跑一组复杂任务，按产物和回答验收 Agent。

用法：
  uv run python scripts/eval_agent.py --mode mock --limit 2
  uv run python scripts/eval_agent.py --mode real

前提：后端已启动，且 `--graph-id` 指向一个可运行的 Agent 图（默认 workbench）。
每次运行的产物在 `workspace/runs/<run_id>/`；脚本只读，不清理产物。
"""

from __future__ import annotations

import argparse
import json
import pathlib
import time
import urllib.error
import urllib.request
from typing import Any


def request(base: str, method: str, path: str, body: dict[str, Any] | None = None) -> Any:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base.rstrip("/") + path,
        method=method,
        data=data,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=180) as response:
        return json.loads(response.read().decode("utf-8"))


def wait_run(base: str, run_id: str, timeout_s: float = 300) -> dict[str, Any]:
    deadline = time.time() + timeout_s
    latest: dict[str, Any] = {}
    while time.time() < deadline:
        latest = request(base, "GET", f"/api/runs/{run_id}")
        if latest.get("status") in {"completed", "failed", "cancelled"}:
            return latest
        time.sleep(0.3)
    raise TimeoutError(f"运行超时：{run_id}，最后状态 {latest.get('status')}")


def trace_events(base: str, run_id: str) -> list[dict[str, Any]]:
    with urllib.request.urlopen(
        base.rstrip("/") + f"/api/runs/{run_id}/trace", timeout=60
    ) as response:
        text = response.read().decode("utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def answer_of(events: list[dict[str, Any]]) -> str:
    for event in reversed(events):
        if event.get("event") != "node_end":
            continue
        outputs = event.get("payload", {}).get("outputs") or {}
        answer = outputs.get("answer")
        if isinstance(answer, str) and answer.strip():
            return answer.strip()
    for event in reversed(events):
        if event.get("event") == "log":
            payload = event.get("payload") or {}
            if payload.get("phase") == "agent_summary":
                return str(payload.get("content") or "").strip()
    return ""


def workspace_paths(base: str, run_id: str) -> set[str]:
    try:
        body = request(
            base, "GET", f"/api/workspace/files?path=runs/{run_id}&deep=true"
        )
    except urllib.error.HTTPError:
        return set()
    return {
        str(item.get("path") or "").rstrip("/")
        for item in body.get("items") or []
    }


def evaluate_one(base: str, graph_id: str, mode: str, task: dict[str, Any]) -> dict[str, Any]:
    started = time.time()
    run = request(
        base,
        "POST",
        f"/api/graphs/{graph_id}/run",
        {"mode": mode, "input": {"task": task["task"]}},
    )
    run_id = str(run["run_id"])
    latest = wait_run(base, run_id)
    events = trace_events(base, run_id)
    answer = answer_of(events)
    paths = workspace_paths(base, run_id)
    expected = [str(item).rstrip("/") for item in task.get("expect_paths") or []]
    missing = [item for item in expected if item not in paths]
    answer_missing = [
        item for item in task.get("expect_answer") or [] if item not in answer
    ]
    return {
        "id": task["id"],
        "run_id": run_id,
        "status": latest.get("status"),
        "seconds": round(time.time() - started, 1),
        "missing_paths": missing,
        "missing_answer_terms": answer_missing,
        "ok": latest.get("status") == "completed" and not missing and not answer_missing,
        "answer": answer[:120].replace("\n", " "),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    parser.add_argument("--graph-id", default="workbench")
    parser.add_argument("--mode", choices=["mock", "real"], default="mock")
    parser.add_argument("--suite", default=str(pathlib.Path(__file__).parent.parent / "tests/eval/complex_tasks.json"))
    parser.add_argument("--limit", type=int, default=0)
    args = parser.parse_args()

    tasks = json.loads(pathlib.Path(args.suite).read_text(encoding="utf-8"))
    if args.limit:
        tasks = tasks[: args.limit]
    results = [
        evaluate_one(args.base_url, args.graph_id, args.mode, task)
        for task in tasks
    ]
    passed = sum(1 for item in results if item["ok"])
    for item in results:
        mark = "PASS" if item["ok"] else "FAIL"
        print(
            f"{mark} {item['id']:<18} {item['seconds']:>5}s  "
            f"missing_paths={item['missing_paths']} "
            f"missing_terms={item['missing_answer_terms']} "
            f"run={item['run_id']}"
        )
        if not item["ok"]:
            print(f"     answer: {item['answer']}")
    print(f"\n{passed}/{len(results)} passed")
    return 0 if passed == len(results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
