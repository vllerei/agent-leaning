"""P3：系统状态 / 备份恢复 / 诊断安全。"""

from __future__ import annotations

import zipfile

import pytest
from fastapi.testclient import TestClient

from app.ops.backup import create_backup, restore_backup, verify_backup


def test_system_status_is_safe_and_complete(client: TestClient) -> None:
    response = client.get("/api/system/status")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["app_version"]
    assert body["parts"] == {"nodes": 18, "routers": 4, "reducers": 8}
    assert {"support", "docs", "ops"} <= set(body["builtin_packs"])
    assert body["storage"] and {item["name"] for item in body["storage"]} >= {
        "data",
        "graphs",
        "runs",
        "traces",
    }
    assert "total" in body["runs"]
    assert body["retention"]["snapshot_limit"] >= 1
    # 绝不回显 key 值：model 只有 api_key_set 布尔
    assert "api_key" not in body["model"]
    assert set(body["model"]) == {
        "base_url",
        "model",
        "api_key_set",
        "configured",
        "missing",
    }


def test_backup_roundtrip_and_refuse_non_empty(tmp_path) -> None:
    source = tmp_path / "data"
    source.mkdir()
    (source / "graphs").mkdir()
    (source / "graphs" / "a.json").write_text("{}", encoding="utf-8")
    (source / "runs").mkdir()
    (source / "runs" / "r1").mkdir()
    (source / "runs" / "r1" / "meta.json").write_text("{}", encoding="utf-8")

    backup = tmp_path / "backup.zip"
    outcome = create_backup(source, backup)
    assert outcome["files"] == 2
    assert verify_backup(backup)["ok"] is True

    target = tmp_path / "restore"
    restore_backup(backup, target)
    assert (target / "graphs" / "a.json").read_text(encoding="utf-8") == "{}"

    with pytest.raises(ValueError, match="force"):
        restore_backup(backup, target)


def test_restore_rejects_zip_slip(tmp_path) -> None:
    backup = tmp_path / "evil.zip"
    with zipfile.ZipFile(backup, "w") as archive:
        archive.writestr("../evil.txt", "x")
    with pytest.raises(ValueError, match="越界"):
        restore_backup(backup, tmp_path / "target", force=True)


def test_studio_bootstrap_aggregates_first_screen(client: TestClient) -> None:
    created = client.post(
        "/api/graphs", json={"template": "agent_full", "graph_id": "m9-bootstrap"}
    )
    assert created.status_code == 200, created.text
    response = client.get("/api/graphs/m9-bootstrap/bootstrap")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["graph"]["document"]["graph_id"] == "m9-bootstrap"
    assert body["parts"]["nodes"]
    assert body["templates"]["templates"]
    assert body["rules"]["rules"]
    assert body["domain_blueprints"]["blueprints"]
    assert body["validation"]["ok"] is True
