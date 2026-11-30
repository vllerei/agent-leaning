"""trace.jsonl 读写（Q1 §8.2 / Q6 §4.4）。

trace 独立于 run 目录（Q1 D20）：`data/traces/<run_id>.jsonl`，一行一个 RunEvent。
**先写 trace 再广播**由 EventBus 保证；回放只读 trace，不依赖当前图定义。
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from app.compiler.document import trace_hash
from app.contracts.events import RunEvent


def trace_path(traces_dir: Path, run_id: str) -> Path:
    """输出：该 run 的 trace 文件路径。"""
    return traces_dir / f"{run_id}.jsonl"


def touch(traces_dir: Path, run_id: str) -> Path:
    """创建（或打开已存在）trace 文件；输出：路径；异常：磁盘不可写抛 ``OSError``。"""
    traces_dir.mkdir(parents=True, exist_ok=True)
    path = trace_path(traces_dir, run_id)
    path.touch(exist_ok=True)
    return path


def append_event(path: Path, event: RunEvent) -> None:
    """追加一行事件；异常：写失败抛 ``OSError``（调用方必须让它冒出来，不能丢事件）。"""
    with path.open("a", encoding="utf-8") as handle:
        handle.write(event.model_dump_json() + "\n")


def read_events(path: Path) -> list[RunEvent]:
    """读回事件列表；异常：文件不存在返回空列表，坏行抛 ``ValueError``。"""
    if not path.exists():
        return []
    events: list[RunEvent] = []
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            events.append(RunEvent.model_validate(json.loads(line)))
        except (json.JSONDecodeError, ValueError) as exc:
            raise ValueError(f"trace 第 {line_number} 行无法解析：{exc}") from exc
    return events


def read_dicts(path: Path) -> list[dict[str, Any]]:
    """输出：原始 dict 形式的事件列表（回放端点直接吐 NDJSON 用）。"""
    return [event.model_dump(mode="json") for event in read_events(path)]


def hash_events(events: Iterable[RunEvent | dict[str, Any]]) -> str:
    """输出：剔除易变字段后的 trace_hash（Q1 D17）。"""
    return trace_hash(list(events))
