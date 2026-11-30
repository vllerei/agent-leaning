"""零件收集清单一致性测试（Q4 §5.4 / X13）。

`nodes/__init__.py` 与 `routers/__init__.py` 按 Q3 §3.5 手工列出子模块；
漏加一个就失败——用测试拿到「自动发现」的安全性，又不引入文件系统顺序的隐式性。
"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any

import pytest

_PACKAGES = ("app.parts.nodes", "app.parts.routers")


def _module_files(package_module: Any) -> set[str]:
    directory = Path(package_module.__file__).parent
    return {
        path.stem for path in directory.glob("*.py") if path.stem not in {"__init__"}
    }


def _spec_module_names(package_module: Any) -> set[str]:
    collected = getattr(package_module, "MODULES", None)
    if collected is None:
        raise AssertionError(f"{package_module.__name__} 必须导出 MODULES 子模块清单")
    return set(collected)


@pytest.mark.parametrize("package_name", _PACKAGES)
def test_collected_modules_match_files(package_name: str) -> None:
    package = importlib.import_module(package_name)
    files = _module_files(package)
    assert files == _spec_module_names(package), (
        f"{package_name} 的子模块清单与目录不一致：文件={sorted(files)}"
        f" 清单={sorted(_spec_module_names(package))}"
    )


@pytest.mark.parametrize("package_name", _PACKAGES)
def test_specs_are_imported_for_every_module(package_name: str) -> None:
    """每个子模块都被真正 import 过，否则它的 SPECS 永远收集不到。"""
    package = importlib.import_module(package_name)
    for name in _spec_module_names(package):
        module = importlib.import_module(f"{package_name}.{name}")
        assert module.SPECS, f"{package_name}.{name} 必须填充 SPECS"


def test_registry_sees_all_collected_parts() -> None:
    from app.parts.registry import Registry

    registry = Registry()
    registry.load_builtins()
    nodes = {spec.id for spec in registry.list_nodes()}
    routers = {spec.id for spec in registry.list_routers()}
    assert nodes == {
        "agent",
        "agent_team",
        "browser",
        "command",
        "file",
        "git",
        "goal_loop",
        "guard",
        "human",
        "mcp_tool",
        "memory_read",
        "memory_search",
        "memory_write",
        "model",
        "skill",
        "subagent",
        "terminal",
        "tool_executor",
    }
    assert routers == {"approval_decision", "command_result", "next_action", "rule_result"}
