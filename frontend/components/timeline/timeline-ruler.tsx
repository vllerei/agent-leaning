"use client";

/**
 * 时间线刻度（Q8 §2.2）。
 *
 * Mock 运行按 **seq 等距**画刻度并标注"模拟节奏"（Q1 D25：Mock 时间戳是推导的，
 * 不能当真耗时用）；真实运行按 ts 分布。两种模式都只用同一套 seq 坐标，
 * 播放头与 span 条因此天然对齐。
 */

export interface TimelineRulerProps {
  totalSeq: number;
  mock: boolean;
}

const TICKS = 6;

export function TimelineRuler({ totalSeq, mock }: TimelineRulerProps) {
  const marks = Array.from({ length: TICKS + 1 }, (_, index) =>
    Math.round((totalSeq * index) / TICKS),
  ).filter((value, index, list) => list.indexOf(value) === index);

  return (
    <div
      className="relative h-6 shrink-0 border-b border-slate-200 text-[10px] text-slate-500"
      data-testid="timeline-ruler"
    >
      {marks.map((seq) => (
        <span
          key={seq}
          className="absolute top-0 -translate-x-1/2"
          style={{ left: `${totalSeq ? (seq / totalSeq) * 100 : 0}%` }}
        >
          <span className="block h-2 w-px bg-slate-300" />
          seq {seq}
        </span>
      ))}
      <span className="absolute bottom-0 right-0 text-[10px] text-mock">
        {mock ? "模拟节奏（按 seq 等距，不展示耗时）" : "按事件时间戳"}
      </span>
    </div>
  );
}
