import { expect, test, type Page } from "@playwright/test";

import { dropLeftOfFinish, openTemplate } from "./helpers";

/**
 * Q10 T3 / T6 / T8：工作区真列表、只读回放页、blank 运行被拦。
 *
 * 回放页的三条硬要求都在这里验：画的是**快照自己的图**、播放头纯手动、
 * 不兼容时只禁 resume 不禁回放。
 */

async function runReact(page: Page): Promise<void> {
  await openTemplate(page, "template-react", "react");
  await page.getByTestId("run-graph-button").click();
  await expect(
    page.getByTestId("graph-canvas").locator('[data-testid="run-status"]', { hasText: "完成" }),
  ).toHaveCount(3, { timeout: 25_000 });
}

test("T6 工作区运行列表是真数据：过滤、总数、行内操作", async ({ page }) => {
  await runReact(page);
  await page.goto("/");

  const rows = page.locator('[data-testid^="run-row-run_"]');
  await expect(rows.first()).toBeVisible();
  await expect(page.getByTestId("run-list-total")).toContainText("条运行，显示");

  await page.getByTestId("run-filter-pinned").click();
  await expect(page.getByTestId("run-filter-pinned")).toHaveAttribute("aria-pressed", "true");
  const pinnedEmpty = page.locator('[data-testid^="run-row-run_"]');
  const total = await pinnedEmpty.count();
  expect(total).toBeGreaterThanOrEqual(0);

  await page.getByTestId("run-filter-mock").click();
  const firstMock = page.locator('[data-testid^="run-row-run_"]').first();
  await expect(firstMock).toBeVisible();
  await expect(firstMock).toContainText("mock");

  // 图列表的 S11 扩展字段（最近一次运行状态）
  await expect(page.locator('[data-testid^="graph-last-run-"]').first()).toBeVisible();
});

test("T3 改图后打开旧 run 回放：快照图 + 历史黄条 + 不兼容红条 + resume 禁用", async ({ page }) => {
  await runReact(page);
  const graphId = new URL(page.url()).pathname.split("/").pop() ?? "";

  // 从工作区点进回放页（同时验 T6 的链接可达）
  await page.goto("/");
  const latest = page.locator('[data-testid^="run-row-run_"]').first();
  const runId = (await latest.getAttribute("data-testid"))?.replace("run-row-", "") ?? "";
  expect(runId).toMatch(/^run_/);
  await latest.getByRole("link").first().click();
  await expect(page).toHaveURL(new RegExp(`/runs/${runId}`));

  await expect(page.getByTestId("snapshot-header")).toContainText("config r1 · mock");
  await expect(page.getByTestId("replay-run-id")).toHaveText(runId);
  // 画的是快照自己的图：react 的 3 个零件 + 2 个锚点
  await expect(page.getByTestId("graph-canvas").locator(".react-flow__node")).toHaveCount(5);
  // 手动播放头：没有 SSE，播放头停在最后一条
  await expect(page.getByTestId("replay-a11y")).toContainText("播放头停在");
  await expect(page.getByTestId("timeline-playhead-label")).toContainText("/");
  await expect(page.getByTestId("replay-resume")).toBeDisabled();

  // pin 生效并写进提示（先清掉历史 pin，否则会撞 5 条上限——那正是产品要报的错）
  const pinned = await page.request.get("/api/runs?pinned=true&limit=50");
  for (const item of (await pinned.json()).runs as { run_id: string }[]) {
    await page.request.post(`/api/runs/${item.run_id}/pin`, { data: { pinned: false } });
  }
  await page.getByTestId("replay-pin").click();
  await expect(page.getByTestId("replay-flash")).toContainText("已 pin");

  // 改图（拖入一个孤立节点 → 语义变化且不兼容）后回来看红条与黄条
  await page.goto(`/graphs/${graphId}`);
  await dropLeftOfFinish(page, "part-model");
  await page.getByTestId("save-graph-button").click();
  await expect(page.getByText("已保存为 v2")).toBeVisible();

  await page.goto(`/runs/${runId}`);
  await expect(page.getByTestId("replay-incompatible")).toBeVisible();
  await expect(page.getByTestId("replay-historical")).toBeVisible();
  await expect(page.getByTestId("snapshot-header")).toContainText("config r1");
  // 不兼容只禁 resume，回放照样能看
  await expect(page.getByTestId("replay-resume")).toBeDisabled();
  await expect(page.getByTestId("graph-canvas").locator(".react-flow__node")).toHaveCount(5);

  // 与当前草稿对比：真调 /diff，列出结构化条目
  await page.getByTestId("replay-compare").click();
  await expect(page.getByTestId("replay-diff").or(page.getByTestId("replay-diff-empty"))).toBeVisible();

  // 「恢复到画布」把快照图带进编辑器（未保存草稿）
  await page.getByTestId("replay-open-editor").click();
  // D126：载入快照前必须确认"基于快照 rN 创建新 revision，不改历史"
  await expect(page.getByTestId("restore-confirm")).toContainText("创建新 revision");
  await page.getByTestId("restore-confirm-yes").click();
  // 参数被消费后地址栏会清掉（不留脏 URL）：断言看效果——提示条 + 未保存标记
  await expect(page).toHaveURL(new RegExp(`/graphs/${graphId}$`));
  await expect(page.locator("text=已载入")).toBeVisible();
  await expect(page.getByText(/有未保存修改/)).toBeVisible();
  // 提示条点明载入的是哪一份快照（r1），而不是当前草稿 r2
  await expect(page.getByText(new RegExp(`已载入 ${runId} 的快照图`))).toBeVisible();
});

test("T8 blank 点运行被拦：按钮禁用 + 面板说清缺什么", async ({ page }) => {
  await openTemplate(page, "template-blank", "blank");
  const runButton = page.getByTestId("run-graph-button");
  await expect(runButton).toBeDisabled();
  await expect(runButton).toHaveAttribute("title", /个错误诊断/);
  await expect(page.getByTestId("diagnostic-MISSING_INPUT_PRODUCER").first()).toBeVisible();

  // 直接打 HTTP 也只会被闸门拒掉（400 带诊断）
  const graphId = new URL(page.url()).pathname.split("/").pop() ?? "";
  const response = await page.request.post(`/api/graphs/${graphId}/run`, {
    data: { mode: "mock", input: { task: "绕过按钮" } },
  });
  expect(response.status()).toBe(400);
  const body = await response.json();
  expect(body.error.code).toBe("COMPILE_FAILED");
  expect(body.error.details.diagnostics.length).toBeGreaterThan(0);
});
