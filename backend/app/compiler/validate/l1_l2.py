"""L1 引用 + L2 结构校验（Q9 §2，S8）。

口径纪律：
- 与 `l2_edges`（S7 单一形状口径）并列，**validate 报诊断**、装配期继续用 `edge_shape_issues` 拒绝；
- 坐标统一 Q9 D107：`edge` 一律写文档里的 `EdgeSpec.id`，分支信息进 `field="routes"` 与 message，
  不使用 `${id}:${label}` 这种 ReactFlow 渲染期 key。
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from app.contracts.diagnostics import Diagnostic, DiagnosticCode
from app.contracts.graph_document import GraphDocument
from app.contracts.schemas import is_unresolved, resolve_schema
from app.parts.registry import Registry

START = "__start__"
END = "__end__"
# 运行请求与 thread 作用域在图外提供的通道：L3 不能要求图内有生产者
EXTERNAL_CHANNELS = frozenset({"task"})


def _node_ids(doc: GraphDocument) -> set[str]:
    return {node.id for node in doc.nodes}


def _successors(doc: GraphDocument) -> dict[str, list[str]]:
    """输出：`source -> 目标列表`（静态边 + routes 分支 + 循环边都算可达）。"""
    out: dict[str, list[str]] = {}
    for edge in doc.edges:
        targets: list[str] = []
        if edge.target:
            targets.append(edge.target)
        targets.extend((edge.routes or {}).values())
        for target in targets:
            out.setdefault(edge.source, []).append(target)
    return out


def validate_refs(
    doc: GraphDocument, registry: Registry, packs: Mapping[str, Any] | None = None
) -> list[Diagnostic]:
    """L1：零件/路由/版本、边端点、包与 config 引用、emits 公开性。

    `packs` 是**已装包**目录（D130）：`{slug: CapabilityPack}`。不给就等于没装，
    引用解析不到一律 `REF_NOT_FOUND`——不能静默放行。
    """
    issues: list[Diagnostic] = []
    ids = _node_ids(doc)

    for node in doc.nodes:
        if registry.has_node(node.part, node.version):
            continue
        known = registry.versions("node", node.part)
        code = (
            DiagnosticCode.PART_VERSION_UNSUPPORTED
            if known
            else DiagnosticCode.PART_NOT_FOUND
        )
        issues.append(
            Diagnostic(
                code=code,
                level="error",
                message=(
                    f"零件 {node.part}@{node.version} 未注册"
                    + (f"（可用版本 {known}）" if known else "")
                ),
                node=node.id,
                field="part",
            )
        )

    for edge in doc.edges:
        for field, value in (("source", edge.source), ("target", edge.target)):
            if value is None:
                continue
            if value not in (START, END) and value not in ids:
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.EDGE_DANGLING,
                        level="error",
                        message=f"边 {edge.id} 的 {field} 指向未知节点：{value}",
                        edge=edge.id,
                        field=field,
                        hint="端点必须是图内节点、__start__ 或 __end__",
                    )
                )
        for label, target in (edge.routes or {}).items():
            if target not in (END,) and target not in ids:
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.EDGE_DANGLING,
                        level="error",
                        message=f"边 {edge.id} 的分支 {label} 指向未知节点：{target}",
                        edge=edge.id,
                        field="routes",
                        hint=f"缺失或错误的分支：{label}",
                    )
                )

    issues.extend(_interrupt_refs(doc, registry, packs))
    issues.extend(_pack_refs(doc, packs))
    issues.extend(_config_refs(doc, registry, packs))
    issues.extend(_emits_public(doc, registry))
    return issues


def _human_nodes(doc: GraphDocument, registry: Registry) -> set[str]:
    """输出：声明了 `human` 能力的节点 id（Q11 §2.1：审批闸的形状来源）。"""
    ids: set[str] = set()
    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        if "human" in set(registry.node(node.part, node.version).capabilities):
            ids.add(node.id)
    return ids


def _schema_reference_exists(name: str, packs: Mapping[str, Any]) -> bool:
    """输出：schema 名能不能解析到**实体**——内置注册表，或 `<pack>.<schema>` 且该包已装、含该名。

    D158：`x-unresolved` 的占位本体不算实体。旧引用形式读得进来、导得出去，但拿它过 L1
    等于"引用了一个其实不存在的定义"，照样 REF_NOT_FOUND——兼容的是数据，不是校验。
    """
    if resolve_schema(name) is not None:
        return True
    pack, separator, schema = name.partition(".")
    if not separator:
        return False
    installed = packs.get(pack)
    if installed is None or schema not in (installed.schemas or {}):
        return False
    return not is_unresolved(installed.schemas[schema])


def _interrupt_refs(
    doc: GraphDocument, registry: Registry, packs: Mapping[str, Any] | None = None
) -> list[Diagnostic]:
    """Q11 D118 + Q12 D130：key 必须是图内 human 节点，两个 schema 名要解析到实体。

    引用形式 `<pack>.<schema>` 现在按**已装包**判存在（D130）；包体 schema 的**本体**取回
    仍属 S14（D131），所以运行期能引用它、但表单/校验拿到定义才放行。
    """
    issues: list[Diagnostic] = []
    installed = packs or {}
    ids = _node_ids(doc)
    humans = _human_nodes(doc, registry)
    for node_id, spec in sorted(doc.interrupts.items()):
        if node_id not in ids:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.REF_NOT_FOUND,
                    level="error",
                    message=f"interrupts 的 key 不是图内节点：{node_id}",
                    node=node_id,
                    field="interrupts",
                    hint="Q1 D31：中断按 node_id 声明",
                )
            )
        elif node_id not in humans:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.REF_NOT_FOUND,
                    level="error",
                    message=f"interrupts[{node_id}] 指向的节点没有 human 能力",
                    node=node_id,
                    field="interrupts",
                    hint="Q1 D31：只有 human 零件能声明中断",
                )
            )
        for attr in ("payload_schema", "resume_schema"):
            name = str(getattr(spec, attr, "") or "").strip()
            if not name:
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.REF_NOT_FOUND,
                        level="error",
                        message=f"interrupts[{node_id}].{attr} 为空",
                        node=node_id,
                        field=f"interrupts.{node_id}.{attr}",
                        hint="审批载荷与回执都要按 schema 校验，名字必须写出来",
                    )
                )
            elif not _schema_reference_exists(name, installed):
                pack, _, _ = name.partition(".")
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.REF_NOT_FOUND,
                        level="error",
                        message=f"interrupts[{node_id}].{attr} 解析不到 schema 实体：{name}",
                        node=node_id,
                        field=f"interrupts.{node_id}.{attr}",
                        hint=(
                            f"包体 schema（{pack}）的装载属 S14"
                            if pack
                            else "内置名见 contracts/schemas.py"
                        ),
                    )
                )
    for node_id in sorted(humans - set(doc.interrupts)):
        issues.append(
            Diagnostic(
                code=DiagnosticCode.REF_NOT_FOUND,
                level="error",
                message=f"human 节点 {node_id} 没有 interrupts 声明",
                node=node_id,
                field="interrupts",
                hint="S12：payload_schema / resume_schema 写在 document.interrupts[node_id]",
            )
        )
    return issues


def _interrupt_progress(doc: GraphDocument, registry: Registry) -> list[Diagnostic]:
    """L2（Q11 §2.1）：resume 之后必须能走到终点，且路上不再撞审批。

    可达性本身由上面 `UNREACHABLE_NODE` 覆盖（审批节点也是节点），这里补的是形状：
    从审批节点的后继出发、不经过另一个 human 节点能否到 `__end__`。不能说明审批只是
    环上的一环——人连点同意也出不去，运行永远停在 awaiting_input。
    """
    issues: list[Diagnostic] = []
    successors = _successors(doc)
    humans = _human_nodes(doc, registry)
    for node_id in sorted(humans):
        seen: set[str] = set()
        stack = list(successors.get(node_id, []))
        escaped = False
        while stack:
            current = stack.pop()
            if current == END:
                escaped = True
                break
            if current in seen or current in humans:
                # 另一个审批节点不再展开：路过它等于"无条件再 interrupt"
                continue
            seen.add(current)
            stack.extend(successors.get(current, []))
        if not escaped:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.NO_TERMINAL,
                    level="error",
                    message=f"审批节点 {node_id} resume 之后走不到终点（除非再撞一个审批）",
                    node=node_id,
                    field="interrupts",
                    hint="给批准/拒绝分支各留一条不经过审批的收口路径",
                )
            )
    return issues


def _pack_refs(
    doc: GraphDocument, packs: Mapping[str, Any] | None = None
) -> list[Diagnostic]:
    """packs 是名字引用；D130 之后校验层手里有已装包，能解析就不报错。

    以前这里对任何引用一律 error（因为没有包可读），于是"挂了包的图"永远跑不起来（D128 半闭环）。
    """
    issues: list[Diagnostic] = []
    installed = packs or {}
    for name in doc.packs:
        escape = ".." in name or name.startswith("/") or ":" in name
        if escape:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.PACK_REF_ESCAPE,
                    level="error",
                    message=f"能力包路径越界：{name}",
                    field="packs",
                    hint="slug 只允许字母数字与 -_",
                )
            )
        elif name not in installed:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.REF_NOT_FOUND,
                    level="error",
                    message=f"能力包引用无法解析：{name}",
                    field="packs",
                    hint="先 PUT /api/packs/{slug} 装上它；D74：packs=[] 是合法的，不要写占位名",
                )
            )
    return issues


_REF_FIELDS = ("pack", "prompt_ref", "output_schema_ref", "model_profile", "context_ref")

# D180：这三个引用键在**包里的容器**。运行期一直认它们（`parts/nodes/model.py` 就按
# `config.output_schema_ref in pack.schemas` 取本体），而校验层在此之前一律判 REF_NOT_FOUND——
# 表现是"写了就必然 400"，功能形同虚设。容器名以 `contracts.packs.CapabilityPack` 为准。
_PACK_CONTAINERS = {
    "prompt_ref": "prompts",
    "output_schema_ref": "schemas",
    "context_ref": "context_policies",
}


def _config_refs(
    doc: GraphDocument, registry: Registry, packs: Mapping[str, Any] | None = None
) -> list[Diagnostic]:
    """节点 config 里的引用字段：显式写了就必须能解析（D74：不写 ≠ 错）。

    D170 让 `model_profile` 可解析；D180 把剩下三个真正有运行期消费者的键也接上解析：
    裸名在**已挂包**的对应容器里找，`<slug>.<name>` 形式只在该 slug 的包里找；
    多个包都供着一个同名裸名时报**歧义**而不是随便挑一个——挑谁都是猜。

    范围就是这四个键。别的字段（`impl_ref`、`pack` 自身等）各有各的既有口径，不在这条路上动。
    """
    issues: list[Diagnostic] = []
    installed = packs or {}
    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        spec = registry.node(node.part, node.version)
        declared = set(spec.config_model.model_fields)
        config: dict[str, Any] = dict(node.config or {})
        for field in _REF_FIELDS:
            if field not in declared or not config.get(field):
                continue
            value = str(config[field])
            if field == "pack" and value in doc.packs:
                continue  # 包内键由 S11 校验
            if field == "model_profile" and _profile_exists(value, config.get("pack"), installed):
                continue
            if field in _PACK_CONTAINERS:
                resolved, ambiguity = _pack_container_ref_resolves(
                    value, field, config.get("pack"), doc, installed
                )
                if resolved:
                    continue
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.REF_NOT_FOUND,
                        level="error",
                        message=(
                            f"节点 {node.id} 的 config.{field}：{ambiguity}"
                            if ambiguity
                            else (
                                f"指向不存在的对象：{value}（已挂包里 "
                                f"{_PACK_CONTAINERS[field]} 里没有它；"
                                "也可以写成 <slug>.<name> 指定来源包）"
                            )
                        ),
                        node=node.id,
                        field=f"config.{field}",
                        hint="先 PUT /api/packs/<slug> 把容器写进包，或去掉这一项引用",
                    )
                )
                continue
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.REF_NOT_FOUND,
                    level="error",
                    message=f"节点 {node.id} 的 config.{field} 指向不存在的对象：{value}",
                    node=node.id,
                    field=f"config.{field}",
                    hint=(
                        "档位要在挂上去的包的 model_profiles 里写明（D170/D172）"
                        if field == "model_profile"
                        else "能力包与 prompt/schema/profile 引用到 S11/S14 才可解析"
                    ),
                )
            )
    return issues


def _pack_container_ref_resolves(
    value: str,
    field: str,
    pack_slug: Any,
    doc: GraphDocument,
    installed: Mapping[str, Any],
) -> tuple[bool, str | None]:
    """输出：`(能解析吗, 歧义说明)`。容器 = `_PACK_CONTAINERS[field]`。

    候选包按运行期的取包方式定：节点显式写了 `pack` 就只认那一个包（零件代码就是这么读的，
    校验层放宽到"随便哪个包里都有"会放行一个运行期拿不到的引用）；没写就看**图上挂的所有包**。
    """
    container = _PACK_CONTAINERS[field]
    slug, separator, name = value.partition(".")
    if separator:  # `<slug>.<name>` 形式：来源唯一，不存在歧义
        pack = installed.get(slug)
        if pack is None:
            return False, f"`{value}` 指向的包 {slug!r} 没装上（或不在这张图的 packs 里）"
        if name not in (getattr(pack, container, None) or {}):
            return False, None
        if _is_unresolved_entry(pack, container, name):
            # 占位本体不是"一份能用的定义"（D158）：照它生成等于瞎编，继续拦
            return False, (
                f"`{value}` 来自旧引用形式，包里没有本体（x-unresolved），"
                "请在新包里写 JSON Schema 本体"
            )
        return True, None

    if pack_slug:
        candidates = [str(pack_slug)] if str(pack_slug) in installed else []
    else:
        candidates = [item for item in doc.packs if item in installed]

    def supplies(slug: str) -> bool:
        """这个包供着这个名字，而且供的不是占位本体（D158：旧引用形式不算"有定义"）。"""
        pack = installed[slug]
        entries = getattr(pack, container, None) or {}
        return value in entries and not _is_unresolved_entry(pack, container, value)

    hits = sorted(slug for slug in candidates if supplies(slug))
    if len(hits) == 1:
        return True, None
    if len(hits) > 1:
        # 多包同名：D180 要求点名歧义，不猜一个。让用户写成 <slug>.<name> 把话说死
        return False, (
            f"`{value}` 在多个已挂包里都有（{', '.join(hits)}）——"
            f"请写成 <slug>.{value} 指定来源包"
        )
    return False, None


def _is_unresolved_entry(pack: Any, container: str, name: str) -> bool:
    """输出：包里这一项是不是**占位本体**（只对 schemas 容器有意义）。"""
    if container != "schemas":
        return False
    entry = (getattr(pack, container, None) or {}).get(name)
    return is_unresolved(entry)


def _profile_exists(name: str, pack_slug: Any, installed: Mapping[str, Any]) -> bool:
    """输出：这一档在**该用的那个包**里存在吗？显式 `pack` 优先，否则看全部已装包。"""
    if pack_slug:
        pack = installed.get(str(pack_slug))
        return pack is not None and name in (pack.model_profiles or {})
    return any(name in (pack.model_profiles or {}) for pack in installed.values())


def _emits_public(doc: GraphDocument, registry: Registry) -> list[Diagnostic]:
    """`emits.fields` 只能指向公开通道（Q1 §8.9：私有字段不得进投影）。"""
    issues: list[Diagnostic] = []
    channels = doc.state.channels
    for node in doc.nodes:
        if not registry.has_node(node.part, node.version):
            continue
        spec = registry.node(node.part, node.version)
        for projection in spec.emits:
            for field in projection.fields:
                channel = channels.get(field)
                if channel is None or channel.public:
                    continue
                issues.append(
                    Diagnostic(
                        code=DiagnosticCode.PRIVATE_FIELD_LEAKED,
                        level="error",
                        message=f"零件 {spec.id} 的 emits 指向私有通道：{field}",
                        node=node.id,
                        field=f"state.channels.{field}.public",
                        hint="把通道设为 public，或从零件 emits 里去掉它",
                    )
                )
    return issues


def validate_structure(doc: GraphDocument, registry: Registry) -> list[Diagnostic]:
    """L2：入口/可达性/终态/有界环/并行上限（routes==labels 与 3 个装配码在 `l2_edges`）。"""
    issues: list[Diagnostic] = []
    successors = _successors(doc)
    entries = [target for target in successors.get(START, [])]
    if len(entries) != 1:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.EDGE_DANGLING,
                level="error",
                message=f"__start__ 需要恰好一条出边，当前 {len(entries)} 条",
                field="edges",
                hint="S5/S6/S7 只支持单入口",
            )
        )
        return issues

    reachable: set[str] = set()
    stack = [entries[0]]
    while stack:
        current = stack.pop()
        if current in reachable or current == END:
            continue
        reachable.add(current)
        stack.extend(successors.get(current, []))

    for node in doc.nodes:
        if node.id not in reachable:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.UNREACHABLE_NODE,
                    level="error",
                    message=f"节点 {node.id} 从入口不可达",
                    node=node.id,
                    field="edges",
                )
            )

    if not any(END in successors.get(node_id, []) for node_id in reachable):
        issues.append(
            Diagnostic(
                code=DiagnosticCode.NO_TERMINAL,
                level="error",
                message="没有任何节点指向 __end__，运行无法收口",
                field="edges",
            )
        )

    for node in doc.nodes:
        outs = successors.get(node.id, [])
        if node.id in reachable and not outs:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.NO_TERMINAL,
                    level="error",
                    message=f"节点 {node.id} 没有出边且不指向 __end__，路径在此断掉",
                    node=node.id,
                    field="edges",
                )
            )
        if len(outs) > node_parallel_limit(doc):
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.LIMIT_EXCEEDS_PLATFORM,
                    level="error",
                    message=(
                        f"节点 {node.id} 的并行出边 {len(outs)} 条超过 limits.max_parallel="
                        f"{node_parallel_limit(doc)}"
                    ),
                    node=node.id,
                    field="limits.max_parallel",
                )
            )

    issues.extend(_loop_bounds(doc, successors))
    issues.extend(_interrupt_progress(doc, registry))
    return issues


def node_parallel_limit(doc: GraphDocument) -> int:
    return doc.limits.max_parallel


def _loop_bounds(doc: GraphDocument, successors: dict[str, list[str]]) -> list[Diagnostic]:
    """环必须有 `loop`（counter + max_iterations），否则运行期可能无界。"""
    issues: list[Diagnostic] = []
    looped = {edge.source: edge for edge in doc.edges if edge.loop}
    loop_targets = {edge.target for edge in doc.edges if edge.loop and edge.target}

    for edge in doc.edges:
        if not edge.loop:
            continue
        channel, _, key = edge.loop.counter.partition(".")
        if not channel or not key:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.LOOP_COUNTER_MISSING,
                    level="error",
                    message=(
                        f"循环边 {edge.id} 的 counter 必须形如 budget.<key>：{edge.loop.counter}"
                    ),
                    edge=edge.id,
                    field="loop.counter",
                )
            )
        elif channel not in doc.state.channels:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.LOOP_COUNTER_MISSING,
                    level="error",
                    message=f"循环边 {edge.id} 的 counter 通道未在 state 声明：{channel}",
                    edge=edge.id,
                    field="loop.counter",
                )
            )

    for source, edge in looped.items():
        assert edge.loop is not None
        alternatives = [item for item in successors.get(source, []) if item != edge.target]
        if not alternatives and source not in loop_targets:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.UNBOUNDED_LOOP,
                    level="warning",
                    message=(
                        f"循环节点 {source} 越界后没有非循环出边可收口"
                        f"（{edge.id}，max_iterations={edge.loop.max_iterations}）"
                    ),
                    edge=edge.id,
                    node=source,
                    field="loop",
                    hint="加一条收口边（如 tools→finish），否则越界只能 node_error（Q9 D93）",
                )
            )
    for node_id in _cycles_without_loop(doc, successors):
        issues.append(
            Diagnostic(
                code=DiagnosticCode.UNBOUNDED_LOOP,
                level="error",
                message=f"节点 {node_id} 处在没有 loop 声明的环上，运行可能无界",
                node=node_id,
                field="loop",
                hint="给回边加 loop.max_iterations 与 loop.counter（Q1 §10.2）",
            )
        )
    return issues


def _cycles_without_loop(doc: GraphDocument, successors: dict[str, list[str]]) -> list[str]:
    """输出：处在"全静态边环"上的节点（任一环节点带 loop 出边即视为有界）。"""
    looped_sources = {edge.source for edge in doc.edges if edge.loop}
    edges = [(source, target) for source, targets in successors.items() for target in targets]
    adj: dict[str, list[str]] = {}
    for source, target in edges:
        adj.setdefault(source, []).append(target)

    found: set[str] = set()
    state: dict[str, int] = {}
    path: list[str] = []

    def visit(node: str) -> None:
        marker = state.get(node, 0)
        if marker == 1:
            start = path.index(node) if node in path else len(path)
            cycle = path[start:]
            if not (set(cycle) & looped_sources):
                found.update(cycle)
            return
        if marker == 2:
            return
        state[node] = 1
        path.append(node)
        for nxt in adj.get(node, []):
            if nxt != END:
                visit(nxt)
        path.pop()
        state[node] = 2

    for node in list(adj):
        visit(node)
    return sorted(found)
