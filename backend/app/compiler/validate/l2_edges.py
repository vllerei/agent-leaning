"""边形状诊断（Q8 D95：3 新码进码表 32→35，routes/labels 复用 Q1 既有码）。

这一份是**唯一口径**：`validate(full)` 用它给问题面板出诊断，
`compiler.assembler.graph_shape` 用它决定是否拒绝装配（compile 失败仍返回 400 + 诊断列表）。
"""

from __future__ import annotations

from app.contracts.diagnostics import Diagnostic, DiagnosticCode
from app.contracts.graph_document import EdgeSpec, GraphDocument
from app.parts.registry import Registry

START = "__start__"  # 与 assembler 同字面值：放这里是为了不让 validate 反向依赖装配器
FALLBACK_HINT = "循环节点只能有一条非循环出边作为边界收口目标（Q8 D95）"


def _routers_and_loops(
    doc: GraphDocument,
) -> tuple[dict[str, list[EdgeSpec]], dict[str, list[EdgeSpec]]]:
    routers: dict[str, list[EdgeSpec]] = {}
    loops: dict[str, list[EdgeSpec]] = {}
    for edge in doc.edges:
        if edge.source == START:
            continue
        if edge.router or edge.routes:
            routers.setdefault(edge.source, []).append(edge)
        if edge.loop:
            loops.setdefault(edge.source, []).append(edge)
    return routers, loops


def edge_shape_issues(doc: GraphDocument, registry: Registry) -> list[Diagnostic]:
    """输出：边形状的 error 级诊断列表（空列表即形状可装配）。"""
    issues: list[Diagnostic] = []
    routers, loops = _routers_and_loops(doc)

    for source, items in sorted(routers.items()):
        if len(items) > 1:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.EDGE_MULTIPLE_ROUTER,
                    level="error",
                    message=f"节点 {source} 有 {len(items)} 条条件边（{[e.id for e in items]}）",
                    node=source,
                    edge=items[-1].id,
                    field="router",
                    hint="S6/S7 每个节点只支持一个路由函数，请合并 routes 或改接静态边",
                )
            )
        if source in loops:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.EDGE_LOOP_ROUTER_CONFLICT,
                    level="error",
                    message=f"节点 {source} 同时有循环边与条件边",
                    node=source,
                    edge=loops[source][0].id,
                    field="loop",
                    hint="出边方向只能由一个路由函数决定：把循环收口写进该路由的 routes",
                )
            )
        issues.extend(_route_label_issues(items[0], registry))

    for source, items in sorted(loops.items()):
        if len(items) > 1:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.EDGE_MULTIPLE_LOOP,
                    level="error",
                    message=f"节点 {source} 有 {len(items)} 条循环边（{[e.id for e in items]}）",
                    node=source,
                    edge=items[-1].id,
                    field="loop",
                    hint="每个节点只允许一个环：合并 counter 或改走条件边（Q10 D112）",
                )
            )
        loop = items[0]
        if loop.target is None:
            continue
        alternatives = sorted(
            {
                edge.target
                for edge in doc.edges
                if edge.source == source
                and edge.target
                and edge.target != loop.target
                and not edge.loop
                and edge is not loop
            }
        )
        if len(alternatives) > 1:
            issues.append(
                Diagnostic(
                    code=DiagnosticCode.LOOP_MULTIPLE_FALLBACK,
                    level="error",
                    message=(
                        f"循环节点 {source} 有 {len(alternatives)} 条非循环出边：{alternatives}"
                    ),
                    node=source,
                    edge=loop.id,
                    field="loop",
                    hint=FALLBACK_HINT,
                )
            )
    return issues


def _route_label_issues(edge: EdgeSpec, registry: Registry) -> list[Diagnostic]:
    """routes 的 key 必须恰好覆盖 router 的 labels（Q1 D48 的装配期子集）。"""
    if not edge.router:
        return [
            Diagnostic(
                code=DiagnosticCode.ROUTER_NOT_FOUND,
                level="error",
                message=f"条件边 {edge.id} 缺少 router",
                edge=edge.id,
                field="router",
                hint="带 routes 的边必须声明 router id",
            )
        ]
    try:
        spec = registry.router(edge.router)
    except LookupError:
        return [
            Diagnostic(
                code=DiagnosticCode.ROUTER_NOT_FOUND,
                level="error",
                message=f"路由零件未注册：{edge.router}（条件边 {edge.id}）",
                edge=edge.id,
                field="router",
            )
        ]
    routes = dict(edge.routes or {})
    if not routes:
        return [
            Diagnostic(
                code=DiagnosticCode.ROUTE_INCOMPLETE,
                level="error",
                message=f"条件边 {edge.id} 缺少 routes 映射",
                edge=edge.id,
                field="routes",
                hint=f"{spec.id} 的 labels：{sorted(spec.labels)}",
            )
        ]
    declared, allowed = set(routes), set(spec.labels)
    issues: list[Diagnostic] = []
    if allowed - declared:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.ROUTE_INCOMPLETE,
                level="error",
                message=f"条件边 {edge.id} 缺 label：{sorted(allowed - declared)}",
                edge=edge.id,
                field="routes",
                hint=f"{spec.id}@{spec.version} 要求覆盖 {sorted(allowed)}",
            )
        )
    if declared - allowed:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.ROUTE_EXTRA_LABEL,
                level="error",
                message=f"条件边 {edge.id} 有多余 label：{sorted(declared - allowed)}",
                edge=edge.id,
                field="routes",
                hint=f"{spec.id}@{spec.version} 只产出 {sorted(allowed)}",
            )
        )
    if edge.target:
        issues.append(
            Diagnostic(
                code=DiagnosticCode.EDGE_DANGLING,
                level="error",
                message=f"条件边 {edge.id} 不应同时带 target（目标由 routes 给出）",
                edge=edge.id,
                field="target",
            )
        )
    return issues
