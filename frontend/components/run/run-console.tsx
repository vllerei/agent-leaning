"use client";

import { useEffect, useMemo, useRef } from "react";

import { runStatusLabel } from "@/lib/run/labels";
import { cn } from "@/lib/utils/cn";
import type { ConnectionState } from "@/lib/store/run";
import type {
  GraphDocument,
  RunEvent,
  RunRecord,
} from "@/lib/types.generated";

type Tone = "ok" | "error" | "warn" | "muted" | "brand";

interface UserItem {
  kind: "user";
  key: string;
  text: string;
  mock: boolean;
}
interface ModelItem {
  kind: "model";
  key: string;
  nodeId: string;
  text: string;
  action?: string | null;
  tool?: string | null;
  args?: Record<string, unknown> | null;
  streaming: boolean;
}
interface ToolItem {
  kind: "tool";
  key: string;
  callId: string;
  nodeId: string;
  tool: string;
  args: Record<string, unknown>;
  ok?: boolean;
  result?: unknown;
  error?: string | null;
}
interface RouteItem {
  kind: "route";
  key: string;
  router: string;
  label: string;
  reason: string | null;
  alternatives: string[];
  scripted: boolean;
}
interface NoteItem {
  kind: "note";
  key: string;
  tone: Tone;
  title: string;
  detail?: string | null;
  nodeId?: string | null;
}
interface ApprovalItem {
  kind: "approval";
  key: string;
  nodeId: string;
  schema: string;
  payload: unknown;
}
type FeedItem = UserItem | ModelItem | ToolItem | RouteItem | NoteItem | ApprovalItem;

function nodeMeta(document: GraphDocument, nodeId: string | null | undefined) {
  const node = nodeId ? document.nodes.find((item) => item.id === nodeId) : undefined;
  return {
    title: node?.title ?? node?.part ?? nodeId ?? "运行",
    part: node?.part ?? null,
  };
}

