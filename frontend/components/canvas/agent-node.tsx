"use client";

import { type Node, type NodeProps, Position } from "@xyflow/react";

import { PortHandle } from "@/components/canvas/port-handle";
import { NODE_STATUS_STYLES, RunBadge } from "@/components/canvas/run-overlay";
import { cn } from "@/lib/utils/cn";
import type { NodeRunView } from "@/lib/run/reducer";
import type { Diagnostic, NodeInstance, NodeSummary } from "@/lib/types.generated";

/** React Flow v12 要求 node data 带索引签名（Q5 R4）。 */
export interface AgentNodeData extends Record<string, unknown> {
  instance: NodeInstance;
  part?: NodeSummary;
  /** S3 恒 false；回放页传 true（Q4 D57）。 */
  readOnly: boolean;
  diagnostics?: Diagnostic[];
  /** 运行覆盖层（S5）：只改样式，不改 GraphDocument。 */
  run?: NodeRunView;
  onRename?: (title: string) => void;
}

export type AgentNodeType = Node<AgentNodeData, "agent">;

export function AgentNode({ data, selected }: NodeProps<AgentNodeType>) {
  const { instance, part, readOnly, diagnostics = [], run, onRename } = data;
  const errors = diagnostics.filter((item) => item.level === "error");
  const channels = Object.entries(part?.inputs ?? {});
  const outputs = Object.entries(part?.outputs ?? {});
  const statusStyle = run ? NODE_STATUS_STYLES[run.status] : null;

  return (
    <div
      data-testid={`canvas-node-${instance.id}`}
      data-run-status={run?.status ?? "idle"}
      className={cn(
        "agent-node w-[264px] rounded-xl border bg-white px-3 pb-2 pt-2 shadow-card transition-[border-color,box-shadow] duration-200",
        run?.status === "running" ? "agent-node-running" : "",
        statusStyle
          ? statusStyle.ring
          : errors.length > 0
            ? "border-error ring-1 ring-error/40"
            : selected
              ? "border-brand ring-2 ring-brand/15"
              : "border-line",
        readOnly ? "border-dashed" : "",
      )}
    >
      <div className="flex items-center gap-2">
        <span
          className="grid h-7 w-7 shrink-0 place-items-center rounded-lg bg-gradient-to-br from-brand to-brand-ink text-[10px] font-bold text-white shadow-[0_6px_12px_-10px_rgba(59,110,246,.9)]"
          aria-hidden="true"
        >
          {(instance.title ?? part?.title ?? instance.id).slice(0, 1).toUpperCase()}
        </span>
        <div className="min-w-0 flex-1">
          {selected && !readOnly && onRename ? (
            <input
              data-testid={`node-title-input-${instance.id}`}
              className="nodrag nopan w-full min-w-0 rounded border border-slate-300 px-1 text-sm font-medium text-ink"
              defaultValue={instance.title ?? part?.title ?? instance.id}
              onBlur={(event) => {
                const next = event.currentTarget.value.trim();
                if (next && next !== (instance.title ?? "")) onRename(next);
              }}
              aria-label="节点标题"
            />
          ) : (
            <span className="block truncate text-sm font-medium text-ink">
              {instance.title ?? part?.title ?? instance.id}
            </span>
          )}
          <span className="mt-0.5 block truncate font-mono text-[9.5px] text-faint">
            {part ? `${part.id}@${part.version}` : `${instance.part}@未注册`}
          </span>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-0.5">
          <span className="font-mono text-[10px] text-faint">{instance.id}</span>
          {run ? (
            <RunBadge status={run.status} />
          ) : errors.length > 0 ? (
            <span className="rounded bg-red-50 px-1.5 text-[10px] text-red-800">
              {errors.length} 个错误
            </span>
          ) : null}
        </div>
      </div>

      {part?.capabilities?.length ? (
        <div className="mt-1.5 flex flex-wrap gap-1">
          {part.capabilities.slice(0, 4).map((capability) => (
            <span key={capability} className="rounded bg-brand-soft px-1.5 py-0.5 text-[8.5px] font-medium text-brand-ink">
              {capability}
            </span>
          ))}
        </div>
      ) : null}

      <div className="mt-2 grid grid-cols-2 gap-2 border-t border-line/60 pt-2 text-[11px]">
        <div className="flex flex-col gap-1">
          {channels.map(([channel, stateType]) => (
            <PortHandle
              key={channel}
              channel={channel}
              stateType={stateType}
              position={Position.Left}
              label={channel}
            />
          ))}
        </div>
        <div className="flex flex-col gap-1">
          {outputs.map(([channel, stateType]) => (
            <PortHandle
              key={channel}
              stateType={stateType}
              channel={channel}
              position={Position.Right}
              label={channel}
            />
          ))}
        </div>
      </div>
    </div>
  );
}
