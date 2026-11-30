"""core 层单元测试：Clock（D25）/ ids（D30）/ errors / logging。"""

from __future__ import annotations

import io
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from app.contracts.limits import PlatformLimits
from app.core.clock import FrozenClock, SystemClock, utc_now
from app.core.config import Settings, load_settings
from app.core.errors import AppError, ErrorCode, not_found
from app.core.ids import (
    EDGE_ID_PATTERN,
    GRAPH_ID_PATTERN,
    is_node_id,
    new_edge_id,
    new_graph_id,
    new_run_id,
)
from app.core.logging import JsonLogFormatter, log_context

START = datetime(2026, 1, 1, tzinfo=UTC)


def test_system_clock_is_utc() -> None:
    assert SystemClock().now().utcoffset() == timedelta(0)


def test_frozen_clock_now_has_no_side_effect() -> None:
    clock = FrozenClock(START)
    assert clock.now() == START
    assert clock.now() == START


def test_frozen_clock_tick_advances_only_when_asked() -> None:
    clock = FrozenClock(START, step=timedelta(milliseconds=5))
    clock.tick()
    clock.tick()
    assert clock.now() == START + timedelta(milliseconds=10)
    assert clock.tick(ms=40) == START + timedelta(milliseconds=50)
    assert clock.now() == START + timedelta(milliseconds=50)


def test_frozen_clock_ts_depends_only_on_tick_count() -> None:
    """同一 tick 次数必须得到同一时间，与代码路径无关（Q1 D25）。"""
    first = FrozenClock(START)
    second = FrozenClock(START)
    for _ in range(7):
        first.tick()
        second.tick()
    assert first.now() == second.now() == START + timedelta(milliseconds=7)


def test_frozen_clock_reset() -> None:
    clock = FrozenClock(START)
    clock.tick()
    clock.reset()
    assert clock.now() == START


def test_frozen_clock_requires_tz() -> None:
    with pytest.raises(ValueError):
        FrozenClock(datetime(2026, 1, 1))  # noqa: DTZ001


def test_utc_now_has_tz() -> None:
    assert utc_now().tzinfo is not None


def test_id_generators_match_document_patterns() -> None:
    assert new_run_id().startswith("run_")
    assert GRAPH_ID_PATTERN.match(new_graph_id())
    assert EDGE_ID_PATTERN.match(new_edge_id())
    assert new_edge_id() != new_edge_id()


def test_is_node_id() -> None:
    assert is_node_id("tool_executor")
    assert not is_node_id("Tool-Executor")


def test_settings_has_no_platform_limits() -> None:
    """Q1 D24：上限只在 PlatformLimits，Settings 不再持有。"""
    for name in ("max_nodes", "max_edges", "max_steps", "node_timeout_s", "max_parallel"):
        assert not hasattr(Settings(), name)
    assert PlatformLimits.MAX_EDGES == 128


def test_settings_data_dirs() -> None:
    settings = Settings(data_dir=Settings().data_dir)
    assert settings.traces_dir.name == "traces"
    assert settings.backups_dir.name == "backups"
    assert set(settings.subdirs) == {
        "graphs",
        "packs",
        "runs",
        "blobs",
        "mocks",
        "traces",
        "backups",
    }


def test_load_settings_rejects_bad_mode() -> None:
    with pytest.raises(ValueError):
        load_settings({"DEFAULT_MODE": "shadow"})
    assert load_settings({"DEFAULT_MODE": "real"}).default_mode == "real"


def test_error_code_status_mapping() -> None:
    expected = {
        ErrorCode.VALIDATION_FAILED: 422,
        ErrorCode.COMPILE_FAILED: 400,
        ErrorCode.NOT_FOUND: 404,
        ErrorCode.RUN_IN_PROGRESS: 409,
        ErrorCode.INCOMPATIBLE_SNAPSHOT: 409,
        ErrorCode.PIN_LIMIT_EXCEEDED: 409,
        ErrorCode.ALREADY_EXISTS: 409,
        ErrorCode.REVISION_CONFLICT: 409,
        ErrorCode.INTERNAL: 500,
    }
    for code, status in expected.items():
        assert AppError(code, "x").status_code == status


def test_app_error_body_shape() -> None:
    body = AppError(ErrorCode.INCOMPATIBLE_SNAPSHOT, "快照基于旧版本", {"run_id": "r1"}).to_body()
    assert body == {
        "error": {
            "code": "INCOMPATIBLE_SNAPSHOT",
            "message": "快照基于旧版本",
            "details": {"run_id": "r1"},
        }
    }
    assert "details" not in AppError(ErrorCode.NOT_FOUND, "图不存在").to_body()["error"]
    assert not_found("能力包").to_body()["error"]["code"] == "NOT_FOUND"


def test_json_formatter_binds_context_and_fields() -> None:
    logger = logging.getLogger("test.json")
    logger.handlers.clear()
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)

    with log_context(run_id="run_abc", node_id="agent"):
        logger.info("node done", extra={"event": "node_end", "duration_ms": 12})

    payload = json.loads(stream.getvalue().strip())
    assert payload["run_id"] == "run_abc"
    assert payload["node_id"] == "agent"
    assert payload["event"] == "node_end"
    assert payload["duration_ms"] == 12
    assert payload["level"] == "INFO"
    assert "ts" in payload


def test_env_file_llm_config_survives_container_env_defaults(monkeypatch, tmp_path) -> None:
    """模型面板保存到 ENV_FILE 的值，不能被 compose 里的空/默认 LLM_* 重启覆盖。"""
    env_file = tmp_path / ".env.local"
    env_file.write_text(
        "LLM_BASE_URL=http://local.example/v1\nLLM_MODEL=local-model\nLLM_API_KEY=local-key\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("ENV_FILE", str(env_file))
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    monkeypatch.setenv("LLM_MODEL", "deepseek-chat")
    monkeypatch.setenv("LLM_API_KEY", "")

    loaded = load_settings()
    assert loaded.llm_base_url == "http://local.example/v1"
    assert loaded.llm_model == "local-model"
    assert loaded.llm_api_key == "local-key"
