import { describe, expect, it } from "vitest";

import type { ChannelSpec, GraphDocument, JsonSchema, NodeSummary } from "@/lib/types.generated";

const EMPTY_SCHEMA = {} as JsonSchema;
import { canConnect, routesIssues } from "@/lib/graph/validate";
import {
  addEdge,
  addNode,
  connect,
  insertCoreChannels,
  missingCoreChannels,
  newEdgeId,
  newNodeId,
  removeEdge,
  removeNode,
  updateNodeConfig,
} from "@/lib/graph/edit";

const CORE: Record<string, ChannelSpec> = {
  messages: { type: "messages", reducer: "add_messages", scope: "thread", public: true },
  task: { type: "string", reducer: "last_non_none", scope: "run", public: true },
  thread_id: { type: "string", reducer: "last_non_none", scope: "thread", public: false },
  status: { type: "string", reducer: "replace", scope: "run", public: true },
  warnings: { type: "list", reducer: "append", scope: "run", public: true },
};

const MODEL: NodeSummary = {
  id: "model",
  version: 1,
  kind: "node",
  title: "模型决策",
  description: "",
  inputs: { messages: "messages", task: "string" },
  outputs: { pending_action: "object", answer: "string" },
  optional_inputs: { tool_results: "list" },
  capabilities: ["generation"],
  emits: [],
  side_effects: ["llm"],
  config_schema: EMPTY_SCHEMA,
};

const TERMINAL: NodeSummary = {
  ...MODEL,
  id: "terminal",
  title: "最终输出",
  inputs: { answer: "string" },
  outputs: { status: "string" },
  optional_inputs: { warnings: "list" },
  capabilities: ["terminal"],
  side_effects: [],
};

function doc(): GraphDocument {
  return {
    schema_version: 1,
    graph_id: "edit-unit",
    revision: 1,
    label: "编辑单测",
    state: { channels: { ...CORE } },
    nodes: [{ id: "finish", part: "terminal", version: 1, config: {} }],
    edges: [
      { id: "e_00000001", source: "__start__", target: "finish" },
      { id: "e_00000002", source: "finish", target: "__end__" },
    ],
    interrupts: {},
    packs: [],
    requires_output_guard: false,
    ui: { layout: {} },
    limits: { max_steps: 24, node_timeout_s: 60, max_nodes: 32, max_parallel: 4, max_tool_calls: 8 },
  };
}

const catalog = {
  nodes: [MODEL, TERMINAL],
  routers: [
    {
      id: "next_action",
      version: 1,
      kind: "router" as const,
      title: "下一步动作",
      description: "",
      labels: ["final", "tool"],
      config_schema: null,
    },
  ],
  standardChannels: {
    pending_action: { type: "object", reducer: "replace", scope: "run", public: true },
    tool_results: { type: "list", reducer: "append", scope: "run", public: true },
    answer: { type: "string", reducer: "last_non_none", scope: "run", public: true },
  } as Record<string, ChannelSpec>,
};

