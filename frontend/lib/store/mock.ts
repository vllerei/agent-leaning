import { create } from "zustand";

/**
 * Mock 面板的状态（Q14 §1.3 F5 + Q15 §1.1 D161）。
 *
 * 这里只攒**运行请求**要用的 `mock_script`：分支指定、故障注入、节奏、脚本原文都是
 * "这一次怎么跑"的输入，不是图定义的一部分，所以不进编辑器文档、不参与 dirty/保存。
 * 覆盖率不在这里——那是跑完之后从 trace 读出来的事实（`coverage-panel` 自己取）。
 *
 * `revision` 是给脚本编辑器做双向同步用的：表单每改一次就 +1，编辑器据此知道
 * "外面的世界变了"，但只有在用户没有本地未应用改动时才真的重写文本。
 */

export interface MockNodeAction {
  action: "tool" | "final" | "text";
  // 生成的契约类型里这些可空（后端 `str | None`），载入场景/脚本时要接得住 null
  tool?: string | null;
  args?: Record<string, unknown> | null;
  text?: string | null;
}

export type FaultMode =
  | "raise"
  | "timeout"
  | "empty"
  | "malformed"
  | "partial"
  | "slow"
  | "resume";

export interface FaultSpec {
  target: string;
  mode: FaultMode;
  /** 1-based；后端有默认值 1，所以从存档/脚本读回来时可能没写这一键。 */
  at_call?: number;
  error?: string | null;
  answers?: unknown[] | null;
  delay_ms?: number | null;
}

/** 脚本编辑器/场景存档回来的形状（后端 `MockScript` 的可子集）。 */
export interface MockScriptDraft {
  nodes?: Record<string, MockNodeAction>;
  faults?: FaultSpec[];
  pacing_ms?: number;
}

export interface MockState {
  nodes: Record<string, MockNodeAction>;
  faults: FaultSpec[];
  /** Mock 节点事件间隔（Q8 D98）：以前挂在页面 state，编辑器要显示它就得有个家。 */
  pacingMs: number;
  revision: number;

  setNodeAction: (nodeId: string, action: MockNodeAction | null) => void;
  setFaults: (faults: FaultSpec[]) => void;
  setPacingMs: (value: number) => void;
  /** 用一份脚本整体替换当前覆盖（编辑器应用、场景载入都走这里）。 */
  applyScript: (script: MockScriptDraft) => void;
  reset: () => void;
}

export const useMockStore = create<MockState>((set) => ({
  nodes: {},
  faults: [],
  pacingMs: 0,
  revision: 0,

  setNodeAction: (nodeId, action) =>
    set((state) => {
      const nodes = { ...state.nodes };
      if (action === null) delete nodes[nodeId];
      else nodes[nodeId] = action;
      return { nodes, revision: state.revision + 1 };
    }),

  setFaults: (faults) => set((state) => ({ faults, revision: state.revision + 1 })),

  setPacingMs: (value) =>
    set((state) => ({ pacingMs: Math.min(5000, Math.max(0, Math.round(value) || 0)), revision: state.revision + 1 })),

  applyScript: (script) =>
    set((state) => ({
      nodes: script.nodes ?? {},
      faults: script.faults ?? [],
      pacingMs: Math.min(5000, Math.max(0, script.pacing_ms ?? 0)),
      revision: state.revision + 1,
    })),

  reset: () => set({ nodes: {}, faults: [], pacingMs: 0, revision: 0 }),
}));

/**
 * 输出：给 `POST /run` 的 `mock_script`；没有任何覆盖时返回 undefined。
 *
 * 空对象也要发过去的话，后端会把它当成一次真实覆盖（`nodes: {}`），
 * 场景哈希就跟着变了——trace 会因此和"没开面板"的那次不一样，这是不该发生的差异。
 */
export function buildMockScript(
  state: Pick<MockState, "nodes" | "faults" | "pacingMs">,
): Record<string, unknown> | undefined {
  const body: Record<string, unknown> = {};
  if (Object.keys(state.nodes).length > 0) body.nodes = state.nodes;
  if (state.faults.length > 0) body.faults = state.faults;
  if (state.pacingMs > 0) body.pacing_ms = state.pacingMs;
  return Object.keys(body).length > 0 ? body : undefined;
}

/** 输出：当前覆盖的脚本原文（编辑器与场景存档共用同一份序列化，避免两个口径）。 */
export function mockScriptText(
  state: Pick<MockState, "nodes" | "faults" | "pacingMs">,
): string {
  const body: Record<string, unknown> = {
    nodes: state.nodes,
    faults: state.faults,
    pacing_ms: state.pacingMs,
  };
  return JSON.stringify(body, null, 2);
}
