"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

import { cn } from "@/lib/utils/cn";

/**
 * `__start__` / `__end__` 锚点节点（Q5 §6 / D68）。
 * 不可删除、不带 config、不进调色板；start 只有输出 handle，end 只有输入 handle。
 */

export const ANCHOR_HANDLE = "anchor";

export interface AnchorNodeData extends Record<string, unknown> {
  anchor: "start" | "end";
  readOnly: boolean;
}

export type AnchorNodeType = Node<AnchorNodeData, "anchor">;

export function AnchorNode({ data, selected }: NodeProps<AnchorNodeType>) {
  const isStart = data.anchor === "start";

  return (
    <div
      data-testid={`canvas-anchor-${isStart ? "start" : "end"}`}
      className={cn(
        "flex h-9 min-w-9 items-center justify-center rounded-full border-2 bg-white px-2 text-[10px] font-semibold tracking-wide",
        selected ? "border-running text-running" : "border-slate-300 text-slate-500",
      )}
    >
      {isStart ? "START" : "END"}
      <Handle
        id={ANCHOR_HANDLE}
        type={isStart ? "source" : "target"}
        position={isStart ? Position.Right : Position.Left}
        className={cn("!h-2 !w-2 !border !border-white", isStart ? "bg-slate-400" : "bg-slate-500")}
      />
    </div>
  );
}
