import { describe, expect, it } from "vitest";

import {
  addEdge,
  listEdges,
  toConditionalEdge,
  toStaticEdge,
  updateEdge,
} from "@/lib/graph/edit";
import { edgeHealthCheck, expectedRenderKeys } from "@/lib/graph/edges";
import type { GraphDocument } from "@/lib/types.generated";

/** Q9 D103（条件边编辑）与 D107/D108（渲染 key 与自检）。 */

function doc(): GraphDocument {
  const base = {
    schema_version: 1,
    graph_id: "edge-edit",
    revision: 1,
    label: "边编辑",
    state: { channels: {} },
    context: {},
    nodes: [
      { id: "agent", part: "model", version: 1, config: {} },
      { id: "tools", part: "tool_executor", version: 1, config: {} },
      { id: "finish", part: "terminal", version: 1, config: {} },
    ],
    edges: [
      { id: "e_00000001", source: "__start__", target: "agent" },
      { id: "e_00000002", source: "agent", target: "tools" },
      { id: "e_00000003", source: "tools", target: "finish" },
    ],
    interrupts: {},
    packs: [],
    requires_output_guard: false,
    ui: { layout: {} },
    limits: {},
  };
  return base as unknown as GraphDocument;
}

describe("条件边编辑（D103）", () => {
  it("转条件边：labels 全部落好默认目标，target 清空", () => {
    const next = toConditionalEdge(doc(), "e_00000002", "next_action", ["tool", "final"]);
    const edge = listEdges(next).find((item) => item.id === "e_00000002");
    expect(edge?.router).toBe("next_action");
    expect(edge?.target).toBeNull();
    // 默认把每个 label 指向原 target，用户再逐个改（不是替用户猜目标）
    expect(edge?.routes).toEqual({ tool: "tools", final: "tools" });
  });

  it("删一个分支后路由不完整（可保存草稿，校验层会拒运行）", () => {
    const conditional = toConditionalEdge(doc(), "e_00000002", "next_action", ["tool", "final"]);
    const trimmed = updateEdge(conditional, "e_00000002", { routes: { tool: "tools" } });
    const edge = listEdges(trimmed).find((item) => item.id === "e_00000002");
    expect(Object.keys(edge?.routes ?? {})).toEqual(["tool"]);
  });

  it("退回静态边：用第一个分支目标", () => {
    const conditional = toConditionalEdge(doc(), "e_00000002", "next_action", ["tool", "final"]);
    const back = toStaticEdge(conditional, "e_00000002");
    const edge = listEdges(back).find((item) => item.id === "e_00000002");
    expect(edge?.router).toBeNull();
    expect(edge?.routes).toBeNull();
    expect(edge?.target).toBe("tools");
  });

  it("编辑不改变其它边，也不产生重复 id", () => {
    const next = toConditionalEdge(doc(), "e_00000002", "next_action", ["tool"]);
    expect(listEdges(next).map((edge) => edge.id)).toEqual([
      "e_00000001",
      "e_00000002",
      "e_00000003",
    ]);
  });
});

describe("边渲染自检（D107 / D108，U11）", () => {
  const conditional = toConditionalEdge(doc(), "e_00000002", "next_action", ["tool", "final"]);

  it("expectedRenderKeys 把条件边按分支展开，其余用文档 id", () => {
    expect(expectedRenderKeys(conditional)).toEqual([
      "e_00000001",
      "e_00000002:tool",
      "e_00000002:final",
      "e_00000003",
    ]);
  });

  it("渲染一致时 ok", () => {
    const keys = expectedRenderKeys(conditional);
    expect(edgeHealthCheck(conditional, keys).ok).toBe(true);
  });

  it("少渲染分支边 → 报缺失（正是 Q8 那次「边层整块为空」的探测手段）", () => {
    const health = edgeHealthCheck(conditional, ["e_00000001", "e_00000002:tool", "e_00000003"]);
    expect(health.ok).toBe(false);
    expect(health.missing).toEqual(["e_00000002:final"]);
    expect(health.extra).toEqual([]);
  });

  it("多渲染幽灵边 → 报多余", () => {
    const health = edgeHealthCheck(conditional, [
      ...expectedRenderKeys(conditional),
      "e_ghost",
    ]);
    expect(health.ok).toBe(false);
    expect(health.extra).toEqual(["e_ghost"]);
  });

  it("文档为空不抛", () => {
    expect(expectedRenderKeys(null)).toEqual([]);
    expect(edgeHealthCheck(undefined, []).ok).toBe(true);
  });

  it("addEdge 仍守 id 形状与唯一性", () => {
    const base = doc();
    expect(() =>
      addEdge(base, { id: "bad", source: "agent", target: "finish" } as never),
    ).toThrow(/e_<8hex>/);
    expect(() =>
      addEdge(base, { id: "e_00000002", source: "agent", target: "finish" } as never),
    ).toThrow(/重复/);
  });
});
