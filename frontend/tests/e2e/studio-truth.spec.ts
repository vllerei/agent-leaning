import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * Studio M0「真实性」回归：
 * - 连接灯来自真实 /api/health，而不是固定成功；
 * - 可选接口失败不阻断编辑器；
 * - 运行中图结构只读；
 * - 模型面板只有一个主操作（验证并保存）。
 */

async function openStudio(page: Page): Promise<FrameLocator> {
  const response = await page.request.post("/api/graphs", {
    data: { template: "agent_runtime" },
  });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await expect(frame.locator("#conn-text")).toHaveText("后端已连接", { timeout: 30_000 });
  return frame;
}

test("studio truth: 连接灯反映真实健康检查", async ({ page }) => {
  const frame = await openStudio(page);

  await page.route("**/studio-api/api/health", (route) =>
    route.fulfill({
      status: 502,
      contentType: "application/json",
      body: JSON.stringify({
        error: {
          code: "UPSTREAM_UNREACHABLE",
          message: "后端不可达：http://127.0.0.1:8000",
        },
      }),
    }),
  );
  await frame.locator(".conn").click();
  await expect(frame.locator("#conn-text")).toContainText("后端不可达");
  await expect(frame.locator("#conn-dot")).toHaveClass(/err/);
});

test("studio truth: 可选接口失败不阻断编辑器", async ({ page }) => {
  await page.route("**/studio-api/api/graphs/*/bootstrap", (route) =>
    route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "TEST", message: "bootstrap down" } }),
    }),
  );
  await page.route("**/studio-api/api/packs", (route) =>
    route.fulfill({
      status: 500,
      contentType: "application/json",
      body: JSON.stringify({ error: { code: "TEST", message: "packs down" } }),
    }),
  );
  const frame = await openStudio(page);
  await expect(frame.locator("#graph-status")).toContainText("部分数据不可用");
  await expect(frame.locator("#nodes .node").first()).toBeVisible();
});

test("studio truth: 模型面板只有验证并保存", async ({ page }) => {
  const frame = await openStudio(page);
  await frame.locator("#model-select").selectOption("deepseek");
  await expect(frame.locator("#studio-real-apply")).toBeVisible();
  await expect(frame.locator("#studio-real-save")).toHaveCount(0);
  await expect(frame.locator("#studio-real-test")).toHaveCount(0);
});

test("studio truth: 运行中不能拖动节点", async ({ page }) => {
  test.slow();
  const frame = await openStudio(page);
  await frame.locator("[data-studio-pacing]").evaluate((el) => {
    const pacing = el as HTMLInputElement;
    pacing.value = "2500";
    pacing.dispatchEvent(new Event("change", { bubbles: true }));
  });
  await frame.locator("#input").fill("hi");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toContainText("运行中", { timeout: 20_000 });

  const node = frame.locator("#nodes .node").first();
  const before = await node.boundingBox();
  expect(before).not.toBeNull();
  if (!before) return;
  await page.mouse.move(before.x + 40, before.y + 20);
  await page.mouse.down();
  await page.mouse.move(before.x + 120, before.y + 80, { steps: 6 });
  await page.mouse.up();

  await expect(frame.locator("#graph-status")).toContainText("运行中不能拖动节点");
  const after = await node.boundingBox();
  expect(after?.x).toBeCloseTo(before.x, 0);
  expect(after?.y).toBeCloseTo(before.y, 0);

  await frame.locator("#stop-run").click().catch(() => undefined);
});
