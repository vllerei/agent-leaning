"""S18：新增安全计算器工具（不 eval、只走 AST 白名单）。"""

from __future__ import annotations

import pytest

from app.parts.tools_registry import build_builtin_tools, calc


@pytest.mark.asyncio
async def test_calc_arithmetic_and_registry() -> None:
    assert await calc({"expression": "(2 + 3) * 4 - 5 // 2"}) == {
        "expression": "(2 + 3) * 4 - 5 // 2",
        "value": 18,
    }
    assert "calc" in build_builtin_tools().names()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').system('echo hacked')",
        "abs(-1)",
        "2 ** 8",
        "x + 1",
        "",
    ],
)
async def test_calc_rejects_non_arithmetic(expression: str) -> None:
    with pytest.raises(ValueError):
        await calc({"expression": expression})
