"use client";

import { useMemo } from "react";

import { useMockStore, type MockNodeAction } from "@/lib/store/mock";
import type { GraphDocument } from "@/lib/types.generated";

/**
 * 分支选择器（Q14 §1.3，F5）：给选中的 model 节点指定这一次走哪条分支。
 *
 * 选项来自图文档里该节点的**出边 routes**，不是写死 tool/final：ReAct 图是 tool/final，
 * 审批图是 approved/rejected，同一件面板都该能用。
 * 指定结果只进运行请求的 `mock_script`，不改图定义、不参与保存。
 */
export interface BranchPickerProps {
  document: GraphDocument;
  nodeId: string | null;
}

const FOLLOW_SCRIPT = "跟随 Mock 脚本（不指定）";

export function BranchPicker({ document, nodeId }: BranchPickerProps) {
  const nodes = useMockStore((state) => state.nodes);
  const setNodeAction = useMockStore((state) => state.setNodeAction);

  const branches = useMemo(() => {
    if (!nodeId) return [] as { label: string; target: string; router: string }[];
    return document.edges
      .filter((edge) => edge.source === nodeId && edge.router && edge.routes)
      .flatMap((edge) =>
        Object.entries(edge.routes ?? {}).map(([label, target]) => ({
          label,
          target,
          router: edge.router ?? "",
        })),
      );
  }, [document.edges, nodeId]);

  if (!nodeId) {
    return (
      <p className="text-[11px] text-slate-500" data-testid="branch-picker-empty">
        先在画布上选中一个 model 节点，这里才会列出它这次的分支选项。
      </p>
    );
  }
  if (branches.length === 0) {
    return (
      <p className="text-[11px] text-slate-500" data-testid="branch-picker-none">
        节点 {nodeId} 没有条件出边，谈不上分支指定。
      </p>
    );
  }

  const current = nodes[nodeId] ?? null;

  function choose(label: string) {
    if (label === "") {
      setNodeAction(nodeId as string, null);
      return;
    }
    const branch = branches.find((item) => item.label === label);
    // 工具分支需要一个工具名：包里只有 echo，默认给 echo，用户可以改
    const action: MockNodeAction =
      branch?.target && label === "tool"
        ? { action: "tool", tool: current?.tool ?? "echo" }
        : label === "final"
          ? { action: "final" }
          : { action: "text", text: current?.text ?? "" };
    setNodeAction(nodeId as string, action);
  }

  return (
    <div className="flex flex-col gap-1" data-testid="branch-picker">
      <label className="text-[11px] font-medium text-slate-700" htmlFor="branch-picker-select">
        {nodeId} · 路由 {branches[0]?.router}
      </label>
      <select
        id="branch-picker-select"
        data-testid="branch-picker-select"
        className="rounded border border-slate-200 bg-white px-2 py-1 text-xs"
        value={current ? currentLabel(current) : ""}
        onChange={(event) => choose(event.target.value)}
      >
        <option value="">{FOLLOW_SCRIPT}</option>
        {branches.map((branch) => (
          <option key={branch.label} value={branch.label}>
            {branch.label} → {branch.target}
          </option>
        ))}
      </select>
      {current?.action === "tool" ? (
        <label className="flex items-center gap-1 text-[11px] text-slate-600">
          工具
          <input
            data-testid="branch-picker-tool"
            className="w-28 rounded border border-slate-200 px-1 py-0.5 text-[11px]"
            value={current.tool ?? ""}
            onChange={(event) =>
              setNodeAction(nodeId as string, { ...current, tool: event.target.value })
            }
          />
        </label>
      ) : null}
      <p className="text-[10px] text-slate-500">
        只影响下一次运行的 Mock 脚本；图定义与已保存版本都不变。
      </p>
    </div>
  );
}

function currentLabel(action: MockNodeAction): string {
  if (action.action === "tool") return "tool";
  if (action.action === "final") return "final";
  return "text";
}
