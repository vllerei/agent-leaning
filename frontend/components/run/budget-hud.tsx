"use client";

import { useMemo } from "react";

import { CLOSURE_LABELS, type ClosureView, type RunView } from "@/lib/run/reducer";
import { cn } from "@/lib/utils/cn";
import type { GraphDocument, RunEvent } from "@/lib/types.generated";

export interface BudgetHudProps {
  document: GraphDocument;
  view: RunView;
  events: RunEvent[];
  playhead: number;
  closure?: ClosureView | null;
}

/**
 * 画布左上角的运行预算 HUD（与独立原型同一位置）：
 * 只展示真实 event/view 计数，Mock 不编造成本。
 */
export function BudgetHud({ document, view, events, playhead, closure }: BudgetHudProps) {
  const limits = document.limits;
  const counts = useMemo(() => {
    let steps = 0;
    let modelCalls = 0;
    for (const event of events) {
      if (event.seq > Math.max(playhead, 0)) break;
      if (event.event !== "node_start") continue;
      steps += 1;
      if (event.part_id === "model") modelCalls += 1;
    }
    return {
      steps,
      modelCalls,
      toolCalls: view.tools.length,
    };
  }, [events, playhead, view.tools.length]);

  const rows = [
    { key: "step", label: "步数", value: counts.steps, max: limits?.max_steps, tone: "bg-brand" },
    { key: "model", label: "模型", value: counts.modelCalls, max: limits?.max_steps, tone: "bg-violet-500" },
    {
      key: "tool",
      label: "工具",
      value: Math.max(counts.toolCalls, view.budgetToolCalls ?? 0),
      max: limits?.max_tool_calls,
      tone: "bg-amber-500",
    },
  ];

  return (
    <div
      className="absolute right-3 top-3 z-20 w-[168px] rounded-xl border border-line bg-white/90 p-2 shadow-card backdrop-blur"
      data-testid="budget-hud"
    >
      <div className="mb-1.5 flex items-center justify-between">
        <span className="text-[8.5px] font-semibold uppercase tracking-[0.1em] text-faint">
          运行预算
        </span>
        <span
          className={cn(
            "rounded-full px-1.5 py-0.5 text-[7.5px]",
            view.mock ? "bg-violet-50 text-violet-700" : view.status ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500",
          )}
        >
          {view.mock ? "Mock" : view.status ? "real" : "待运行"}
        </span>
      </div>
      <div className="flex flex-col gap-1">
        {rows.map((row) => {
          const ratio = row.max ? Math.min(1, row.value / row.max) : 0;
          return (
            <div key={row.key} className="flex items-center gap-1.5" data-budget-row={row.key}>
              <span className="w-8 shrink-0 text-[8px] text-faint">{row.label}</span>
              <span className="w-9 shrink-0 text-right font-mono text-[8px] text-slate-600">
                {row.value}/{row.max ?? "—"}
              </span>
              <span className="h-1 min-w-0 flex-1 overflow-hidden rounded-full bg-slate-100">
                <span
                  className={cn("block h-full rounded-full transition-[width] duration-300", row.tone)}
                  style={{ width: `${ratio * 100}%` }}
                />
              </span>
            </div>
          );
        })}
      </div>
      {closure ? (
        <div className="mt-1.5 rounded-md bg-slate-100 px-1.5 py-0.5 text-[7.5px] text-slate-600" title={closure.detail}>
          收口：{CLOSURE_LABELS[closure.kind]}
        </div>
      ) : null}
    </div>
  );
}
