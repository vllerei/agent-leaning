"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useToast } from "@/components/ui/toaster";
import { ApiClientError, api } from "@/lib/api";
import { buildMockScript, useMockStore } from "@/lib/store/mock";

/**
 * Mock 场景面板（Q15 §1.1 D161，H7）。
 *
 * 场景 = 运行输入 + MockScript 的配方（`PUT/GET /api/scenarios/{id}`，落在 `data/mocks/`）。
 * 载入时**两样一起换**：只换脚本不换 task 的话，用户拿到的不是当初那份配方，
 * 而是一个新造出来的组合——那还不如直接编辑脚本。
 */

const ID_PATTERN = /^[a-z][a-z0-9-]{0,63}$/;

export interface ScenarioPanelProps {
  task: string;
  onTaskChange: (task: string) => void;
}

export function ScenarioPanel({ task, onTaskChange }: ScenarioPanelProps) {
  const { toast } = useToast();
  const queryClient = useQueryClient();
  const applyScript = useMockStore((state) => state.applyScript);
  const [name, setName] = useState("default");
  const [busy, setBusy] = useState(false);
  // D175：场景是**全局命名空间**（跨图复用是它的用途），所以同名覆盖是真的会丢东西。
  // 后端覆盖写是明确的语义，不该被前端悄悄执行——第一次点只提醒，第二次才真写。
  const [armedOverwrite, setArmedOverwrite] = useState(false);

  const list = useQuery({
    queryKey: ["scenarios"],
    queryFn: api.listScenarios,
    staleTime: 0,
    refetchOnMount: "always",
  });
  const exists = (list.data?.scenarios ?? []).some((item) => item.scenario_id === name);

  async function save() {
    if (!ID_PATTERN.test(name)) {
      toast("场景 id 只能小写字母开头，用字母、数字与连字符", "error");
      return;
    }
    if (exists && !armedOverwrite) {
      setArmedOverwrite(true);
      toast(`场景 ${name} 已存在，再点一次「覆盖写入」才会真的盖掉它`, "info");
      return;
    }
    setBusy(true);
    try {
      await api.putScenario(name, {
        input: { task },
        mock_script: buildMockScript(useMockStore.getState()) ?? null,
      });
      void queryClient.invalidateQueries({ queryKey: ["scenarios"] });
      setArmedOverwrite(false);
      toast(exists ? `已覆盖场景 ${name}` : `场景已存为 ${name}（data/mocks/${name}.json）`);
    } catch (error: unknown) {
      toast(
        error instanceof ApiClientError ? `${error.code}：${error.message}` : "场景保存失败",
        "error",
      );
    } finally {
      setBusy(false);
    }
  }

  async function remove(id: string) {
    setBusy(true);
    try {
      await api.deleteScenario(id);
      void queryClient.invalidateQueries({ queryKey: ["scenarios"] });
      toast(`已删除场景 ${id}（已跑过的 run 不受影响，回放读 trace）`);
    } catch (error: unknown) {
      toast(error instanceof ApiClientError ? error.message : "场景删除失败", "error");
    } finally {
      setBusy(false);
    }
  }

  async function load(id: string) {
    setBusy(true);
    try {
      const scenario = await api.getScenario(id);
      applyScript(scenario.mock_script ?? {});
      onTaskChange(String(scenario.input?.task ?? ""));
      void queryClient.invalidateQueries({ queryKey: ["scenarios"] });
      toast(`已载入场景 ${id}（输入与脚本一起换）`);
    } catch (error: unknown) {
      toast(error instanceof ApiClientError ? `${error.code}：${error.message}` : "场景载入失败", "error");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex flex-col gap-1" data-testid="scenario-panel">
      <span className="text-[11px] font-medium text-slate-700">场景（输入 + Mock 脚本）</span>
      <div className="flex flex-wrap items-center gap-1">
        <input
          aria-label="场景名"
          data-testid="scenario-name"
          className="w-32 rounded border border-slate-200 px-1 py-0.5 text-[11px]"
          value={name}
          onChange={(event) => {
            setName(event.target.value);
            setArmedOverwrite(false); // 改名等于换目标，覆盖确认不该跟着走
          }}
        />
        <button
          type="button"
          onClick={save}
          disabled={busy}
          data-testid="scenario-save"
          className="rounded border border-slate-200 bg-white px-2 py-0.5 text-[11px] text-slate-700 disabled:opacity-50"
        >
          {armedOverwrite ? "确认覆盖写入" : exists ? "覆盖已有场景" : "存为场景"}
        </button>
        {armedOverwrite ? (
          <span className="text-[10px] text-amber-800" data-testid="scenario-overwrite-hint">
            场景 {name} 已存在，再点一次才真覆盖
          </span>
        ) : null}
      </div>

      {list.isPending ? <p className="text-[10px] text-slate-500">读取场景列表…</p> : null}
      {list.data && list.data.scenarios.length === 0 ? (
        <p className="text-[10px] text-slate-500">还没有场景：先配好脚本，再「存为场景」。</p>
      ) : null}

      <ul className="flex flex-col gap-1" data-testid="scenario-list">
        {(list.data?.scenarios ?? []).map((item) => (
          <li
            key={item.scenario_id}
            className="flex items-center gap-2 text-[11px]"
            data-testid={`scenario-row-${item.scenario_id}`}
          >
            <span className="font-mono text-slate-700">{item.scenario_id}</span>
            <span className="text-slate-500">
              钉 {item.node_count} 节点 · 注入 {item.fault_count} · 节奏 {item.pacing_ms}ms
            </span>
            <button
              type="button"
              onClick={() => load(item.scenario_id)}
              disabled={busy}
              data-testid={`scenario-load-${item.scenario_id}`}
              className="ml-auto rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-700 disabled:opacity-50"
            >
              载入
            </button>
            <button
              type="button"
              onClick={() => remove(item.scenario_id)}
              disabled={busy}
              data-testid={`scenario-delete-${item.scenario_id}`}
              className="rounded border border-slate-200 bg-white px-1.5 py-0.5 text-[11px] text-slate-600 disabled:opacity-50"
            >
              删
            </button>
          </li>
        ))}
      </ul>
      <p className="text-[10px] text-slate-500">
        载入会把当前脚本与运行输入一起换掉；下一次运行的请求带 <code>scenario_id</code> 时，
        后端也会按存下来的配方跑。
      </p>
    </div>
  );
}
