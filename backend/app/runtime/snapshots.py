"""快照身份、`meta.json` 与兼容判定（Q10 §2.1，S10）。

快照身份 = `snapshot_identity(config_hash, mode, scenario_hash, trace_hash)`（Q1 D42）：
`trace_hash` 在 run 终态前为 None，因此只在终态算一次，不回填、不伪造。

兼容判定（§2.1）：`config_hash` + `state_schema_hash` 与**当前图的最新 revision**
全一致才算兼容；Mock 与真实模式同一口径。不兼容不拦回放，只拦"继续运行/resume"（Q10 §2.2）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from app.compiler.document import snapshot_identity
from app.contracts.runs import RunRecord
from app.contracts.snapshots import SnapshotMeta

META_FILE = "meta.json"


@dataclass(frozen=True)
class GraphSignature:
    """当前图的可比较身份（由 blueprint 给出，不掺 revision）。"""

    config_hash: str
    state_schema_hash: str


@dataclass(frozen=True)
class Compatibility:
    compatible: bool
    reason: str | None = None


def identity_for(record: RunRecord) -> str | None:
    """输出：该 run 的快照身份；trace_hash 还没写时返回 None（不编造，D42）。"""
    if not record.trace_hash:
        return None
    return snapshot_identity(
        config_hash=record.config_hash,
        mode=record.mode,
        scenario_hash=record.scenario_hash,
        trace_hash=record.trace_hash,
    )


def compare(record: RunRecord, current: GraphSignature | None) -> Compatibility:
    """输出：这份快照相对当前图是否兼容；不一致时给出可读原因。"""
    if current is None:
        return Compatibility(False, "当前图已不存在，无法比较")
    reasons: list[str] = []
    if record.config_hash != current.config_hash:
        reasons.append("图定义（config_hash）已改变")
    if record.state_schema_hash != current.state_schema_hash:
        reasons.append("state 通道结构（state_schema_hash）已改变")
    # 真实模式在 S15/S16 已交付；它和 Mock 走同一份图/通道快照，
    # 不能再用“模式不是 mock”拒绝 resume/restore。
    return Compatibility(not reasons, "；".join(reasons) if reasons else None)


def meta_path(runs_dir: Path, run_id: str) -> Path:
    return runs_dir / run_id / META_FILE


def write_meta(
    *, record: RunRecord, runs_dir: Path, digest: str, moment: datetime
) -> dict[str, Any]:
    """写 `runs/<run_id>/meta.json`；输出：写入的字典（调用方失败时只记日志，不影响运行）。"""
    meta = SnapshotMeta(
        run_id=record.run_id,
        config_hash=record.config_hash,
        state_schema_hash=record.state_schema_hash,
        parts_versions=record.parts_versions,
        mode=record.mode,
        scenario_hash=record.scenario_hash,
        trace_hash=digest,
        pinned=record.pinned,
        created_at=moment,
    )
    payload = meta.model_dump(mode="json")
    payload["snapshot_identity"] = snapshot_identity(
        config_hash=meta.config_hash,
        mode=meta.mode,
        scenario_hash=meta.scenario_hash,
        trace_hash=meta.trace_hash,
    )
    path = meta_path(runs_dir, record.run_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, sort_keys=True, indent=2), encoding="utf-8")
    return payload


def load_meta(runs_dir: Path, run_id: str) -> dict[str, Any] | None:
    """输出：`meta.json` 内容；文件缺失或损坏返回 None（回放不该因为元数据崩掉）。"""
    path = meta_path(runs_dir, run_id)
    if not path.exists():
        return None
    try:
        parsed = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def sync_pinned(runs_dir: Path, run_id: str, *, pinned: bool) -> None:
    """pin 状态变化要同步进 meta.json（回放页读它，不能只信索引库）。"""
    payload = load_meta(runs_dir, run_id)
    if payload is None:
        return
    payload["pinned"] = pinned
    meta_path(runs_dir, run_id).write_text(
        json.dumps(payload, sort_keys=True, indent=2), encoding="utf-8"
    )


__all__ = [
    "Compatibility",
    "GraphSignature",
    "META_FILE",
    "compare",
    "identity_for",
    "load_meta",
    "meta_path",
    "sync_pinned",
    "write_meta",
]
