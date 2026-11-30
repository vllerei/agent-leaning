/**
 * 图编辑纯函数（Q5 §9.2）。所有函数返回**新文档**，不原地修改；
 * store 负责 history/future（D67），连线规则在 `lib/graph/validate.ts`。
 */

import type {
  ChannelSpec,
  EdgeSpec,
  GraphDocument,
  NodeInstance,
} from "@/lib/types.generated";

export const START = "__start__";
export const END = "__end__";

const EDGE_ID_PATTERN = /^e_[0-9a-f]{8}$/;
const HISTORY_LIMIT = 50;

export { HISTORY_LIMIT };

function hex8(): string {
  const raw =
    globalThis.crypto?.randomUUID?.().replace(/-/g, "") ??
    Math.random().toString(16).slice(2).padEnd(8, "0");
  return raw.slice(0, 8).toLowerCase();
}

/** 边 id 由前端生成（Q5 D55，沿用 Q1 D30）。 */
export function newEdgeId(): string {
  return `e_${hex8()}`;
}

/** 节点 id：零件名 + 短随机后缀，满足 `^[a-z][a-z0-9_]*$`。 */
export function newNodeId(part: string, existing: NodeInstance[]): string {
  const base = part.toLowerCase().replace(/[^a-z0-9_]/g, "_");
  let candidate = `${base}_${hex8().slice(0, 4)}`;
  const taken = new Set(existing.map((node) => node.id));
  while (taken.has(candidate)) {
    candidate = `${base}_${hex8().slice(0, 4)}`;
  }
  return candidate;
}

function channelsOf(document: GraphDocument): Record<string, ChannelSpec> {
  return document.state?.channels ?? {};
}

function withChannels(document: GraphDocument, channels: Record<string, ChannelSpec>): GraphDocument {
  return { ...document, state: { ...document.state, channels } };
}

export function ensureUi(document: GraphDocument): GraphDocument {
  return { ...document, ui: { ...document.ui } };
}

export function listEdges(document: GraphDocument): EdgeSpec[] {
  return document.edges ?? [];
}

export function addNode(
  document: GraphDocument,
  part: string,
  options: { title?: string; config?: Record<string, unknown>; version?: number } = {},
): { document: GraphDocument; nodeId: string } {
  const nodeId = newNodeId(part, document.nodes);
  const instance: NodeInstance = {
    id: nodeId,
    part,
    version: options.version ?? 1,
    config: options.config ?? {},
    ...(options.title ? { title: options.title } : {}),
  };
  return { document: { ...document, nodes: [...document.nodes, instance] }, nodeId };
}

/** 删除节点同时清掉引用它的边，避免留下悬空边（L2 在 S8 才权威校验）。 */
export function removeNode(document: GraphDocument, nodeId: string): GraphDocument {
  return {
    ...document,
    nodes: document.nodes.filter((node) => node.id !== nodeId),
    edges: listEdges(document)
      .filter((edge) => edge.source !== nodeId && edge.target !== nodeId)
      .map((edge) => {
        if (!edge.routes) return edge;
        const routes = Object.fromEntries(
          Object.entries(edge.routes).filter(([, target]) => target !== nodeId),
        );
        return { ...edge, routes };
      }),
  };
}

export function updateNodeTitle(
  document: GraphDocument,
  nodeId: string,
  title: string,
): GraphDocument {
  return {
    ...document,
    nodes: document.nodes.map((node) =>
      node.id === nodeId ? { ...node, title } : node,
    ),
  };
}

export function updateNodeConfig(
  document: GraphDocument,
  nodeId: string,
  patch: Record<string, unknown>,
): GraphDocument {
  return {
    ...document,
    nodes: document.nodes.map((node) =>
      node.id === nodeId ? { ...node, config: { ...node.config, ...patch } } : node,
    ),
  };
}

export function setLabel(document: GraphDocument, label: string): GraphDocument {
  return { ...document, label };
}

/** 整体替换某个节点的 config（JSON 编辑器用：写了什么就是什么，不与旧值合并）。 */
export function replaceNodeConfig(
  document: GraphDocument,
  nodeId: string,
  config: Record<string, unknown>,
): GraphDocument {
  return {
    ...document,
    nodes: document.nodes.map((node) => (node.id === nodeId ? { ...node, config } : node)),
  };
}

/**
 * D128：给图挂包 = 只改 `document.packs` 的 slug 列表（去重排序，保存后 `pack_slugs` 才有值）。
 * 包体本身的装载与生效仍属 S14，这里不伪装成"装了包"。
 */
export function setPacks(document: GraphDocument, packs: string[]): GraphDocument {
  return { ...document, packs: [...new Set(packs)].sort() };
}

/**
 * 恢复默认 = **删键**（Q12 §2.2）：把默认值写进 config 等于永久声明 node 覆盖，
 * 三级优先级（node > pack > default）就再也落不回包/默认了。
 */
