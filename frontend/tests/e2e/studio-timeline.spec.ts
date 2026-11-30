import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * M1：运行时间线与回放同构。
 * - 一次运行能按「分级 → 规划 → 步骤 → 汇总 → 守卫 → 输出」读完；
 * - 最终答复不再重复思考过程；
 * - 回放复用同一个时间线渲染器。
 */

async function openAgentStudio(page: Page): Promise<FrameLocator> {
  const response = await page.request.post("/api/graphs", {
    data: { template: "agent_runtime" },
  });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return frame;
}

test("studio timeline: 运行可读、答复不重复思考、回放同构", async ({ page }) => {
  test.slow();
  const frame = await openAgentStudio(page);
  await frame.locator("#input").fill(
    "请分步骤完成一个稍复杂的任务：先分析需求，再列出三个执行步骤，然后逐步给出结果，最后汇总成一份完整的说明。",
  );
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toHaveText("已完成", { timeout: 60_000 });

  const timeline = frame.locator("#studio-runview");
  await expect(timeline).toBeVisible();
  await expect(timeline.locator(".tl-status")).toHaveText("已完成");
  const titles = timeline.locator(".tl-title");
  await expect(titles.filter({ hasText: "任务分级" })).toHaveCount(1);
  await expect(titles.filter({ hasText: "汇总" })).toHaveCount(1);
  await expect(timeline.locator(".tl-block").first()).toBeVisible();

  // 最终答复只保留答案，不再把思考过程重复塞进气泡。
  await expect(frame.locator("#messages .thought-box")).toHaveCount(0);
  await expect(frame.locator("#messages .process-btn")).toHaveCount(0);

  // 回放：同一个时间线，状态标成“回放”。
  await frame.locator('.cat-btn[data-cat="runs"]').click();
  const replay = frame.locator('[data-run-action="replay"]').first();
  await expect(replay).toBeVisible({ timeout: 20_000 });
  await replay.click();
  await expect(timeline.locator(".tl-status")).toHaveText("回放", { timeout: 20_000 });
  await expect(timeline.locator(".tl-block").first()).toBeVisible();
});
