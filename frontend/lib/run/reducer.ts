/**
 * 事件归约（Q1 §8.3 / §13.4，Q6 §4.9）。
 *
 * 组件不做业务推导：所有"节点现在什么状态、哪条边在活动、谁最后写了这个通道"
 * 都在这里从事件序列算出来，纯函数、可单测、可按 playhead 截断回放。
 */

import type { RunEvent, RunStatus } from "@/lib/types.generated";

export type NodeRunStatus =
  | "idle"
  | "running"
  | "awaiting_input"
  | "ok"
  | "error"
  | "skipped"
  | "retrying";

export interface NodeRunView {
  status: NodeRunStatus;
  attempt: number;
  iteration: number;
  revisionRound: number;
  durationMs: number | null;
  error?: string;
  toolCalls: number;
  lastSeq: number;
  /** Mock 标识唯一来源：事件里的 `mock` 字段（Q1 §20）。 */
  mock: boolean;
}

export interface EdgeRunView {
  status: "idle" | "active" | "done";
  label?: string;
  count: number;
}

export interface StateDeltaView {
  seq: number;
  nodeId: string;
  channel: string;
  before: unknown;
  after: unknown;
  writer: string | null;
  truncated: boolean;
}

export interface ToolCallView {
  seq: number;
  nodeId: string;
  callId: string;
  tool: string;
  args: Record<string, unknown>;
  ok?: boolean;
  result?: unknown;
  error?: string | null;
  durationMs?: number | null;
}

export type ClosureKind = "model_final" | "loop_boundary" | "tool_budget";

export interface ClosureView {
  kind: ClosureKind;
  seq: number;
  nodeId: string;
  detail: string;
}

export const CLOSURE_LABELS: Record<ClosureKind, string> = {
  model_final: "模型收口（final 分支）",
  loop_boundary: "达到循环上限",
  tool_budget: "工具调用达上限后收口",
};

export interface RouteDecisionView {
  seq: number;
  nodeId: string;
  /**
   * 文档里的 `EdgeSpec.id`（Q8 D96 由装配器给出）：诊断、选中、store 一律用它（Q9 D107）。
   * null 表示事件没带 edge_id（旧 trace 回放），此时不高亮任何边，也不编造。
   */
  edgeId: string | null;
  /** ReactFlow 渲染 key：条件边按分支拆成 `${edgeId}:${label}`，只在前端内部流转（D107）。 */
  renderKey: string | null;
  router: string;
  label: string;
  reason: string | null;
  alternatives: { label: string; score: number | null }[];
  /** 该分支由 Mock 脚本指定（Q7 §3.4），来源是同节点的 `mock_generated(source=scripted)`。 */
  scripted: boolean;
}

/** 画布边 id：条件边按分支拆成 `${edge_id}:${label}`（React Flow 一根边不能双目标）。 */
export function branchEdgeId(edgeId: string, label: string): string {
  return `${edgeId}:${label}`;
}

export interface RunView {
  nodes: Record<string, NodeRunView>;
  edges: Record<string, EdgeRunView>;
  stateDeltas: StateDeltaView[];
  tools: ToolCallView[];
  routeDecisions: RouteDecisionView[];
  /** 这一圈为什么停了（Q9 D104）：由事件推导，不新增事件类型。 */
  closure: ClosureView | null;
  /** `budget.tool_calls` 的最新值（编译器隐式生产者写入）。 */
  budgetToolCalls: number | null;
  warnings: string[];
  status: RunStatus | null;
  mock: boolean;
  lastSeq: number;
}

const IDLE_NODE: NodeRunView = {
  status: "idle",
  attempt: 1,
  iteration: 1,
  revisionRound: 1,
  durationMs: null,
  toolCalls: 0,
  lastSeq: 0,
  mock: false,
};

export function emptyRunView(): RunView {
  return {
    nodes: {},
    edges: {},
    stateDeltas: [],
    tools: [],
    routeDecisions: [],
    closure: null,
    budgetToolCalls: null,
    warnings: [],
    status: null,
    mock: false,
    lastSeq: 0,
  };
}

