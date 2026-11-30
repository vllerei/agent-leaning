"""统一错误类型与 HTTP 状态码映射（backend-spec §11.1、§11.4）。"""

from __future__ import annotations

from enum import StrEnum
from typing import Any


class ErrorCode(StrEnum):
    """API 层错误码；诊断码另见 ``app.contracts.diagnostics.DiagnosticCode``。"""

    VALIDATION_FAILED = "VALIDATION_FAILED"
    COMPILE_FAILED = "COMPILE_FAILED"
    NOT_FOUND = "NOT_FOUND"
    RUN_IN_PROGRESS = "RUN_IN_PROGRESS"
    INCOMPATIBLE_SNAPSHOT = "INCOMPATIBLE_SNAPSHOT"
    PIN_LIMIT_EXCEEDED = "PIN_LIMIT_EXCEEDED"
    ALREADY_EXISTS = "ALREADY_EXISTS"
    REVISION_CONFLICT = "REVISION_CONFLICT"
    INTERNAL = "INTERNAL"


_STATUS_BY_CODE: dict[ErrorCode, int] = {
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


class AppError(Exception):
    """携带稳定错误码的应用异常；输出形状固定为 ``{"error": {code, message, details}}``。"""

    def __init__(
        self, code: ErrorCode, message: str, details: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details: dict[str, Any] = details or {}

    @property
    def status_code(self) -> int:
        """HTTP 状态码（backend-spec §11.4）。"""
        return _STATUS_BY_CODE[self.code]

    def to_body(self) -> dict[str, Any]:
        """渲染响应体。"""
        error: dict[str, Any] = {"code": self.code.value, "message": self.message}
        if self.details:
            error["details"] = self.details
        return {"error": error}


def not_found(what: str, **details: Any) -> AppError:
    """构造 404 错误。"""
    return AppError(ErrorCode.NOT_FOUND, f"{what}不存在", details)
