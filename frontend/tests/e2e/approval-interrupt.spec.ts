import { expect, test, type Page } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q11 S2 / S3 / S6 + D126 / D127 / D128：审批中断在真实浏览器里的链路。
 *
 * 退出条件只能在这里验——"停在 human 节点"是界面上的一个状态，夹具绿灯说明不了
 * 徽标、空档、表单和取消长什么样。trace 层面的事实（一次 run_start、interrupt/resume
 * 成对）在同一条用例里用真 HTTP 复核，不靠前端推断。
 */

/** trace 里一条事件的形状（信封 15 字段冻结，这里只声明用得到的）。 */
interface TraceEvent {
  seq: number;
  event: string;
  node_id?: string;
  payload: Record<string, unknown>;
}

async function startApproval(page: Page): Promise<string> {
  const path = await openTemplate(page, "template-approval", "approval");
  await page.getByTestId("run-task-input").fill("先看看再决定");
  await page.getByTestId("run-graph-button").click();
  await expect(page.getByTestId("awaiting-approval")).toBeVisible({ timeout: 20_000 });
  return path;
}

async function latestRunId(page: Page, path: string): Promise<string> {
  const graphId = decodeURIComponent(path.split("/").pop() ?? "");
  const response = await page.request.get(`/api/runs?graph_id=${graphId}&limit=1`);
  const body = await response.json();
  const runId = String(body.runs[0]?.run_id ?? "");
  expect(runId).toMatch(/^run_/);
  return runId;
}

async function traceOf(page: Page, runId: string): Promise<TraceEvent[]> {
  const response = await page.request.get(`/api/runs/${runId}/trace`);
  expect(response.ok()).toBe(true);
  return (await response.text())
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as TraceEvent);
}

test("S2 停在审批：节点徽标 + TopBar + 照 resume_schema 生成的表单", async ({ page }) => {
  await startApproval(page);

  await expect(
    page.getByTestId("canvas-node-approve").getByTestId("run-status"),
  ).toContainText("等待输入");

  // 现场一出现就翻到中断视图：不该让用户先猜哪一格能点同意
  await expect(page.getByTestId("interrupt-tab")).toBeVisible();
  await expect(page.getByTestId("interrupt-question")).toContainText("允许执行这一步");
  await expect(page.getByTestId("approval-option-approved")).toBeVisible();
  await expect(page.getByTestId("approval-option-rejected")).toBeVisible();
  await expect(page.getByTestId("approval-field-note")).toBeVisible();
  // note 不在 required 里，decision 在：没选之前提交按钮不给点
  await expect(page.getByTestId("approval-submit")).toBeDisabled();
  await expect(page.getByTestId("approval-status")).toContainText("decision");

  // 停在审批不是终态：trace 里有 interrupt、还没有 run_end
  const runId = await latestRunId(page, new URL(page.url()).pathname);
  const events = await traceOf(page, runId);
  expect(events.some((event) => event.event === "interrupt")).toBe(true);
  expect(events.some((event) => event.event === "run_end")).toBe(false);
});

test("S3 提交批准后同一条 run 跑完，时间线留出等待审批的空档", async ({ page }) => {
  const path = await startApproval(page);
  await page.getByTestId("approval-option-approved").check();
  await page.getByTestId("approval-submit").click();

  await expect(page.getByTestId("awaiting-approval")).toBeHidden({ timeout: 20_000 });
  await expect(
    page
      .getByTestId("graph-canvas")
      .locator('[data-testid="run-status"]', { hasText: "完成" }),
  ).toHaveCount(3, { timeout: 25_000 });
  await expect(page.locator('[data-testid^="await-gap-"]')).toContainText("等待审批");

  const runId = await latestRunId(page, path);
  const events = await traceOf(page, runId);
  // 继续的是原运行：不重开 run_id，也不重发 run_start
  expect(events.filter((event) => event.event === "run_start")).toHaveLength(1);
  expect(events.filter((event) => event.event === "run_end")).toHaveLength(1);
  expect(events.filter((event) => event.event === "interrupt")).toHaveLength(1);
  const resume = events.find((event) => event.event === "resume");
  expect(resume?.payload.decision).toEqual({ decision: "approved" });
  expect(events.map((event) => event.seq)).toEqual(
    [...events.map((event) => event.seq)].sort((a, b) => a - b),
  );

  const detail = await (await page.request.get(`/api/runs/${runId}`)).json();
  expect(detail.status).toBe("completed");
  expect(detail.pending_interrupt).toBeNull();
  const started = new Set(
    events.filter((event) => event.event === "node_start").map((event) => event.node_id),
  );
  expect(started.has("finish")).toBe(true);
  expect(started.has("denied")).toBe(false);
});

