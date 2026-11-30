"""Hooks / schedules API 契约。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def _graph(client: TestClient) -> str:
    response = client.post("/api/graphs", json={"template": "blank"})
    assert response.status_code == 200
    return response.json()["graph_id"]


def test_hooks_crud(client: TestClient) -> None:
    graph_id = _graph(client)
    created = client.post(
        f"/api/graphs/{graph_id}/hooks",
        json={"url": "http://example.com/hook", "event": "run_start"},
    )
    assert created.status_code == 200, created.text
    hook_id = created.json()["id"]
    listed = client.get(f"/api/graphs/{graph_id}/hooks").json()["hooks"]
    assert [item["id"] for item in listed] == [hook_id]
    assert client.delete(f"/api/graphs/{graph_id}/hooks/{hook_id}").json()["deleted"] == 1


def test_hook_policy_allows_local_by_default(client: TestClient, monkeypatch) -> None:
    monkeypatch.delenv("HOOK_ALLOWED_HOSTS", raising=False)
    policy = client.get("/api/hooks/policy").json()
    assert policy["configured"] is True
    assert policy["local_only"] is True
    assert "127.0.0.1" in policy["allowed_hosts"]

    tested = client.post(
        "/api/graphs/any/hooks/test",
        json={"url": "http://example.com/hook", "event": "run_end"},
    ).json()
    assert tested["ok"] is False
    assert "不允许" in tested["error"] or "允许列表" in tested["error"]


def test_schedules_crud(client: TestClient) -> None:
    graph_id = _graph(client)
    created = client.post(
        f"/api/graphs/{graph_id}/schedules",
        json={
            "run_at": "2030-01-01T00:00:00Z",
            "mode": "mock",
            "input": {"task": "later"},
            "repeat_s": 60,
        },
    )
    assert created.status_code == 200, created.text
    schedule_id = created.json()["id"]
    rows = client.get(f"/api/graphs/{graph_id}/schedules").json()["schedules"]
    assert rows[0]["id"] == schedule_id
    assert rows[0]["input"] == {"task": "later"}
    assert rows[0]["repeat_s"] == 60
    assert client.delete(f"/api/graphs/{graph_id}/schedules/{schedule_id}").json()["deleted"] == 1


def test_cron_next_run() -> None:
    from datetime import datetime

    from app.core.cron import next_cron, parse_cron

    assert parse_cron("*/5 * * * *")[0] == set(range(0, 60, 5))
    after = datetime(2030, 1, 1, 0, 0)
    assert next_cron("*/5 * * * *", after) == datetime(2030, 1, 1, 0, 5)
    assert next_cron("0 9 * * 1", after) == datetime(2030, 1, 7, 9, 0)


def test_schedule_cron_crud(client: TestClient) -> None:
    graph_id = _graph(client)
    created = client.post(
        f"/api/graphs/{graph_id}/schedules",
        json={"run_at": "2030-01-01T00:00:00Z", "cron": "*/5 * * * *", "input": {"task": "cron"}},
    )
    assert created.status_code == 200, created.text
    assert created.json()["cron"] == "*/5 * * * *"
    bad = client.post(
        f"/api/graphs/{graph_id}/schedules",
        json={"run_at": "2030-01-01T00:00:00Z", "cron": "bad"},
    )
    assert bad.status_code == 422
