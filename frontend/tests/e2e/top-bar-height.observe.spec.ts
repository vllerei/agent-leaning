import { expect, test } from "@playwright/test";

import { openTemplate } from "./helpers";

/**
 * 顶栏高度**观测**（Q16 D176：从 S15 的硬门禁降级为报告）。
 *
 * 为什么保留但不 gate：S15 我加模式控件时确实把顶栏撑换行了，画布被顶下去、拖拽族跟着红，
 * 这条量高度当场抓到过一次真问题——所以它有价值。但把"永远只能一行"写成门禁是对未来 UI 的
 * 过度约束（真要两行控件的合理需求是存在的），布局稳定的正解是 nodes-ready/冻结布局信号
 * 而不是行数。于是：跑、报数字、不 gate（`observation` project，与 drag 同等待遇）。
 */

const SINGLE_LINE_LIMIT = 70;

test("观测：顶栏在 1680 下的高度（换行只报告，不 gate）", async ({ page }) => {
  await openTemplate(page, "template-react", "react");
  const header = page.getByTestId("top-bar");
  const mockHeight = (await header.boundingBox())?.height ?? 0;

  await page.getByTestId("run-mode-select").selectOption("real");
  const realHeight = (await header.boundingBox())?.height ?? 0;

  // 报告值：轮到这一步的日志里能直接看到数字，不用打开 trace
  console.log(
    `[observation] 顶栏高度 Mock=${mockHeight}px Real=${realHeight}px` +
      `（单行上限 ${SINGLE_LINE_LIMIT}px；超出=换行，画布可能被顶下去）`
  );
  expect(mockHeight, "顶栏应该存在并可量").toBeGreaterThan(0);
});
