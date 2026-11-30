import type {
  CoverageResult,
  CreateGraphRequest,
  ExportResult,
  GraphDetail,
  GraphDiff,
  GraphDocument,
  GraphList,
  GraphSummary,
  GraphVersionList,
  PackList,
  PartsCatalog,
  PinResult,
  RunDetail,
  RunList,
  RunRecord,
  RunRequest,
  RunRestore,
  ScenarioList,
  ScenarioResult,
  TemplateList,
  UpdateGraphRequest,
  ValidateResult,
} from "./types.generated";

const API_PREFIX = "/api";

export interface AppErrorDetails {
  code: string;
  message: string;
  details?: unknown;
}

/** frontend-spec §7.3：所有 HTTP 失败统一转换为该结构。 */
export class ApiClientError extends Error {
  readonly code: string;
  readonly status: number;
  readonly details?: unknown;

  constructor(code: string, message: string, status: number, details?: unknown) {
    super(message);
    this.name = "ApiClientError";
    this.code = code;
    this.status = status;
    this.details = details;
  }
}

async function readError(response: Response): Promise<ApiClientError> {
  let body: { error?: AppErrorDetails } | null = null;
  try {
    body = (await response.json()) as { error?: AppErrorDetails };
  } catch {
    body = null;
  }
  const error = body?.error;
  return new ApiClientError(
    error?.code ?? `HTTP_${response.status}`,
    error?.message ?? `请求失败（HTTP ${response.status}）`,
    response.status,
    error?.details,
  );
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_PREFIX}${path}`, {
      ...init,
      headers: {
        Accept: "application/json",
        ...(init?.body ? { "Content-Type": "application/json" } : {}),
        ...init?.headers,
      },
    });
  } catch {
    throw new ApiClientError("NETWORK_ERROR", "无法连接后端，请确认服务已启动", 0);
  }
  if (!response.ok) {
    throw await readError(response);
  }
  return (await response.json()) as T;
}

type QueryParams = Record<string, string | number | boolean | undefined | null>;

function query(params: QueryParams): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === "") continue;
    // 布尔 false 与后端默认值一致，不写进 query，避免 URL 里出现 pinned=false 的噪音
    if (typeof value === "boolean" && !value) continue;
    search.set(key, String(value));
  }
  const text = search.toString();
  return text ? `?${text}` : "";
}

export const api = {
  /** 零件目录三数组；frontend-spec §7.2 要求长缓存。 */
  getParts(): Promise<PartsCatalog> {
    return request<PartsCatalog>("/parts");
  },

  /** 拓扑模板元数据（Q1 §17.5 D35 / Q3 §3.5）。 */
  getTemplates(): Promise<TemplateList> {
    return request<TemplateList>("/templates");
  },

  /** 图列表（Q4 §2.2，按 updated_at desc）。 */
  listGraphs(params: { limit?: number; offset?: number } = {}): Promise<GraphList> {
    return request<GraphList>(`/graphs${query(params)}`);
  },

  /** 从模板创建 revision 1（S3 只接受 template，A4）。 */
  createGraph(body: CreateGraphRequest): Promise<GraphSummary> {
    return request<GraphSummary>("/graphs", {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  /** 读取指定版本或最新版本图详情。 */
  getGraph(graphId: string, revision?: number): Promise<GraphDetail> {
    return request<GraphDetail>(`/graphs/${graphId}${query({ revision })}`);
  },

  /** 保存新 revision（Q5 D61：`{document, base_revision}`，label 取 document.label）。 */
  saveGraph(graphId: string, document: GraphDocument, baseRevision: number): Promise<GraphSummary> {
    return request<GraphSummary>(`/graphs/${graphId}`, {
      method: "PUT",
      body: JSON.stringify({ document, base_revision: baseRevision } satisfies UpdateGraphRequest),
    });
  },

  /** L0 校验（Q5 §5.1）；结果不阻塞保存，只驱动问题面板。 */
  validateGraph(document: GraphDocument, level: "fast" | "full" = "full"): Promise<ValidateResult> {
    return request<ValidateResult>("/graphs/validate", {
      method: "POST",
      body: JSON.stringify({ document, level }),
    });
  },

  /** 启动一次运行（Q6 §4.5）。 */
  startRun(graphId: string, body: RunRequest): Promise<RunRecord> {
    return request<RunRecord>(`/graphs/${graphId}/run`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  /** 运行详情：含快照身份、兼容判定与回收标志（Q10 §2.1）。 */
  getRun(runId: string): Promise<RunDetail> {
    return request<RunDetail>(`/runs/${runId}`);
  },

  /** 运行列表（Q10 §3.1）：支持按图/模式/状态/pinned 过滤。 */
  listRuns(
    params: {
      graphId?: string;
      mode?: string;
      status?: string;
      pinned?: boolean;
      limit?: number;
      offset?: number;
    } = {},
  ): Promise<RunList> {
    return request<RunList>(`/runs${query({ ...params })}`);
  },

  /** pin / 取消 pin；超过上限会抛 `PIN_LIMIT_EXCEEDED`（Q10 §2.1）。 */
  pinRun(runId: string, pinned: boolean): Promise<PinResult> {
    return request<PinResult>(`/runs/${runId}/pin`, {
      method: "POST",
      body: JSON.stringify({ pinned }),
    });
  },

  /** 删除运行（pinned 的会被拒）。 */
  deleteRun(runId: string): Promise<{ run_id: string; status: string }> {
    return request<{ run_id: string; status: string }>(`/runs/${runId}`, { method: "DELETE" });
  },

  /** 取回**这份快照自己的图**（回放页用它，不用当前草稿）。 */
  restoreRun(runId: string): Promise<RunRestore> {
    return request<RunRestore>(`/runs/${runId}/restore`, { method: "POST" });
  },

  /** 图的 revision 列表（对比用）。 */
  getVersions(graphId: string): Promise<GraphVersionList> {
    return request<GraphVersionList>(`/graphs/${graphId}/versions`);
  },

  /** 两个 revision 的结构化差异。 */
  getDiff(graphId: string, from: number, to: number): Promise<GraphDiff> {
    return request<GraphDiff>(`/graphs/${graphId}/diff${query({ from_revision: from, to_revision: to })}`);
  },

  /** L5 冒烟：用 Mock 装配真跑一遍样例输入，只回诊断（Q10 D114 手动入口）。 */
  smokeGraph(graphId: string): Promise<ValidateResult> {
    return request<ValidateResult>(`/graphs/${graphId}/smoke`, { method: "POST" });
  },

  /** 取消运行中的 run（Q6 §4.9 的 TopBar 取消按钮）。 */
  cancelRun(runId: string): Promise<RunRecord> {
    return request<RunRecord>(`/runs/${runId}/cancel`, { method: "POST" });
  },

  /**
   * S12：审批回执唤醒停在 human 节点的原运行。
   * 审批字段原样交给后端按 resume_schema 校验，未声明字段 → 422（不是前端先删掉再发）。
   */
  resumeRun(
    runId: string,
    body: { interrupt_id?: string; [key: string]: unknown },
  ): Promise<RunDetail> {
    return request<RunDetail>(`/runs/${runId}/resume`, {
      method: "POST",
      body: JSON.stringify(body),
    });
  },

  /**
   * S16：导出 L1 定义包（七类产物落在后端 data/exports/<graph_id>）。
   * MVP 的交付物就是它——导出成功与否要说得清，所以返回 includes 清单而不是布尔。
   */
  exportGraph(graphId: string): Promise<ExportResult> {
    return request<ExportResult>(`/graphs/${graphId}/export`, { method: "POST" });
  },

  /** 能力包目录（D128 的"给图挂包"从这里取 slug）。 */
  getPacks(): Promise<PackList> {
    return request<PackList>("/packs");
  },

  /** 单个包的包体（S14 编辑面板读它； schemas 存的是本体，D154）。 */
  getPack(slug: string): Promise<Record<string, unknown>> {
    return request<Record<string, unknown>>(`/packs/${slug}`);
  },

  /** 整体覆盖一个包；`impl_ref` 未注册、`node_defaults` 写错零件/字段都会 422。 */
  putPack(slug: string, pack: Record<string, unknown>): Promise<PackList> {
    return request<PackList>(`/packs/${slug}`, { method: "PUT", body: JSON.stringify(pack) });
  },

  /**
   * 分支覆盖率（F6）：省略 runId 时后端取该图最近一条已完成的运行。
   * 没有已完成的运行是 404，不是 0%——"没跑过"和"跑了都没走到"不能共用一个数字。
   */
  getCoverage(graphId: string, runId?: string): Promise<CoverageResult> {
    return request<CoverageResult>(`/graphs/${graphId}/coverage${query({ run_id: runId })}`);
  },

  /** 场景目录（D161）：面板的"有哪些配方"列表。 */
  listScenarios(): Promise<ScenarioList> {
    return request<ScenarioList>("/scenarios");
  },

  /** 读一份场景（运行输入 + Mock 脚本）。不存在是 404，不是空配方。 */
  getScenario(scenarioId: string): Promise<ScenarioResult> {
    return request<ScenarioResult>(`/scenarios/${scenarioId}`);
  },

  /** 整体覆盖存一份场景；id 规则与 graph_id 同规（非法形状后端 422）。 */
  putScenario(
    scenarioId: string,
    body: { input: Record<string, unknown>; mock_script?: Record<string, unknown> | null },
  ): Promise<ScenarioResult> {
    return request<ScenarioResult>(`/scenarios/${scenarioId}`, {
      method: "PUT",
      body: JSON.stringify(body),
    });
  },

  /** 删掉一份场景（D175）。不存在是 404；不动任何已跑过的 run——回放读 trace，不读配方。 */
  deleteScenario(scenarioId: string): Promise<{ scenario_id: string; status: string }> {
    return request<{ scenario_id: string; status: string }>(`/scenarios/${scenarioId}`, {
      method: "DELETE",
    });
  },

  /** trace 回放原文（NDJSON 字符串，前端只在需要时拉取）。 */
  async getTraceText(runId: string): Promise<string> {
    const base = process.env.NEXT_PUBLIC_API_ORIGIN ?? "";
    const response = await fetch(`${base}/api/runs/${runId}/trace`);
    if (!response.ok) {
      throw await readError(response);
    }
    return response.text();
  },
};
