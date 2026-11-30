"use client";

/**
 * 工具调用 Tab（Q1 §12.4）：失败的 observation 也要展示——模型下一轮会看到它。
 */

import { JsonTree } from "@/components/inspector/json-tree";
import type { ToolCallView } from "@/lib/run/reducer";

export function ToolsTab({ tools }: { tools: ToolCallView[] }) {
  if (tools.length === 0) {
    return (
      <p className="rounded-md border border-dashed border-slate-300 px-3 py-4 text-center text-[11px] text-slate-500">
        这次运行还没有工具调用
      </p>
    );
  }

  return (
    <ul className="flex flex-col gap-2" data-testid="tools-list">
      {tools.map((tool) => (
        <li key={tool.callId} className="rounded-md border border-slate-200 bg-white px-2 py-2">
          <div className="flex items-baseline justify-between gap-2">
            <span className="font-mono text-[11px] font-semibold text-slate-800">{tool.tool}</span>
            <span
              className={
                tool.ok === false
                  ? "rounded bg-red-50 px-1.5 text-[10px] text-red-800"
                  : tool.ok === true
                    ? "rounded bg-green-50 px-1.5 text-[10px] text-green-800"
                    : "rounded bg-slate-100 px-1.5 text-[10px] text-slate-600"
              }
            >
              {tool.ok === undefined ? "执行中" : tool.ok ? "成功" : "失败"}
            </span>
          </div>
          <p className="mt-0.5 text-[10px] text-slate-400">
            seq {tool.seq} · {tool.nodeId || "—"} · {tool.callId}
          </p>
          <div className="mt-1">
            <span className="text-[10px] text-slate-400">参数</span>
            <JsonTree value={tool.args} defaultOpen={false} />
          </div>
          {tool.result !== undefined ? (
            <div className="mt-1">
              <span className="text-[10px] text-slate-400">结果</span>
              <JsonTree value={tool.result} />
            </div>
          ) : null}
          {tool.error ? (
            <p className="mt-1 rounded bg-red-50 px-2 py-1 text-[10px] text-red-900" data-testid="tool-error">
              observation：{tool.error}
            </p>
          ) : null}
          {tool.durationMs == null && tool.ok !== undefined ? (
            <p className="mt-1 text-[10px] text-slate-400">耗时：模拟节奏（Mock 不报耗时）</p>
          ) : null}
        </li>
      ))}
    </ul>
  );
}
