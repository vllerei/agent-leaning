/**
 * 连线与路由的本地校验（Q5 §5.3）。纯函数、只做即时反馈：
 *
 * - 类型严格同名（string↔string、list↔list、messages↔messages…）
 * - `__start__` 只能发出、`__end__` 只能接收
 * - 条件边 `routes` 的 key 集合 vs router labels 的缺失/多余提示（后端权威校验在 S8）
 * - **允许保存不合法草稿**：这里只返回原因，不抛异常
 */

import type {
  ChannelSpec,
  EdgeSpec,
  GraphDocument,
  NodeSummary,
  RouterSummary,
  StateTypeName,
} from "@/lib/types.generated";

import { END, START } from "@/lib/graph/edit";

export interface CatalogSnapshot {
  nodes: NodeSummary[];
  routers: RouterSummary[];
  standardChannels: Record<string, ChannelSpec>;
}

export interface ConnectionAttempt {
  source: string;
  sourceHandle?: string | null;
  target: string;
  targetHandle?: string | null;
}

export interface ConnectionVerdict {
  ok: boolean;
  reason: string | null;
}

function partOf(partId: string, catalog: CatalogSnapshot | undefined): NodeSummary | undefined {
  if (!catalog) return undefined;
  return catalog.nodes
    .filter((part) => part.id === partId)
    .sort((a, b) => b.version - a.version)[0];
}

function instanceOf(document: GraphDocument, nodeId: string) {
  return document.nodes.find((node) => node.id === nodeId);
}

function declaredType(
  document: GraphDocument,
  catalog: CatalogSnapshot | undefined,
  nodeId: string,
  handle: string | null | undefined,
  direction: "source" | "target",
): StateTypeName | null {
  if (!handle) return null;
  const instance = instanceOf(document, nodeId);
  const part = instance ? partOf(instance.part, catalog) : undefined;
  const fromPart = part
    ? direction === "source"
      ? part.outputs[handle]
      : part.inputs[handle]
    : undefined;
  return (
    fromPart ?? catalog?.standardChannels?.[handle]?.type ?? document.state.channels[handle]?.type ?? null
  );
}

export function canConnect(
  document: GraphDocument,
  catalog: CatalogSnapshot | undefined,
  attempt: ConnectionAttempt,
): ConnectionVerdict {
  const reject = (reason: string): ConnectionVerdict => ({ ok: false, reason });

  if (attempt.source === attempt.target) return reject("不能连到自己");
  if (attempt.source === END) return reject(`${END} 只能作为终点，不能发出连线`);
  if (attempt.target === START) return reject(`${START} 只能作为起点，不能接收连线`);
  if (attempt.source !== START && !instanceOf(document, attempt.source)) {
    return reject(`未知节点：${attempt.source}`);
  }
  if (attempt.target !== END && !instanceOf(document, attempt.target)) {
    return reject(`未知节点：${attempt.target}`);
  }
  if (!attempt.sourceHandle || !attempt.targetHandle) return reject("必须从端口起连线");
  if (attempt.source === START || attempt.target === END) return { ok: true, reason: null };

  const from = declaredType(document, catalog, attempt.source, attempt.sourceHandle, "source");
  const to = declaredType(document, catalog, attempt.target, attempt.targetHandle, "target");
  if (!from) return reject(`输出端口 ${attempt.sourceHandle} 不在零件 outputs 中`);
  if (!to) return reject(`输入端口 ${attempt.targetHandle} 不在零件 inputs 中`);
  if (from !== to) return reject(`类型不匹配：${from} → ${to}（要求同名类型）`);

  const duplicated = (document.edges ?? []).some(
    (edge) =>
      !edge.router && edge.source === attempt.source && edge.target === attempt.target,
  );
  if (duplicated) return reject("同一对节点之间已有静态边");
  return { ok: true, reason: null };
}

export interface RoutesIssue {
  edgeId: string;
  router: string;
  missing: string[];
  extra: string[];
}

/** 条件边 routes 与 router labels 的差集（Q5 §5.3；D48 的前端即时反馈版）。 */
export function routesIssues(
  document: GraphDocument,
  catalog: CatalogSnapshot | undefined,
): RoutesIssue[] {
  if (!catalog) return [];
  const issues: RoutesIssue[] = [];
  for (const edge of document.edges ?? []) {
    if (!edge.router) continue;
    const router = catalog.routers.find((item) => item.id === edge.router);
    const keys = Object.keys(edge.routes ?? {});
    if (!router) {
      issues.push({ edgeId: edge.id, router: edge.router, missing: [], extra: keys });
      continue;
    }
    const labels = router.labels;
    const missing = labels.filter((label) => !keys.includes(label));
    const extra = keys.filter((key) => !labels.includes(key));
    if (missing.length > 0 || extra.length > 0) {
      issues.push({ edgeId: edge.id, router: edge.router, missing, extra });
    }
  }
  return issues;
}

export function edgeIsVisible(edge: EdgeSpec): boolean {
  if (edge.router && edge.routes) return Object.keys(edge.routes).length > 0;
  return typeof edge.target === "string" && edge.target.length > 0;
}
