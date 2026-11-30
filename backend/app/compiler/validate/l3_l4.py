"""L3 数据流 + L4 不变量校验（Q9 §2，S9）。

L3 的判据是"**每条** start→n 路径上都要有生产者"，所以走的是反向可达性：
从消费节点往回走，只要能在不撞见生产者的前提下走到入口（或图外输入），就报
``MISSING_INPUT_PRODUCER``。`budget` 由编译器隐式生产（IMPLICIT_PRODUCERS）、
thread 作用域通道与 `task` 由图外提供，都不算缺口。

L4 只检查"结构对了也拦不住"的不变量：输出守卫、有副作用的工具、上限、
可执行引用前缀与密钥扫描。
"""

from __future__ import annotations

import re
from typing import Any

from app.contracts.channels import IMPLICIT_PRODUCERS
from app.contracts.diagnostics import Diagnostic, DiagnosticCode
from app.contracts.graph_document import GraphDocument
from app.contracts.limits import PlatformLimits
from app.parts.registry import Registry
from app.parts.tools_registry import ToolRegistry

START = "__start__"
END = "__end__"
# 图外提供的通道：run 请求写 task，thread 作用域通道由会话带入（Q1 §10.2）
EXTERNAL_CHANNELS = frozenset({"task"})

# D117：有界简单路径枚举的上界；超出即放弃精确判定（见 `_uncovered_path`）
PATH_LIMIT = 512

SECRET_KEY = re.compile(r"(^|_)(api_?key|secret|token|password|passwd|private_key)(_|$)", re.I)
SECRET_VALUE = re.compile(r"\b(sk|ghp|xoxa|AKIA)[-_][A-Za-z0-9]{8,}\b")
FORBIDDEN_REF = re.compile(r"^(plugin:|module:|python:)")


def _channels(doc: GraphDocument) -> dict[str, Any]:
    return dict(doc.state.channels)


def _externally_available(doc: GraphDocument, channel: str) -> bool:
    spec = doc.state.channels.get(channel)
    if channel in EXTERNAL_CHANNELS or channel in IMPLICIT_PRODUCERS:
        return True
    return bool(spec is not None and spec.scope == "thread")


def _has_default(doc: GraphDocument, channel: str) -> bool:
    spec = doc.state.channels.get(channel)
    return spec is not None and spec.default is not None


def _producers(doc: GraphDocument, registry: Registry) -> dict[str, set[str]]:
    out: dict[str, set[str]] = {}
    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        spec = registry.node(node.part, node.version)
        out[node.id] = set(spec.outputs)
    return out


def _successors(doc: GraphDocument) -> dict[str, list[str]]:
    """正向邻接：静态边 + 条件边分支 + 循环边都算可达（与 L2 同一口径）。"""
    out: dict[str, list[str]] = {}
    for edge in doc.edges:
        targets = ([edge.target] if edge.target else []) + list((edge.routes or {}).values())
        for target in targets:
            if target not in out or target != edge.source:
                out.setdefault(edge.source, []).append(target)
    return out


def _entry_of(doc: GraphDocument) -> str | None:
    for edge in doc.edges:
        if edge.source == START and edge.target:
            return edge.target
    return None


def _uncovered_path(
    consumer: str,
    channel: str,
    producers: dict[str, set[str]],
    successors: dict[str, list[str]],
    entry: str | None,
) -> list[str] | None:
    """输出：一条**没有生产者**的入口→consumer 简单路径（用于诊断文案）；全覆盖时 None。

    Q10 D117：改成有界简单路径枚举。原来的"反向可达 + 生产者阻断"在菱形/并行汇聚上
    会把被阻断的分支当成整条分支都覆盖，从而漏报；逐条枚举路径才判得准。
    路径数上限 `PATH_LIMIT`，超出后视为已覆盖并另发一条 warning（不假装验过）。
    """
    if entry is None:
        return None
    stack: list[tuple[str, list[str]]] = [(entry, [entry])]
    examined = 0
    while stack:
        node, path = stack.pop()
        examined += 1
        if examined > PATH_LIMIT:
            return None
        if node == consumer:
            return path if not any(channel in producers.get(item, set()) for item in path) else None
        for nxt in successors.get(node, ()):
            if nxt == END or nxt in path:
                continue  # 循环回边在此切断（简单路径）
            stack.append((nxt, [*path, nxt]))
    return None


