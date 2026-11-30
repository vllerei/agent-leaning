/**
 * Run Store（Q1 §6.2，Q6 §4.9）。
 *
 * 事件由 SSE 推入这里（不走 TanStack Query）；`playhead` 支持回放截断，
 * `connection` 只描述传输状态，不参与业务推导。
 */

import { create } from "zustand";

import type { RunEvent, RunRecord, RunStatus } from "@/lib/types.generated";

export type ConnectionState = "idle" | "connecting" | "live" | "closed" | "error";
export type PlaybackSpeed = 0.5 | 1 | 2 | 4;

const MEMORY_EVENT_LIMIT = 20_000;

/**
 * 等待中的审批现场（S12）。
 *
 * 形状直接来自 `interrupt` 事件的 payload：`schema_definition` 是表单的生成依据，
 * `payload` 是给人看的待审动作——两者都在 trace 里，刷新页面也能从 GET run 拿回。
 */
export interface PendingInterrupt {
  interrupt_id: string;
  node_id: string;
  schema: string;
  schema_definition: Record<string, unknown>;
  payload: Record<string, unknown>;
}

function interruptFrom(event: RunEvent): PendingInterrupt | null {
  if (event.event !== "interrupt") return null;
  const payload = event.payload as unknown as Partial<PendingInterrupt>;
  if (!payload || typeof payload.interrupt_id !== "string") return null;
  return {
    interrupt_id: payload.interrupt_id,
    node_id: String(payload.node_id ?? event.node_id ?? ""),
    schema: String(payload.schema ?? ""),
    schema_definition: (payload.schema_definition ?? {}) as Record<string, unknown>,
    payload: (payload.payload ?? {}) as Record<string, unknown>,
  };
}

export interface RunState {
  runId: string | null;
  record: RunRecord | null;
  events: RunEvent[];
  droppedEvents: number;
  playhead: number;
  playing: boolean;
  speed: PlaybackSpeed;
  status: RunStatus | null;
  connection: ConnectionState;
  lastSeq: number;
  /** live 跟随态：新事件把播放头推到最新。手动拖/单步即退出跟随（Q9 D105）。 */
  following: boolean;
  /** S12：停在 human 节点时的审批现场；resume 事件到达即清。 */
  pendingInterrupt: PendingInterrupt | null;

  setRun: (record: RunRecord) => void;
  appendEvents: (events: RunEvent[]) => void;
  setRecord: (record: RunRecord) => void;
  setStatus: (status: RunStatus | null) => void;
  setPendingInterrupt: (interrupt: PendingInterrupt | null) => void;
  setConnection: (connection: ConnectionState) => void;
  setPlayhead: (playhead: number) => void;
  step: (delta: number) => void;
  followLive: () => void;
  togglePlaying: () => void;
  setSpeed: (speed: PlaybackSpeed) => void;
  reset: () => void;
}

const EMPTY: Pick<
  RunState,
  | "runId"
  | "record"
  | "events"
  | "droppedEvents"
  | "playhead"
  | "playing"
  | "speed"
  | "status"
  | "connection"
  | "lastSeq"
  | "following"
  | "pendingInterrupt"
> = {
  runId: null,
  record: null,
  events: [],
  droppedEvents: 0,
  playhead: 0,
  playing: false,
  speed: 1,
  status: null,
  connection: "idle",
  lastSeq: 0,
  following: true,
  pendingInterrupt: null,
};

export const useRunStore = create<RunState>((set, get) => ({
  ...EMPTY,

  setRun: (record) =>
    set({
      ...EMPTY,
      runId: record.run_id,
      record,
      status: record.status,
      connection: "connecting",
    }),

  appendEvents: (incoming) => {
    const state = get();
    const bySeq = new Map<number, RunEvent>(state.events.map((event) => [event.seq, event]));
    for (const event of incoming) {
      if (event.run_id !== state.runId) continue;
      bySeq.set(event.seq, event);
    }
    let events = [...bySeq.values()].sort((a, b) => a.seq - b.seq);
    let dropped = state.droppedEvents;
    if (events.length > MEMORY_EVENT_LIMIT) {
      dropped += events.length - MEMORY_EVENT_LIMIT;
      events = events.slice(events.length - MEMORY_EVENT_LIMIT);
    }
    const lastSeq = events.length > 0 ? (events[events.length - 1]?.seq ?? state.lastSeq) : state.lastSeq;
    const ended = events.some((event) => event.event === "run_end");
    // S12：只看这批事件——历史现场已在 state.pendingInterrupt 里，重连补发也只是重设同一个值
    let pendingInterrupt = state.pendingInterrupt;
    let status = state.status;
    for (const event of incoming) {
      const next = interruptFrom(event);
      if (next) {
        pendingInterrupt = next;
        status = "awaiting_input";
      } else if (event.event === "resume") {
        pendingInterrupt = null;
        status = "running";
      }
    }
    const endedStatus = ended
      ? ((events.find((event) => event.event === "run_end")?.payload as { status?: RunStatus })
          ?.status ?? state.status)
      : status;
    if (ended) pendingInterrupt = null;
    set({
      events,
      droppedEvents: dropped,
      lastSeq,
      pendingInterrupt,
      // D105：只有在跟随态才把播放头拽到最新；手动态下用户看到的 seq 不会跳走
      playhead: state.following ? lastSeq : state.playhead,
      status: endedStatus,
      connection: ended ? "closed" : state.connection,
    });
  },

  setRecord: (record) => set({ record, status: record.status }),
  setStatus: (status) => set({ status }),
  setPendingInterrupt: (pendingInterrupt) => set({ pendingInterrupt }),
  setConnection: (connection) => set({ connection }),
  setPlayhead: (playhead) => set({ playhead, following: false }),
  step: (delta) => {
    const state = get();
    const next = Math.min(Math.max(state.playhead + delta, 0), state.lastSeq);
    set({ playhead: next, following: false });
  },
  followLive: () => set((state) => ({ following: true, playhead: state.lastSeq })),
  togglePlaying: () => set((state) => ({ playing: !state.playing })),
  setSpeed: (speed) => set({ speed }),
  reset: () => set({ ...EMPTY }),
}));