function isObject(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function preview(value: unknown, max = 240): string {
  let text: string;
  if (typeof value === "string") text = value;
  else {
    try {
      text = JSON.stringify(value, null, 2);
    } catch {
      text = String(value);
    }
  }
  return text.length > max ? `${text.slice(0, max)}…` : text;
}

/** 把真实 RunEvent 序列表述成 agent ↔ 模型 ↔ 工具的对话流水；不发明数据。 */
function buildFeed(
  document: GraphDocument,
  events: RunEvent[],
  playhead: number,
): FeedItem[] {
  const items: FeedItem[] = [];
  const modelIndex = new Map<string, number>();
  const toolIndex = new Map<string, number>();
  const limit = Math.max(playhead, 0);

  const modelFor = (nodeId: string, iteration: number, key: string): ModelItem => {
    const mapKey = `${nodeId}#${iteration}`;
    const index = modelIndex.get(mapKey);
    if (index != null && items[index]?.kind === "model") return items[index] as ModelItem;
    const item: ModelItem = {
      kind: "model",
      key,
      nodeId,
      text: "",
      streaming: true,
    };
    modelIndex.set(mapKey, items.length);
    items.push(item);
    return item;
  };

  for (const event of events) {
    if (event.seq > limit) break;
    const part = event.part_id ?? nodeMeta(document, event.node_id).part;
    const payload = event.payload ?? {};

    switch (event.event) {
      case "run_start": {
        const text = String(
          (payload as { input_preview?: unknown }).input_preview ?? "（无输入）",
        );
        items.push({ kind: "user", key: `u-${event.seq}`, text, mock: Boolean(event.mock) });
        break;
      }
      case "node_start": {
        if (part === "model" && event.node_id) {
          modelFor(
            event.node_id,
            event.iteration,
            `m-${event.node_id}-${event.iteration}-${event.seq}`,
          ).streaming = true;
        }
        break;
      }
      case "token": {
        if (!event.node_id) break;
        const text = String((payload as { text?: unknown }).text ?? "");
        if (!text) break;
        const item = modelFor(
          event.node_id,
          event.iteration,
          `m-${event.node_id}-${event.iteration}-${event.seq}`,
        );
        item.text += text;
        item.streaming = true;
        break;
      }
      case "node_end": {
        const outputs = (payload as { outputs?: Record<string, unknown> }).outputs ?? {};
        if (part === "model" && event.node_id) {
          const action = outputs.pending_action;
          const item = modelFor(
            event.node_id,
            event.iteration,
            `m-${event.node_id}-${event.iteration}-${event.seq}`,
          );
          item.streaming = false;
          if (isObject(action)) {
            const act = typeof action.action === "string" ? action.action : null;
            const tool = typeof action.tool === "string" ? action.tool : null;
            const args = isObject(action.args) ? action.args : null;
            const text = typeof action.text === "string" ? action.text : "";
            item.action = act;
            item.tool = tool;
            item.args = args;
            if (text) item.text = text;
            else if (act === "tool") item.text = item.text || `决定调用工具 ${tool ?? ""}`;
            else if (act === "final") item.text = item.text || "模型选择 final 分支";
            else item.text = item.text || preview(action, 180);
          } else if (!item.text) {
            item.text = preview(outputs, 220);
          }
        } else if (part === "terminal" && event.node_id) {
          const answer = outputs.answer ?? outputs.text;
          items.push({
            kind: "note",
            key: `n-${event.seq}`,
            tone: "ok",
            title: `${nodeMeta(document, event.node_id).title} 输出完成`,
            detail: typeof answer === "string" ? answer : null,
            nodeId: event.node_id,
          });
        }
        break;
      }
      case "tool_call": {
        const call = payload as {
          call_id?: string;
          tool?: string;
          args?: Record<string, unknown>;
        };
        const callId = String(call.call_id ?? `call-${event.seq}`);
        toolIndex.set(callId, items.length);
        items.push({
          kind: "tool",
          key: `t-${callId}`,
          callId,
          nodeId: event.node_id ?? "",
          tool: String(call.tool ?? "tool"),
          args: call.args ?? {},
        });
        break;
      }
      case "tool_result": {
        const result = payload as {
          call_id?: string;
          ok?: boolean;
          result?: unknown;
          error?: string | null;
        };
        const index = result.call_id ? toolIndex.get(result.call_id) : undefined;
        const item = index != null ? items[index] : undefined;
        if (item?.kind === "tool") {
          item.ok = result.ok;
          item.result = result.result;
          item.error = result.error ?? null;
        }
        break;
      }
      case "route_decision": {
        const route = payload as {
          router?: string;
          label?: string;
          reason?: string | null;
          alternatives?: { label?: string }[];
        };
        const scripted = events.some(
          (candidate) =>
            candidate.seq < event.seq &&
            candidate.node_id === event.node_id &&
            candidate.event === "mock_generated" &&
            (candidate.payload as { source?: string }).source === "scripted",
        );
        items.push({
          kind: "route",
          key: `r-${event.seq}`,
          router: String(route.router ?? "router"),
          label: String(route.label ?? "?"),
          reason: route.reason ?? null,
          alternatives: (route.alternatives ?? [])
            .map((entry) => entry.label)
            .filter((label): label is string => Boolean(label)),
          scripted,
        });
        break;
      }
      case "state_delta": {
        const changes = (payload as {
          changes?: Record<string, { after?: unknown }>;
        }).changes;
        const answer = changes?.answer?.after;
        if (typeof answer === "string" && answer.trim()) {
          items.push({
            kind: "model",
            key: `m-answer-${event.seq}`,
            nodeId: event.node_id ?? "",
            text: answer,
            streaming: false,
          });
        }
        break;
      }
      case "interrupt": {
        if (!event.node_id) break;
        items.push({
          kind: "approval",
          key: `i-${event.seq}`,
          nodeId: event.node_id,
          schema: String((payload as { schema?: unknown }).schema ?? "approval"),
          payload: (payload as { payload?: unknown }).payload ?? payload,
        });
        break;
      }
      case "node_error": {
        items.push({
          kind: "note",
          key: `e-${event.seq}`,
          tone: "error",
          title: `${nodeMeta(document, event.node_id).title} 出错`,
          detail: String(
            (payload as { message?: unknown }).message ??
              (payload as { error_code?: unknown }).error_code ??
              "node_error",
          ),
          nodeId: event.node_id,
        });
        break;
      }
      case "log": {
        const level = (payload as { level?: string }).level;
        if (event.status === "error" || level === "error" || event.status === "warning" || level === "warning") {
          items.push({
            kind: "note",
            key: `l-${event.seq}`,
            tone: event.status === "error" || level === "error" ? "error" : "warn",
            title: (payload as { error_code?: string }).error_code ?? "运行日志",
            detail: String((payload as { message?: unknown }).message ?? ""),
            nodeId: event.node_id,
          });
        }
        break;
      }
      case "run_end": {
        const end = payload as { status?: string; warning_count?: number };
        items.push({
          kind: "note",
          key: `end-${event.seq}`,
          tone: end.status === "completed" ? "ok" : end.status === "cancelled" ? "muted" : "error",
          title: `运行结束 · ${runStatusLabel(end.status ?? event.status)}`,
          detail: end.warning_count ? `${end.warning_count} 条警告` : null,
        });
        break;
      }
      default:
        break;
    }
  }
  return items;
}

const TONE_STYLE: Record<Tone, { chip: string; dot: string }> = {
  ok: { chip: "bg-emerald-50 text-emerald-700 border-emerald-100", dot: "bg-ok" },
  error: { chip: "bg-red-50 text-red-700 border-red-100", dot: "bg-error" },
  warn: { chip: "bg-amber-50 text-amber-800 border-amber-100", dot: "bg-amber-500" },
  muted: { chip: "bg-slate-100 text-slate-600 border-slate-200", dot: "bg-slate-400" },
  brand: { chip: "bg-brand-soft text-brand-ink border-brand-line", dot: "bg-brand" },
};

function FeedCard({
  item,
  document,
  onSelectNode,
}: {
  item: FeedItem;
  document: GraphDocument;
  onSelectNode: (nodeId: string) => void;
}) {
  if (item.kind === "user") {
    return (
      <div className="flex justify-end">
        <div className="max-w-[86%] rounded-[13px] rounded-br-[4px] bg-gradient-to-br from-[#5b86ff] to-brand px-3 py-2 text-[11.5px] leading-relaxed text-white shadow-[0_10px_24px_-22px_rgba(59,110,246,.9)]">
          <div className="mb-1 flex items-center justify-end gap-1 text-[8px] text-white/70">
            {item.mock ? "Mock 输入" : "真实输入"}
          </div>
          <p className="whitespace-pre-wrap break-words">{item.text}</p>
        </div>
      </div>
    );
  }

  if (item.kind === "model") {
    const meta = nodeMeta(document, item.nodeId);
    return (
      <div className="flex items-start gap-2">
        <span className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-lg bg-gradient-to-br from-[#7c9bff] to-[#6d5cff] text-[9px] font-bold text-white">
          M
        </span>
        <div className="min-w-0 max-w-[86%]">
          <div className="mb-1 flex items-center gap-1.5 text-[8.5px] text-faint">
            <button
              type="button"
              onClick={() => item.nodeId && onSelectNode(item.nodeId)}
              className="font-medium text-slate-600 hover:text-brand-ink"
            >
              {meta.title}
            </button>
            <span className="font-mono">{item.nodeId}</span>
            {item.streaming ? (
              <span className="flex items-center gap-0.5 text-brand">
                <i className="h-1 w-1 animate-bounce rounded-full bg-brand" />
                <i className="h-1 w-1 animate-bounce rounded-full bg-brand [animation-delay:120ms]" />
                <i className="h-1 w-1 animate-bounce rounded-full bg-brand [animation-delay:240ms]" />
              </span>
            ) : null}
          </div>
          <div className="rounded-[12px] rounded-bl-[4px] border border-line bg-slate-50/80 px-3 py-2 text-[11.5px] leading-relaxed text-ink">
            {item.text ? (
              <p className="whitespace-pre-wrap break-words">{item.text}</p>
            ) : (
              <span className="text-faint">等待模型输出…</span>
            )}
            {item.action === "tool" ? (
              <div className="mt-1.5 flex flex-wrap items-center gap-1">
                <span className="rounded-full bg-amber-100 px-1.5 py-0.5 text-[8px] font-semibold text-amber-800">
                  tool
                </span>
                <span className="font-mono text-[9px] text-amber-800">{item.tool}</span>
              </div>
            ) : null}
            {item.args ? (
              <pre className="mt-1.5 max-h-32 overflow-auto rounded-lg bg-slate-950 px-2 py-1.5 font-mono text-[8.5px] leading-relaxed text-slate-100">
                {JSON.stringify(item.args, null, 2)}
              </pre>
            ) : null}
          </div>
        </div>
      </div>
    );
  }

  if (item.kind === "tool") {
    const status =
      item.ok === false ? "失败" : item.ok ? "完成" : "调用中";
    const tone = item.ok === false ? "err" : item.ok ? "ok" : "pending";
    return (
      <div className="ml-7 max-w-[86%] rounded-[11px] border border-line bg-white px-2.5 py-2 shadow-card">
        <div className="flex items-center gap-1.5">
          <span className="grid h-5 w-5 place-items-center rounded-md bg-amber-50 text-[10px] text-amber-600">
            ⌘
          </span>
          <span className="font-mono text-[10.5px] font-semibold text-ink">{item.tool}</span>
          <span className="font-mono text-[8px] text-faint">{item.callId}</span>
          <span
            className={cn(
              "ml-auto rounded-full px-1.5 py-0.5 text-[8px] font-semibold",
              tone === "ok"
                ? "bg-emerald-50 text-emerald-700"
                : tone === "err"
                  ? "bg-red-50 text-red-700"
                  : "bg-amber-50 text-amber-700",
            )}
          >
            {status}
          </span>
        </div>
        <pre className="mt-1 truncate font-mono text-[8.5px] text-faint">
          {JSON.stringify(item.args)}
        </pre>
        <details className="mt-1">
          <summary className="cursor-pointer text-[8.5px] text-faint">结果 / 错误</summary>
          <pre className="mt-1 max-h-40 overflow-auto rounded-lg bg-slate-950 px-2 py-1.5 font-mono text-[8.5px] leading-relaxed text-slate-100">
            {JSON.stringify({ result: item.result, error: item.error }, null, 2)}
          </pre>
        </details>
      </div>
    );
  }

  if (item.kind === "route") {
    return (
      <div className="ml-7 flex flex-wrap items-center gap-1 text-[9px]">
        <span className="rounded-full border border-violet-100 bg-violet-50 px-1.5 py-0.5 font-mono text-violet-700">
          {item.router}
        </span>
        <span className="text-faint">→</span>
        <span className="rounded-full bg-violet-600 px-1.5 py-0.5 font-semibold text-white">
          {item.label}
        </span>
        {item.scripted ? (
          <span className="rounded bg-violet-50 px-1 text-[7.5px] text-violet-600">scripted</span>
        ) : null}
        {item.reason ? <span className="text-faint">{item.reason}</span> : null}
        {item.alternatives.length > 0 ? (
          <span className="text-faint">未走：{item.alternatives.join(" / ")}</span>
        ) : null}
      </div>
    );
  }

  if (item.kind === "approval") {
    return (
      <div className="ml-7 rounded-xl border border-violet-200 bg-violet-50/70 px-2.5 py-2">
        <div className="flex items-center gap-1.5 text-[10px] font-semibold text-violet-900">
          <span className="grid h-4 w-4 place-items-center rounded-full bg-violet-600 text-[8px] text-white">!</span>
          等待审批 · {item.nodeId}
        </div>
        <div className="mt-0.5 font-mono text-[8px] text-violet-600">{item.schema}</div>
        <pre className="mt-1 max-h-36 overflow-auto rounded-lg bg-slate-950 px-2 py-1.5 font-mono text-[8.5px] text-slate-100">
          {JSON.stringify(item.payload, null, 2)}
        </pre>
      </div>
    );
  }

  const tone = TONE_STYLE[item.tone];
  return (
    <div className="ml-7 flex items-start gap-1.5">
      <span className={cn("mt-1 h-1.5 w-1.5 shrink-0 rounded-full", tone.dot)} />
      <div className="min-w-0">
        <div className="flex flex-wrap items-center gap-1.5">
          <span className="text-[9.5px] font-medium text-slate-600">{item.title}</span>
          {item.nodeId ? (
            <button
              type="button"
              onClick={() => onSelectNode(item.nodeId as string)}
              className="font-mono text-[8px] text-faint hover:text-brand-ink"
            >
              {item.nodeId}
            </button>
          ) : null}
        </div>
        {item.detail ? (
          <p className="mt-0.5 whitespace-pre-wrap break-words text-[9px] leading-relaxed text-faint">
            {item.detail}
          </p>
        ) : null}
      </div>
    </div>
  );
}

export interface RunConsoleProps {
  document: GraphDocument;
  events: RunEvent[];
  playhead: number;
  record: RunRecord | null;
  status: string | null;
  connection: ConnectionState;
  task: string;
  onTaskChange: (task: string) => void;
  mode: "mock" | "real";
  errorCount: number;
  running: boolean;
  onRun: () => void;
  onCancel: () => void;
  onSelectNode: (nodeId: string) => void;
}

/**
 * 右侧运行台：对话流水 + composer + 检查器/问题（作为 children）。
 * 对话完全由 RunEvent 生成；没有事件时不编造模型发言。
 */
export function RunConsole({
  document,
  events,
  playhead,
  record,
  status,
  connection,
  task,
  onTaskChange,
  mode,
  errorCount,
  running,
  onRun,
  onCancel,
  onSelectNode,
}: RunConsoleProps) {
  const items = useMemo(() => buildFeed(document, events, playhead), [document, events, playhead]);
  const scroller = useRef<HTMLDivElement | null>(null);
  const stick = useRef(true);

  useEffect(() => {
    const element = scroller.current;
    if (element && stick.current) element.scrollTop = element.scrollHeight;
  }, [items.length, status]);

  useEffect(() => {
    stick.current = true;
    const element = scroller.current;
    if (element) element.scrollTop = element.scrollHeight;
  }, [record?.run_id]);

  const awaiting = status === "awaiting_input";
  const statusTone =
    status === "failed" || status === "cancelled"
      ? "bg-red-50 text-red-700 border-red-100"
      : status === "completed"
        ? "bg-emerald-50 text-emerald-700 border-emerald-100"
        : awaiting
          ? "bg-violet-50 text-violet-700 border-violet-100"
          : status === "running"
            ? "bg-brand-soft text-brand-ink border-brand-line"
            : "bg-slate-100 text-slate-600 border-slate-200";

  return (
    <aside
      data-testid="run-console"
      aria-label="运行控制台"
      className="hidden w-console shrink-0 flex-col border-l border-line bg-white/70 lg:flex"
    >
      <header className="flex h-11 shrink-0 items-center gap-2 border-b border-line px-3">
        <h2 className="text-[11px] font-semibold text-ink">运行</h2>
        <span
          className={cn("rounded-full border px-1.5 py-0.5 text-[8.5px] font-medium", statusTone)}
          data-testid="run-console-status"
        >
          {runStatusLabel(status)}
        </span>
        {awaiting ? (
          <span
            className="rounded-full bg-violet-600 px-1.5 py-0.5 text-[8px] font-semibold text-white"
            data-testid="awaiting-approval"
          >
            等待审批
          </span>
        ) : null}
        <span className="ml-auto flex items-center gap-2 text-[8.5px] text-faint">
          <span className="font-mono">{events.length} ev</span>
          <span
            className={cn(
              "h-1.5 w-1.5 rounded-full",
              connection === "live"
                ? "animate-pulse bg-brand"
                : connection === "error"
                  ? "bg-error"
                  : "bg-slate-300",
            )}
          />
        </span>
      </header>

      <div
        ref={scroller}
        onScroll={(event) => {
          const element = event.currentTarget;
          stick.current = element.scrollHeight - element.scrollTop - element.clientHeight < 48;
        }}
        className="min-h-[140px] flex-1 overflow-y-auto px-3 py-3"
        data-testid="run-feed"
      >
        {items.length === 0 ? (
          <div className="flex h-full flex-col items-center justify-center gap-1 px-4 text-center">
            <span className="grid h-9 w-9 place-items-center rounded-xl bg-brand-soft text-brand">✦</span>
            <b className="mt-1 text-[11px] text-slate-700">在左边拼好图，再运行</b>
            <span className="text-[9.5px] leading-relaxed text-faint">
              输入任务 → 模型 →（工具 → 回传）→ 回答。
              <br />
              图决定模型能用哪些工具、结果走到哪里。
            </span>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            {items.map((item) => (
              <FeedCard key={item.key} item={item} document={document} onSelectNode={onSelectNode} />
            ))}
          </div>
        )}
      </div>

      <div className="shrink-0 border-t border-line bg-white px-2.5 pb-2.5 pt-2">
        <div className="flex items-end gap-1.5">
          <div className="min-w-0 flex-1 rounded-xl border border-line bg-surface/70 px-2 py-1.5 transition focus-within:border-brand-line focus-within:bg-white">
            <textarea
              aria-label="运行输入 task"
              data-testid="run-task-input"
              rows={2}
              className="w-full resize-none bg-transparent text-[11px] leading-relaxed text-ink outline-none placeholder:text-faint"
              value={task}
              onChange={(event) => onTaskChange(event.target.value)}
              onKeyDown={(event) => {
                if (event.key === "Enter" && !event.shiftKey) {
                  event.preventDefault();
                  if (!running && !awaiting && errorCount === 0) onRun();
                }
              }}
              placeholder="输入任务，例如：研究一下 SSE 并给出结论"
            />
          </div>
          {running || awaiting ? (
            <button
              type="button"
              onClick={onCancel}
              data-testid="cancel-run-button"
              aria-label="停止运行"
              title="停止运行"
              className="grid h-9 w-9 shrink-0 place-items-center rounded-full border border-red-200 bg-red-50 text-[12px] text-red-700 transition hover:bg-red-100"
            >
              ■
            </button>
          ) : (
            <button
              type="button"
              onClick={onRun}
              data-testid="run-graph-button"
              aria-label={mode === "mock" ? "Mock 运行" : "真实运行"}
              disabled={errorCount > 0}
              title={
                errorCount > 0
                  ? `有 ${errorCount} 个错误，运行被禁用`
                  : mode === "mock"
                    ? "用当前草稿启动一次 Mock 运行"
                    : "用当前草稿启动一次真实模型运行"
              }
              className="grid h-9 w-9 shrink-0 place-items-center rounded-full bg-brand text-[12px] text-white shadow-[0_8px_16px_-12px_rgba(59,110,246,.95)] transition hover:bg-brand-ink disabled:cursor-not-allowed disabled:opacity-40"
            >
              ▶
            </button>
          )}
        </div>
        {errorCount > 0 ? (
          <p className="mt-1 px-0.5 text-[8px] text-red-600">
            {errorCount} 个错误，运行被禁用；修复后再试。
          </p>
        ) : (
          <p className="mt-1 px-0.5 text-[8px] leading-relaxed text-faint">
            {mode === "mock"
              ? "Mock 只演示流程，不调用模型。"
              : "真实运行会调用已配置的模型。"}
            <span className="ml-1 text-slate-300">Enter 运行 · Shift+Enter 换行</span>
          </p>
        )}
      </div>
    </aside>
  );
}
