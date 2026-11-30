import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * M3：刷新接入、审批恢复、回放条、首页入口。
 */

async function openGraph(page: Page, template: string): Promise<{ frame: FrameLocator; graphId: string }> {
  const response = await page.request.post("/api/graphs", { data: { template } });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return { frame, graphId };
}

test("studio continuity: 运行中刷新后接入并跑完", async ({ page }) => {
  test.slow();
  const { frame } = await openGraph(page, "agent_full");
  await frame.locator("#studio-run-settings [data-studio-pacing]").evaluate((el) => {
    const input = el as HTMLInputElement;
    input.value = "4000";
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await frame.locator("#input").fill("写一个链表，并解释每一步");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toContainText("运行中", { timeout: 20_000 });

  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForLoadState("load");
  const next = page.frameLocator('[data-testid="studio-frame"]');
  await expect(next.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await page.waitForTimeout(400);

  const banner = next.locator("#studio-attach");
  await expect(banner).toBeVisible({ timeout: 60_000 });
  await expect(next.locator("#studio-attach-text")).toContainText(/运行中|等待审批/);
  await next.locator("#studio-attach-btn").click();
  await expect(next.locator("#run-status")).toHaveText("已完成", { timeout: 90_000 });
  await expect(next.locator("#studio-runview .tl-status")).toHaveText("已完成");
});

test("studio continuity: 审批等待刷新后可继续", async ({ page }) => {
  test.slow();
  const { frame } = await openGraph(page, "command_workflow");
  await frame.locator("#input").fill("hello");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toHaveText("等待审批", { timeout: 60_000 });

  await page.reload({ waitUntil: "domcontentloaded" });
  await page.waitForLoadState("load");
  const next = page.frameLocator('[data-testid="studio-frame"]');
  await expect(next.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await page.waitForTimeout(400);
  await expect(next.locator("#studio-attach")).toBeVisible({ timeout: 30_000 });
  await expect(next.locator("#studio-attach-text")).toContainText("等待审批");
  await next.locator("#studio-attach-btn").click();

  const approval = next.locator(".approval-card").first();
  await expect(approval).toBeVisible({ timeout: 30_000 });
  await approval.locator("button.approve").click();
  await expect(next.locator("#run-status")).toHaveText("已完成", { timeout: 90_000 });
});

test("studio continuity: 回放用画布底部播放条", async ({ page }) => {
  test.slow();
  const { frame } = await openGraph(page, "agent_runtime");
  await frame.locator("#input").fill("hi");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toHaveText("已完成", { timeout: 60_000 });

  await frame.locator('.cat-btn[data-cat="runs"]').click();
  const replay = frame.locator('[data-run-action="replay"]').first();
  await expect(replay).toBeVisible({ timeout: 20_000 });
  await replay.click();

  await expect(frame.locator("#studio-replay-bar")).toBeVisible({ timeout: 20_000 });
  await expect(frame.locator("#studio-replay")).toHaveCount(0);
  await expect(frame.locator("#studio-runview .tl-status")).toHaveText("回放");
  await frame.locator("#studio-replay-end").click();
  await expect(frame.locator("#studio-replay-pos")).toContainText("/");
});

test("studio continuity: 取消是两阶段的，成功后进入已取消", async ({ page }) => {
  test.slow();
  const { frame } = await openGraph(page, "agent_full");
  await frame.locator("#studio-run-settings [data-studio-pacing]").evaluate((el) => {
    const input = el as HTMLInputElement;
    input.value = "4000";
    input.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await frame.locator("#input").fill("写一个链表");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toContainText("运行中", { timeout: 20_000 });
  await frame.locator("#stop-run").click();
  await expect(frame.locator("#run-status")).toHaveText("已取消", { timeout: 30_000 });
  await expect(frame.locator("#stop-run")).toBeHidden();
});

test("studio home: / 直接打开工作台", async ({ page }) => {
  await page.goto("/");
  await expect(page).toHaveURL(/\/graphs\/[a-z0-9-]+/, { timeout: 60_000 });
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator("#nodes .node").first()).toBeVisible();
});
