/**
 * SSE 客户端（Q1 §8.1/§13.6，Q6 §4.4，Q4 D13）。
 *
 * - 直连 `NEXT_PUBLIC_API_ORIGIN`，不走 Next rewrite（rewrite 会缓冲，破坏实时性）；
 * - 按 `\\n\\n` 切帧，解析 `id:` / `event:` / `data:`；data 解析失败丢弃并计数；
 * - 断线重连带 `after_seq=已消费的最大 seq`，最多 3 次，退避 1/2/4s，20s 无消息判心跳超时；
 * - 批处理：每 50ms 或累计 50 条 flush 一次；`token` 单独 30ms 节流；flush 时按 seq 排序去重。
 */

import type { RunEvent } from "@/lib/types.generated";

export const HEARTBEAT_TIMEOUT_MS = 20_000;
export const FLUSH_INTERVAL_MS = 50;
export const FLUSH_BATCH = 50;
export const TOKEN_THROTTLE_MS = 30;
export const MAX_RECONNECTS = 3;

export interface StreamOptions {
  afterSeq?: number;
  onEvents: (events: RunEvent[]) => void;
  onConnection?: (state: "connecting" | "live" | "closed" | "error") => void;
  signal?: AbortSignal;
  origin?: string;
  /** 测试注入：单次读取的最大毫秒数，避免真的等 20s。 */
  heartbeatTimeoutMs?: number;
}

export interface SseFrame {
  id?: number;
  event?: string;
  data?: string;
}

const ORIGIN = () => process.env.NEXT_PUBLIC_API_ORIGIN ?? "";

function parseFrame(block: string): SseFrame | null {
  const frame: SseFrame = {};
  let sawField = false;
  for (const line of block.split("\n")) {
    if (line.startsWith(":")) {
      continue; // 心跳注释
    }
    const separator = line.indexOf(":");
    if (separator === -1) continue;
    const field = line.slice(0, separator);
    const value = line.slice(separator + 1).replace(/^ /, "");
    if (field === "id") {
      frame.id = Number.parseInt(value, 10);
      sawField = true;
    } else if (field === "event") {
      frame.event = value;
      sawField = true;
    } else if (field === "data") {
      frame.data = (frame.data ?? "") + value;
      sawField = true;
    }
  }
  return sawField ? frame : null;
}

function decode(block: string): RunEvent | null {
  const frame = parseFrame(block);
  if (!frame?.data) return null;
  try {
    const parsed = JSON.parse(frame.data) as RunEvent;
    if (typeof parsed.seq !== "number" || typeof parsed.event !== "string") return null;
    return parsed;
  } catch {
    return null;
  }
}

export const sse = { parseFrame, decode };

/**
 * 订阅一次运行的事件流。返回一个用于手动停止的 `close()`；
 * 流自然结束（收到 run_end 后服务端关闭）时 `onConnection("closed")`。
 */
export function streamRunEvents(runId: string, options: StreamOptions): { close: () => void } {
  const controller = new AbortController();
  const external = options.signal;
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener("abort", () => controller.abort());
  }

  let closed = false;
  let lastSeq = options.afterSeq ?? 0;
  let attempts = 0;
  const pending: RunEvent[] = [];
  const seen = new Set<number>();
  let flushTimer: ReturnType<typeof setTimeout> | null = null;
  let tokenTimer: ReturnType<typeof setTimeout> | null = null;

  const emitTokens = () => {
    if (tokenTimer) return;
    tokenTimer = setTimeout(() => {
      tokenTimer = null;
      flush();
    }, TOKEN_THROTTLE_MS);
  };

  function flush() {
    if (flushTimer) {
      clearTimeout(flushTimer);
      flushTimer = null;
    }
    if (pending.length === 0) return;
    pending.sort((a, b) => a.seq - b.seq);
    const batch = pending.splice(0, pending.length);
    options.onEvents(batch);
  }

  const queue = (event: RunEvent) => {
    if (seen.has(event.seq)) return;
    seen.add(event.seq);
    if (event.seq > lastSeq) lastSeq = event.seq;
    pending.push(event);
    if (pending.length >= FLUSH_BATCH) {
      flush();
      return;
    }
    if (event.event === "token") {
      emitTokens();
      return;
    }
    if (!flushTimer) {
      flushTimer = setTimeout(flush, FLUSH_INTERVAL_MS);
    }
  };

  const connect = async () => {
    const base = options.origin ?? ORIGIN();
    const url = `${base}/api/runs/${runId}/events?after_seq=${lastSeq}`;
    options.onConnection?.("connecting");
    let response: Response;
    try {
      response = await fetch(url, {
        headers: { Accept: "text/event-stream" },
        signal: controller.signal,
      });
    } catch {
      options.onConnection?.("error");
      return reconnect();
    }
    if (!response.ok || !response.body) {
      options.onConnection?.("error");
      return reconnect();
    }

    attempts = 0;
    options.onConnection?.("live");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";

    while (!closed) {
      const outcome = await readWithTimeout(reader, options.heartbeatTimeoutMs ?? HEARTBEAT_TIMEOUT_MS);
      if (outcome === "timeout") {
        options.onConnection?.("error");
        await safeCancel(reader);
        return reconnect();
      }
      const { done, value } = outcome;
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      let boundary = buffer.indexOf("\n\n");
      while (boundary !== -1) {
        const block = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const event = decode(block);
        if (event) queue(event);
        boundary = buffer.indexOf("\n\n");
      }
    }

    const tail = decode(buffer);
    if (tail) queue(tail);
    flush();
    options.onConnection?.("closed");
  };

  const reconnect = async () => {
    if (closed || controller.signal.aborted) return;
    if (attempts >= MAX_RECONNECTS) {
      options.onConnection?.("error");
      return;
    }
    attempts += 1;
    await sleep(2 ** (attempts - 1) * 1000);
    await connect();
  };

  void connect();

  return {
    close: () => {
      closed = true;
      flush();
      controller.abort();
    },
  };
}

type ReadOutcome = { done: boolean; value?: Uint8Array } | "timeout";

async function readWithTimeout(
  reader: ReadableStreamDefaultReader<Uint8Array>,
  timeoutMs: number,
): Promise<ReadOutcome> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const timeout = new Promise<"timeout">((resolve) => {
    timer = setTimeout(() => resolve("timeout"), timeoutMs);
  });
  try {
    return await Promise.race([reader.read(), timeout]);
  } finally {
    if (timer) clearTimeout(timer);
  }
}

async function safeCancel(reader: ReadableStreamDefaultReader<Uint8Array>) {
  try {
    await reader.cancel();
  } catch {
    // 取消失败无关紧要：连接已判定为超时
  }
}

function sleep(ms: number) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
