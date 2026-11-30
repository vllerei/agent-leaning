import { expect, test } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * Q15 S15 的真实模式在浏览器里的样子（H2 / D164 / D166）。
 *
 * 这里**故意不给后端配凭据**：真实模式该被拒，而且要说清缺哪几项。
 * 真跑通（token 流、真耗时、成本）的证据在 `verify_s15.py` 与 pytest 的本地假 base_url 里，
 * 不在浏览器里重复一遍——那需要给 E2E 的后端注入凭据，会把"缺配置必须拒"这条路验没了。
 */

test("H2 真实模式缺凭据：拒绝启动、逐项点名、运行没起来", async ({ page }) => {
  await openTemplate(page, "template-linear", "linear");
  await expect(page.getByTestId("run-mode-select")).toHaveValue("mock");
  await page.getByTestId("run-mode-select").selectOption("real");

  // D98/D166：real 下节奏旋钮让位给 run 级预算，两种模式的控件数持平（顶栏不换行 = 画布不漂）
  await expect(page.getByTestId("run-budget-tokens")).toBeVisible();
  await expect(page.getByTestId("run-pacing-input")).toHaveCount(0);
  await expect(page.getByTestId("run-graph-button")).toContainText("真实运行");

  await page.getByTestId("run-graph-button").click();
  const toast = page.getByRole("status").last();
  await expect(toast).toContainText("VALIDATION_FAILED", { timeout: 20_000 });
  for (const name of ["LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"]) {
    await expect(toast).toContainText(name);
  }
  // 被拒的运行不该建立事件流
  await expect(page.getByTestId("run-connection")).toContainText("未连接");
  const runs = await (
    await page.request.get(`/api/runs?graph_id=${encodeURIComponent(
      decodeURIComponent(new URL(page.url()).pathname.split("/").pop() ?? "")
    )}&mode=real`)
  ).json();
  expect(runs.total).toBe(0);
});

test("D166 预算填了才随运行请求发出去，且是 run 级不是图级", async ({ page }) => {
  await openTemplate(page, "template-linear", "linear");
  await page.getByTestId("run-mode-select").selectOption("real");
  await page.getByTestId("run-budget-tokens").fill("500");
  await page.getByTestId("run-budget-cost").fill("0.02");

  const request = page
    .waitForRequest((item) => item.url().endsWith("/run"), { timeout: 20_000 })
    .catch(() => null);
  await page.getByTestId("run-graph-button").click();
  const sent = await request;
  expect(sent, "点运行应该发出 /run 请求").not.toBeNull();
  const body = JSON.parse(String(sent?.postData())) as Record<string, unknown>;
  expect(body.mode).toBe("real");
  expect(body.budget).toEqual({ max_tokens: 500, max_cost_usd: 0.02 });

  // 预算不该进图定义：文档里出现 budget 键就说明它被误写成图级配置了
  const graphId = decodeURIComponent(new URL(page.url()).pathname.split("/").pop() ?? "");
  const detail = await (await page.request.get(`/api/graphs/${graphId}`)).json();
  expect(JSON.stringify(detail.document)).not.toContain("max_tokens");

  // Mock 模式下这两个输入框不出现（不产生账单，就不给一个会被忽略的格子）
  await page.getByTestId("run-mode-select").selectOption("mock");
  await expect(page.getByTestId("run-budget-tokens")).toHaveCount(0);
  await expect(page.getByTestId("run-pacing-input")).toBeVisible();
});

/*
 * 顶栏高度**不在这里量了**（Q16 D176）。S15 我把它做成硬门禁，理由是"加控件把行撑爆会
 * 让画布漂、拖拽族跟着红"（那次确实抓到一个真换行）；但把"永远只能一行"写死成门禁，
 * 是对未来 UI 的过度约束——布局稳定的真正保障是 nodes-ready/冻结布局信号，不是行数。
 * 现在它移进 `top-bar-height.observe.spec.ts`：observation project 只报告、不 gate。
 */
