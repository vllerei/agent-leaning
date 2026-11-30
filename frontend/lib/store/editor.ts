/**
 * Editor Store（Q5 §9.2；Q1 §6.1；D67 undo 口径）。
 *
 * - `history` / `future` 存**整份 document 快照（含 ui.layout）**，上限 50。
 * - 每次语义编辑 push；**`moveNode` 不 push**（位置变化不构成 undo 点）。
 * - `undo()` 恢复上一快照，位置随之回跳，属预期行为。
 * - `markSaved(revision)` 清 dirty，**不清 history**。
 */

import { create } from "zustand";

import type { ChannelSpec, Diagnostic, GraphDocument } from "@/lib/types.generated";

import {
  HISTORY_LIMIT,
  addEdge as addEdgePure,
  addNode as addNodePure,
  connect,
  deleteNodeConfig as deleteNodeConfigPure,
  insertCoreChannels as insertCoreChannelsPure,
  removeChannel as removeChannelPure,
  replaceNodeConfig as replaceNodeConfigPure,
  removeEdge as removeEdgePure,
  removeNode as removeNodePure,
  setLabel as setLabelPure,
  setPacks as setPacksPure,
  toConditionalEdge as toConditionalEdgePure,
  toStaticEdge as toStaticEdgePure,
  updateEdge as updateEdgePure,
  updateChannel as updateChannelPure,
  updateNodeConfig as updateNodeConfigPure,
  updateNodeTitle as updateNodeTitlePure,
  type ConnectInput,
  type EdgePatch,
} from "@/lib/graph/edit";
import type { Point } from "@/lib/graph/layout";
import { layoutPositions, withLayout } from "@/lib/graph/layout";

export interface EditorState {
  graphId: string | null;
  document: GraphDocument | null;
  savedDocument: GraphDocument | null;
  baseRevision: number | null;
  latestRevision: number | null;
  dirty: boolean;
  simpleMode: boolean;
  positions: Record<string, Point>;
  history: GraphDocument[];
  future: GraphDocument[];
  diagnostics: Diagnostic[];
  /**
   * S13：`validate` 回来的三级生效配置（`{node_id: {config, sources}}`）。
   * 它和 diagnostics 来自同一次校验，所以放一起；不写进文档，也不参与 dirty。
   */
  effectiveConfigs: Record<string, Record<string, unknown>>;
  /**
   * D146：文档**载入那一刻**每个节点的 config 快照，用来区分"用户显式覆盖"与"模板/包预填"。
   * 只跟随 setDocument/loadDraft 更新，编辑配置不会改它。
   */
  configBaseline: Record<string, Record<string, unknown>>;
  validating: boolean;
  conflictRevision: number | null;

  setDocument: (document: GraphDocument, latestRevision?: number) => void;
  /** 把一份外部图当作**未保存草稿**载入（回放页「恢复到画布」，Q10 §2.2）。 */
  loadDraft: (document: GraphDocument, latestRevision?: number) => void;
  markSaved: (revision: number, saved?: GraphDocument) => void;
  setDiagnostics: (diagnostics: Diagnostic[], validating?: boolean) => void;
  setValidating: (validating: boolean) => void;
  setConflict: (currentRevision: number | null) => void;
  toggleSimpleMode: () => void;

  moveNode: (nodeId: string, position: Point) => void;
  addNode: (part: string, options?: { title?: string }) => string | null;
  removeNode: (nodeId: string) => void;
  renameNode: (nodeId: string, title: string) => void;
  patchNodeConfig: (nodeId: string, patch: Record<string, unknown>) => void;
  /** S13：恢复默认 = 删掉这个键（不是写默认值）。 */
  deleteNodeConfigKey: (nodeId: string, key: string) => void;
  setEffectiveConfigs: (configs: Record<string, Record<string, unknown>>) => void;
  /** D142：JSON 编辑器整体替换本节点 config（合并语义会把删掉的键留在文档里）。 */
  setNodeConfig: (nodeId: string, config: Record<string, unknown>) => void;
  setGraphLabel: (label: string) => void;
  /** D128：给图挂包（只写 document.packs 的 slug 列表）。 */
  setPacks: (packs: string[]) => void;
  createEdge: (input: ConnectInput) => void;
  removeEdgeById: (edgeId: string) => void;
  /** 条件边编辑（Q9 D103）：改 router / routes / target 的最小补丁。 */
  patchEdge: (edgeId: string, patch: EdgePatch) => void;
  makeEdgeConditional: (edgeId: string, routerId: string, labels: string[]) => void;
  makeEdgeStatic: (edgeId: string) => void;
  patchChannel: (name: string, patch: Partial<ChannelSpec>) => void;
  deleteChannel: (name: string) => void;
  insertCoreChannels: (coreChannels: Record<string, ChannelSpec>) => void;

  undo: () => void;
  redo: () => void;
  reset: () => void;
}

type EditorData = Pick<
  EditorState,
  | "graphId"
  | "document"
  | "savedDocument"
  | "baseRevision"
  | "latestRevision"
  | "dirty"
  | "simpleMode"
  | "positions"
  | "history"
  | "future"
  | "diagnostics"
  | "effectiveConfigs"
  | "configBaseline"
  | "validating"
  | "conflictRevision"
>;

const EMPTY: EditorData = {
  graphId: null,
  document: null,
  savedDocument: null,
  baseRevision: null,
  latestRevision: null,
  dirty: false,
  simpleMode: true,
  positions: {},
  history: [],
  future: [],
  diagnostics: [],
  effectiveConfigs: {},
  configBaseline: {},
  validating: false,
  conflictRevision: null,
};

