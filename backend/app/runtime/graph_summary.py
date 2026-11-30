"""给模型看的当前工作流摘要。

模型节点/Agent 节点只拿 task 时看不到图，用户问“解释这张图”会被当成
“没有提供内容”。这里把节点、边、工具、守卫规则压成一段短上下文注入。
"""

from __future__ import annotations

from typing import Any

from app.contracts.graph_document import GraphDocument


def _clip(value: Any, size: int = 260) -> str:
    text = " ".join(str(value or "").split())
    return text if len(text) <= size else text[: size - 1] + "…"


def summarize_document(doc: GraphDocument) -> str:
    """输出：适合放进 system 消息的工作流摘要（控制在约 2.5KB）。"""
    lines = [
        "当前工作流（用户正在看的这张图）：",
        f"- graph_id: {doc.graph_id} · label: {doc.label} · revision: {doc.revision}",
        f"- packs: {', '.join(doc.packs) or '无'}",
        "节点：",
    ]
    for node in doc.nodes:
        config = node.config or {}
        bits: list[str] = [f"{node.id} ({node.part})"]
        if node.part in {"model", "agent"}:
            prompt = config.get("prompt") or config.get("react_prompt") or config.get("plan_prompt")
            if prompt:
                bits.append(f"提示词={_clip(prompt)}")
            if config.get("tool_allowlist"):
                bits.append(f"工具={', '.join(map(str, config['tool_allowlist']))}")
            if config.get("mode"):
                bits.append(f"模式={config['mode']}")
        elif node.part == "tool_executor":
            bits.append(
                f"工具={', '.join(map(str, config.get('tool_allowlist') or [])) or '未绑定'}"
            )
        elif node.part == "guard":
            bits.append(f"规则={', '.join(map(str, config.get('rules') or [])) or '未绑定'}")
        elif node.part in {"subagent", "goal_loop"}:
            bits.append(f"子图={config.get('graph_id') or '未绑定'}")
        elif node.part == "agent_team":
            bits.append(f"成员={', '.join(map(str, config.get('graph_ids') or [])) or '未绑定'}")
        lines.append("- " + " · ".join(bits))
    lines.append("边：")
    for edge in doc.edges:
        if edge.target:
            loop = f"（循环，上限 {edge.loop.max_iterations}）" if edge.loop else ""
            lines.append(f"- {edge.source} → {edge.target}{loop}")
        elif edge.router:
            routes = ", ".join(f"{key}→{value}" for key, value in (edge.routes or {}).items())
            lines.append(f"- {edge.source} --{edge.router}--> {routes}")
    channels = ", ".join(doc.state.channels.keys())
    if channels:
        lines.append(f"状态通道：{channels}")
    return "\n".join(lines)[:6000]
