"use client";

/**
 * 折叠与嵌套（Q8 §2.1/§2.2）：
 * - `GroupHead`：一个 (节点, iteration) 组的表头行；组内的 attempt 由 `SpanRow` 逐行缩进嵌套；
 * - `LoopFold`：同节点连续 iteration>1 折叠成一段，**默认折叠**。
 *
 * 两者都只占一行（`ROW_HEIGHT`），时间线因此可以按固定行高做窗口虚拟化。
 */

import type { LoopRun, SpanGroup } from "@/lib/run/spans";

export interface GroupHeadProps {
  group: SpanGroup;
  /** 圈号 = 折叠段内序号（1-based，Q9 D106）；非循环段为 undefined。 */
  lap?: number;
}

export function GroupHead({ group, lap }: GroupHeadProps) {
  const label =
    lap != null
      ? `${group.nodeId} · 第 ${lap} 圈`
      : group.loopIndex > 0
        ? `${group.nodeId} · 第 ${group.iteration} 次执行`
        : `${group.nodeId} · 单次执行`;

  return (
    <div
      className="flex items-center gap-2 bg-slate-50 px-2 py-1 text-[10px] text-slate-500"
      data-testid={`span-group-${group.key}`}
    >
      <span className="font-mono text-slate-700">{label}</span>
      {group.retried ? (
        <span className="rounded bg-amber-50 px-1 text-amber-800" data-testid="attempt-badge">
          重试嵌套 {group.spans.length} 次尝试
        </span>
      ) : null}
      {group.revisionRound > 1 ? (
        <span className="rounded bg-slate-100 px-1 text-slate-600">
          自我修整第 {group.revisionRound} 轮
        </span>
      ) : null}
      <span className="ml-auto font-mono" title={`iteration=${group.iteration} revision=${group.revisionRound}`}>
        seq {group.startSeq}
      </span>
    </div>
  );
}

export interface LoopFoldProps {
  run: LoopRun;
  open: boolean;
  onToggle: () => void;
}

/**
 * 循环折叠段的表头（**默认折叠**）。展开状态由时间线容器持有：
 * 折叠时整段只占一行，虚拟化才能按固定行高窗口。
 */
export function LoopFold({ run, open, onToggle }: LoopFoldProps) {
  return (
    <button
      type="button"
      onClick={onToggle}
      aria-expanded={open}
      data-testid={`loop-fold-${run.key}`}
      className="flex w-full items-center gap-2 border-y border-slate-200 bg-violet-50/60 px-2 py-1 text-left text-[11px] text-violet-900"
    >
      <span className="font-mono">{open ? "▾" : "▸"}</span>
      <span>
        循环 <span className="font-mono">{run.nodes.join(" → ")}</span> · {run.groups.length} 圈
        <span className="ml-1 text-[10px] text-violet-700" title="调试用：段内 iteration 范围">
          iteration {run.fromIteration}–{run.toIteration}
        </span>
      </span>
      <span className="ml-auto text-[10px] text-violet-700">{open ? "折叠" : "展开"}</span>
    </button>
  );
}
