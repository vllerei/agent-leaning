"""发布前就绪检查（M6）。

只读：读 GraphDocument + 零件目录 + 工具 manifest + 能力包，输出可定位的检查项。
`fail` = 发布阻断，`warn` = 建议修，`pass` = 已覆盖。
"""

from __future__ import annotations

from collections.abc import Mapping

from app.contracts.api import ReadinessCheck, ReadinessReport
from app.contracts.graph_document import GraphDocument
from app.contracts.packs import CapabilityPack
from app.parts.registry import Registry
from app.parts.rule_library import builtin_rules
from app.parts.tools_registry import RegisteredTool, ToolRegistry


def _tool_facts(
    name: str, tool_registry: ToolRegistry, packs: Mapping[str, CapabilityPack]
) -> tuple[bool, bool, bool]:
    """输出：(known, side_effect, idempotent)。"""
    tool: RegisteredTool | None = tool_registry.get(name)
    if tool is not None:
        return True, tool.side_effect, tool.idempotent
    for pack in packs.values():
        for item in pack.tools:
            if item.id == name or item.impl_ref == name:
                return True, item.side_effect, item.idempotency is not None
    return False, False, False


def _check(
    checks: list[ReadinessCheck],
    identifier: str,
    ok: bool,
    message: str,
    *,
    warn: bool = False,
    node: str | None = None,
) -> None:
    checks.append(
        ReadinessCheck(
            id=identifier,
            status="pass" if ok else ("warn" if warn else "fail"),
            message=message,
            node=node,
        )
    )


def build_readiness(
    doc: GraphDocument,
    registry: Registry,
    tool_registry: ToolRegistry,
    packs: Mapping[str, CapabilityPack],
) -> ReadinessReport:
    """输出：发布检查报告；不抛异常（零件缺失也折算成 fail 项）。"""
    checks: list[ReadinessCheck] = []
    channels = set(doc.state.channels)
    parts = {node.part for node in doc.nodes}
    tool_nodes = [node for node in doc.nodes if node.part in {"tool_executor", "agent"}]
    guard_nodes = [node for node in doc.nodes if node.part == "guard"]
    human_nodes = [node for node in doc.nodes if node.part == "human"]

    _check(
        checks,
        "input_contract",
        "task" in channels,
        "有 task 通道，可作为运行输入" if "task" in channels else "缺少 task 通道，运行输入无处落",
        warn=True,
    )
    _check(
        checks,
        "output_contract",
        "answer" in channels,
        "有 answer 通道" if "answer" in channels else "缺少 answer 通道，终态无法表达答复",
        warn=True,
    )
    missing_parts = [
        f"{node.id}:{node.part}@{node.version or 1}"
        for node in doc.nodes
        if not registry.has_node(node.part, node.version or 1)
    ]
    _check(
        checks,
        "parts",
        not missing_parts,
        "零件引用完整" if not missing_parts else "零件不可用：" + "、".join(missing_parts),
    )
    _check(
        checks,
        "terminal",
        "terminal" in parts,
        "有终态节点" if "terminal" in parts else "没有终态节点，运行无法收口",
    )
    _check(
        checks,
        "model",
        bool(parts & {"model", "agent", "command"}),
        "有执行/模型节点" if parts & {"model", "agent", "command"} else "图里没有执行节点",
        warn=True,
    )

    allowlisted: list[tuple[str, str]] = []
    empty_tool_nodes: list[str] = []
    for node in tool_nodes:
        names = node.config.get("tool_allowlist") if isinstance(node.config, dict) else None
        names = [str(item) for item in names] if isinstance(names, list) else []
        if node.part == "tool_executor" and not names:
            empty_tool_nodes.append(node.id)
        for name in names:
            allowlisted.append((node.id, name))

    unknown = []
    side_effect_tools: list[tuple[str, str]] = []
    non_idempotent: list[str] = []
    for node_id, name in allowlisted:
        known, side_effect, idempotent = _tool_facts(name, tool_registry, packs)
        if not known:
            unknown.append(f"{node_id}:{name}")
            continue
        if side_effect:
            side_effect_tools.append((node_id, name))
        if not idempotent:
            non_idempotent.append(name)
    _check(
        checks,
        "tool_allowlist",
        not unknown and not empty_tool_nodes,
        (
            "工具绑定完整"
            if not unknown and not empty_tool_nodes
            else "未注册工具："
            + "、".join(unknown or ["—"])
            + "；空 allowlist 节点："
            + "、".join(empty_tool_nodes or ["—"])
        ),
        warn=not empty_tool_nodes,
    )

    approval_required = "side_effect" in doc.reliability.approval_required_for
    has_human = bool(human_nodes)
    side_effect_blocker = bool(side_effect_tools) and not has_human
    _check(
        checks,
        "side_effect_approval",
        not side_effect_blocker,
        (
            "副作用工具已有人审批节点"
            if side_effect_tools and has_human
            else (
                "有副作用工具，当前没有人工审批节点；个人工作流可先运行，生产使用建议补审批："
                + "、".join(name for _, name in side_effect_tools)
                if side_effect_blocker
                else "没有声明副作用工具"
            )
        ),
        warn=bool(side_effect_tools),
    )
    if approval_required and not has_human:
        _check(
            checks,
            "approval_policy",
            False,
            "reliability.approval_required_for 要求 side_effect，但图里没有 human 节点",
        )

    rule_catalog = builtin_rules()
    for pack in packs.values():
        rule_catalog.update(pack.rules)
    missing_rules: list[str] = []
    rules_without_fixtures: list[str] = []
    guards_without_rules: list[str] = []
    for node in guard_nodes:
        names = node.config.get("rules") if isinstance(node.config, dict) else None
        names = [str(item) for item in names] if isinstance(names, list) else []
        if not names:
            guards_without_rules.append(node.id)
        for name in names:
            rule = rule_catalog.get(name)
            if rule is None:
                missing_rules.append(f"{node.id}:{name}")
            elif not rule.fixtures:
                rules_without_fixtures.append(name)
    _check(
        checks,
        "rule_fixtures",
        not missing_rules and not rules_without_fixtures,
        (
            "守卫规则都有 fixture"
            if not missing_rules and not rules_without_fixtures
            else "缺失规则："
            + "、".join(missing_rules or ["—"])
            + "；无 fixture："
            + "、".join(rules_without_fixtures or ["—"])
        ),
        warn=True,
    )
    if guards_without_rules:
        _check(
            checks,
            "guard_rules",
            False,
            "守卫节点没有绑定规则：" + "、".join(guards_without_rules),
            warn=True,
        )

    if side_effect_tools and not doc.reliability.redact:
        _check(
            checks,
            "redaction",
            False,
            "有副作用工具但 reliability.redact 为空，trace 可能泄露凭据",
            warn=True,
        )
    elif side_effect_tools:
        _check(checks, "redaction", True, "已配置 trace 脱敏字段")

    if doc.reliability.idempotency == "required" and non_idempotent:
        _check(
            checks,
            "idempotency",
            False,
            "reliability.idempotency=required，但这些工具未声明幂等："
            + "、".join(sorted(set(non_idempotent))),
            warn=True,
        )

    _check(
        checks,
        "budget",
        doc.limits.max_steps > 0 and doc.limits.max_tool_calls > 0,
        f"步数 {doc.limits.max_steps} · 工具 {doc.limits.max_tool_calls}",
        warn=True,
    )

    blockers = [item for item in checks if item.status == "fail"]
    warnings = [item for item in checks if item.status == "warn"]
    return ReadinessReport(
        ok=not blockers,
        blockers=blockers,
        warnings=warnings,
        checks=checks,
    )
