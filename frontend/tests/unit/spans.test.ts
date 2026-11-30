import { describe, expect, it } from "vitest";

import type { RunEvent } from "@/lib/types.generated";
import { reduceRunView } from "@/lib/run/reducer";
import { awaitGaps, buildSpans, groupSpans, loopRuns } from "@/lib/run/spans";

/** S7 spans 树夹具：手写事件序列，形状与后端 EventBus 一致（span_id 逐次分配）。 */
function event(
  seq: number,
  kind: string,
  partial: Partial<RunEvent> = {},
): RunEvent {
  return {
    run_id: "run_spans",
    seq,
    ts: `2026-11-22T00:00:${String(seq).padStart(2, "0")}Z`,
    span_id: null,
    node_id: null,
    part_id: null,
    part_version: null,
    attempt: 1,
    iteration: 1,
    revision_round: 1,
    parent_span_id: null,
    status: null,
    mock: true,
    payload: {},
    event: kind,
    ...partial,
  } as RunEvent;
}

/** 两轮循环：agent(1)→tools(1)→agent(2 带重试)→finish。 */
const events: RunEvent[] = [
  event(1, "run_start", { payload: { mode: "mock" } }),
  event(2, "node_start", { node_id: "agent", part_id: "model", part_version: 1, span_id: "sp_000000000001" }),
  event(3, "route_decision", {
    node_id: "agent",
    part_id: "model",
    part_version: 1,
    span_id: "sp_000000000001",
    status: "tool",
    payload: {
      router: "next_action@1",
      label: "tool",
      reason: "pending_action.action=tool",
      edge_id: "e_00000002",
      alternatives: [{ label: "final", score: null }],
    },
  }),
  event(4, "node_end", {
    node_id: "agent",
    part_id: "model",
    part_version: 1,
    span_id: "sp_000000000001",
    status: "ok",
    payload: { duration_ms: null, outputs: {} },
  }),
  event(5, "node_start", {
    node_id: "tools",
    part_id: "tool_executor",
    part_version: 1,
    span_id: "sp_000000000002",
  }),
  event(6, "node_end", {
    node_id: "tools",
    part_id: "tool_executor",
    part_version: 1,
    span_id: "sp_000000000002",
    status: "ok",
    payload: { duration_ms: null, outputs: {} },
  }),
  // 第二轮：agent iteration=2，第一次尝试失败后重试
  event(7, "node_start", {
    node_id: "agent",
    part_id: "model",
    part_version: 1,
    span_id: "sp_000000000003",
    iteration: 2,
  }),
  event(8, "node_error", {
    node_id: "agent",
    part_id: "model",
    part_version: 1,
    span_id: "sp_000000000003",
    iteration: 2,
    status: "error",
    payload: { error_code: "INTERNAL", message: "模型输出不可解析", error_policy: "retry" },
  }),
  event(9, "node_start", {
    node_id: "agent",
    part_id: "model",
    part_version: 1,
    span_id: "sp_000000000004",
    iteration: 2,
    attempt: 2,
  }),
  event(10, "route_decision", {
    node_id: "agent",
    part_id: "model",
    part_version: 1,
    span_id: "sp_000000000004",
    iteration: 2,
    attempt: 2,
    status: "final",
    payload: {
      router: "next_action@1",
      label: "final",
      reason: "pending_action.action=final",
      edge_id: "e_00000002",
      alternatives: [{ label: "tool", score: null }],
    },
  }),
  event(11, "node_end", {
    node_id: "agent",
    part_id: "model",
    span_id: "sp_000000000004",
    iteration: 2,
    attempt: 2,
    status: "ok",
    payload: { duration_ms: null, outputs: {} },
  }),
  event(12, "run_end", { status: "completed", payload: { status: "completed", duration_ms: null } }),
];

