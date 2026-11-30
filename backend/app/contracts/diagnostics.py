"""编译期诊断（Q1 §5.5、§8.9；Q2 §4.2 起 32 项；Q8 D95 起 35 项；Q10 D112 起 36 项）。"""

from __future__ import annotations

from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict

Severity = Literal["error", "warning", "info"]


class DiagnosticCode(StrEnum):
    """编译期诊断码，逐项来自 Q1 §8.9 + Q2 §4.2；新增必须先补码表。"""

    DOC_UNKNOWN_FIELD = "DOC_UNKNOWN_FIELD"
    DOC_UNSUPPORTED_VERSION = "DOC_UNSUPPORTED_VERSION"
    DOC_DUPLICATE_NODE = "DOC_DUPLICATE_NODE"
    DOC_DUPLICATE_EDGE_ID = "DOC_DUPLICATE_EDGE_ID"
    STATE_TYPE_UNSUPPORTED = "STATE_TYPE_UNSUPPORTED"
    STATE_REDUCER_UNSUPPORTED = "STATE_REDUCER_UNSUPPORTED"
    STATE_CORE_CHANNEL_MISSING = "STATE_CORE_CHANNEL_MISSING"
    STATE_CORE_CHANNEL_INVALID = "STATE_CORE_CHANNEL_INVALID"
    PART_NOT_FOUND = "PART_NOT_FOUND"
    PART_VERSION_UNSUPPORTED = "PART_VERSION_UNSUPPORTED"
    ROUTER_NOT_FOUND = "ROUTER_NOT_FOUND"
    IMPL_REF_INVALID = "IMPL_REF_INVALID"
    PACK_REF_ESCAPE = "PACK_REF_ESCAPE"
    REF_NOT_FOUND = "REF_NOT_FOUND"
    EDGE_DANGLING = "EDGE_DANGLING"
    # Q8 D95：装配期就能确定的边形状错误，进 validate(full) 让问题面板可见
    EDGE_MULTIPLE_ROUTER = "EDGE_MULTIPLE_ROUTER"
    EDGE_LOOP_ROUTER_CONFLICT = "EDGE_LOOP_ROUTER_CONFLICT"
    LOOP_MULTIPLE_FALLBACK = "LOOP_MULTIPLE_FALLBACK"
    # Q10 D112：同节点多条循环边是结构冲突（不是"缺界"，所以不并入 UNBOUNDED_LOOP）
    EDGE_MULTIPLE_LOOP = "EDGE_MULTIPLE_LOOP"
    ROUTE_INCOMPLETE = "ROUTE_INCOMPLETE"
    ROUTE_EXTRA_LABEL = "ROUTE_EXTRA_LABEL"
    UNREACHABLE_NODE = "UNREACHABLE_NODE"
    NO_TERMINAL = "NO_TERMINAL"
    UNBOUNDED_LOOP = "UNBOUNDED_LOOP"
    LOOP_COUNTER_MISSING = "LOOP_COUNTER_MISSING"
    MISSING_INPUT_PRODUCER = "MISSING_INPUT_PRODUCER"
    TYPE_MISMATCH = "TYPE_MISMATCH"
    REDUCER_MISMATCH = "REDUCER_MISMATCH"
    EMITS_UNKNOWN_EVENT = "EMITS_UNKNOWN_EVENT"
    PRIVATE_FIELD_LEAKED = "PRIVATE_FIELD_LEAKED"
    GUARD_REQUIRED = "GUARD_REQUIRED"
    SIDE_EFFECT_APPROVAL_REQUIRED = "SIDE_EFFECT_APPROVAL_REQUIRED"
    LIMIT_EXCEEDS_PLATFORM = "LIMIT_EXCEEDS_PLATFORM"
    SECRET_IN_CONFIG = "SECRET_IN_CONFIG"
    SMOKE_FAILED = "SMOKE_FAILED"
    MOCK_MISSING = "MOCK_MISSING"


DIAGNOSTIC_CODES: frozenset[str] = frozenset(code.value for code in DiagnosticCode)

REF_NOT_FOUND_COORDINATES: frozenset[str] = frozenset(
    {"context", "config", "guards", "interrupts", "packs", "routes"}
)


class Diagnostic(BaseModel):
    """带坐标的诊断；`edge` 是 EdgeSpec.id（Q1 D45），不再是 (source, target) 元组。"""

    model_config = ConfigDict(extra="forbid")

    code: DiagnosticCode
    level: Severity
    message: str
    node: str | None = None
    edge: str | None = None
    field: str | None = None
    hint: str | None = None
