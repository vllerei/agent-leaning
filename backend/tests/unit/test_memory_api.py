"""长期记忆读写端点。"""

from __future__ import annotations

from fastapi.testclient import TestClient


def test_memory_write_read_delete(client: TestClient) -> None:
    created = client.post(
        "/api/memory",
        json={"key": "novel:characters", "value": "林默：主角，22 岁。"},
    )
    assert created.status_code == 200, created.text

    rows = client.get("/api/memory", params={"namespace": "novel"}).json()["entries"]
    assert any(item["key"] == "novel:characters" for item in rows)
    assert any("林默" in str(item["value"]) for item in rows)

    deleted = client.delete("/api/memory", params={"key": "novel:characters"})
    assert deleted.status_code == 200, deleted.text
    assert deleted.json()["deleted"] == 1
    rows = client.get("/api/memory", params={"namespace": "novel"}).json()["entries"]
    assert all(item["key"] != "novel:characters" for item in rows)
