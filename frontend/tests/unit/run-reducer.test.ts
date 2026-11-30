import { describe, expect, it } from "vitest";

import type { RunEvent } from "@/lib/types.generated";
import { reduceRunView, isMockRun, resolveClosure } from "@/lib/run/reducer";

function event(partial: Partial<RunEvent> & Pick<RunEvent, "seq" | "event">): RunEvent {
  return {
    run_id: "run_test",
    ts: "2026-11-22T00:00:00Z",
    attempt: 1,
    iteration: 1,
    revision_round: 1,
    mock: true,
    payload: {},
    ...partial,
  } as RunEvent;
}

describe("reduceRunView", () => {
  const events: RunEvent[] = [
    event({ seq: 1, event: "run_start", payload: { mode: "mock" } }),
    event({
      seq: 2,
      event: "node_start",
      node_id: "agent",
      part_id: "model",
      part_version: 1,
      span_id: "sp_000000000001",
    }),
    event({
      seq: 3,
      event: "state_delta",
      node_id: "agent",
      span_id: "sp_000000000001",
      payload: {
        changes: { pending_action: { before: null, after: { action: "tool" }, writer: "agent" } },
        truncated: false,
      },
    }),
    event({
      seq: 4,
      event: "node_end",
      node_id: "agent",
      status: "ok",
      span_id: "sp_000000000001",
      payload: { duration_ms: null, outputs: { pending_action: {} } },
    }),
    event({ seq: 5, event: "tool_call", node_id: "tools", payload: { call_id: "call_1", tool: "echo", args: {} } }),
    event({
      seq: 6,
      event: "tool_result",
      node_id: "tools",
      status: "error",
      payload: { call_id: "call_1", tool: "echo", ok: false, result: null, error: "TOOL_DENIED", duration_ms: null },
    }),
    event({ seq: 7, event: "node_error", node_id: "tools", status: "skipped", payload: { message: "skipped" } }),
    event({ seq: 8, event: "run_end", status: "completed", payload: { status: "completed", duration_ms: null, warning_count: 1 } }),
  ];

  it("按事件推导节点状态", () => {
    const view = reduceRunView(events);
    expect(view.nodes.agent?.status).toBe("ok");
    expect(view.nodes.agent?.durationMs).toBeNull();
    expect(view.nodes.agent?.toolCalls).toBe(0);
    expect(view.nodes.tools?.status).toBe("skipped");
    expect(view.nodes.tools?.toolCalls).toBe(1);
    expect(view.status).toBe("completed");
    expect(view.mock).toBe(true);
    expect(isMockRun(events)).toBe(true);
  });

  it("playhead 截断到第 N 条", () => {
    const view = reduceRunView(events, 4);
    expect(view.nodes.agent?.status).toBe("ok");
    expect(view.nodes.tools).toBeUndefined();
    expect(view.lastSeq).toBe(4);
    expect(view.status).toBe("running");
  });

  it("state_delta 累积成 diff 列表并保留写入者", () => {
    const view = reduceRunView(events);
    expect(view.stateDeltas).toHaveLength(1);
    expect(view.stateDeltas[0]?.channel).toBe("pending_action");
    expect(view.stateDeltas[0]?.writer).toBe("agent");
    expect(view.stateDeltas[0]?.truncated).toBe(false);
  });

  it("tool_result 按 call_id 回填", () => {
    const view = reduceRunView(events);
    expect(view.tools).toHaveLength(1);
    expect(view.tools[0]?.ok).toBe(false);
    expect(view.tools[0]?.error).toBe("TOOL_DENIED");
  });

  it("重试事件用 retrying，interrupt 用 awaiting_input", () => {
    const retry = reduceRunView([
      event({ seq: 1, event: "node_start", node_id: "agent" }),
      event({ seq: 2, event: "node_error", node_id: "agent", status: "error", payload: { message: "x" } }),
      event({ seq: 3, event: "node_start", node_id: "agent", attempt: 2 }),
    ]);
    expect(retry.nodes.agent?.status).toBe("retrying");
    expect(retry.nodes.agent?.attempt).toBe(2);

    const interrupted = reduceRunView([
      event({ seq: 1, event: "interrupt", node_id: "approve", payload: { interrupt_id: "int_000000000001" } }),
    ]);
    expect(interrupted.nodes.approve?.status).toBe("awaiting_input");
  });

  it("未触达的节点不在视图里（保持画布 idle 样式）", () => {
    const view = reduceRunView([event({ seq: 1, event: "run_start" })]);
    expect(view.nodes).toEqual({});
    expect(view.warnings).toEqual([]);
  });

  it("warning 事件被收集", () => {
    const view = reduceRunView([
      event({ seq: 1, event: "log", status: "warning", payload: { level: "warning", message: "降级" } }),
    ]);
    expect(view.warnings).toEqual(["降级"]);
  });

  it("重复事件与乱序输入都不破坏 seq 单调视图", () => {
    const duplicated = [...events, events[3]!, events[1]!];
    const view = reduceRunView(duplicated);
    expect(view.lastSeq).toBe(8);
    expect(view.nodes.agent?.status).toBe("ok");
  });
});

