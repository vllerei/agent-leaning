"""分支覆盖率（Q14 §1.3，F6）。

口径要说清覆盖的是**哪些分支**：声明的每条分支（条件边的每个 label、每条静态边）对比
trace 里真走到的分支。静态边也算进分母——否则"只有一条直路的图"永远 100%，那种数字没意义。

对齐口径只能靠 `节点 + label`：`route_decision` 的 payload 是冻结的四项
`{router, label, reason, alternatives}`（Q7 §3.4），里面**没有** edge_id。

**不做补跑**（D32 → D156 延续）：这里只报告已覆盖/未覆盖，不给"把没走的分支跑一遍"的按钮。
补跑等于制造 trace，制造出来的绿不是用户跑出来的绿。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.contracts.graph_document import GraphDocument

END = "__end__"


@dataclass(frozen=True)
class BranchCoverage:
    """一条可被走到的分支：静态边没有 label，条件边每个 label 各一条。"""

    edge_id: str
    source: str
    target: str
    label: str | None = None

    @property
    def key(self) -> str:
        return self.edge_id if self.label is None else f"{self.source}:{self.label}"


@dataclass(frozen=True)
class CoverageReport:
    declared: list[BranchCoverage]
    covered: list[BranchCoverage]
    uncovered: list[BranchCoverage]
    ratio: float
    run_id: str | None = None

    def as_payload(self) -> dict[str, Any]:
        def dump(item: BranchCoverage) -> dict[str, Any]:
            return {
                "edge_id": item.edge_id,
                "source": item.source,
                "target": item.target,
                "label": item.label,
                "key": item.key,
            }

        return {
            "declared": [dump(item) for item in self.declared],
            "covered": [dump(item) for item in self.covered],
            "uncovered": [dump(item) for item in self.uncovered],
            "ratio": self.ratio,
            "run_id": self.run_id,
        }


def declared_branches(doc: GraphDocument) -> list[BranchCoverage]:
    out: list[BranchCoverage] = []
    for edge in doc.edges:
        if edge.router and edge.routes:
            for label, target in sorted(edge.routes.items()):
                out.append(
                    BranchCoverage(edge_id=edge.id, source=edge.source, target=target, label=label)
                )
            continue
        if edge.target:
            out.append(BranchCoverage(edge_id=edge.id, source=edge.source, target=edge.target))
    return out


def walked_decisions(events: list[dict[str, Any]]) -> set[str]:
    """输出：`{node_id}:{label}` 集合（trace 里真发生过的路由决定）。"""
    out: set[str] = set()
    for event in events:
        if event.get("event") != "route_decision":
            continue
        payload = event.get("payload") or {}
        node_id = event.get("node_id") or payload.get("node_id")
        label = payload.get("label")
        if node_id and label:
            out.add(f"{node_id}:{label}")
    return out


def started_nodes(events: list[dict[str, Any]]) -> set[str]:
    return {
        str(event["node_id"])
        for event in events
        if event.get("event") == "node_start" and event.get("node_id")
    }


def reached_end(events: list[dict[str, Any]]) -> bool:
    """`__end__` 不是节点、不会有 `node_start`：它的"走到"证据只能是收口成功的那一条。"""
    return any(
        event.get("event") == "run_end"
        and (event.get("payload") or {}).get("status") == "completed"
        for event in events
    )


def coverage(
    doc: GraphDocument, events: list[dict[str, Any]], run_id: str | None = None
) -> CoverageReport:
    """输出：`CoverageReport`；异常：无（空图给 ratio=0，不抛）。"""
    decisions = walked_decisions(events)
    started = started_nodes(events)
    ended = reached_end(events)
    declared = declared_branches(doc)
    covered: list[BranchCoverage] = []
    uncovered: list[BranchCoverage] = []
    for branch in declared:
        if branch.label is not None:
            hit = branch.key in decisions
        elif branch.target == END:
            hit = ended
        else:
            hit = branch.target in started
        (covered if hit else uncovered).append(branch)
    ratio = round(len(covered) / len(declared), 4) if declared else 0.0
    return CoverageReport(
        declared=declared, covered=covered, uncovered=uncovered, ratio=ratio, run_id=run_id
    )


__all__ = ["BranchCoverage", "CoverageReport", "coverage", "declared_branches"]
