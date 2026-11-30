"""快照与回收策略（Q1 §5.6、D20）。"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.contracts.runs import RunMode


class RetentionPolicy(BaseModel):
    """checkpoint 7 天 / 15 条，trace 30 天，pinned 永久。"""

    model_config = ConfigDict(extra="forbid")

    max_runs_per_graph: int = Field(default=15, ge=1)
    ttl_days: int = Field(default=7, ge=1)
    trace_ttl_days: int = Field(default=30, ge=1)
    max_pins: int = Field(default=5, ge=0)


class SnapshotMeta(BaseModel):
    """`runs/<run_id>/meta.json` 的结构；`trace_hash` 必填（Q1 D42）。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    config_hash: str
    state_schema_hash: str
    parts_versions: dict[str, str]
    mode: RunMode
    scenario_hash: str
    trace_hash: str
    pinned: bool = False
    created_at: datetime
