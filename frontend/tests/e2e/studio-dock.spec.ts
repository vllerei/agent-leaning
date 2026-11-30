import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * M2：右侧 Dock（配置 / 运行 / 证据）与画布去日志化。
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

test("studio dock: 配置弹层、单新建入口、证据详情、快照入口移除", async ({ page }) => {
  test.slow();
  const frame = await openAgentStudio(page);

  // 快照 dock 已移除；输入/路由是视图节点。
  await expect(frame.locator("#snapshot-dock")).toHaveCount(0);
  await expect(frame.locator(".node.is-synthetic").first()).toBeVisible();
  await expect(frame.locator(".chat-pane [data-dock-tab]")).toHaveCount(0);

  // 图设置只在左栏工具里提供操作，不再有信息板。
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-readiness-open")).toBeVisible();
  await expect(frame.locator("#dock-new-agent")).toHaveCount(0);
  await frame.locator("#cat-back").click();
  await frame.locator("#studio-new").click();
  await expect(frame.locator("#studio-new-menu")).toBeVisible();
  await expect(frame.locator('[data-new-template="default_agent"]')).toBeVisible();
  await expect(frame.locator('[data-new-template="blank"]')).toBeVisible();
  await frame.locator("#studio-new").click();

  // 双击真实节点：配置面板贴着节点弹出，不在聊天区。
  const realNode = frame.locator("#nodes .node:not(.is-synthetic)").first();
  await realNode.dblclick();
  const nodePanel = frame.locator(".studio-edit-panel");
  await expect(nodePanel).toBeVisible();
  const position = await nodePanel.evaluate((el) => getComputedStyle(el).position);
  expect(position).toBe("fixed");
  await nodePanel.locator(".cfg-close").click();

  // 先跑一次，运行记录里才有可选的运行详情。
  await frame.locator("#input").fill("hi");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toHaveText("已完成", { timeout: 60_000 });

  await frame.locator('.cat-btn[data-cat="runs"]').click();
  const card = frame.locator("[data-run-select]").first();
  await expect(card).toBeVisible({ timeout: 20_000 });
  await card.click();
  await expect(frame.locator("#dock-evidence")).toContainText("运行详情");
  await expect(frame.locator("#dock-evidence")).toContainText("回放轨迹");
  await frame.locator("#studio-runs-modal-close").click();

  // 左栏工具入口：版本 / 导出可达。
  await frame.locator("#studio-graph").click();
  await frame.locator("#dock-graph-open").click();
  await expect(frame.locator("#studio-settings-export")).toBeVisible();
  await expect(frame.locator("#studio-graph-back")).toBeVisible();
});
