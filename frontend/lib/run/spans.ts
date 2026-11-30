/**
 * spans 树（Q8 §2.1，纯函数、可单测）。
 *
 * 口径：
 * - 按事件信封的 `span_id` 配对 `node_start`/`node_end`，**不靠 node|attempt 推导**；
 * - `route_decision` 归入其 source span（Q8 D97），不单独成 span；
 * - 循环折叠按 `iteration`（Q8 D92：iteration = 该节点第 n 次执行），组号 = iteration − 1；
 * - 重试嵌套按 `attempt`（同 iteration 内 attempt>1 挂在组里）；
 * - `revision_round` 分组结构预留（S12 前恒 1）；interrupt→resume 之间留"等待审批"空档。
 */

import type { RunEvent } from "@/lib/types.generated";
import type { NodeRunStatus } from "@/lib/run/reducer";

export interface SpanRouteDecision {
  seq: number;
  router: string;
  label: string;
  reason: string | null;
  edgeId: string | null;
  alternatives: string[];
}

export interface Span {
  id: string;
  nodeId: string;
  partId: string;
  partVersion: number;
  attempt: number;
  iteration: number;
  revisionRound: number;
  parentSpanId: string | null;
  startSeq: number;
  endSeq: number;
  startTs: string;
  endTs: string | null;
  status: NodeRunStatus;
  error: string | null;
  durationMs: number | null;
  mock: boolean;
  routeDecisions: SpanRouteDecision[];
}

export interface SpanGroup {
  /** `${nodeId}#${iteration}#${revisionRound}` */
  key: string;
  nodeId: string;
  iteration: number;
  revisionRound: number;
  /** 走环次数（D92：iteration − 1）；0 表示不是循环带进来的。 */
  loopIndex: number;
  spans: Span[];
  startSeq: number;
  endSeq: number;
  status: NodeRunStatus;
  /** 组内是否出现过 attempt>1（重试嵌套）。 */
  retried: boolean;
  maxAttempt: number;
}

export interface AwaitGap {
  afterSeq: number;
  beforeSeq: number;
  nodeId: string;
}

function statusFromEnd(event: RunEvent): NodeRunStatus {
  if (event.status === "skipped") return "skipped";
  if (event.status === "degraded") return "ok";
  return "ok";
}

function decisionOf(event: RunEvent): SpanRouteDecision {
  const payload = event.payload as {
    router?: string;
    label?: string;
    reason?: string | null;
    edge_id?: string | null;
    alternatives?: { label?: string }[];
  };
  return {
    seq: event.seq,
    router: payload.router ?? "",
    label: payload.label ?? "",
    reason: payload.reason ?? null,
    edgeId: payload.edge_id ?? null,
    alternatives: (payload.alternatives ?? []).map((item) => item.label ?? "").filter(Boolean),
  };
}

/**
 * 输出：按 `startSeq` 升序的 span 列表（未结束的 span 也在内，status=running）。
 * 异常：无——未知事件忽略，不抛（事件流可能因取消而不完整）。
 */
export function buildSpans(events: RunEvent[]): Span[] {
  const byId = new Map<string, Span>();
  const ordered = [...events].sort((a, b) => a.seq - b.seq);

  for (const event of ordered) {
    if (event.event === "node_start" && event.span_id) {
      byId.set(event.span_id, {
        id: event.span_id,
        nodeId: event.node_id ?? "",
        partId: event.part_id ?? "",
        partVersion: event.part_version ?? 0,
        attempt: event.attempt,
        iteration: event.iteration,
        revisionRound: event.revision_round,
        parentSpanId: event.parent_span_id ?? null,
        startSeq: event.seq,
        endSeq: event.seq,
        startTs: event.ts,
        endTs: null,
        status: event.attempt > 1 ? "retrying" : "running",
        error: null,
        durationMs: null,
        mock: event.mock,
        routeDecisions: [],
      });
      continue;
    }

    const span = event.span_id ? byId.get(event.span_id) : undefined;
    if (!span) continue;

    if (event.event === "node_end") {
      span.endSeq = event.seq;
      span.endTs = event.ts;
      span.status = statusFromEnd(event);
      span.durationMs = (event.payload as { duration_ms?: number | null }).duration_ms ?? null;
    } else if (event.event === "node_error") {
      span.endSeq = event.seq;
      span.endTs = event.ts;
      const payload = event.payload as { message?: string; error_code?: string };
      span.status =
        event.status === "skipped" ? "skipped" : event.status === "degraded" ? "ok" : "error";
      span.error = payload.message ?? payload.error_code ?? null;
    } else if (event.event === "route_decision") {
      // D97：路由决策归 source span，不单独成 span
      span.routeDecisions.push(decisionOf(event));
      span.endSeq = Math.max(span.endSeq, event.seq);
    } else if (event.event === "interrupt") {
      span.status = "awaiting_input";
    } else if (event.event === "resume") {
      span.status = "running";
    } else {
      span.endSeq = Math.max(span.endSeq, event.seq);
    }
  }

  return [...byId.values()].sort((a, b) => a.startSeq - b.startSeq);
}

