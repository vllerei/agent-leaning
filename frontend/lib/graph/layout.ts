/**
 * dagre 自动布局（Q4 §4.2 / D56；Q1 §13.5）。
 *
 * 规则：`ui.layout` 为空 → dagre 产出坐标；非空 → 用已保存坐标。
 * 纯函数，不依赖 React；`lib/store/editor.ts` 负责把拖动结果写回 `ui.layout`。
 */

import dagre from "@dagrejs/dagre";

import type { GraphDocument } from "@/lib/types.generated";

export interface Point {
  x: number;
  y: number;
}

export type LayoutMap = Record<string, Point>;

export const NODE_WIDTH = 264;
export const NODE_HEIGHT = 148;

const START = "__start__";
const END = "__end__";

type SavedLayout = Record<string, [number, number]> | undefined;

function isFinitePoint(point: Point | undefined): point is Point {
  return !!point && Number.isFinite(point.x) && Number.isFinite(point.y);
}

function fromSaved(layout: SavedLayout): LayoutMap | null {
  if (!layout) return null;
  const map: LayoutMap = {};
  for (const [id, pair] of Object.entries(layout)) {
    const point = { x: pair[0], y: pair[1] };
    if (isFinitePoint(point)) map[id] = point;
  }
  return Object.keys(map).length > 0 ? map : null;
}

function autoLayout(document: GraphDocument): LayoutMap {
  const graph = new dagre.graphlib.Graph();
  graph.setDefaultEdgeLabel(() => ({}));
  graph.setGraph({ rankdir: "LR", nodesep: 64, ranksep: 96 });

  for (const node of document.nodes) {
    graph.setNode(node.id, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }
  for (const edge of document.edges) {
    if (edge.source === START || edge.target == null || edge.target === END) continue;
    if (edge.source === edge.target) continue;
    graph.setEdge(edge.source, edge.target);
    for (const target of Object.values(edge.routes ?? {})) {
      if (target !== END) graph.setEdge(edge.source, target);
    }
  }

  dagre.layout(graph);

  const map: LayoutMap = {};
  for (const node of document.nodes) {
    const box = graph.node(node.id) as { x: number; y: number } | undefined;
    const point = box ? { x: box.x - NODE_WIDTH / 2, y: box.y - NODE_HEIGHT / 2 } : undefined;
    map[node.id] = isFinitePoint(point) ? point : { x: 0, y: 0 };
  }
  return map;
}

/** 输出：`node_id -> 坐标`；已保存布局优先，缺失的节点用 dagre 补齐。 */
export function layoutPositions(document: GraphDocument): LayoutMap {
  const saved = fromSaved(document.ui?.layout);
  if (!saved) return autoLayout(document);
  const merged: LayoutMap = { ...autoLayout(document) };
  for (const [id, point] of Object.entries(saved)) {
    if (id in merged) merged[id] = point;
  }
  return merged;
}

/** 把新坐标写回文档的 `ui.layout`（仅本地，不发请求；保存属 S4，D59）。 */
export function withLayout(document: GraphDocument, positions: LayoutMap): GraphDocument {
  const layout: Record<string, [number, number]> = {};
  for (const node of document.nodes) {
    const point = positions[node.id] ?? { x: 0, y: 0 };
    layout[node.id] = [point.x, point.y];
  }
  return { ...document, ui: { ...document.ui, layout } };
}
