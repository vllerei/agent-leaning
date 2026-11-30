"use client";

/**
 * 播放控制（Q8 §2.2/§2.3）：播放 / 暂停（Space）、单步（←/→）、调速 0.5/1/2/4、跳首尾。
 *
 * 纪律：**播放只推进 playhead，不重建 RunView**——画布与检查器由页面 selector
 * `reduceRunView(events, playhead)` 推导（Q1 §11.4），所以拖动播放头天然可回滚。
 * live 运行中 playhead 跟随最新事件（appendEvents 里做），因此播放只在运行结束后有意义。
 */

import { useEffect } from "react";

import { useRunStore } from "@/lib/store/run";
import { cn } from "@/lib/utils/cn";

const SPEEDS = [0.5, 1, 2, 4] as const;
const BASE_TICK_MS = 700;

export function ReplayControls() {
  const playhead = useRunStore((state) => state.playhead);
  const lastSeq = useRunStore((state) => state.lastSeq);
  const playing = useRunStore((state) => state.playing);
  const speed = useRunStore((state) => state.speed);
  const connection = useRunStore((state) => state.connection);
  const following = useRunStore((state) => state.following);

  const live = connection === "connecting" || connection === "live";
  const atEnd = lastSeq > 0 && playhead >= lastSeq;

  useEffect(() => {
    if (!playing) return;
    const timer = setInterval(() => {
      const state = useRunStore.getState();
      if (state.playhead >= state.lastSeq) {
        state.togglePlaying();
        return;
      }
      state.step(1);
    }, Math.max(60, BASE_TICK_MS / speed));
    return () => clearInterval(timer);
  }, [playing, speed]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT" ||
          target.isContentEditable)
      ) {
        return;
      }
      const store = useRunStore.getState();
      if (event.code === "Space") {
        event.preventDefault();
        store.togglePlaying();
      } else if (event.key === "ArrowLeft") {
        event.preventDefault();
        store.step(-1);
      } else if (event.key === "ArrowRight") {
        event.preventDefault();
        store.step(1);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <div className="flex flex-wrap items-center gap-2 text-[11px]" data-testid="replay-controls">
      <button
        type="button"
        data-testid="timeline-play"
        disabled={live || lastSeq === 0}
        title={live ? "运行中跟随最新事件，结束后可播放" : "播放 / 暂停（Space）"}
        onClick={() => {
          const store = useRunStore.getState();
          if (atEnd) store.setPlayhead(0);
          store.togglePlaying();
        }}
        className={cn(
          "rounded px-2 py-1",
          playing ? "bg-slate-900 text-white" : "bg-white text-slate-700 ring-1 ring-slate-200",
          (live || lastSeq === 0) && "cursor-not-allowed opacity-50",
        )}
      >
        {playing ? "❚❚ 暂停" : "▶ 播放"}
      </button>

      <button
        type="button"
        data-testid="timeline-jump-start"
        onClick={() => useRunStore.getState().setPlayhead(0)}
        className="rounded bg-white px-2 py-1 text-slate-700 ring-1 ring-slate-200"
        title="跳到第一条事件"
      >
        ⏮
      </button>
      <button
        type="button"
        data-testid="timeline-step-back"
        onClick={() => useRunStore.getState().step(-1)}
        className="rounded bg-white px-2 py-1 text-slate-700 ring-1 ring-slate-200"
        title="上一条事件（←）"
      >
        ←
      </button>
      <button
        type="button"
        data-testid="timeline-step-forward"
        onClick={() => useRunStore.getState().step(1)}
        className="rounded bg-white px-2 py-1 text-slate-700 ring-1 ring-slate-200"
        title="下一条事件（→）"
      >
        →
      </button>
      <button
        type="button"
        data-testid="timeline-jump-end"
        onClick={() => useRunStore.getState().setPlayhead(useRunStore.getState().lastSeq)}
        className="rounded bg-white px-2 py-1 text-slate-700 ring-1 ring-slate-200"
        title="跳到最后一条事件"
      >
        ⏭
      </button>

      <span className="flex items-center gap-1" data-testid="timeline-speed">
        {SPEEDS.map((item) => (
          <button
            key={item}
            type="button"
            onClick={() => useRunStore.getState().setSpeed(item)}
            aria-pressed={speed === item}
            className={cn(
              "rounded px-1.5 py-1",
              speed === item ? "bg-blue-600 text-white" : "bg-white text-slate-600 ring-1 ring-slate-200",
            )}
          >
            {item}×
          </button>
        ))}
      </span>

      {/* D105：手动拖播放头即退出跟随态；给一条明确的路回到 live */}
      <button
        type="button"
        data-testid="timeline-follow"
        onClick={() => useRunStore.getState().followLive()}
        aria-pressed={following}
        className={cn(
          "rounded px-2 py-1",
          following
            ? "bg-green-50 text-green-800 ring-1 ring-green-200"
            : "bg-white text-slate-700 ring-1 ring-slate-200",
        )}
        title={following ? "正在跟随最新事件" : "播放头停在历史位置，点击回到 live"}
      >
        {following ? "● 跟随 live" : "○ 回到 live"}
      </button>

      <span className="font-mono text-slate-600" data-testid="timeline-playhead-label">
        playhead {playhead}/{lastSeq}
      </span>
      <span className="sr-only" role="status" aria-live="polite" data-testid="timeline-a11y">
        播放头在第 {playhead} 条事件，共 {lastSeq} 条{live ? "（运行中跟随最新）" : ""}
      </span>
    </div>
  );
}
