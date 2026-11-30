import { expect, test } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q14 §1.2 pack 编辑（F3 的浏览器面）：在 /packs 写一条 node_defaults，
 * 回到图里看生效配置的来源徽标真的换成「能力包」。
 *
 * 这一条把 D155 的三级串起来跑：包写默认 → 节点没写就用它 → 节点写了就赢。
 * 后端同口径在 pytest/verify 里已有，这里只验界面有没有把事实说对人。
 */

const SLUG = "e2e-s14-pack";

test("pack 编辑 → node_defaults 生效 → 来源徽标=能力包 → 节点覆盖优先", async ({ page }) => {
  await page.goto("/packs");

  await page.getByTestId("pack-new").click();
  await page.getByTestId("pack-slug").fill(SLUG);
  await page.getByTestId("pack-label").fill("E2E S14 包");
  await page.getByTestId("pack-tool-add").click();
  await page.getByTestId("pack-tool-id-0").fill("echo");
  await page.getByTestId("pack-tool-impl-0").fill("echo");
  await page.getByTestId("pack-default-add").click();
  await page.getByTestId("pack-default-part-0").fill("tool_executor");
  await page.getByTestId("pack-default-field-0").fill("timeout_s");
  await page.getByTestId("pack-default-value-0").fill("35");
  await page.getByTestId("pack-save").click();
  await expect(page.getByTestId("packs-flash")).toContainText(`已保存 ${SLUG}`, {
    timeout: 20_000,
  });

  // 挂包（D128 的入口）并保存
  const path = await openTemplate(page, "template-linear", "linear");
  const graphId = decodeURIComponent(path.split("/").pop() ?? "");
  await page.getByRole("tab", { name: "概览" }).click();
  await page.getByTestId(`pack-option-${SLUG}`).click();
  await page.getByTestId("save-graph-button").click();

  await page.getByTestId("canvas-node-tools").click();
  await page.getByRole("tab", { name: "配置" }).click();
  await expect(page.getByTestId("config-unset")).toContainText("默认 35");
  await expect(page.getByTestId("config-source-pack")).toBeVisible();

  // 节点写了就赢：三级里 node 最高
  await page.getByTestId("config-field-timeout_s").fill("12");
  await expect(page.getByTestId("config-value")).toHaveText("12");
  await expect(page.getByTestId("config-source-node")).toBeVisible();

  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(detail.document.packs).toContain(SLUG);
});

test("包编辑写错 node_defaults 的字段名：后端 422 要说清是哪个字段", async ({ page }) => {
  await page.goto("/packs");
  await page.getByTestId("pack-new").click();
  await page.getByTestId("pack-slug").fill(`${SLUG}-bad`);
  await page.getByTestId("pack-label").fill("写错字段的包");
  await page.getByTestId("pack-default-add").click();
  await page.getByTestId("pack-default-part-0").fill("tool_executor");
  await page.getByTestId("pack-default-field-0").fill("not_a_field");
  await page.getByTestId("pack-default-value-0").fill("1");
  await page.getByTestId("pack-save").click();
  await expect(page.getByTestId("packs-flash")).toContainText("VALIDATION_FAILED", {
    timeout: 20_000,
  });
  await expect(page.getByTestId("packs-flash")).toContainText("not_a_field");
});
