import { expect, test } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q9 D109/D110（U10）：1280×720 project。
 * 窄屏下三栏放不下 → 检查器改抽屉；时间线矮屏默认折叠，保证画布至少 480px 高。
 */

test("1280×720：时间线默认折叠且画布够高；<1280 检查器走抽屉", async ({ page }) => {
  await openTemplate(page, "template-react", "react");
  const canvas = page.getByTestId("graph-canvas");

  const timeline = page.getByTestId("run-timeline");
  await expect(timeline).toBeVisible();
  await expect(page.getByTestId("timeline-toggle")).toContainText("展开时间线");
  await expect(page.getByTestId("timeline-rows")).toHaveCount(0);

  const box = await canvas.boundingBox();
  expect(box).not.toBeNull();
  expect(box?.height).toBeGreaterThanOrEqual(480);

  // 展开后仍能收回去（折叠不是单向的）
  await page.getByTestId("timeline-toggle").click();
  await expect(page.getByTestId("timeline-rows")).toBeVisible();
  await page.getByTestId("timeline-toggle").click();
  await expect(page.getByTestId("timeline-rows")).toHaveCount(0);

  // 宽到 1200：xl 三栏断掉，检查器改抽屉
  await page.setViewportSize({ width: 1200, height: 720 });
  await expect(page.getByRole("region", { name: /检查器/ })).toBeHidden();
  await page.getByTestId("inspector-drawer-toggle").click();
  const drawer = page.getByTestId("inspector-drawer");
  await expect(drawer).toBeVisible();
  await expect(drawer.getByRole("region", { name: /检查器/ })).toBeVisible();
  await expect(drawer.getByRole("tab", { name: "State" })).toBeVisible();
  await page.getByTestId("inspector-drawer-close").click();
  await expect(drawer).toHaveCount(0);

  // 回到宽屏：抽屉按钮退场，三栏回来
  await page.setViewportSize({ width: 1440, height: 900 });
  await expect(page.getByTestId("inspector-drawer-toggle")).toBeHidden();
  await expect(page.getByRole("region", { name: /检查器/ })).toBeVisible();
});

test("T11 窄屏抽屉里也能编辑条件边（Q10 D119）", async ({ page }) => {
  await openTemplate(page, "template-react", "react");
  await page.setViewportSize({ width: 1200, height: 720 });
  const canvas = page.getByTestId("graph-canvas");

  // 先在还能看见画布时选中收口边
  await canvas.locator('.react-flow__edge[data-id="e_00000005"]').dispatchEvent("click");
  await page.getByTestId("inspector-drawer-toggle").click();
  const drawer = page.getByTestId("inspector-drawer");
  await expect(drawer).toBeVisible();

  await drawer.getByRole("tab", { name: "边" }).click();
  await expect(drawer.getByTestId("edge-kind")).toHaveText("静态边");
  await drawer.getByTestId("edge-router-select").selectOption("next_action");
  await expect(drawer.getByTestId("edge-kind")).toHaveText("条件边");
  await expect(drawer.getByTestId("edge-route-target-tool")).toBeVisible();

  // 删掉一个分支 → 抽屉里的问题面板要能报出来（L2 单一口径）
  await drawer.getByTestId("edge-route-remove-final").click();
  await expect(drawer.getByTestId("diagnostic-ROUTE_INCOMPLETE")).toBeVisible({ timeout: 15_000 });
  await expect(drawer.getByTestId("edge-routes-missing")).toContainText("缺 label：final");
});