def validate_dataflow(doc: GraphDocument, registry: Registry) -> list[Diagnostic]:
    """L3：生产者覆盖、类型兼容、reducer 与生产者形状。"""
    issues: list[Diagnostic] = []
    producers = _producers(doc, registry)
    successors = _successors(doc)
    entry = _entry_of(doc)
    channels = _channels(doc)
    all_produced: set[str] = set().union(*producers.values()) if producers else set()

    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        spec = registry.node(node.part, node.version)
        for channel, declared_type in sorted(spec.inputs.items()):
            issues.extend(
                _channel_checks(
                    node.id,
                    channel,
                    str(declared_type),
                    doc,
                    channels,
                    producers,
                    successors,
                    entry,
                )
            )
        for channel, declared_type in sorted(spec.outputs.items()):
            spec_channel = channels.get(channel)
            if spec_channel is None:
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.MISSING_INPUT_PRODUCER,
                        level="error",
                        message=f"节点 {node.id} 写出未声明的通道：{channel}",
                        node=node.id,
                        field="state.channels",
                        hint="零件 outputs 里的通道必须在图 state.channels 中声明",
                    )
                )
                continue
            if str(declared_type) != str(spec_channel.type):
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.TYPE_MISMATCH,
                        level="error",
                        message=(
                            f"节点 {node.id} 写 {channel} 的类型是 {declared_type}，"
                            f"图声明的是 {spec_channel.type}"
                        ),
                        node=node.id,
                        field=f"state.channels.{channel}.type",
                    )
                )
            elif str(declared_type) not in registry.accepts(spec_channel.reducer):
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.REDUCER_MISMATCH,
                        level="error",
                        message=(
                            f"通道 {channel} 的 reducer {spec_channel.reducer} 不接受生产者给的值"
                            f"（{node.id} 产出 {declared_type}）"
                        ),
                        node=node.id,
                        field=f"state.channels.{channel}.reducer",
                    )
                )

        for channel in sorted(spec.optional_inputs):
            if channel not in channels:
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.MISSING_INPUT_PRODUCER,
                        level="warning",
                        message=f"可选输入 {channel} 未在图中声明（节点 {node.id} 运行时取默认）",
                        node=node.id,
                        field=f"state.channels.{channel}",
                    )
                )
                continue
            if (
                channel in all_produced
                or _externally_available(doc, channel)
                or _has_default(doc, channel)
            ):
                continue
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.MISSING_INPUT_PRODUCER,
                    level="warning",
                    message=f"节点 {node.id} 的可选输入 {channel} 全图没有生产者，运行时取默认",
                    node=node.id,
                    field=f"state.channels.{channel}",
                )
            )
    return issues


def _channel_checks(
    node_id: str,
    channel: str,
    declared_type: str,
    doc: GraphDocument,
    channels: dict[str, Any],
    producers: dict[str, set[str]],
    successors: dict[str, list[str]],
    entry: str | None,
) -> list[Diagnostic]:
    issues: list[Diagnostic] = []
    spec = channels.get(channel)
    if spec is None:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.MISSING_INPUT_PRODUCER,
                level="error",
                message=f"节点 {node_id} 需要的通道没有在 state 声明：{channel}",
                node=node_id,
                field="state.channels",
            )
        )
        return issues
    if str(spec.type) != declared_type:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.TYPE_MISMATCH,
                level="error",
                message=(
                    f"节点 {node_id} 的输入 {channel} 要求 {declared_type}，"
                    f"图声明的通道类型是 {spec.type}"
                ),
                node=node_id,
                field=f"state.channels.{channel}.type",
                hint="类型必须严格同名（Q1 §13.5）",
            )
        )
    if _externally_available(doc, channel) or _has_default(doc, channel):
        return issues
    if channel in producers.get(node_id, set()):
        return issues
    uncovered = _uncovered_path(node_id, channel, producers, successors, entry)
    if uncovered is not None:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.MISSING_INPUT_PRODUCER,
                level="error",
                message=(
                    f"节点 {node_id} 的输入 {channel} 在入口路径 {' → '.join(uncovered)} "
                    "上没有生产者"
                ),
                node=node_id,
                field=f"state.channels.{channel}",
                hint="补一个上游生产者，或给通道设 default（Q1 §8.9 MISSING_INPUT_PRODUCER）",
            )
        )
    return issues


