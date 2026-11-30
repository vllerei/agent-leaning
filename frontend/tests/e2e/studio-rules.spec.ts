import { expect, test, type FrameLocator, type Page } from "@playwright/test";

/**
 * M5：守卫节点规则绑定、规则库测试台、可靠性档案。
 */

async function openAgentFull(page: Page): Promise<{ frame: FrameLocator; graphId: string }> {
  const response = await page.request.post("/api/graphs", {
    data: { template: "agent_full" },
  });
  expect(response.ok()).toBeTruthy();
  const { graph_id: graphId } = (await response.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  return { frame, graphId };
}

test("studio rules: 守卫绑定 + 规则测试 + 可靠性", async ({ page }) => {
  test.slow();
  const { frame, graphId } = await openAgentFull(page);

  // 守卫节点在画布上；节点面板里是规则勾选，不是 JSON 文本。
  const guard = frame.locator('#nodes .node[data-kind="guard"]').first();
  await expect(guard).toBeVisible();
  await guard.dblclick();
  const dock = frame.locator(".studio-edit-panel");
  await expect(dock.locator('[data-rule-bind="answer_not_empty"]')).toBeChecked();
  await dock.locator('[data-rule-bind="citations_required"]').check();
  await dock.locator("#studio-node-save").click();

  // 规则库：fixture 现场测试。
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-rules-open")).toBeVisible();
  await frame.locator("#dock-rules-open").click();
  await expect(frame.locator('[data-rule-open="citations_required"]')).toBeVisible();
  await frame.locator('[data-rule-open="citations_required"]').click();
  const detail = frame.locator("#studio-rule-detail");
  await expect(detail).toContainText("citations_required");
  await detail.locator('[data-rule-fixture]').filter({ hasText: "无来源" }).click();
  await expect(frame.locator("#studio-rule-result")).toContainText("未通过");
  await detail.locator('[data-rule-fixture]').filter({ hasText: "带来源" }).click();
  await expect(frame.locator("#studio-rule-result")).toHaveText("通过");
  await frame.locator("#studio-rules-close").click();

  // 可靠性：profile retry 写入 document.reliability。
  await expect(frame.locator("#dock-reliability-open")).toBeVisible();
  await frame.locator("#dock-reliability-open").click();
  await frame.locator("#studio-rel-retry-enabled").check();
  await frame.locator("#studio-rel-attempts").fill("2");
  await frame.locator("#studio-rel-backoff").fill("100");
  await frame.locator("#studio-rel-save").click();

  // 跑一次：守卫应检查 citations，Mock 回答无来源 → 走 fail 分支。
  await frame.locator("#input").fill("写一个链表");
  await frame.locator("#run").click();
  await expect(frame.locator("#run-status")).toHaveText("已完成", { timeout: 60_000 });
  await expect(frame.locator("#studio-runview")).toContainText("输出守卫");
  await expect(frame.locator("#studio-runview")).toContainText("未通过");

  const saved = await page.request.get(`/api/graphs/${graphId}`);
  const document = (await saved.json()).document as {
    reliability?: { retry?: { max_attempts?: number; backoff_ms?: number } };
  };
  expect(document.reliability?.retry?.max_attempts).toBe(2);
  expect(document.reliability?.retry?.backoff_ms).toBe(100);
});