function node(view: RunView, nodeId: string): NodeRunView {
  const current = view.nodes[nodeId];
  if (current) return current;
  const fresh: NodeRunView = { ...IDLE_NODE };
  view.nodes[nodeId] = fresh;
  return fresh;
}

/**
 * 输出：到 `upToSeq` 为止的运行视图；异常：无（未知事件类型忽略，不抛）。
 *
 * 归约口径逐条对应 Q1 §8.3：`node_start`→running、`node_end(ok)`→ok、
 * `node_error`→error（attempt 再增则为 retrying）、`interrupt`→awaiting_input、
 * `run_end`→顶层状态；未被触达的节点保持 idle。
 */
export function reduceRunView(events: RunEvent[], upToSeq?: number): RunView {
  const view = emptyRunView();
  const limit = upToSeq ?? Number.POSITIVE_INFINITY;
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const scriptedNodes = new Set<string>();
  const activeEdgeBySource: Record<string, string> = {};

  for (const event of ordered) {
    if (event.seq > limit) break;
    view.lastSeq = event.seq;
    if (event.mock) view.mock = true;

    switch (event.event) {
      case "run_start": {
        view.status = "running";
        break;
      }
      case "run_end": {
        const payload = event.payload as { status?: RunStatus; warning_count?: number };
        view.status = payload.status ?? (event.status as RunStatus) ?? null;
        break;
      }
      case "node_start": {
        if (!event.node_id) break;
        const target = node(view, event.node_id);
        target.attempt = Math.max(target.attempt, event.attempt);
        target.iteration = Math.max(target.iteration, event.iteration);
        target.revisionRound = Math.max(target.revisionRound, event.revision_round);
        // Q1 D3：attempt 只表示重试，重试中的节点用 retrying（琥珀色）而非 error
        target.status = event.attempt > 1 ? "retrying" : "running";
        target.mock = event.mock;
        target.lastSeq = event.seq;
        break;
      }
      case "node_end": {
        if (!event.node_id) break;
        const target = node(view, event.node_id);
        const payload = event.payload as { duration_ms?: number | null };
        target.status = event.status === "skipped" ? "skipped" : "ok";
        target.durationMs = payload.duration_ms ?? null;
        target.lastSeq = event.seq;
        target.mock = event.mock;
        break;
      }
      case "node_error": {
        if (!event.node_id) break;
        const target = node(view, event.node_id);
        const payload = event.payload as { message?: string; error_code?: string };
        if (event.status === "skipped") target.status = "skipped";
        else if (event.status === "degraded") target.status = "ok";
        else target.status = "error";
        target.error = payload.message ?? payload.error_code ?? "node_error";
        target.lastSeq = event.seq;
        target.mock = event.mock;
        break;
      }
      case "state_delta": {
        const payload = event.payload as {
          changes?: Record<string, { before: unknown; after: unknown; writer: string | null }>;
          truncated?: boolean;
        };
        for (const [channel, change] of Object.entries(payload.changes ?? {})) {
          if (channel === "budget") {
            const value = (change.after as { tool_calls?: number } | null)?.tool_calls;
            if (typeof value === "number") view.budgetToolCalls = value;
          }
          view.stateDeltas.push({
            seq: event.seq,
            nodeId: event.node_id ?? "",
            channel,
            before: change.before,
            after: change.after,
            writer: change.writer ?? null,
            truncated: Boolean(payload.truncated),
          });
          if (event.node_id) {
            const target = node(view, event.node_id);
            target.lastSeq = event.seq;
          }
        }
        break;
      }
      case "tool_call": {
        const payload = event.payload as { call_id: string; tool: string; args: Record<string, unknown> };
        view.tools.push({
          seq: event.seq,
          nodeId: event.node_id ?? "",
          callId: payload.call_id,
          tool: payload.tool,
          args: payload.args ?? {},
        });
        if (event.node_id) node(view, event.node_id).toolCalls += 1;
        break;
      }
      case "tool_result": {
        const payload = event.payload as {
          call_id: string;
          ok: boolean;
          result?: unknown;
          error?: string | null;
          duration_ms?: number | null;
        };
        const match = [...view.tools].reverse().find((item) => item.callId === payload.call_id);
        if (match) {
          match.ok = payload.ok;
          match.result = payload.result;
          match.error = payload.error;
          match.durationMs = payload.duration_ms ?? null;
        }
        break;
      }
      case "route_decision": {
        const payload = event.payload as {
          router?: string;
          label?: string;
          reason?: string | null;
          edge_id?: string | null;
          alternatives?: { label: string; score: number | null }[];
        };
        const source = event.node_id ?? "";
        const label = payload.label ?? "";
        const edgeId = payload.edge_id ?? null;
        const renderKey = edgeId ? branchEdgeId(edgeId, label) : null;
        view.routeDecisions.push({
          seq: event.seq,
          nodeId: source,
          edgeId,
          renderKey,
          router: payload.router ?? "",
          label,
          reason: payload.reason ?? null,
          alternatives: payload.alternatives ?? [],
          scripted: scriptedNodes.has(source),
        });
        if (renderKey) {
          const previous = activeEdgeBySource[source];
          if (previous && previous !== renderKey && view.edges[previous]) {
            view.edges[previous] = { ...view.edges[previous], status: "done" };
          }
          const current = view.edges[renderKey] ?? { status: "active" as const, count: 0 };
          view.edges[renderKey] = {
            ...current,
            status: "active",
            label,
            count: current.count + 1,
          };
          activeEdgeBySource[source] = renderKey;
        }
        if (label === "final") {
          // 条件边走到 final：模型自己收口（是否因预算耗尽由 resolveClosure 再分一档）
          view.closure = {
            kind: "model_final",
            seq: event.seq,
            nodeId: source,
            detail: payload.reason ?? "路由到 final 分支",
          };
        }
        break;
      }
      case "mock_generated": {
        const payload = event.payload as { source?: string };
        if (payload.source === "scripted" && event.node_id) scriptedNodes.add(event.node_id);
        break;
      }
      case "guard_result": {
        break;
      }
      case "interrupt": {
        if (event.node_id) node(view, event.node_id).status = "awaiting_input";
        break;
      }
      case "resume": {
        if (event.node_id) node(view, event.node_id).status = "running";
        break;
      }
      case "log": {
        if (event.status === "warning" || (event.payload as { level?: string }).level === "warning") {
          const message = String((event.payload as { message?: string }).message ?? "");
          view.warnings.push(message);
          // 装配器越界时留的那条 log 就是 loop_boundary 的唯一证据（D104，不新增事件）
          if (message.includes("max_iterations")) {
            view.closure = {
              kind: "loop_boundary",
              seq: event.seq,
              nodeId: event.node_id ?? "",
              detail: message,
            };
          }
        }
        break;
      }
      default:
        break;
    }
  }

  return view;
}

/** Mock 标识必须由事件驱动：只要有一条 mock 事件就认定这次运行是 Mock（Q1 §20）。 */
export function isMockRun(events: RunEvent[]): boolean {
  return events.some((event) => event.mock);
}

/**
 * 收口原因的最后一档（Q9 D104）：模型走 final 时若 `budget.tool_calls` 已达
 * `limits.max_tool_calls`，真实原因是工具预算耗尽，而不是它自己决定回答。
 */
export function resolveClosure(view: RunView, maxToolCalls?: number): ClosureView | null {
  const closure = view.closure;
  if (!closure || closure.kind !== "model_final") return closure;
  if (maxToolCalls && view.budgetToolCalls !== null && view.budgetToolCalls >= maxToolCalls) {
    return { ...closure, kind: "tool_budget", detail: `${closure.detail}（tool_calls=${view.budgetToolCalls}）` };
  }
  return closure;
}