test("S3b 提交拒绝走拒绝分支", async ({ page }) => {
  const path = await startApproval(page);
  await page.getByTestId("approval-option-rejected").check();
  await page.getByTestId("approval-field-note").fill("这一步我不认");
  await page.getByTestId("approval-submit").click();
  await expect(page.getByTestId("awaiting-approval")).toBeHidden({ timeout: 20_000 });

  const events = await traceOf(page, await latestRunId(page, path));
  const started = new Set(
    events.filter((event) => event.event === "node_start").map((event) => event.node_id),
  );
  expect(started.has("denied")).toBe(true);
  expect(started.has("finish")).toBe(false);
  const decision = events.find((event) => event.event === "route_decision");
  expect(decision?.payload.label).toBe("rejected");
});

test("S6 等待审批时取消 → cancelled，且这条路再也醒不过来", async ({ page }) => {
  const path = await startApproval(page);
  const runId = await latestRunId(page, path);

  await page.getByTestId("cancel-run-button").click();
  await expect(page.getByTestId("awaiting-approval")).toBeHidden({ timeout: 15_000 });

  const detail = await (await page.request.get(`/api/runs/${runId}`)).json();
  expect(detail.status).toBe("cancelled");
  expect(detail.pending_interrupt).toBeNull();
  const refused = await page.request.post(`/api/runs/${runId}/resume`, {
    data: { decision: "approved" },
  });
  expect(refused.status()).toBe(409);
  expect((await refused.json()).error.code).toBe("INCOMPATIBLE_SNAPSHOT");
});

test("R6/D129 被校验闸门拦住：面板自己展开并滚到第一条错误，运行按钮仍是禁用", async ({ page }) => {
  await openTemplate(page, "template-blank", "blank");
  const toggle = page.getByTestId("problems-toggle");
  const first = page
    .getByTestId("problems-body")
    .locator("[data-testid^='diagnostic-']")
    .first();

  // 出现 error 级诊断的那一刻面板自己展开、焦点给第一条——不依赖任何点击
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(first).toBeFocused({ timeout: 20_000 });
  await expect(first).toContainText("MISSING_INPUT_PRODUCER");
  // D113 的断言不被破坏：闸门还是 disabled（只是不再是唯一线索）
  await expect(page.getByTestId("run-graph-button")).toBeDisabled();

  // 用户仍然可以自己折叠（自动展开只在错误变多时抢一次，不是常驻状态）
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
});

test("D128 挂包入口写进 document.packs，保存后列表里 pack_slugs 有值", async ({ page }) => {
  const slug = "e2e-s12-pack";
  const written = await page.request.put(`/api/packs/${slug}`, {
    data: {
      slug,
      label: "E2E 审批包",
      tools: [],
      prompts: {},
      schemas: {},
      context_policies: {},
      guards: [],
      model_profiles: {},
      retrieval: {},
      evaluation: {},
    },
  });
  expect(written.ok()).toBe(true);

  const path = await openTemplate(page, "template-linear", "linear");
  const graphId = decodeURIComponent(path.split("/").pop() ?? "");
  await expect(page.getByTestId(`pack-option-${slug}`)).toBeVisible();
  await page.getByTestId(`pack-option-${slug}`).click();
  await page.getByTestId("save-graph-button").click();

  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(detail.document.packs).toContain(slug);
  const list = await (await page.request.get("/api/graphs")).json();
  const row = list.graphs.find((item: { graph_id: string }) => item.graph_id === graphId);
  expect(row.pack_slugs).toContain(slug);
});
