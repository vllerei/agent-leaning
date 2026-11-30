"use client";

import { BaseEdge, EdgeLabelRenderer, type Edge, type EdgeProps, getBezierPath } from "@xyflow/react";

import { edgeRunClass } from "@/components/canvas/run-overlay";
import { LoopBadge } from "@/components/canvas/loop-badge";
import { cn } from "@/lib/utils/cn";

/**
 * S3/S5/S6 的边渲染（Q4 §4.2、Q1 §9.5、Q7 §3.4）：
 * 静态实线；条件边每个分支一条并显示 `routes` 的 key，走到的分支是活动色、未走的灰；
 * 循环边虚线 + `第 n/max 次`；活动边只加**短脉冲**样式（class 切换），不做无限流光动画。
 */
export interface AgentEdgeData extends Record<string, unknown> {
  label?: string | null;
  loopMax?: number | null;
  loopIteration?: number | null;
  closure?: string | null;
  status?: "idle" | "active" | "done" | null;
  /**
   * Q11 D120：节点盒子测完的标记。React Flow 的 EdgeWrapper 是 memo 的，锚点 handleBounds
   * 晚到一帧时它不会自己补画；把这一位放进 data 并在翻转时重建边对象，memo 比较即失配、重绘。
   */
  nodesReady?: boolean;
}

export type AgentEdgeType = Edge<AgentEdgeData, "agent">;

export function AgentEdge(props: EdgeProps<AgentEdgeType>) {
  const { sourceX, sourceY, targetX, targetY, sourcePosition, targetPosition, markerEnd, data } =
    props;
  const [path, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  const loopMax = data?.loopMax ?? null;
  const loopIteration = data?.loopIteration ?? null;
  const closure = (data?.closure ?? null) as "model_final" | "loop_boundary" | "tool_budget" | null;
  const label = data?.label ?? null;
  const status = data?.status ?? null;

  return (
    <>
      <BaseEdge
        path={path}
        markerEnd={markerEnd}
        className={cn(
          loopMax ? "[stroke-dasharray:6_4]" : "",
          status === "active" ? "agent-edge-active" : "",
          status ? edgeRunClass(status) : loopMax ? "stroke-slate-400" : "stroke-slate-300",
        )}
        data-testid={label ? `edge-label-${label}` : undefined}
      />
      {/* Moving packets are extra SVG children, not another edge path: E2E's edge count and
          `path.stroke-running` assertions keep their one-visible-path semantics. */}
      {status === "active" ? (
        <>
          {[0, 1, 2].map((index) => (
            <circle
              key={`packet-${index}`}
              r={index === 0 ? 3.6 : 2.3}
              fill="#2563eb"
              opacity={index === 0 ? 1 : 0.55}
              className="pointer-events-none"
            >
              <animateMotion
                dur="1.05s"
                begin={`-${index * 0.35}s`}
                repeatCount="indefinite"
                path={path}
              />
            </circle>
          ))}
          <path
            d="M-5,-3 L3,0 L-5,3"
            fill="none"
            stroke="#2563eb"
            strokeWidth="2"
            strokeLinecap="round"
            strokeLinejoin="round"
            className="pointer-events-none"
            opacity="0.9"
          >
            <animateMotion dur="1.05s" repeatCount="indefinite" rotate="auto" path={path} />
          </path>
        </>
      ) : null}
      <EdgeLabelRenderer>
        <div
          className="nodrag nopan absolute flex gap-1"
          style={{ transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)` }}
        >
          {label ? (
            <span
              className={cn(
                "rounded px-1.5 py-0.5 font-mono text-[11px]",
                status === "active"
                  ? "bg-blue-100 text-blue-900"
                  : status === "done"
                    ? "bg-green-50 text-green-800"
                    : "bg-slate-100 text-slate-500",
              )}
            >
              {label}
            </span>
          ) : null}
          {loopMax ? (
            loopIteration == null ? (
              // D100 三态之一：未运行只说上限，不编造圈数
              <span
                className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-[11px] text-slate-600"
                data-testid="loop-badge"
                data-state="idle"
              >
                上限 {loopMax} 次
              </span>
            ) : (
              <LoopBadge iteration={loopIteration} max={loopMax} closure={closure} />
            )
          ) : null}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}
