/**
 * 共享选中态（Q1 §6.3）：画布、问题面板、时间线（S7）三处同步。
 */

import { create } from "zustand";

export type InspectorTab =
  | "overview"
  | "config"
  | "state"
  | "route"
  | "edge"
  | "interrupt"
  | "mock"
  | "tools"
  | "guard"
  | "attempts";

interface SelectionState {
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  selectedSpanId: string | null;
  inspectorTab: InspectorTab;
  selectNode: (nodeId: string | null) => void;
  selectEdge: (edgeId: string | null) => void;
  selectSpan: (spanId: string | null) => void;
  setInspectorTab: (tab: InspectorTab) => void;
  clear: () => void;
}

export const useSelectionStore = create<SelectionState>((set) => ({
  selectedNodeId: null,
  selectedEdgeId: null,
  selectedSpanId: null,
  inspectorTab: "overview",
  selectNode: (selectedNodeId) => set({ selectedNodeId, selectedEdgeId: null }),
  selectEdge: (selectedEdgeId) => set({ selectedEdgeId, selectedNodeId: null }),
  selectSpan: (selectedSpanId) => set({ selectedSpanId }),
  setInspectorTab: (inspectorTab) => set({ inspectorTab }),
  clear: () => set({ selectedNodeId: null, selectedEdgeId: null, selectedSpanId: null }),
}));
