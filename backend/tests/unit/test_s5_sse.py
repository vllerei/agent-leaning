"""SSE 断线重连测试（Q6 Z7）。

先跑完一次 Mock 运行，再按 `after_seq` 拉事件流：
断言不丢（seq 全覆盖）、不重（无重复 seq）、帧格式符合 Q1 §8.3。
"""

from __future__ import annotations

import re
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app
from app.parts.registry import Registry

SEQ_RE = re.compile(r"^id: (\d+)$", re.MULTILINE)
KIND_RE = re.compile(r"^event: ([a-z_]+)$", re.MULTILINE)


def make_client(tmp_path: Path) -> tuple[TestClient, Settings]:
    settings = Settings(data_dir=tmp_path / "data", db_path=tmp_path / "data" / "index.sqlite")
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    registry = Registry()
    registry.load_builtins()
    app = create_app(settings, registry=registry)
    client = TestClient(app)
    client.__enter__()
    return client, settings


def start_and_finish(client: TestClient) -> str:
    client.post("/api/graphs", json={"template": "linear", "graph_id": "sse-linear"})
    started = client.post(
        "/api/graphs/sse-linear/run", json={"mode": "mock", "input": {"task": "SSE 重连"}}
    )
    assert started.status_code == 200
    run_id = started.json()["run_id"]
    deadline = time.time() + 10
    while time.time() < deadline:
        if client.get(f"/api/runs/{run_id}").json()["status"] != "running":
            return run_id
        time.sleep(0.05)
    raise AssertionError("run 未在超时内结束")


def frames(body: str) -> tuple[list[int], list[str]]:
    return [int(match) for match in SEQ_RE.findall(body)], KIND_RE.findall(body)


def test_sse_flushes_every_event_once(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path)
    try:
        run_id = start_and_finish(client)
        response = client.get(f"/api/runs/{run_id}/events?after_seq=0")
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-cache"

        seqs, kinds = frames(response.text)
        assert seqs == list(range(1, len(seqs) + 1)), "seq 必须连续且无重复"
        assert kinds[0] == "run_start" and kinds[-1] == "run_end"
        assert "mock_generated" in kinds and "tool_call" in kinds

        trace = client.get(f"/api/runs/{run_id}/trace")
        assert len(trace.text.strip().splitlines()) == len(seqs), "SSE 与 trace 必须同源同量"
    finally:
        client.__exit__(None, None, None)


def test_sse_after_seq_only_tails(tmp_path: Path) -> None:
    client, _ = make_client(tmp_path)
    try:
        run_id = start_and_finish(client)
        full = client.get(f"/api/runs/{run_id}/events?after_seq=0")
        total = len(frames(full.text)[0])

        tail = client.get(f"/api/runs/{run_id}/events?after_seq={total - 2}")
        seqs, _kinds = frames(tail.text)
        assert seqs == [total - 1, total], "断线重连必须精确补齐未消费的事件"

        empty = client.get(f"/api/runs/{run_id}/events?after_seq={total}")
        assert frames(empty.text)[0] == []

        missing = client.get("/api/runs/run_absent/events")
        assert missing.status_code == 404
    finally:
        client.__exit__(None, None, None)
