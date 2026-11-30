"use client";

/**
 * 循环边徽标（Q7 §3.4）：显示"第 n/max 次"，n 来自回环目标节点的 `iteration` 信封字段。
 * 循环的折叠/时间线可视化属 S7，这里只保证"看得见走到第几圈、有没有贴边"。
 */

import { cn } from "@/lib/utils/cn";

import type { ClosureKind } from "@/lib/run/reducer";

export interface LoopBadgeProps {
  iteration: number;
  max: number;
  /** 收口原因（Q9 D104）：区分"循环上限"与"工具预算耗尽"。 */
  closure?: ClosureKind | null;
}

/**
 * 状态（Q8 D100 + Q9 D104）：
 * - 未运行（`iteration == null`，由调用方处理）：显示"上限 max 次"；
 * - 越界被拦（`iteration > max`）：显示"达到上限"——这一趟不再走环；
 * - 运行中：`第 n/max 次`（D91 后 n 本不超 max，`min` 只作安全兜底）。
 */
export function LoopBadge({ iteration, max, closure }: LoopBadgeProps) {
  const state: "running" | "loop_boundary" | "tool_budget" =
    closure === "tool_budget" || iteration > max
      ? "tool_budget"
      : closure === "loop_boundary"
        ? "loop_boundary"
        : "running";
  const text =
    state === "tool_budget"
      ? `工具上限 ${max} 次`
      : state === "loop_boundary"
        ? `达到上限 ${max} 次`
        : `第 ${Math.min(iteration, max)}/${max} 次`;
  return (
    <span
      className={cn(
        "rounded px-1.5 py-0.5 font-mono text-[11px]",
        state === "running" ? "bg-amber-50 text-amber-800" : "bg-red-50 text-red-800",
      )}
      data-testid="loop-badge"
      data-state={state}
      title={`循环上限 ${max} 次，第 ${iteration} 次进入该节点${closure ? `（${closure}）` : ""}`}
    >
      {text}
    </span>
  );
}