/** 输出：按 (节点, iteration, revision_round) 折叠的组；组内 spans 按 attempt 升序（重试嵌套）。 */
export function groupSpans(spans: Span[]): SpanGroup[] {
  const groups = new Map<string, SpanGroup>();
  for (const span of spans) {
    const key = `${span.nodeId}#${span.iteration}#${span.revisionRound}`;
    const current = groups.get(key);
    if (current) {
      current.spans.push(span);
      current.startSeq = Math.min(current.startSeq, span.startSeq);
      current.endSeq = Math.max(current.endSeq, span.endSeq);
      current.maxAttempt = Math.max(current.maxAttempt, span.attempt);
      current.retried = current.retried || span.attempt > 1;
      if (span.status === "error") current.status = "error";
      else if (span.status !== "ok" && current.status === "ok") current.status = span.status;
      continue;
    }
    groups.set(key, {
      key,
      nodeId: span.nodeId,
      iteration: span.iteration,
      revisionRound: span.revisionRound,
      loopIndex: span.iteration - 1,
      spans: [span],
      startSeq: span.startSeq,
      endSeq: span.endSeq,
      status: span.status,
      retried: span.attempt > 1,
      maxAttempt: span.attempt,
    });
  }
  return [...groups.values()]
    .map((group) => ({ ...group, spans: [...group.spans].sort((a, b) => a.attempt - b.attempt) }))
    .sort((a, b) => a.startSeq - b.startSeq);
}

/**
 * 输出：循环段——**连续的** iteration>1 组归成一段（Q8 §2.1，D92 的 iteration 口径）。
 *
 * react 的 trace 是 agent/tools 交替的，"同节点的连续组"永远只有一组，
 * 所以折叠单位必须是"连续的循环参与段"（可跨节点），否则 react 的循环折不起来。
 */
export interface LoopRun {
  /** 折叠块标识：涉及节点按字典序拼接，如 `agent+tools`。 */
  key: string;
  nodes: string[];
  groups: SpanGroup[];
  fromIteration: number;
  toIteration: number;
}

export function loopRuns(groups: SpanGroup[]): LoopRun[] {
  const runs: LoopRun[] = [];
  let current: SpanGroup[] = [];

  const flush = () => {
    if (current.length > 1) {
      const nodes = [...new Set(current.map((group) => group.nodeId))].sort();
      runs.push({
        key: nodes.join("+"),
        nodes,
        groups: current,
        fromIteration: Math.min(...current.map((group) => group.iteration)),
        toIteration: Math.max(...current.map((group) => group.iteration)),
      });
    }
    current = [];
  };

  for (const group of groups) {
    if (group.loopIndex > 0) current.push(group);
    else flush();
  }
  flush();
  return runs;
}

/** 输出：interrupt→resume 之间的"等待审批"空档（S12 有真实事件后自动生效）。 */
export function awaitGaps(events: RunEvent[]): AwaitGap[] {
  const ordered = [...events].sort((a, b) => a.seq - b.seq);
  const gaps: AwaitGap[] = [];
  let open: { seq: number; nodeId: string } | null = null;
  for (const event of ordered) {
    if (event.event === "interrupt") open = { seq: event.seq, nodeId: event.node_id ?? "" };
    else if (event.event === "resume" && open) {
      gaps.push({ afterSeq: open.seq, beforeSeq: event.seq, nodeId: open.nodeId });
      open = null;
    }
  }
  return gaps;
}
