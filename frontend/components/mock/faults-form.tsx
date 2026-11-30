"use client";

import { useMockStore, type FaultMode, type FaultSpec } from "@/lib/store/mock";

/**
 * 故障注入表单（Q14 §1.3，F5 的后半）。
 *
 * 每条注入的合法性由后端在 API 边界判（`FaultSpec` 的 mode/必填配对：raise 要 error、
 * partial 要 answers、slow 要 delay_ms），这里只把"该填的格子"露出来，不自己放宽。
 * 注入进的是运行请求 `mock_script.faults`，不改图定义。
 */
const MODES: { value: FaultMode; label: string }[] = [
  { value: "raise", label: "抛错（重试/降级）" },
  { value: "timeout", label: "超时" },
  { value: "empty", label: "空返回" },
  { value: "malformed", label: "格式不合" },
  { value: "partial", label: "分段返回" },
  // D167：这两个从"S14 前不生效"变成真实现——slow 只改节奏不改结果，
  // resume 说的是"第 N 次唤醒"，所以 target 要写审批节点的 id。
  { value: "slow", label: "变慢（事件间插延迟，不改结果）" },
  { value: "resume", label: "续跑时炸（at_call=第几次唤醒）" },
];

function blank(): FaultSpec {
  return { target: "echo", mode: "raise", at_call: 1, error: "MOCK_MISSING" };
}

export function FaultsForm() {
  const faults = useMockStore((state) => state.faults);
  const setFaults = useMockStore((state) => state.setFaults);

  function update(index: number, patch: Partial<FaultSpec>) {
    setFaults(faults.map((item, at) => (at === index ? { ...item, ...patch } : item)));
  }

  return (
    <div className="flex flex-col gap-2" data-testid="faults-form">
      <div className="flex items-center justify-between">
        <span className="text-[11px] font-medium text-slate-700">故障注入</span>
        <button
          type="button"
          data-testid="fault-add"
          onClick={() => setFaults([...faults, blank()])}
          className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-600"
        >
          加一条
        </button>
      </div>

      {faults.length === 0 ? (
        <p className="text-[10px] text-slate-500">
          没有注入：下一次运行按 Mock 脚本正常走。注入只影响下一次运行的请求，不改图。
        </p>
      ) : null}

      {faults.map((fault, index) => (
        <div
          key={`${fault.target}-${index}`}
          className="flex flex-col gap-1 rounded border border-slate-200 p-2"
          data-testid={`fault-row-${index}`}
        >
          <div className="flex flex-wrap items-center gap-1 text-[11px]">
            <input
              aria-label="故障目标"
              data-testid={`fault-target-${index}`}
              className="w-24 rounded border border-slate-200 px-1 py-0.5"
              value={fault.target}
              onChange={(event) => update(index, { target: event.target.value })}
            />
            <select
              aria-label="故障模式"
              data-testid={`fault-mode-${index}`}
              className="rounded border border-slate-200 bg-white px-1 py-0.5"
              value={fault.mode}
              onChange={(event) => update(index, { mode: event.target.value as FaultMode })}
            >
              {MODES.map((mode) => (
                <option key={mode.value} value={mode.value}>
                  {mode.value}｜{mode.label}
                </option>
              ))}
            </select>
            <label className="flex items-center gap-1">
              第
              <input
                type="number"
                min={1}
                aria-label="第几次调用"
                data-testid={`fault-at-call-${index}`}
                className="w-12 rounded border border-slate-200 px-1 py-0.5"
                value={fault.at_call ?? 1}
                onChange={(event) => update(index, { at_call: Number(event.target.value) || 1 })}
              />
              次
            </label>
            <button
              type="button"
              aria-label="删除这条注入"
              data-testid={`fault-remove-${index}`}
              onClick={() => setFaults(faults.filter((_, at) => at !== index))}
              className="ml-auto rounded border border-slate-200 px-1.5 text-[11px] text-slate-600"
            >
              删
            </button>
          </div>
          {fault.mode === "raise" ? (
            <input
              aria-label="错误码"
              data-testid={`fault-error-${index}`}
              className="rounded border border-slate-200 px-1 py-0.5 text-[11px]"
              placeholder="error，如 MOCK_MISSING"
              value={fault.error ?? ""}
              onChange={(event) => update(index, { error: event.target.value })}
            />
          ) : null}
          {fault.mode === "partial" ? (
            <input
              aria-label="分段答案"
              data-testid={`fault-answers-${index}`}
              className="rounded border border-slate-200 px-1 py-0.5 text-[11px]"
              placeholder="answers，逗号分隔"
              value={(fault.answers ?? []).join(",")}
              onChange={(event) =>
                update(index, { answers: event.target.value.split(",").filter(Boolean) })
              }
            />
          ) : null}
          {fault.mode === "slow" ? (
            <input
              type="number"
              aria-label="延迟毫秒"
              data-testid={`fault-delay-${index}`}
              className="w-28 rounded border border-slate-200 px-1 py-0.5 text-[11px]"
              placeholder="delay_ms"
              value={fault.delay_ms ?? ""}
              onChange={(event) => update(index, { delay_ms: Number(event.target.value) || 0 })}
            />
          ) : null}
        </div>
      ))}
      <p className="text-[10px] text-slate-500" data-testid="faults-note">
        七种 mode 在 Mock 下全部生效（Q15 D167）：<code>slow</code> 在事件之间插延迟、不改结果，
        <code>resume</code> 在唤醒那一次注入错误并走真实重试/降级。真实模式忽略全部注入并留一条
        warning（Q1 §10.5）。
      </p>
    </div>
  );
}
