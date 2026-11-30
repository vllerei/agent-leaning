"""L0 文档结构校验（Q5 §5.1；Q1 §8.3、D6、D24）。

Pydantic 已负责结构与字面量白名单（不合法在 API 边界 422）；L0 负责**结构合法但仍不成立**
的那一类：核心五通道缺失或规格不符、节点/边 id 重复、`(reducer, type)` 组合不在
`ReducerSpec.accepts` 白名单、节点数/边数超上限。

不自动注入任何通道（D6）：缺失只报诊断，由模板或「一键插入核心通道」补。
"""

from __future__ import annotations

from app.contracts.diagnostics import Diagnostic, DiagnosticCode
from app.contracts.graph_document import CORE_CHANNEL_SPECS, GraphDocument
from app.contracts.limits import PlatformLimits
from app.parts.registry import Registry, UnknownPartError

_REDUCER_COMBO_HINT: str = (
    "reducer 白名单为 replace / append / add_messages / merge / max / min / sum / last_non_none"
)


def _sorted_names(names: set[str]) -> str:
    return ", ".join(sorted(names))


def validate_l0(doc: GraphDocument, registry: Registry) -> list[Diagnostic]:
    """输出：L0 诊断列表（空列表即 L0 通过）；异常：无（不抛，全部走诊断）。"""
    diagnostics: list[Diagnostic] = []

    if len(doc.nodes) > doc.limits.max_nodes:
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.LIMIT_EXCEEDS_PLATFORM,
                level="error",
                message=f"节点数 {len(doc.nodes)} 超过本图 limits.max_nodes={doc.limits.max_nodes}",
                field="limits.max_nodes",
                hint=f"平台上限为 {PlatformLimits.MAX_NODES}",
            )
        )

    if len(doc.edges) > PlatformLimits.MAX_EDGES:
        diagnostics.append(
            Diagnostic(
                code=DiagnosticCode.LIMIT_EXCEEDS_PLATFORM,
                level="error",
                message=f"边数 {len(doc.edges)} 超过平台上限 {PlatformLimits.MAX_EDGES}",
                field="edges",
            )
        )

    seen_nodes: set[str] = set()
    for node in doc.nodes:
        if node.id in seen_nodes:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.DOC_DUPLICATE_NODE,
                    level="error",
                    message=f"节点 id 重复：{node.id}",
                    node=node.id,
                    field="nodes",
                )
            )
        seen_nodes.add(node.id)

    seen_edges: set[str] = set()
    for edge in doc.edges:
        if edge.id in seen_edges:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.DOC_DUPLICATE_EDGE_ID,
                    level="error",
                    message=f"边 id 重复：{edge.id}",
                    edge=edge.id,
                    field="edges",
                    hint="边 id 必须文档内唯一（Q1 D30）",
                )
            )
        seen_edges.add(edge.id)

    for name, expected in CORE_CHANNEL_SPECS.items():
        field = f"state.channels.{name}"
        spec = doc.state.channels.get(name)
        if spec is None:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.STATE_CORE_CHANNEL_MISSING,
                    level="error",
                    message=f"缺少核心通道：{name}",
                    field=field,
                    hint=(
                        f"模板应声明 {name}: {expected.type}/{expected.reducer}/{expected.scope}；"
                        "或用「一键插入核心通道」补回"
                    ),
                )
            )
            continue
        actual = (spec.type, spec.reducer, spec.scope)
        want = (expected.type, expected.reducer, expected.scope)
        if actual != want:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.STATE_CORE_CHANNEL_INVALID,
                    level="error",
                    message=(
                        f"核心通道 {name} 规格不符：实际 {actual[0]}/{actual[1]}/{actual[2]}，"
                        f"要求 {want[0]}/{want[1]}/{want[2]}（public/default 可自定义）"
                    ),
                    field=field,
                )
            )

    for name, spec in doc.state.channels.items():
        field = f"state.channels.{name}.reducer"
        try:
            accepts = registry.accepts(spec.reducer)
        except UnknownPartError:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.STATE_REDUCER_UNSUPPORTED,
                    level="error",
                    message=f"reducer 不在白名单：{spec.reducer}",
                    field=field,
                    hint=_REDUCER_COMBO_HINT,
                )
            )
            continue
        if spec.type not in accepts:
            diagnostics.append(
                Diagnostic(
                    code=DiagnosticCode.STATE_REDUCER_UNSUPPORTED,
                    level="error",
                    message=(
                        f"通道 {name} 的组合不被允许：type={spec.type} reducer={spec.reducer}；"
                        f"{spec.reducer} 只接受 {_sorted_names(set(accepts))}"
                    ),
                    field=f"state.channels.{name}",
                    hint=_REDUCER_COMBO_HINT,
                )
            )

    return diagnostics
