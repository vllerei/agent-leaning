"use client";

import type { NodeSummary } from "@/lib/types.generated";

/** 调色板拖入用 HTML5 dataTransfer（Q1 §13.5 指定的机制；`application/x-agent-part`）。 */
export function PartItem({ part }: { part: NodeSummary }) {
  const channels = Object.entries(part.inputs);
  const optional = Object.entries(part.optional_inputs);

  return (
    <li
      className="cursor-grab rounded-md border border-slate-200 bg-white px-3 py-2 active:cursor-grabbing"
      data-testid={`part-${part.id}`}
      draggable
      onDragStart={(event) => {
        event.dataTransfer.setData("application/x-agent-part", part.id);
        event.dataTransfer.effectAllowed = "move";
      }}
    >
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-sm font-medium text-slate-900">{part.title}</span>
        <span className="font-mono text-xs text-slate-500">
          {part.id}@{part.version}
        </span>
      </div>
      <p className="mt-1 line-clamp-2 text-xs text-slate-500">{part.description}</p>
      {part.capabilities.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-1">
          {part.capabilities.map((capability) => (
            <span
              key={capability}
              className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] text-slate-600"
            >
              {capability}
            </span>
          ))}
        </div>
      ) : null}
      {channels.length > 0 || optional.length > 0 ? (
        <div className="mt-2 flex flex-wrap gap-x-3 gap-y-1 text-[11px] text-slate-500">
          {channels.map(([channel, stateType]) => (
            <span key={`in-${channel}`}>
              in {channel}: {stateType}
            </span>
          ))}
          {optional.map(([channel, stateType]) => (
            <span key={`opt-${channel}`}>
              opt {channel}: {stateType}
            </span>
          ))}
        </div>
      ) : null}
    </li>
  );
}