describe("buildSpans（Q8 §2.1）", () => {
  it("按 span_id 配对，未结束的 span 不合并", () => {
    const spans = buildSpans(events);
    expect(spans.map((span) => span.id)).toEqual([
      "sp_000000000001",
      "sp_000000000002",
      "sp_000000000003",
      "sp_000000000004",
    ]);
    expect(spans[0]).toMatchObject({ nodeId: "agent", startSeq: 2, endSeq: 4, status: "ok" });
    expect(spans[2]).toMatchObject({ status: "error", iteration: 2, attempt: 1 });
    expect(spans[2]?.error).toContain("模型输出不可解析");
  });

  it("route_decision 归入 source span，不单独成 span（D97）", () => {
    const spans = buildSpans(events);
    expect(spans[0]?.routeDecisions).toHaveLength(1);
    expect(spans[0]?.routeDecisions[0]).toEqual({
      seq: 3,
      router: "next_action@1",
      label: "tool",
      reason: "pending_action.action=tool",
      edgeId: "e_00000002",
      alternatives: ["final"],
    });
    expect(spans[3]?.routeDecisions[0]?.label).toBe("final");
    expect(spans.some((span) => span.id.startsWith("route-"))).toBe(false);
  });

  it("Mock 的 durationMs 是 null，不是 0（D80/D84）", () => {
    for (const span of buildSpans(events)) expect(span.durationMs).toBeNull();
  });
});

describe("groupSpans / loopRuns", () => {
  it("循环按 iteration 折叠，组号 = iteration − 1（D92）", () => {
    const groups = groupSpans(buildSpans(events));
    expect(groups.map((group) => `${group.nodeId}#${group.loopIndex}`)).toEqual([
      "agent#0",
      "tools#0",
      "agent#1",
    ]);
    expect(groups[2]?.iteration).toBe(2);
    expect(groups[2]?.spans.map((span) => span.attempt)).toEqual([1, 2]);
  });

  it("重试在同组内按 attempt 嵌套，且组状态取失败的那次", () => {
    const groups = groupSpans(buildSpans(events));
    const retried = groups[2];
    expect(retried?.retried).toBe(true);
    expect(retried?.maxAttempt).toBe(2);
    expect(retried?.status).toBe("error");
    expect(retried?.spans[0]?.status).toBe("error");
    expect(retried?.spans[1]?.status).toBe("ok");
  });

  it("loopRuns 把连续的同节点 iteration>1 组连成一段", () => {
    const spans = buildSpans([
      ...events,
      event(13, "node_start", {
        node_id: "agent",
        part_id: "model",
        span_id: "sp_000000000005",
        iteration: 3,
      }),
    ]);
    const runs = loopRuns(groupSpans(spans));
    expect(runs).toHaveLength(1);
    expect(runs[0]?.key).toBe("agent");
    expect(runs[0]?.groups.map((group) => group.iteration)).toEqual([2, 3]);
  });

  it("interrupt→resume 之间给出等待空档（结构预留，S12 生效）", () => {
    const gaps = awaitGaps([
      event(1, "interrupt", { node_id: "approve", span_id: "sp_x", payload: { interrupt_id: "i1" } }),
      event(9, "resume", { node_id: "approve", span_id: "sp_x", payload: { interrupt_id: "i1" } }),
    ]);
    expect(gaps).toEqual([{ afterSeq: 1, beforeSeq: 9, nodeId: "approve" }]);
  });

  it("空事件流不抛，返回空结构", () => {
    expect(buildSpans([])).toEqual([]);
    expect(groupSpans([])).toEqual([]);
    expect(loopRuns([])).toEqual([]);
    expect(awaitGaps([])).toEqual([]);
  });
});

describe("playhead selector 一致性（V7 / Q8 §2.3）", () => {

  it("playhead=N 与只喂前 N 条事件的归约结果相同", () => {
    for (const limit of [1, 3, 6, 9, 12, 99]) {
      const upto = events.filter((item) => item.seq <= limit);
      expect(reduceRunView(events, limit)).toEqual(reduceRunView(upto, undefined));
    }
  });

  it("播放头回滚后，边活动状态回到该 seq 时应有的样子", () => {
    const afterFinal = reduceRunView(events, undefined);
    const during = reduceRunView(events, 4);
    expect(afterFinal.edges["e_00000002:final"]?.status).toBe("active");
    expect(during.edges["e_00000002:final"]).toBeUndefined();
    expect(during.edges["e_00000002:tool"]?.status).toBe("active");
  });

  it("span 树也随播放头截断（时间线与画布同源）", () => {
    expect(buildSpans(events.filter((item) => item.seq <= 6))).toHaveLength(2);
    expect(buildSpans(events)).toHaveLength(4);
  });
});
