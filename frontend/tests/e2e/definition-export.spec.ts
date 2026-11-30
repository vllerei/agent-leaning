import { expect, test } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q13 S16：导出按钮在真实浏览器里走一次（E2 的交互面）。
 *
 * 七类产物是否齐全、manifest 字段、以及"换个目录再跑一次 trace 一致"由
 * `tests/unit/test_s16_export.py` + `scripts/load_definition.py` 真执行验证；
 * 这里只验用户点下去看到的是什么——包括坏图被拒时说的是人话。
 */

test("导出 L1 定义包：按钮给出产物路径与项数", async ({ page }) => {
  await openTemplate(page, "template-linear", "linear");
  const button = page.getByTestId("export-graph-button");
  await expect(button).toBeEnabled();

  await button.click();
  const toast = page.getByRole("status").last();
  await expect(toast).toContainText("已导出 L1 定义包", { timeout: 30_000 });
  await expect(toast).toContainText("项产物");
  await expect(button).toBeEnabled();
});

test("坏图导出被拒：报 COMPILE_FAILED 而不是假装成功", async ({ page }) => {
  await openTemplate(page, "template-blank", "blank");
  await page.getByTestId("export-graph-button").click();
  await expect(page.getByText(/COMPILE_FAILED/).first()).toBeVisible({ timeout: 20_000 });
});
