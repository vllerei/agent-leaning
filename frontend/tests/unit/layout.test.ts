import { describe, expect, it } from "vitest";

import {
  layoutPositions,
  NODE_HEIGHT,
  NODE_WIDTH,
  withLayout,
} from "@/lib/graph/layout";
import type { GraphDocument } from "@/lib/types.generated";

function baseDocument(overrides: Partial<GraphDocument> = {}): GraphDocument {
  const document: GraphDocument = {
    schema_version: 1,
    graph_id: "layout-unit",
    revision: 1,
    label: "布局单测",
    state: { channels: {} },
    context: {},
    nodes: [
      { id: "agent", part: "model", version: 1, config: {} },
      { id: "tools", part: "tool_executor", version: 1, config: {} },
      { id: "finish", part: "terminal", version: 1, config: {} },
    ],
    edges: [
      { id: "e_00000001", source: "__start__", target: "agent" },
      {
        id: "e_00000002",
        source: "agent",
        router: "next_action",
        routes: { tool: "tools", final: "finish" },
      },
      {
        id: "e_00000003",
        source: "tools",
        target: "agent",
        loop: { max_iterations: 8, counter: "budget.tool_calls" },
      },
      { id: "e_00000004", source: "finish", target: "__end__" },
    ],
    interrupts: {},
    packs: [],
    requires_output_guard: false,
    ui: { layout: {} },
    limits: {
      max_steps: 24,
      node_timeout_s: 60,
      max_nodes: 32,
      max_parallel: 4,
      max_tool_calls: 8,
    },
  };
  return { ...document, ...overrides };
}

describe("layoutPositions", () => {
  it("空 layout 时产出全部节点的非空有限坐标", () => {
    const positions = layoutPositions(baseDocument());
    expect(Object.keys(positions).sort()).toEqual(["agent", "finish", "tools"]);
    for (const point of Object.values(positions)) {
      expect(Number.isFinite(point.x)).toBe(true);
      expect(Number.isFinite(point.y)).toBe(true);
    }
    // 条件边与回边都必须参与布局，agent 与 tools 不应重合
    expect(positions.agent.x).not.toBe(positions.tools.x);
  });

  it("已保存 layout 原样返回，不被自动布局覆盖", () => {
    const saved: Record<string, [number, number]> = {
      agent: [10, 20],
      tools: [300, 40],
      finish: [600, 80],
    };
    expect(layoutPositions(baseDocument({ ui: { layout: saved } }))).toEqual({
      agent: { x: 10, y: 20 },
      tools: { x: 300, y: 40 },
      finish: { x: 600, y: 80 },
    });
  });

  it("layout 部分缺失时缺失节点仍拿到坐标", () => {
    const positions = layoutPositions(baseDocument({ ui: { layout: { agent: [7, 9] } } }));
    expect(positions.agent).toEqual({ x: 7, y: 9 });
    expect(Number.isFinite(positions.tools.x)).toBe(true);
  });

  it("withLayout 写回全部节点并保留其他 ui 字段", () => {
    const document = baseDocument({ ui: { layout: {}, template_id: "react" } });
    const updated = withLayout(document, {
      agent: { x: 1, y: 2 },
      tools: { x: NODE_WIDTH, y: NODE_HEIGHT },
    });
    expect(updated.ui?.layout).toEqual({ agent: [1, 2], finish: [0, 0], tools: [264, 148] });
    expect(updated.ui?.template_id).toBe("react");
  });
});
