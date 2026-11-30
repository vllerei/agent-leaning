import { expect, test } from "@playwright/test";

/**
 * P2：ops 领域模板 + 审批收件箱 + 命令输出卡。
 */

test("studio ops: 领域模板、待审批收件箱、命令输出", async ({ page }) => {
  test.slow();
  const created = await page.request.post("/api/graphs", {
    data: { template: "ops_agent" },
  });
  expect(created.ok()).toBeTruthy();
  const { graph_id: graphId } = (await created.json()) as { graph_id: string };
  await page.goto(`/graphs/${graphId}`);
  const first = page.frameLocator('[data-testid="studio-frame"]');
  await expect(first.locator("#template-select")).toBeEnabled({ timeout: 60_000 });

  // 启动一次运维运行，停在审批节点。
  const started = await page.request.post(`/api/graphs/${graphId}/run`, {
    data: { mode: "mock", input: { task: "检查磁盘空间" } },
  });
  expect(started.ok()).toBeTruthy();
  const { run_id: runId } = (await started.json()) as { run_id: string };
  await expect
    .poll(async () => (await (await page.request.get(`/api/runs/${runId}`)).json()).status, {
      timeout: 30_000,
    })
    .toBe("awaiting_input");

  // 重新打开图（不带 run），从收件箱进入审批。
  await page.goto(`/graphs/${graphId}`);
  const frame = page.frameLocator('[data-testid="studio-frame"]');
  await expect(frame.locator("#template-select")).toBeEnabled({ timeout: 60_000 });
  await frame.locator("#studio-graph").click();
  await expect(frame.locator("#dock-inbox-open")).toBeVisible();
  await frame.locator("#dock-inbox-open").click();
  const inbox = frame.locator(`[data-inbox-run="${runId}"]`);
  await expect(inbox).toBeVisible({ timeout: 20_000 });
  await inbox.click();

  const attached = page.frameLocator('[data-testid="studio-frame"]');
  const approval = attached.locator(".approval-card").first();
  await expect(approval).toBeVisible({ timeout: 30_000 });
  await approval.locator("button.approve").click();
  await expect(attached.locator("#run-status")).toHaveText("已完成", { timeout: 60_000 });

  // 命令输出卡：stdout / 退出码可展开。
  await expect(attached.locator("#studio-runview")).toContainText("命令输出");
  await expect(attached.locator("#studio-runview")).toContainText("agent:");
});
