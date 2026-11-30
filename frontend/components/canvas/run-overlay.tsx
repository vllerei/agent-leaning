"use client";

/**
 * 运行覆盖层（Q1 §9.5 / Q6 §4.9）。
 *
 * 不改 GraphDocument：只提供状态色、状态图标文字、attempt 与 Mock 徽标的样式，
 * 由 `AgentNode` / `GraphCanvas` 通过 `data.run` 读取。
 * Q1 §15.1：不能只靠颜色区分，因此每项都带图标符号与文字。
 */

import type { NodeRunStatus } from "@/lib/run/reducer";
import { cn } from "@/lib/utils/cn";

export const NODE_STATUS_STYLES: Record<NodeRunStatus, { ring: string; chip: string; glyph: string; label: string }> = {
  idle: { ring: "border-slate-200", chip: "bg-slate-100 text-slate-600", glyph: "○", label: "未运行" },
  running: { ring: "border-running ring-1 ring-running/40", chip: "bg-blue-50 text-blue-800", glyph: "◐", label: "运行中" },
  awaiting_input: { ring: "border-mock", chip: "bg-violet-50 text-violet-800", glyph: "⧖", label: "等待输入" },
  ok: { ring: "border-ok", chip: "bg-green-50 text-green-800", glyph: "✓", label: "完成" },
  error: { ring: "border-error", chip: "bg-red-50 text-red-800", glyph: "✕", label: "失败" },
  skipped: { ring: "border-dashed border-skipped", chip: "bg-slate-100 text-slate-500", glyph: "∅", label: "跳过" },
  retrying: { ring: "border-retrying", chip: "bg-amber-50 text-amber-800", glyph: "↻", label: "重试中" },
};

export function RunBadge({ status }: { status: NodeRunStatus }) {
  const style = NODE_STATUS_STYLES[status];
  return (
    <span className={cn("rounded-full px-1.5 py-0.5 text-[9px]", style.chip)} data-testid="run-status">
      {style.glyph} {style.label}
    </span>
  );
}

export function edgeRunClass(status: "idle" | "active" | "done" | undefined): string {
  if (status === "active") return "stroke-running";
  if (status === "done") return "stroke-ok";
  return "stroke-slate-300";
}