describe("edit.ts 纯函数", () => {
  it("newEdgeId 满足 e_<8hex>，newNodeId 满足节点 id 正则且不重复", () => {
    expect(newEdgeId()).toMatch(/^e_[0-9a-f]{8}$/);
    const first = newNodeId("tool_executor", []);
    expect(first).toMatch(/^[a-z][a-z0-9_]*$/);
    expect(newNodeId("tool_executor", [{ id: first, part: "tool_executor", config: {} }])).not.toBe(
      first,
    );
  });

  it("addNode 不改原文档，removeNode 连带清掉引用边", () => {
    const original = doc();
    const { document: added, nodeId } = addNode(original, "model");
    expect(original.nodes).toHaveLength(1);
    expect(added.nodes).toHaveLength(2);
    const withEdge = addEdge(added, connect(added, { source: nodeId, target: "finish" }));
    expect(withEdge.edges).toHaveLength(3);
    const removed = removeNode(withEdge, nodeId);
    expect(removed.nodes).toHaveLength(1);
    expect(removed.edges).toHaveLength(2);
  });

  it("removeEdge 按 id 删除，不依赖索引（Q1 D30）", () => {
    const next = removeEdge(doc(), "e_00000002");
    expect(next.edges.map((edge) => edge.id)).toEqual(["e_00000001"]);
  });

  it("addEdge 拒绝重复 id 与非法 id", () => {
    expect(() => addEdge(doc(), { id: "e_00000001", source: "finish", target: "__end__" })).toThrow(
      /重复/,
    );
    expect(() => addEdge(doc(), { id: "edge-9", source: "finish", target: "__end__" })).toThrow(
      /e_<8hex>/,
    );
  });

  it("updateNodeConfig 合并补丁而不是覆盖整份 config", () => {
    const base = doc();
    const one = updateNodeConfig(base, "finish", { include_warnings: true });
    const two = updateNodeConfig(one, "finish", { extra: 1 });
    expect(two.nodes[0].config).toEqual({ include_warnings: true, extra: 1 });
  });

  it("insertCoreChannels 写入文档自身，可被 missingCoreChannels 检出", () => {
    const stripped = removeEdge(
      { ...doc(), state: { channels: { task: CORE.task, messages: CORE.messages } } },
      "e_00000001",
    );
    expect(missingCoreChannels(stripped, CORE).sort()).toEqual([
      "status",
      "thread_id",
      "warnings",
    ]);
    const fixed = insertCoreChannels(stripped, CORE);
    expect(missingCoreChannels(fixed, CORE)).toEqual([]);
    expect(fixed.state.channels.messages).toEqual(CORE.messages);
  });
});

describe("validate.ts 连线规则", () => {
  const withModel = addNode(doc(), "model").document;
  const modelId = withModel.nodes[1].id;

  it("同名字段可连", () => {
    const verdict = canConnect(
      withModel,
      catalog,
      { source: modelId, sourceHandle: "answer", target: "finish", targetHandle: "answer" },
    );
    expect(verdict).toEqual({ ok: true, reason: null });
  });

  it("object → string 被拒且给出可读原因", () => {
    const verdict = canConnect(
      withModel,
      catalog,
      {
        source: modelId,
        sourceHandle: "pending_action",
        target: "finish",
        targetHandle: "answer",
      },
    );
    expect(verdict.ok).toBe(false);
    expect(verdict.reason).toContain("类型不匹配");
  });

  it("锚点方向与自连被拒", () => {
    expect(
      canConnect(withModel, catalog, {
        source: "__end__",
        sourceHandle: "anchor",
        target: modelId,
        targetHandle: "answer",
      }).reason,
    ).toContain("终点");
    expect(
      canConnect(withModel, catalog, {
        source: modelId,
        sourceHandle: "answer",
        target: "__start__",
        targetHandle: "anchor",
      }).reason,
    ).toContain("起点");
    expect(
      canConnect(withModel, catalog, {
        source: modelId,
        sourceHandle: "answer",
        target: modelId,
        targetHandle: "task",
      }).reason,
    ).toBe("不能连到自己");
  });

  it("start → 节点 允许（S4 连线可从起点出发）", () => {
    expect(
      canConnect(withModel, catalog, {
        source: "__start__",
        sourceHandle: "anchor",
        target: modelId,
        targetHandle: "task",
      }),
    ).toEqual({ ok: true, reason: null });
  });

  it("routes 与 labels 的缺失/多余分别报告（D48 前端提示）", () => {
    const partial = addEdge(withModel, {
      id: newEdgeId(),
      source: modelId,
      target: null,
      router: "next_action",
      routes: { tool: "finish", retry: "finish" },
    });
    const issues = routesIssues(partial, catalog);
    expect(issues).toHaveLength(1);
    expect(issues[0].missing).toEqual(["final"]);
    expect(issues[0].extra).toEqual(["retry"]);
  });
});
