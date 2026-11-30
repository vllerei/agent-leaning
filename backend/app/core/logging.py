"""JSON 日志，绑定 run_id（backend-spec §13）。

只记录 hash 与 preview，不记录完整 prompt 或密钥；密钥类字段禁止进入日志。
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

_FIELDS = ("event", "graph_id", "node_id", "code", "duration_ms")
_run_id: ContextVar[str | None] = ContextVar("run_id", default=None)
_graph_id: ContextVar[str | None] = ContextVar("graph_id", default=None)
_node_id: ContextVar[str | None] = ContextVar("node_id", default=None)


class JsonLogFormatter(logging.Formatter):
    """把 LogRecord 渲染成单行 JSON。"""

    def format(self, record: logging.LogRecord) -> str:
        """输入：LogRecord；输出：JSON 字符串；异常：无（不可序列化字段降级为 ``str``）。"""
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for name in _FIELDS:
            value = getattr(record, name, None)
            if value is not None:
                payload[name] = value
        for name, value in (
            ("run_id", _run_id.get()),
            ("graph_id", _graph_id.get()),
            ("node_id", _node_id.get()),
        ):
            if value is not None:
                payload.setdefault(name, value)
        if record.exc_info:
            payload["exc"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(level: int = logging.INFO) -> None:
    """给根 logger 装上 JSON handler；重复调用幂等。"""
    root = logging.getLogger()
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler()
    handler.setFormatter(JsonLogFormatter())
    root.addHandler(handler)
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    """输出：命名 logger。"""
    return logging.getLogger(name)


@contextmanager
def log_context(
    *, run_id: str | None = None, graph_id: str | None = None, node_id: str | None = None
) -> Iterator[None]:
    """在作用域内给所有日志附加 run_id / graph_id / node_id。"""
    tokens = [
        (_run_id, _run_id.set(run_id)),
        (_graph_id, _graph_id.set(graph_id)),
        (_node_id, _node_id.set(node_id)),
    ]
    try:
        yield
    finally:
        for var, token in tokens:
            if token is not None:
                var.reset(token)


def log_event(
    logger: logging.Logger,
    level: int,
    event: str,
    *,
    code: str | None = None,
    duration_ms: int | None = None,
    **extra: Any,
) -> None:
    """记录结构化事件；异常字段必须带 ``code``（backend-spec §16 禁止裸 except）。"""
    record_extra: dict[str, Any] = {"event": event}
    if code is not None:
        record_extra["code"] = code
    if duration_ms is not None:
        record_extra["duration_ms"] = duration_ms
    record_extra.update(extra)
    logger.log(level, event, extra=record_extra)
