import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";

import {
  ROW_HEIGHT,
  RunTimeline,
  shouldCollapseByDefault,
  visibleWindow,
} from "@/components/timeline/run-timeline";
import type { RunEvent } from "@/lib/types.generated";
import { useRunStore } from "@/lib/store/run";

/** V8（Q8 §4.2）：>2000 spans 时虚拟化生效——DOM 行数远小于总行数。 */

function spanEvents(count: number): RunEvent[] {
  const events: RunEvent[] = [
    {
      run_id: "run_virtual",
      seq: 1,
      ts: "2026-11-22T00:00:00Z",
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
      payload: { mode: "mock" },
      event: "run_start",
    } as RunEvent,
  ];
  let seq = 2;
  for (let index = 0; index < count; index += 1) {
    const spanId = `sp_${String(index + 1).padStart(12, "0")}`;
    events.push({
      ...events[0]!,
      seq: seq++,
      span_id: spanId,
      node_id: `n${index}`,
      part_id: "model",
      part_version: 1,
      event: "node_start",
      status: "running",
      payload: { inputs: {} },
    } as RunEvent);
    events.push({
      ...events[0]!,
      seq: seq++,
      span_id: spanId,
      node_id: `n${index}`,
      part_id: "model",
      part_version: 1,
      event: "node_end",
      status: "ok",
      payload: { duration_ms: null, outputs: {} },
    } as RunEvent);
  }
  events.push({
    ...events[0]!,
    seq,
    event: "run_end",
    status: "completed",
    payload: { status: "completed", duration_ms: null, warning_count: 0 },
  } as RunEvent);
  return events;
}

/** D110：矮屏（jsdom 768）默认折叠，测试要看得进行就先展开。 */
function expandTimeline() {
  const toggle = screen.getByTestId("timeline-toggle");
  if (toggle.textContent?.includes("展开")) fireEvent.click(toggle);
}

function seed(count: number) {
  const events = spanEvents(count);
  const lastSeq = events[events.length - 1]!.seq;
  useRunStore.setState({
    runId: "run_virtual",
    record: null,
    events,
    lastSeq,
    playhead: lastSeq,
    status: "completed",
    connection: "closed",
    droppedEvents: 0,
    playing: false,
    speed: 1,
  });
  return lastSeq;
}

afterEach(() => {
  cleanup();
  useRunStore.getState().reset();
});

describe("visibleWindow（Q8 §2.2 虚拟化阈值）", () => {
  it("未超阈值时返回全量", () => {
    expect(visibleWindow(500, 0, 200)).toEqual([0, 500]);
    expect(visibleWindow(2000, 0, 200)).toEqual([0, 2000]);
  });

  it("超阈值时只给视口窗口（含前后缓冲）", () => {
    const [start, end] = visibleWindow(4002, 30_000, 200);
    expect(start).toBe(990);
    expect(end - start).toBeLessThan(40);
    expect(end).toBeLessThan(4002);
  });
});

describe("RunTimeline", () => {
  it(">2000 spans 时 DOM 只渲染窗口内的行，但总高度按全量算", () => {
    seed(1400); // 1400 组 ×（1 表头 + 1 span）= 2800 行 > 2000 阈值
    const { container } = render(<RunTimeline onSelectNode={() => undefined} />);
    expandTimeline();
    const rows = container.querySelectorAll('[data-testid="timeline-line"]');
    const total = screen.getByTestId("timeline-canvas") as HTMLElement;
    expect(rows.length).toBeGreaterThan(10);
    expect(rows.length).toBeLessThan(60);
    expect(parseInt(total.style.height, 10)).toBeGreaterThan(2000 * ROW_HEIGHT);
  });

  it("未超阈值时全部渲染（不为了虚拟化牺牲可读性）", () => {
    seed(6);
    const { container } = render(<RunTimeline onSelectNode={() => undefined} />);
    expandTimeline();
    expect(container.querySelectorAll('[data-testid="timeline-line"]')).toHaveLength(12);
  });

  it("拖动播放头只改 store，不改事件序列（画布回滚由 selector 负责）", () => {
    const lastSeq = seed(3);
    render(<RunTimeline onSelectNode={() => undefined} />);
    expandTimeline();
    const scrubber = screen.getByTestId("timeline-scrubber") as HTMLInputElement;
    fireEvent.change(scrubber, { target: { value: "1" } });
    expect(useRunStore.getState().playhead).toBe(1);
    expect(useRunStore.getState().events).toHaveLength(lastSeq);
    expect(screen.getByTestId("timeline-playhead-label").textContent).toContain("playhead 1/");
  });

  it("键盘 Space 播放、→ 单步（§2.3）；手动步退即退出 live 跟随（D105）", () => {
    seed(3);
    render(<RunTimeline onSelectNode={() => undefined} />);
    const before = useRunStore.getState().playhead;
    fireEvent.keyDown(window, { key: "ArrowLeft" });
    expect(useRunStore.getState().playhead).toBe(before - 1);
    fireEvent.keyDown(window, { code: "Space", key: " " });
    expect(useRunStore.getState().playing).toBe(true);
    fireEvent.keyDown(window, { code: "Space", key: " " });
    expect(useRunStore.getState().playing).toBe(false);
  });

  it("手动步退即退出 live 跟随，「回到 live」恢复（Q9 D105）", () => {
    seed(4);
    render(<RunTimeline onSelectNode={() => undefined} />);
    expect(useRunStore.getState().following).toBe(true);
    fireEvent.click(screen.getByTestId("timeline-step-back"));
    expect(useRunStore.getState().following).toBe(false);
    const parked = useRunStore.getState().playhead;
    // 手动态下新事件不再把播放头拽走
    fireEvent.click(screen.getByTestId("timeline-step-back"));
    useRunStore.getState().appendEvents([]);
    expect(useRunStore.getState().playhead).toBe(Math.max(parked - 1, 0));
    fireEvent.click(screen.getByTestId("timeline-follow"));
    expect(useRunStore.getState().following).toBe(true);
    expect(useRunStore.getState().playhead).toBe(useRunStore.getState().lastSeq);
  });

  it("默认折叠规则（Q9 D110）：矮屏折叠，够高才展开", () => {
    expect(shouldCollapseByDefault(720)).toBe(true);
    expect(shouldCollapseByDefault(899)).toBe(true);
    expect(shouldCollapseByDefault(1050)).toBe(false);
  });

  it("收口原因进时间线（Q9 D104）", () => {
    seed(3);
    const { rerender } = render(<RunTimeline onSelectNode={() => undefined} />);
    expandTimeline();
    expect(screen.queryByTestId("run-closure")).toBeNull();
    rerender(
      <RunTimeline
        onSelectNode={() => undefined}
        closure={{ kind: "loop_boundary", seq: 9, nodeId: "tools", detail: "已达上限" }}
      />,
    );
    expect(screen.getByTestId("run-closure").textContent).toContain("达到循环上限");
    rerender(
      <RunTimeline
        onSelectNode={() => undefined}
        closure={{ kind: "tool_budget", seq: 9, nodeId: "agent", detail: "tool_calls=8" }}
      />,
    );
    expect(screen.getByTestId("run-closure").textContent).toContain("工具调用达上限");
  });

  it("空运行不崩，给出下一步提示", () => {
    useRunStore.getState().reset();
    render(<RunTimeline onSelectNode={() => undefined} />);
    expandTimeline();
    expect(screen.getByTestId("run-timeline")).toBeInTheDocument();
    expect(screen.getByTestId("timeline-rows").textContent).toContain("运行后这里显示");
  });
});
