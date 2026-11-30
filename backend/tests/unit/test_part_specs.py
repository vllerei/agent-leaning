"""内置零件契约测试（Q3 §3 / W16）。

每个 NodeSpec 的 inputs/outputs/config_schema/emits 必须与 Q3 §3 的表格逐项一致，
工厂必须能实例化，但调用即抛 `NotImplementedError`（S2 是 stub，禁止静默 no-op）。
"""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from app.contracts.json_schema import XUi
from app.parts.nodes.model import ModelConfig, make_model
from app.parts.nodes.terminal import TerminalConfig, make_terminal
from app.parts.nodes.tool_executor import ToolExecutorConfig, make_tool_executor
from app.parts.registry import Registry
from app.parts.routers.next_action import RouterInputError, next_action

EXPECTED: dict[str, dict[str, Any]] = {
    "model": {
        "title": "模型决策",
        "inputs": {"messages": "messages", "task": "string"},
        "outputs": {"pending_action": "object", "answer": "string"},
        "optional_inputs": {"tool_results": "list"},
        "capabilities": {"generation"},
        "side_effects": {"llm"},
        "emits": [
            ("mock_generated", (), "replace"),
            ("token", (), "append"),
            ("node_end", ("pending_action", "answer"), "replace"),
        ],
        "retry": (2, 500),
        "policy": "raise",
    },
    "tool_executor": {
        "title": "工具执行",
        "inputs": {"pending_action": "object"},
        "outputs": {"tool_results": "list"},
        "optional_inputs": {},
        "capabilities": {"tool_call"},
        "side_effects": {"http"},
        "emits": [
            ("tool_call", (), "append"),
            ("tool_result", (), "append"),
            ("node_end", ("tool_results",), "replace"),
        ],
        "retry": (1, 0),
        "policy": "raise",
    },
    "terminal": {
        "title": "最终输出",
        "inputs": {"answer": "string"},
        "outputs": {"status": "string"},
        "optional_inputs": {"warnings": "list"},
        "capabilities": {"terminal"},
        "side_effects": set(),
        "emits": [("node_end", ("status",), "replace")],
        "retry": (1, 0),
        "policy": "raise",
    },
}

FACTORIES = {
    "model": make_model,
    "tool_executor": make_tool_executor,
    "terminal": make_terminal,
}


@pytest.mark.parametrize("part_id", sorted(EXPECTED))
def test_node_spec_matches_spec_table(registry: Registry, part_id: str) -> None:
    expected = EXPECTED[part_id]
    spec = registry.node(part_id, 1)
    assert spec.title == expected["title"]
    assert spec.version == 1
    assert dict(spec.inputs) == expected["inputs"]
    assert dict(spec.outputs) == expected["outputs"]
    assert dict(spec.optional_inputs) == expected["optional_inputs"]
    assert set(spec.capabilities) == expected["capabilities"]
    assert set(spec.side_effects) == expected["side_effects"]
    assert [(item.event, item.fields, item.mode) for item in spec.emits] == expected["emits"]
    assert (spec.retry_policy.max_attempts, spec.retry_policy.backoff_ms) == expected["retry"]
    assert spec.error_policy.policy == expected["policy"]
    assert spec.description, "Q3 §3 的 description 不得为空"


@pytest.mark.parametrize("part_id", sorted(EXPECTED))
def test_factory_instantiates_to_async_node(registry: Registry, part_id: str) -> None:
    """Q3 的 stub 断言由 Q6 取代：工厂现在返回可执行的 async 节点函数。"""
    import inspect

    spec = registry.node(part_id, 1)
    config = spec.config_model.model_validate({})
    node_fn = FACTORIES[part_id](config, runtime=None)  # type: ignore[arg-type]
    assert inspect.iscoroutinefunction(node_fn)


@pytest.mark.parametrize("part_id", sorted(EXPECTED))
def test_config_defaults_and_x_ui(registry: Registry, part_id: str) -> None:
    spec = registry.node(part_id, 1)
    schema = spec.config_model.model_json_schema()
    for _name, prop in schema["properties"].items():
        ui = prop["x-ui"]
        assert ui["mode"] in {"simple", "advanced"}
        assert isinstance(ui["order"], int)
    assert spec.config_model.model_validate({}) is not None


def test_model_config_simple_fields_only_pack_and_prompt() -> None:
    schema = ModelConfig.model_json_schema()
    simple = {
        name
        for name, prop in schema["properties"].items()
        if XUi.model_validate(prop["x-ui"]).mode == "simple"
    }
    assert simple == {"pack", "prompt_ref"}
    defaults = ModelConfig()
    assert (defaults.pack, defaults.prompt_ref, defaults.temperature, defaults.max_tokens) == (
        None,
        None,
        0.7,
        1024,
    )
    with pytest.raises(ValidationError):
        ModelConfig(temperature=3)
    with pytest.raises(ValidationError):
        ModelConfig(max_tokens=0)


def test_tool_executor_config_defaults_and_bounds() -> None:
    config = ToolExecutorConfig()
    assert config.timeout_s == 20
    assert config.tool_allowlist == []
    schema = ToolExecutorConfig.model_json_schema()
    assert schema["properties"]["timeout_s"]["maximum"] == 300
    assert XUi.model_validate(schema["properties"]["tool_allowlist"]["x-ui"]).widget == "json"
    with pytest.raises(ValidationError):
        ToolExecutorConfig(timeout_s=0)


def test_terminal_config_single_switch() -> None:
    schema = TerminalConfig.model_json_schema()
    assert set(schema["properties"]) == {"include_warnings"}
    assert XUi.model_validate(schema["properties"]["include_warnings"]["x-ui"]).widget == "switch"
    assert TerminalConfig().include_warnings is False


def test_next_action_spec(registry: Registry) -> None:
    spec = registry.router("next_action", 1)
    assert spec.title == "下一步动作"
    assert spec.description.startswith("按 pending_action.action")
    assert spec.labels == frozenset({"tool", "final"})
    assert spec.config_model is None
    assert next(r.fn for r in registry.list_routers() if r.id == "next_action") is next_action


@pytest.mark.parametrize("action", ["tool", "final"])
def test_next_action_routes_labels(action: str) -> None:
    assert next_action({"pending_action": {"action": action}}, None) == action


@pytest.mark.parametrize(
    "state",
    [
        {},
        {"pending_action": None},
        {"pending_action": "tool"},
        {"pending_action": {"action": "retry"}},
        {"pending_action": {"action": None}},
        "not-a-mapping",
    ],
)
def test_next_action_fails_loudly(state: Any) -> None:
    """Q3 §3.4：非法输入抛 RouterInputError，不静默兜底成 final。"""
    with pytest.raises(RouterInputError):
        next_action(state, None)


def test_next_action_ignores_config_and_limits() -> None:
    """router 是纯函数：即使 limits 已耗尽也只按 action 判定（上限由别处承担）。"""
    state = {"pending_action": {"action": "tool"}, "budget": {"tool_calls": 999}}
    assert next_action(state, None) == "tool"


def test_builtin_catalog_counts(registry: Registry) -> None:
    assert registry.counts() == {"nodes": 18, "routers": 4, "reducers": 8}
