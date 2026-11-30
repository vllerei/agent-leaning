import { beforeEach, describe, expect, it } from "vitest";

import type { RunEvent } from "@/lib/types.generated";
import { useRunStore } from "@/lib/store/run";

/**
 * S12 的 store 侧口径：现场来自 `interrupt` 事件，`resume` 一到就清，
 * `run_end`（取消/失败）也必须清——留着一个醒不过来的表单比没有更糟。
 */

function event(partial: Partial<RunEvent> & Pick<RunEvent, "seq" | "event">): RunEvent {
  return {
    run_id: "run_test",
    ts: "2026-11-23T00:00:00Z",
    attempt: 1,
    iteration: 1,
    revision_round: 1,
    mock: true,
    payload: {},
    ...partial,
  } as RunEvent;
}

const interruptPayload = {
  interrupt_id: "run_test#1",
  node_id: "approve",
  schema: "approval_decision",
  schema_definition: {
    type: "object",
    required: ["decision"],
    properties: { decision: { enum: ["approved", "rejected"] }, note: { type: ["string", "null"] } },
  },
  payload: { question: "允许执行这一步？", decision_options: ["approved", "rejected"] },
};

function store() {
  return useRunStore.getState();
}

describe("run store 的审批现场", () => {
  beforeEach(() => {
    useRunStore.getState().reset();
    useRunStore.getState().setRun({
      run_id: "run_test",
      graph_id: "g",
      revision: 1,
      config_hash: "h",
      state_schema_hash: "s",
      parts_versions: {},
      mode: "mock",
      scenario_hash: "sc",
      trace_hash: null,
      status: "running",
      pinned: false,
      created_at: "2026-11-23T00:00:00Z",
      updated_at: "2026-11-23T00:00:00Z",
    } as never);
  });

  it("interrupt 事件把现场与状态一起带进来", () => {
    store().appendEvents([
      event({ seq: 1, event: "run_start", payload: { mode: "mock" } }),
      event({ seq: 2, event: "interrupt", node_id: "approve", payload: interruptPayload }),
    ]);

    expect(store().status).toBe("awaiting_input");
    expect(store().pendingInterrupt?.interrupt_id).toBe("run_test#1");
    expect(store().pendingInterrupt?.node_id).toBe("approve");
    expect(store().pendingInterrupt?.schema_definition).toMatchObject({ required: ["decision"] });
    expect(store().pendingInterrupt?.payload).toMatchObject({ question: "允许执行这一步？" });
  });

  it("resume 一到就清现场，状态回到 running", () => {
    store().appendEvents([event({ seq: 1, event: "interrupt", payload: interruptPayload })]);
    store().appendEvents([
      event({
        seq: 2,
        event: "resume",
        node_id: "approve",
        payload: { interrupt_id: "run_test#1", decision: { decision: "approved" } },
      }),
    ]);

    expect(store().pendingInterrupt).toBeNull();
    expect(store().status).toBe("running");
  });

  it("停在审批时收到 run_end（取消）不留旧现场", () => {
    store().appendEvents([event({ seq: 1, event: "interrupt", payload: interruptPayload })]);
    store().appendEvents([
      event({ seq: 2, event: "run_end", payload: { status: "cancelled", warning_count: 0 } }),
    ]);

    expect(store().pendingInterrupt).toBeNull();
    expect(store().status).toBe("cancelled");
  });

  it("载荷缺 interrupt_id 不当作现场（不给半截表单）", () => {
    store().appendEvents([
      event({ seq: 1, event: "interrupt", payload: { node_id: "approve", payload: {} } }),
    ]);

    expect(store().pendingInterrupt).toBeNull();
  });
});