function sameContent(left: GraphDocument | null, right: GraphDocument | null): boolean {
  if (!left || !right) return left === right;
  return JSON.stringify(left) === JSON.stringify(right);
}

function commit(
  state: Pick<EditorData, "document" | "history" | "future" | "savedDocument">,
  next: GraphDocument,
): Partial<EditorData> {
  const history = state.document
    ? [...state.history, state.document].slice(-HISTORY_LIMIT)
    : [];
  return {
    document: next,
    history,
    future: [],
    positions: layoutPositions(next),
    dirty: !sameContent(next, state.savedDocument),
  };
}

/** D146：文档载入那一刻的 config 快照——区分"用户覆盖"与"模板/包预填"的唯一依据。 */
function baselineOf(document: GraphDocument): Record<string, Record<string, unknown>> {
  const out: Record<string, Record<string, unknown>> = {};
  for (const node of document.nodes) out[node.id] = { ...node.config };
  return out;
}

export const useEditorStore = create<EditorState>((set, get) => ({
  ...EMPTY,

  setDocument: (document, latestRevision) =>
    set({
      graphId: document.graph_id,
      document,
      savedDocument: document,
      baseRevision: document.revision,
      latestRevision: latestRevision ?? document.revision,
      dirty: false,
      positions: layoutPositions(document),
      history: [],
      future: [],
      conflictRevision: null,
      configBaseline: baselineOf(document),
    }),

  loadDraft: (document, latestRevision) => {
    const state = get();
    // savedDocument 保持为已落库的那一版，PUT 的 base_revision 才是对的；
    // 载入的快照与已存版本不同 → dirty=true，界面必须显出"有未保存修改"。
    const saved = state.savedDocument ?? state.document;
    set({
      graphId: document.graph_id,
      document,
      savedDocument: saved,
      baseRevision: saved?.revision ?? document.revision,
      latestRevision: latestRevision ?? state.latestRevision,
      dirty: !sameContent(document, saved),
      positions: layoutPositions(document),
      configBaseline: baselineOf(document),
    });
  },

  markSaved: (revision, saved) => {
    const current = get().document;
    const persisted = saved ?? (current ? { ...current, revision } : null);
    set({
      document: persisted,
      savedDocument: persisted,
      baseRevision: revision,
      latestRevision: revision,
      dirty: false,
      conflictRevision: null,
    });
  },

  setDiagnostics: (diagnostics, validating = false) => set({ diagnostics, validating }),
  setValidating: (validating) => set({ validating }),
  setConflict: (conflictRevision) => set({ conflictRevision }),
  toggleSimpleMode: () => set((state) => ({ simpleMode: !state.simpleMode })),

  moveNode: (nodeId, position) => {
    const current = get().document;
    if (!current) return;
    const positions = { ...get().positions, [nodeId]: position };
    const next = withLayout(current, positions);
    set({
      positions,
      document: next,
      dirty: !sameContent(next, get().savedDocument),
    });
  },

  addNode: (part, options = {}) => {
    const current = get().document;
    if (!current) return null;
    const { document: next, nodeId } = addNodePure(current, part, options);
    set(commit(get(), next));
    return nodeId;
  },

  removeNode: (nodeId) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), removeNodePure(current, nodeId)));
  },

  renameNode: (nodeId, title) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), updateNodeTitlePure(current, nodeId, title)));
  },

  patchNodeConfig: (nodeId, patch) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), updateNodeConfigPure(current, nodeId, patch)));
  },

  deleteNodeConfigKey: (nodeId, key) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), deleteNodeConfigPure(current, nodeId, key)));
  },

  setEffectiveConfigs: (effectiveConfigs) => set({ effectiveConfigs }),

  setNodeConfig: (nodeId, config) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), replaceNodeConfigPure(current, nodeId, config)));
  },

  setGraphLabel: (label) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), setLabelPure(current, label)));
  },

  setPacks: (packs) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), setPacksPure(current, packs)));
  },

  createEdge: (input) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), addEdgePure(current, connect(current, input))));
  },

  removeEdgeById: (edgeId) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), removeEdgePure(current, edgeId)));
  },

  patchEdge: (edgeId, patch) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), updateEdgePure(current, edgeId, patch)));
  },

  makeEdgeConditional: (edgeId, routerId, labels) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), toConditionalEdgePure(current, edgeId, routerId, labels)));
  },

  makeEdgeStatic: (edgeId) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), toStaticEdgePure(current, edgeId)));
  },

  patchChannel: (name, patch) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), updateChannelPure(current, name, patch)));
  },

  deleteChannel: (name) => {
    const current = get().document;
    if (!current) return;
    set(commit(get(), removeChannelPure(current, name)));
  },

  insertCoreChannels: (coreChannels) => {
    const current = get().document;
    if (!current) return;
    const next = insertCoreChannelsPure(current, coreChannels);
    if (next === current) return;
    set(commit(get(), next));
  },

  undo: () => {
    const { history, document, future, savedDocument } = get();
    if (!document || history.length === 0) return;
    const previous = history[history.length - 1];
    set({
      document: previous,
      history: history.slice(0, -1),
      future: [document, ...future].slice(0, HISTORY_LIMIT),
      positions: layoutPositions(previous),
      dirty: !sameContent(previous, savedDocument),
    });
  },

  redo: () => {
    const { future, document, history, savedDocument } = get();
    if (!document || future.length === 0) return;
    const [next, ...rest] = future;
    set({
      document: next,
      future: rest,
      history: [...history, document].slice(-HISTORY_LIMIT),
      positions: layoutPositions(next),
      dirty: !sameContent(next, savedDocument),
    });
  },

  reset: () => set({ ...EMPTY }),
}));
