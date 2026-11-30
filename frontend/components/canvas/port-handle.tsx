"use client";

import { Handle, Position } from "@xyflow/react";

import { styleFor } from "@/components/canvas/state-types";
import { cn } from "@/lib/utils/cn";
import type { StateTypeName } from "@/lib/types.generated";

export interface PortHandleProps {
  /** handle id = channel 名（Q1 §13.5），连线校验与运行覆盖层都按它对齐。 */
  channel: string;
  stateType: StateTypeName | undefined;
  position: Position;
  label: string;
}

export function PortHandle({ channel, stateType, position, label }: PortHandleProps) {
  const style = styleFor(stateType);
  const isSource = position === Position.Right;

  const dot = (
    <Handle
      id={channel}
      type={isSource ? "source" : "target"}
      position={position}
      className={cn(
        // 每行一个可命中的端口：React Flow 默认把 handle 绝对定位到节点纵向中点，
        // 多端口节点的端口会互相叠在一起（只有最后渲染的那个能被拖到）。
        "!static !transform-none !h-2.5 !w-2.5 shrink-0 !border-2 !border-white",
        isSource ? "!mr-[-10px]" : "!ml-[-10px]",
        style.dot,
      )}
      title={`${channel}: ${stateType ?? "unknown"}`}
    />
  );

  return (
    <div className={cn("flex items-center gap-1", isSource ? "justify-end" : "justify-start")}>
      {isSource ? (
        <>
          <span className={cn("rounded px-1 text-[10px] leading-4", style.chip)}>{style.glyph}</span>
          <span className="truncate text-[11px] text-slate-500">{label}</span>
          {dot}
        </>
      ) : (
        <>
          {dot}
          <span className={cn("rounded px-1 text-[10px] leading-4", style.chip)}>{style.glyph}</span>
          <span className="truncate text-[11px] text-slate-500">{label}</span>
        </>
      )}
    </div>
  );
}
