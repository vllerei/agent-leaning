"""S18：模型节点的真实上下文（G1/G2）。

真实 provider 之前只拿到空的 `messages`：task 没有注入，工具结果没有回传，
pack.prompts 也没有被消费。这里用捕获型 ChatProvider 直接验证 model 节点
送进 provider 的上下文，不依赖网络。
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from app.contracts.packs import CapabilityPack
from app.core.config import Settings
from app.packs.registry import PackRegistry
from app.parts.nodes.model import DEFAULT_SYSTEM_PROMPT, ModelConfig, make_model
from app.parts.providers.chat import ModelOutput


class CaptureChat:
    """只记录 complete 的入参，返回最终动作。"""

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    async def complete(
        self,
        *,
        messages: list[Any],
        tools: list[dict],
        output_schema: dict | None,
        config: Any,
        ctx: Any,
    ) -> ModelOutput:
        self.calls.append(
            {
                "messages": list(messages),
                "tools": list(tools),
                "output_schema": output_schema,
                "config": dict(config),
            }
        )
        return ModelOutput(
            structured={"action": "final", "tool": None, "args": {}, "text": "完成"},
            text="完成",
        )

    async def aclose(self) -> int:
        return 0


def runtime_for(tmp_path: Path, pack: CapabilityPack, chat: CaptureChat) -> SimpleNamespace:
    return SimpleNamespace(
        settings=Settings(data_dir=tmp_path),
        packs=PackRegistry([pack]),
        chat=chat,
    )


def pack() -> CapabilityPack:
    return CapabilityPack(
        slug="demo",
        label="Demo 包",
        prompts={"assistant": "你是终端助手，先查目录再回答。"},
        schemas={
            "answer_shape": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            }
        },
    )


@pytest.mark.asyncio
async def test_task_and_tool_results_reach_provider(tmp_path: Path) -> None:
    chat = CaptureChat()
    node = make_model(
        ModelConfig(pack="demo", prompt_ref="assistant"),
        runtime_for(tmp_path, pack(), chat),  # type: ignore[arg-type]
    )

    await node(
        {
            "messages": [{"role": "assistant", "content": "上一轮"}],
            "task": "写一个链表",
            "tool_results": [
                {"tool": "echo", "ok": True, "result": {"echoed": {"q": "x"}}}
            ],
        },
        {},
    )

    sent = chat.calls[0]["messages"]
    assert sent[0] == {"role": "system", "content": "你是终端助手，先查目录再回答。"}
    assert {"role": "assistant", "content": "上一轮"} in sent
    assert {"role": "user", "content": "写一个链表"} in sent
    assert "工具结果（observation）" in sent[-1]["content"]
    assert '"echo"' in sent[-1]["content"]


@pytest.mark.asyncio
async def test_default_prompt_and_no_duplicate_task(tmp_path: Path) -> None:
    chat = CaptureChat()
    node = make_model(ModelConfig(), runtime_for(tmp_path, pack(), chat))  # type: ignore[arg-type]

    await node(
        {
            "messages": [{"role": "user", "content": "写一个链表"}],
            "task": "写一个链表",
        },
        {},
    )

    sent = chat.calls[0]["messages"]
    assert sent[0] == {"role": "system", "content": DEFAULT_SYSTEM_PROMPT}
    assert [item["content"] for item in sent].count("写一个链表") == 1


@pytest.mark.asyncio
async def test_qualified_prompt_and_schema_refs(tmp_path: Path) -> None:
    chat = CaptureChat()
    node = make_model(
        ModelConfig(prompt_ref="demo.assistant", output_schema_ref="demo.answer_shape"),
        runtime_for(tmp_path, pack(), chat),  # type: ignore[arg-type]
    )

    await node({"task": "t"}, {})

    call = chat.calls[0]
    assert call["messages"][0]["content"] == "你是终端助手，先查目录再回答。"
    assert call["output_schema"]["required"] == ["text"]


@pytest.mark.asyncio
async def test_unresolved_prompt_ref_fails_closed(tmp_path: Path) -> None:
    node = make_model(
        ModelConfig(pack="demo", prompt_ref="missing"),
        runtime_for(tmp_path, pack(), CaptureChat()),  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError, match="prompt_ref 无法解析"):
        await node({"task": "t"}, {})


@pytest.mark.asyncio
async def test_node_prompt_overrides_pack_prompt(tmp_path: Path) -> None:
    """规划/执行/汇总节点各自带 prompt；节点级 prompt 优先于包 prompt。"""
    chat = CaptureChat()
    node = make_model(
        ModelConfig(pack="demo", prompt_ref="assistant", prompt="你是规划器，只拆解任务。"),
        runtime_for(tmp_path, pack(), chat),  # type: ignore[arg-type]
    )
    await node({"task": "写考研计划"}, {})
    assert chat.calls[0]["messages"][0] == {
        "role": "system",
        "content": "你是规划器，只拆解任务。",
    }


@pytest.mark.asyncio
async def test_previous_stage_answer_reaches_next_model(tmp_path: Path) -> None:
    """上一阶段的 answer 要作为 assistant 消息进入下一阶段，多节点 agent 才接得上。"""
    chat = CaptureChat()
    node = make_model(ModelConfig(), runtime_for(tmp_path, pack(), chat))  # type: ignore[arg-type]
    await node({"task": "写考研计划", "answer": "1. 基础 2. 强化 3. 冲刺"}, {})
    sent = chat.calls[0]["messages"]
    assert {"role": "assistant", "content": "1. 基础 2. 强化 3. 冲刺"} in sent


def test_model_context_includes_current_graph_summary() -> None:
    from types import SimpleNamespace

    from app.parts.nodes.model import ModelConfig, _model_messages

    runtime = SimpleNamespace(
        graph_summary=(
            "当前工作流：\n"
            "- agent (model) 判断下一步\n"
            "- tools (tool_executor) 读写文件"
        )
    )
    messages = _model_messages({"task": "解释这张图"}, ModelConfig(prompt="sys"), runtime)
    contents = [str(item.get("content") or "") for item in messages]
    assert any("当前工作流" in item and "tool_executor" in item for item in contents)


def test_consecutive_same_tool_failure_stops_retry() -> None:
    from app.parts.nodes.model import _consecutive_tool_failure

    failed = {
        "tool_results": [
            {"tool": "write_file", "ok": False, "error": "需要 path"},
            {"tool": "write_file", "ok": False, "error": "需要 path"},
        ]
    }
    assert _consecutive_tool_failure(failed) == ("write_file", "需要 path")
    mixed = {
        "tool_results": [
            {"tool": "list_files", "ok": True, "result": {}},
            {"tool": "write_file", "ok": False, "error": "x"},
        ]
    }
    assert _consecutive_tool_failure(mixed) is None


def test_empty_final_falls_back_to_tool_result() -> None:
    from app.parts.nodes.model import _fallback_answer

    state = {
        "tool_results": [
            {
                "tool": "calc",
                "ok": True,
                "result": {"expression": "(23 * 7 + 5) / 2", "value": 83.0},
            }
        ]
    }
    assert _fallback_answer(state) == "(23 * 7 + 5) / 2 = 83.0"
