"""启动与错误体测试（Q1 §9.12、§12.1、D8）。"""

from __future__ import annotations

import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.storage.migrate import current_version

EXPECTED_TABLES = {"graphs", "runs", "blobs", "packs", "blob_refs"}


def test_health_reports_versions_and_parts(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["app"] == "agent-builder-backend"
    assert body["default_mode"] == "mock"
    assert body["parts"] == {"nodes": 18, "routers": 4, "reducers": 8}
    assert body["catalog_version"]
    assert "time" in body


def test_unknown_route_is_404(client: TestClient) -> None:
    assert client.get("/api/nope").status_code == 404


def test_tools_catalog_exposes_hints(client: TestClient) -> None:
    """低代码 Agent 配方用工具目录勾选；参数提示来自注册表，不暴露实现。"""
    response = client.get("/api/tools")
    assert response.status_code == 200, response.text
    tools = {item["id"]: item for item in response.json()["tools"]}
    assert {"calc", "echo"} <= set(tools)
    assert tools["calc"]["hints"]["expression"]
    assert "impl" not in tools["calc"]


def test_startup_creates_data_dirs_and_migrated_db(
    client: TestClient, settings: Settings
) -> None:
    for name in settings.subdirs:
        assert (settings.data_dir / name).is_dir()
    assert settings.db_path.exists()

    connection = sqlite3.connect(str(settings.db_path))
    try:
        tables = {
            row[1]
            for row in connection.execute("SELECT type, name FROM sqlite_master WHERE type='table'")
        }
        indexes = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type='index'")
        }
        journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
        version = current_version(connection)
    finally:
        connection.close()

    assert EXPECTED_TABLES <= tables
    expected_indexes = {
        "idx_runs_graph",
        "idx_runs_pinned",
        "idx_graphs_updated",
        "idx_blob_refs_hash",
    }
    assert expected_indexes <= indexes
    assert journal.lower() == "wal"
    assert version == 9


def test_app_error_renders_frozen_error_body(client: TestClient) -> None:
    """409 等状态码走统一错误体（Q1 §12.1 / §12.4）。"""
    app: FastAPI = client.app

    @app.get("/api/_error_probe")
    async def _probe() -> None:
        raise AppError(ErrorCode.RUN_IN_PROGRESS, "已有运行中", {"graph_id": "linear-demo"})

    response = client.get("/api/_error_probe")
    assert response.status_code == 409
    assert response.json() == {
        "error": {
            "code": "RUN_IN_PROGRESS",
            "message": "已有运行中",
            "details": {"graph_id": "linear-demo"},
        }
    }


def test_cors_allows_local_frontend(client: TestClient) -> None:
    response = client.options(
        "/api/health",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "GET"},
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
