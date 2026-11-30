"use client";

/**
 * 状态 diff（Q1 §12.2 / §13.9，Q2 D28）。
 * 只显示变化的通道；截断与否**只看事件的 `truncated` 标志**，前端不再自己算字节数。
 */

import { JsonTree } from "@/components/inspector/json-tree";
import { cn } from "@/lib/utils/cn";
import type { StateDeltaView } from "@/lib/run/reducer";

const COMPILER_WRITER = "compiler:loop";

export function writerLabel(writer: string | null): string {
  if (!writer) return "未知写入者";
  if (writer === COMPILER_WRITER) return "编译器（循环计数）";
  return writer;
}

export function StateDiff({ deltas }: { deltas: StateDeltaView[] }) {
  if (deltas.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-slate-300 px-3 py-4 text-center text-[11px] text-slate-500">
        还没有 state 变化
      </p>
    );
  }

  return (
    <ul className="flex flex-col gap-2" data-testid="state-diff">
      {deltas.map((delta, index) => (
        <li
          key={`${delta.seq}-${delta.channel}-${index}`}
          className="rounded-md border border-slate-200 bg-white px-2 py-2"
          data-testid={`state-delta-${delta.channel}`}
        >
          <div className="flex items-baseline justify-between gap-2">
            <span className="font-mono text-[11px] font-semibold text-slate-800">{delta.channel}</span>
            <span className="text-[10px] text-slate-500">
              seq {delta.seq} · 写入者 {writerLabel(delta.writer)}
            </span>
          </div>
          <div className="mt-1 grid grid-cols-2 gap-2">
            <div>
              <span className="text-[10px] text-slate-400">before</span>
              <JsonTree value={delta.before} defaultOpen={false} />
            </div>
            <div className={cn("border-l border-slate-100 pl-2")}>
              <span className="text-[10px] text-slate-400">after</span>
              <JsonTree value={delta.after} />
            </div>
          </div>
          {delta.truncated ? (
            <p className="mt-1 text-[10px] text-amber-700">
              字段超过 2KB 已截断，完整值请查看原始 trace
            </p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