export function deleteNodeConfig(
  document: GraphDocument,
  nodeId: string,
  key: string,
): GraphDocument {
  return {
    ...document,
    nodes: document.nodes.map((node) => {
      if (node.id !== nodeId) return node;
      const config = { ...node.config };
      delete config[key];
      return { ...node, config };
    }),
  };
}

export function addEdge(document: GraphDocument, edge: EdgeSpec): GraphDocument {
  if (!EDGE_ID_PATTERN.test(edge.id)) {
    throw new Error(`边 id 必须形如 e_<8hex>，收到 ${edge.id}`);
  }
  if (listEdges(document).some((existing) => existing.id === edge.id)) {
    throw new Error(`边 id 重复：${edge.id}`);
  }
  return { ...document, edges: [...listEdges(document), edge] };
}

export function removeEdge(document: GraphDocument, edgeId: string): GraphDocument {
  return { ...document, edges: listEdges(document).filter((edge) => edge.id !== edgeId) };
}

/** 条件边编辑的最小补丁集（Q9 D103）；`routes` 的 key 必须来自 router 的 labels。 */
export interface EdgePatch {
  router?: string | null;
  routes?: Record<string, string> | null;
  target?: string | null;
}

export function updateEdge(
  document: GraphDocument,
  edgeId: string,
  patch: EdgePatch,
): GraphDocument {
  return {
    ...document,
    edges: listEdges(document).map((edge) => (edge.id === edgeId ? { ...edge, ...patch } : edge)),
  };
}

/**
 * 静态边 → 条件边（D103）：默认把 router 的每个 label 都指向原 target，
 * 用户再逐个改目标；删掉某个 label 的分支就会撞出 `ROUTE_INCOMPLETE`（这是有意的可编辑性）。
 */
export function toConditionalEdge(
  document: GraphDocument,
  edgeId: string,
  routerId: string,
  labels: string[],
): GraphDocument {
  const edge = listEdges(document).find((item) => item.id === edgeId);
  if (!edge) return document;
  const fallback = edge.target ?? Object.values(edge.routes ?? {})[0] ?? "";
  const routes: Record<string, string> = {};
  for (const label of labels) routes[label] = edge.routes?.[label] ?? fallback;
  return updateEdge(document, edgeId, { router: routerId, routes, target: null });
}

/** 条件边 → 静态边：退回它原本指向的第一个目标。 */
export function toStaticEdge(document: GraphDocument, edgeId: string): GraphDocument {
  const edge = listEdges(document).find((item) => item.id === edgeId);
  if (!edge) return document;
  const first = Object.values(edge.routes ?? {})[0] ?? edge.target ?? "";
  return updateEdge(document, edgeId, { router: null, routes: null, target: first });
}

export interface ConnectInput {
  source: string;
  target: string;
  sourceHandle?: string | null;
  targetHandle?: string | null;
  router?: string | null;
  routes?: Record<string, string> | null;
}

/** 把一次连线落成静态边或条件边；锚点连线写成 `__start__` / `__end__`。 */
export function connect(document: GraphDocument, input: ConnectInput): EdgeSpec {
  const edge: EdgeSpec = { id: newEdgeId(), source: input.source, target: input.target };
  if (input.router && input.routes) {
    return { ...edge, target: null, router: input.router, routes: input.routes };
  }
  return edge;
}

export function updateChannel(
  document: GraphDocument,
  name: string,
  patch: Partial<ChannelSpec>,
): GraphDocument {
  const current = channelsOf(document)[name];
  if (!current) throw new Error(`通道不存在：${name}`);
  return withChannels(document, {
    ...channelsOf(document),
    [name]: { ...current, ...patch },
  });
}

export function removeChannel(document: GraphDocument, name: string): GraphDocument {
  const channels = { ...channelsOf(document) };
  delete channels[name];
  return withChannels(document, channels);
}

/**
 * 一键插入核心通道（Q5 §4）：写入的是 document 自身，保持自包含，
 * 不是编译器注入（D6）。数据源是 `/api/parts` 的 `core_channels`，前端不持有副本。
 */
export function insertCoreChannels(
  document: GraphDocument,
  coreChannels: Record<string, ChannelSpec>,
): GraphDocument {
  const channels = channelsOf(document);
  const missing = Object.entries(coreChannels).filter(([name]) => !(name in channels));
  if (missing.length === 0) return document;
  const next = { ...channels };
  for (const [name, spec] of missing) next[name] = { ...spec };
  return withChannels(document, next);
}

export function missingCoreChannels(
  document: GraphDocument,
  coreChannels: Record<string, ChannelSpec>,
): string[] {
  const channels = channelsOf(document);
  return Object.keys(coreChannels).filter((name) => !(name in channels));
}
