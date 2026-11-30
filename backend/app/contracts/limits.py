"""平台硬上限常量（Q1 D24）。

环境变量不再承载上限：`Settings` 只保留运行参数，`RunLimits` 只能 ≤ 这里的值。
"""

from __future__ import annotations

from typing import Final


class PlatformLimits:
    """编译器与运行时段都必须引用的硬上限。"""

    MAX_STEPS: Final = 64
    NODE_TIMEOUT_S: Final = 300
    MAX_NODES: Final = 64
    MAX_PARALLEL: Final = 8
    MAX_TOOL_CALLS: Final = 32
    MAX_EDGES: Final = 128
    PREVIEW_LIMIT_BYTES: Final = 2048
