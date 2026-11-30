"""运行期错误码（Q1 D5 / §8.9.1）。

与编译期 `DiagnosticCode`、HTTP `ErrorCode` 三张表分离；码名可跨表重复，按载体判别。
"""

from __future__ import annotations

from enum import StrEnum


class RunErrorCode(StrEnum):
    """运行期错误码，出现在 `node_error.payload.error_code`。"""

    CASSETTE_MISS = "CASSETTE_MISS"
    MOCK_MISSING = "MOCK_MISSING"
    NODE_TIMEOUT = "NODE_TIMEOUT"
    TOOL_DENIED = "TOOL_DENIED"
    RESUME_SCHEMA_INVALID = "RESUME_SCHEMA_INVALID"
    BUDGET_EXCEEDED = "BUDGET_EXCEEDED"
    TOOL_NOT_IMPLEMENTED = "TOOL_NOT_IMPLEMENTED"
    REDUCER_TYPE_MISMATCH = "REDUCER_TYPE_MISMATCH"
    INTERNAL = "INTERNAL"


RUN_ERROR_CODES: frozenset[str] = frozenset(code.value for code in RunErrorCode)
