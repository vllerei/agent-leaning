"""一次运行的身份（Q1 §5.3、D19）。"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict

RunMode = Literal["mock", "real"]
RunStatus = Literal[
    "pending",
    "running",
    "awaiting_input",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
    "incompatible",
]

RUN_STATUSES: frozenset[str] = frozenset(
    {
        "pending",
        "running",
        "awaiting_input",
        "completed",
        "failed",
        "cancelled",
        "interrupted",
        "incompatible",
    }
)


class RunRecord(BaseModel):
    """运行记录；`trace_hash` 在终态前为 None（Q1 D42）。"""

    model_config = ConfigDict(extra="forbid")

    run_id: str
    graph_id: str
    revision: int
    config_hash: str
    state_schema_hash: str
    parts_versions: dict[str, str]
    mode: RunMode
    scenario_hash: str
    trace_hash: str | None = None
    status: RunStatus
    pinned: bool = False
    created_at: datetime
    updated_at: datetime
