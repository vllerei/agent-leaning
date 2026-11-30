"use client";

/** 折叠式 JSON 树（Q1 §12.4：raw JSON 折叠展示，不引第三方组件）。 */

import { useState } from "react";

import { cn } from "@/lib/utils/cn";

type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

function isObject(value: Json): value is Record<string, Json> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

export function JsonTree({
  value,
  name,
  depth = 0,
  defaultOpen = true,
}: {
  value: unknown;
  name?: string;
  depth?: number;
  defaultOpen?: boolean;
}) {
  const data = value as Json;
  const compound = Array.isArray(data) || isObject(data);
  const [open, setOpen] = useState(defaultOpen && depth < 2);

  if (!compound) {
    return (
      <div className="flex gap-1 text-[11px]" style={{ marginLeft: depth * 12 }}>
        {name ? <span className="text-slate-500">{name}:</span> : null}
        <span
          className={cn(
            "font-mono",
            typeof data === "number" ? "text-emerald-700" : typeof data === "boolean" ? "text-violet-700" : "text-slate-800",
          )}
        >
          {data === null ? "null" : JSON.stringify(data)}
        </span>
      </div>
    );
  }

  const entries: [string, Json][] = Array.isArray(data)
    ? data.map((item, index) => [String(index), item as Json])
    : Object.entries(data);

  return (
    <div style={{ marginLeft: depth * 12 }}>
      <button
        type="button"
        className="text-[11px] text-slate-600 hover:underline"
        onClick={() => setOpen((current) => !current)}
        aria-expanded={open}
      >
        {open ? "▾" : "▸"} {name ?? (Array.isArray(data) ? `数组 ${entries.length} 项` : "对象")}
      </button>
      {open ? (
        <div className="border-l border-slate-200 pl-1">
          {entries.map(([key, item]) => (
            <JsonTree key={key} name={key} value={item} depth={0} />
          ))}
        </div>
      ) : null}
    </div>
  );
}