describe("route_decision 归约（S6 §3.4 / S8 D96）", () => {
  const decision = (
    seq: number,
    label: string,
    reason: string | null = `pending_action.action=${label}`,
    edgeId: string | null = "e_00000002",
  ) =>
    event({
      seq,
      event: "route_decision",
      node_id: "agent",
      status: label,
      payload: {
        router: "next_action@1",
        label,
        reason,
        edge_id: edgeId,
        alternatives: [{ label: label === "tool" ? "final" : "tool", score: null }],
      },
    });

  it("走到的分支是 active，未走的分支不进入 edges（画布据此灰显）", () => {
    const view = reduceRunView([decision(1, "tool")]);
    expect(view.edges["e_00000002:tool"]).toMatchObject({
      status: "active",
      label: "tool",
      count: 1,
    });
    expect(view.edges["e_00000002:final"]).toBeUndefined();
    expect(view.routeDecisions[0]).toMatchObject({
      nodeId: "agent",
      edgeId: "e_00000002",
      renderKey: "e_00000002:tool",
      router: "next_action@1",
      reason: "pending_action.action=tool",
      scripted: false,
    });
  });

  it("同一节点多次决策：最后一条 active，之前降为 done", () => {
    const view = reduceRunView([decision(1, "tool"), decision(2, "tool"), decision(3, "final")]);
    expect(view.edges["e_00000002:tool"]).toMatchObject({ status: "done", count: 2 });
    expect(view.edges["e_00000002:final"]).toMatchObject({ status: "active", count: 1 });
    expect(view.routeDecisions.map((item) => item.label)).toEqual(["tool", "tool", "final"]);
  });

  it("Mock 脚本指定的分支标 scripted（来自同节点 mock_generated）", () => {
    const view = reduceRunView([
      event({
        seq: 1,
        event: "mock_generated",
        node_id: "agent",
        payload: { source: "scripted", node_id: "agent", seed: "script" },
      }),
      decision(2, "tool"),
    ]);
    expect(view.routeDecisions[0]?.scripted).toBe(true);
  });

  it("事件没带 edge_id 时不编造高亮（旧 trace 回放）", () => {
    const view = reduceRunView([decision(1, "tool", null, null)]);
    expect(view.routeDecisions[0]?.edgeId).toBeNull();
    expect(view.routeDecisions[0]?.renderKey).toBeNull();
    expect(view.routeDecisions[0]?.reason).toBeNull();
    expect(view.edges).toEqual({});
  });

  it("收口原因推导（D104）：final 分支 + 预算耗尽 = tool_budget，边界 log = loop_boundary", () => {
    const finalOnly = reduceRunView([decision(1, "final")]);
    expect(finalOnly.closure?.kind).toBe("model_final");
    expect(resolveClosure({ ...finalOnly, budgetToolCalls: 8 }, 8)?.kind).toBe("tool_budget");
    expect(resolveClosure(finalOnly, 8)?.kind).toBe("model_final");

    const withBoundary = reduceRunView([
      event({
        seq: 2,
        event: "log",
        node_id: "tools",
        status: "warning",
        payload: { level: "warning", message: "循环边 e_00000003 已达 max_iterations=2，改走 finish" },
      }),
    ]);
    expect(withBoundary.closure?.kind).toBe("loop_boundary");
  });
});
