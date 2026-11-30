import { describe, expect, it } from "vitest";

import { sse, FLUSH_BATCH, MAX_RECONNECTS } from "@/lib/sse";

describe("SSE 帧解析", () => {
  it("解析 id/event/data 三行帧", () => {
    const frame = sse.parseFrame('id: 12\nevent: state_delta\ndata: {"seq":12,"event":"state_delta"}');
    expect(frame).toEqual({ id: 12, event: "state_delta", data: '{"seq":12,"event":"state_delta"}' });
  });

  it("心跳注释行不算帧", () => {
    expect(sse.parseFrame(": ping")).toBeNull();
  });

  it("多行 data 拼接（NDJSON 不会被拆坏）", () => {
    const frame = sse.parseFrame("event: log\ndata: {\"a\":\ndata: 1}");
    expect(frame?.data).toBe('{"a":1}');
    expect(sse.decode("event: log\ndata: {\"a\":1}")).toBeNull(); // 缺 run_id/seq 的裸片段被丢弃
  });

  it("data 非法 JSON 时丢弃而不是抛错", () => {
    expect(sse.decode("event: log\ndata: {broken")).toBeNull();
    expect(sse.decode("event: log\ndata: {\"seq\":\"x\"}")).toBeNull();
    expect(sse.decode("id: 3")).toBeNull();
  });

  it("完整事件可解码", () => {
    const payload = {
      run_id: "run_1",
      seq: 4,
      ts: "2026-11-22T00:00:00Z",
      event: "node_end",
      mock: true,
      payload: { duration_ms: null, outputs: {} },
    };
    const decoded = sse.decode(`id: 4\nevent: node_end\ndata: ${JSON.stringify(payload)}`);
    expect(decoded?.seq).toBe(4);
    expect(decoded?.event).toBe("node_end");
    expect(decoded?.mock).toBe(true);
  });

  it("重连与批处理常量按 Q1 §8 固定", () => {
    expect(MAX_RECONNECTS).toBe(3);
    expect(FLUSH_BATCH).toBe(50);
  });
});
