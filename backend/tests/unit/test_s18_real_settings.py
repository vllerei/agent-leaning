"""S18：前端“模型连接”端点（凭据只写本地 .env.local，不回显）。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.api.routes import settings as settings_route
from app.core.config import Settings
from app.main import create_app
from app.parts.registry import Registry


def make_client(tmp_path: Path, monkeypatch) -> TestClient:
    settings = Settings(
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "index.sqlite",
    )
    registry = Registry()
    registry.load_builtins()
    written: dict[str, str] = {}

    def fake_write(values):
        written.update(values)
        return tmp_path / ".env.local"

    monkeypatch.setattr(settings_route, "write_env_local_values", fake_write)
    client = TestClient(create_app(settings, registry=registry))
    client.written = written  # type: ignore[attr-defined]
    return client


def test_real_settings_never_echoes_key(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    with client:
        initial = client.get("/api/settings/real")
        assert initial.status_code == 200
        assert initial.json()["configured"] is False
        assert set(initial.json()["missing"]) == {"LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"}

        saved = client.put(
            "/api/settings/real",
            json={
                "base_url": "http://127.0.0.1:11434/v1",
                "model": "qwen2.5:7b",
                "api_key": "sk-local-only",
            },
        )
        assert saved.status_code == 200, saved.text
        body = saved.json()
        assert body["configured"] is True
        assert body["api_key_set"] is True
        assert "sk-local-only" not in saved.text
        assert client.written["LLM_BASE_URL"] == "http://127.0.0.1:11434/v1"
        assert client.written["LLM_API_KEY"] == "sk-local-only"
        container = client.app.state.container
        assert container.settings.llm_model == "qwen2.5:7b"
        assert container.runner.settings.llm_model == "qwen2.5:7b"

        kept = client.put("/api/settings/real", json={"model": "qwen2.5:14b"})
        assert kept.json()["api_key_set"] is True
        cleared = client.put("/api/settings/real", json={"clear_api_key": True})
        assert cleared.json()["api_key_set"] is False


def test_real_settings_rejects_bad_base_url(tmp_path: Path, monkeypatch) -> None:
    client = make_client(tmp_path, monkeypatch)
    with client:
        response = client.put("/api/settings/real", json={"base_url": "file:///etc/passwd"})
    assert response.status_code == 422


def test_real_test_accepts_unsaved_form_values(tmp_path: Path, monkeypatch) -> None:
    """切换 API 后还没保存时，测试连接应使用表单里的 base_url/key，而不是旧配置。"""
    client = make_client(tmp_path, monkeypatch)
    with client:
        response = client.post(
            "/api/settings/real/test",
            json={"base_url": "file:///etc/passwd", "api_key": "sk-not-saved"},
        )
        body = response.json()
        assert response.status_code == 200, body
        assert body["ok"] is False
        assert "http(s)" in body["message"]
        assert client.app.state.container.settings.llm_base_url == ""  # 测试不落盘
