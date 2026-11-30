"use client";

/**
 * 单条 span（Q8 §2.2）。
 *
 * Q1 §15.1：状态不能只靠颜色，所以每条都带字形 + 文字。
 * Mock 的耗时是 null（D80/D84），这里**不编造**毫秒数，改标"模拟节奏"。
 */

import type { NodeRunStatus } from "@/lib/run/reducer";
import { NODE_STATUS_STYLES } from "@/components/canvas/run-overlay";
import type { Span } from "@/lib/run/spans";
import { cn } from "@/lib/utils/cn";

export interface SpanRowProps {
  span: Span;
  totalSeq: number;
  depth: number;
  playhead: number;
  onSelect: (nodeId: string) => void;
}

export function SpanRow({ span, totalSeq, depth, playhead, onSelect }: SpanRowProps) {
  const style = NODE_STATUS_STYLES[span.status];
  const start = Math.max(span.startSeq - 1, 0);
  const width = Math.max(span.endSeq - span.startSeq + 1, 1);
  const left = totalSeq ? (start / totalSeq) * 100 : 0;
  const barWidth = totalSeq ? (width / totalSeq) * 100 : 100;
  const inside = playhead >= span.startSeq && playhead <= span.endSeq;

  return (
    <div
      className="flex items-center gap-2 border-b border-slate-100 py-1 text-[11px]"
      data-testid={`span-row-${span.id}`}
      data-status={span.status}
      aria-current={inside ? "true" : undefined}
    >
      <button
        type="button"
        onClick={() => onSelect(span.nodeId)}
        className={cn(
          "flex w-56 shrink-0 items-center gap-1 truncate text-left",
          inside ? "font-semibold text-slate-900" : "text-slate-600",
        )}
        style={{ marginLeft: `${depth * 12}px` }}
        title={`${span.nodeId} · ${span.partId}@${span.partVersion}`}
      >
        <span className={cn("rounded px-1", style.chip)}>
          {style.glyph} {style.label}
        </span>
        <span className="truncate font-mono">
          {span.nodeId}
          {span.attempt > 1 ? ` · 重试 ${span.attempt}` : ""}
          {span.iteration > 1 ? ` · 第 ${span.iteration} 圈` : ""}
        </span>
      </button>

      <div className="relative h-3 min-w-0 flex-1 rounded bg-slate-100">
        <span
          className={cn(
            "absolute top-0 h-3 rounded",
            span.status === "error" ? "bg-error" : "",
            span.status === "ok" ? "bg-ok" : "",
            span.status === "running" || span.status === "retrying" ? "bg-running" : "",
            span.status === "awaiting_input" ? "bg-mock" : "",
            span.status === "skipped" || span.status === "idle" ? "bg-slate-400" : "",
          )}
          style={{ left: `${left}%`, width: `${Math.max(barWidth, 1.5)}%` }}
        />
      </div>

      <span className="w-40 shrink-0 truncate text-[10px] text-slate-500">
        {span.routeDecisions.length > 0
          ? `路由 ${span.routeDecisions.map((item) => item.label).join("→")}`
          : span.error
            ? span.error
            : span.durationMs == null
              ? span.mock
                ? "模拟节奏"
                : "—"
              : `${span.durationMs} ms`}
      </span>
    </div>
  );
}

/** 供其它组件复用的状态标签（避免各处再各写一份颜色映射）。 */
export function statusLabel(status: NodeRunStatus): string {
  return NODE_STATUS_STYLES[status].label;
}