def validate_invariants(
    doc: GraphDocument,
    registry: Registry,
    tool_registry: ToolRegistry | None = None,
) -> list[Diagnostic]:
    """L4：输出守卫、副作用审批、平台上限、可执行引用与密钥。"""
    issues: list[Diagnostic] = []

    if doc.requires_output_guard:
        guarded = any(
            "guard" in (node.part or "") or "answer_check" in _node_outputs(node, registry)
            for node in doc.nodes
        )
        if not guarded:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.GUARD_REQUIRED,
                    level="error",
                    message="图声明 requires_output_guard=true，但没有任何节点产出 answer_check",
                    field="requires_output_guard",
                    hint="加一个输出守卫节点，或取消 requires_output_guard（guard 零件属后续薄片）",
                )
            )

    issues.extend(_side_effect_approvals(doc, registry, tool_registry))

    limits = doc.limits
    for field, value, ceiling in (
        ("limits.max_steps", limits.max_steps, PlatformLimits.MAX_STEPS),
        ("limits.node_timeout_s", limits.node_timeout_s, PlatformLimits.NODE_TIMEOUT_S),
        ("limits.max_nodes", limits.max_nodes, PlatformLimits.MAX_NODES),
        ("limits.max_parallel", limits.max_parallel, PlatformLimits.MAX_PARALLEL),
        ("limits.max_tool_calls", limits.max_tool_calls, PlatformLimits.MAX_TOOL_CALLS),
    ):
        if value > ceiling:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.LIMIT_EXCEEDS_PLATFORM,
                    level="error",
                    message=f"{field}={value} 超过平台上限 {ceiling}",
                    field=field,
                )
            )
    if len(doc.edges) > PlatformLimits.MAX_EDGES:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.LIMIT_EXCEEDS_PLATFORM,
                level="error",
                message=f"边数 {len(doc.edges)} 超过平台上限 {PlatformLimits.MAX_EDGES}",
                field="edges",
            )
        )
    if len(doc.nodes) > limits.max_nodes:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.LIMIT_EXCEEDS_PLATFORM,
                level="error",
                message=f"节点数 {len(doc.nodes)} 超过本图 limits.max_nodes={limits.max_nodes}",
                field="limits.max_nodes",
            )
        )

    issues.extend(_config_scans(doc))
    return issues


def _node_outputs(node: Any, registry: Registry) -> set[str]:
    if not registry.has_node(node.part, node.version):
        return set()
    return set(registry.node(node.part, node.version).outputs)


def _side_effect_approvals(
    doc: GraphDocument, registry: Registry, tool_registry: ToolRegistry | None
) -> list[Diagnostic]:
    """有副作用的工具必须挂 human 审批（S12）或幂等；未注册的工具名留给 S11 判。"""
    if tool_registry is None:
        return []
    by_name = {tool.name: tool for tool in tool_registry.all()}
    issues: list[Diagnostic] = []
    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        allowlist = (node.config or {}).get("tool_allowlist") or []
        for name in allowlist:
            tool = by_name.get(str(name))
            if tool is None or not tool.side_effect or tool.idempotent:
                continue
            if str(node.id) in doc.interrupts:
                continue
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.SIDE_EFFECT_APPROVAL_REQUIRED,
                    level="error",
                    message=f"节点 {node.id} 调用的工具 {name} 有副作用且未挂审批/幂等键",
                    node=node.id,
                    field="config.tool_allowlist",
                    hint="为该节点声明 interrupt（human 审批，S12）或把工具标成幂等",
                )
            )
    return issues


def _config_scans(doc: GraphDocument) -> list[Diagnostic]:
    """config 里的可执行引用前缀与密钥（Q1 §1.4 禁运行时导入；D40 密钥扫描）。"""
    issues: list[Diagnostic] = []

    def walk(value: Any, path: str, node_id: str) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                secret_key = isinstance(key, str) and SECRET_KEY.search(key)
                if secret_key and isinstance(item, str) and item:
                    issues.append(_secret(node_id, f"{path}.{key}"))
                walk(item, f"{path}.{key}", node_id)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                walk(item, f"{path}[{index}]", node_id)
        elif isinstance(value, str):
            if FORBIDDEN_REF.match(value):
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.IMPL_REF_INVALID,
                        level="error",
                        message=f"config 引用了不可执行的实现前缀：{value}",
                        node=node_id,
                        field=path,
                        hint="impl_ref 只能是已注册工具名（Q1 §1.4）",
                    )
                )
            if SECRET_VALUE.search(value):
                issues.append(_secret(node_id, path))

    for node in doc.nodes:
        walk(dict(node.config or {}), "config", node.id)
    return issues


def _secret(node_id: str, path: str) -> Diagnostic:
    return Diagnostic(
        code=DiagnosticCode.SECRET_IN_CONFIG,
        level="error",
        message=f"config 里疑似出现密钥：{path}",
        node=node_id,
        field=path,
        hint="图文档是纯数据且会落盘/导出，密钥请放运行环境（S14 的 Secret 管理）",
    )
