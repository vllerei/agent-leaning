import { expect, test, type Page } from "@playwright/test";

import { dropLeftOfFinish, dragHandle, handleRows, openTemplate } from "./helpers";

/**
 * S6/S7 的浏览器面（Q7 W4/W7/W8/W9 + Q8 V5/V6/V9/V10）。
 *
 * 口径：画布只高亮实际走的边；时间线折叠循环、播放头能把画布与检查器回滚到任意 seq；
 * Mock 一律标"模拟节奏"，不展示伪造耗时（Q1 D25 / D80）。
 */

async function createReact(page: Page) {
  return openTemplate(page, "template-react", "react");
}

async function runUntilDone(page: Page, canvas: ReturnType<Page["getByTestId"]>) {
  await page.getByTestId("run-graph-button").click();
  await expect(canvas.locator('[data-testid="run-status"]', { hasText: "完成" })).toHaveCount(3, {
    timeout: 25_000,
  });
}

test("V4/W4 react 分支：走到的边高亮、Route tab 可读", async ({ page }) => {
  await createReact(page);
  const canvas = page.getByTestId("graph-canvas");

  // 运行前先确认两个分支边都在（画布边层空掉时，这条比"样式不匹配"更早暴露）
  await expect(canvas.locator('[data-testid^="edge-label-"]')).toHaveCount(2);

  await page.getByTestId("run-task-input").fill("研究一下条件边");
  await runUntilDone(page, canvas);

  const finalBranch = canvas.locator('[data-testid="edge-label-final"]');
  const toolBranch = canvas.locator('[data-testid="edge-label-tool"]');
  // 稳定屏障：运行期间 runEdges 每次都重建画布边集合，先确认两个分支还在再断言样式
  await expect(canvas.locator('[data-testid^="edge-label-"]')).toHaveCount(2);
  await expect(finalBranch).toHaveClass(/stroke-running/);
  await expect(finalBranch).toHaveClass(/animate-pulse/);
  await expect(toolBranch).toHaveClass(/stroke-ok/);
  // 6 条边（2 分支 + 循环 + D93 收口 + 2 静态）里只有一条是活动边
  await expect(canvas.locator(".react-flow__edge")).toHaveCount(6);
  await expect(canvas.locator(".react-flow__edge path.stroke-running")).toHaveCount(1);

  // 点边走到的分支即切到 Route tab（共享选中态）
  await toolBranch.dispatchEvent("click");
  await expect(page.getByRole("tab", { name: "Route" })).toHaveAttribute("aria-selected", "true");
  await expect(page.getByTestId("route-tab")).toBeVisible();
  await expect(page.getByTestId("route-branch-tool")).toContainText("tool");
  await expect(page.getByTestId("route-branch-final")).toContainText("final");
  const decisions = page.locator('[data-testid^="route-decision-"]');
  expect(await decisions.count()).toBeGreaterThan(1);
  await expect(decisions.first()).toContainText("pending_action.action=");
  await expect(decisions.first()).toContainText("未走分支");
});

test("U9/V10 循环徽标与收口原因：未运行说上限、运行中数圈、预算耗尽可区分", async ({ page }) => {
  await createReact(page);
  const canvas = page.getByTestId("graph-canvas");
  const badge = canvas.getByTestId("loop-badge");

  await expect(badge).toHaveAttribute("data-state", "idle");
  await expect(badge).toContainText("上限 8 次");

  // 节奏 250ms：慢到能看清"第 n/8 次"，也慢到能点取消（D98）
  await page.getByTestId("run-pacing-input").fill("250");
  await page.getByTestId("run-graph-button").click();
  await expect(badge).toHaveAttribute("data-state", "running");
  await expect(badge).toHaveText(/第 [1-7]\/8 次/);

  await expect(canvas.locator('[data-testid="run-status"]', { hasText: "完成" })).toHaveCount(3, {
    timeout: 30_000,
  });
  // D104：react 的收口其实是工具预算耗尽（8/8），与"循环上限被拦"是两件事
  await expect(badge).toHaveAttribute("data-state", "tool_budget");
  await expect(badge).toContainText("工具上限 8 次");
});

test("V9 pacing 输入写入 run 请求，取消按钮真的可点", async ({ page }) => {
  await createReact(page);
  await page.getByTestId("run-pacing-input").fill("400");
  await page.getByTestId("run-graph-button").click();

  const cancel = page.getByTestId("cancel-run-button");
  await expect(cancel).toBeVisible();
  await cancel.click();
  // 能取消成功就说明节奏真的写进了 run 请求：pacing=0 时 run 早已终态，取消会拿 409

  await expect(page.getByTestId("run-a11y-summary")).toContainText("运行状态：cancelled", {
    timeout: 15_000,
  });
  await expect(cancel).toHaveCount(0);
  await expect(page.getByTestId("run-graph-button")).toBeVisible();
});

test("V5 时间线：循环折叠 + Mock 标注", async ({ page }) => {
  await createReact(page);
  const canvas = page.getByTestId("graph-canvas");
  await runUntilDone(page, canvas);

  const timeline = page.getByTestId("run-timeline");
  await expect(timeline).toBeVisible();
  await expect(page.getByTestId("timeline-ruler")).toContainText("模拟节奏");
  await expect(page.getByTestId("timeline-playhead-label")).toContainText("/");

  // 折叠段：agent/tools 的循环体（iteration>1 的连续段）默认收起来，只占一行
  const fold = page.getByTestId("loop-fold-agent+tools");
  await expect(fold).toHaveAttribute("aria-expanded", "false");
  await expect(page.getByTestId("span-group-agent#2#1")).toHaveCount(0);
  await fold.click();
  await expect(fold).toHaveAttribute("aria-expanded", "true");
  await expect(page.getByTestId("span-group-agent#2#1")).toBeVisible();
  // span 行不编造耗时（Mock duration_ms=null）
  await expect(page.getByTestId("span-row-sp_000000000001")).toContainText("路由 tool");
  await expect(page.getByTestId("span-row-sp_000000000002")).toContainText("模拟节奏");

  // U9/D106：段内圈号是"第几圈"，不是 iteration 值
  await expect(page.getByTestId("span-group-agent#2#1")).toContainText("第 1 圈");
  await expect(page.getByTestId("span-group-tools#2#1")).toContainText("第 2 圈");
  // U9/D104：收口原因写进时间线
  await expect(page.getByTestId("run-closure")).toContainText("工具调用达上限后收口");
});

test("V6 播放头：回滚与前进时画布和检查器同步", async ({ page }) => {
  await createReact(page);
  const canvas = page.getByTestId("graph-canvas");
  await runUntilDone(page, canvas);

  const doneChips = canvas.locator('[data-testid="run-status"]', { hasText: "完成" });
  await expect(doneChips).toHaveCount(3);

  await page.getByTestId("timeline-jump-start").click();
  await expect(page.getByTestId("timeline-playhead-label")).toContainText("playhead 0/");
  // 零事件时不该有运行徽标：徽标由事件推导，不预设"未运行"占位
  await expect(canvas.locator('[data-testid="run-status"]')).toHaveCount(0);

  // 单步（按钮与 → 键等价，← 可回退）
  await page.getByTestId("timeline-step-forward").click();
  await expect(page.getByTestId("timeline-playhead-label")).toContainText("playhead 1/");
  await page.getByTestId("timeline-step-back").click();
  await expect(page.getByTestId("timeline-playhead-label")).toContainText("playhead 0/");

  // 检查器 State tab 也随之回滚：播放头归零后没有任何 delta
  await page.getByRole("tab", { name: "State" }).click();
  await expect(page.getByTestId("state-delta-pending_action")).toHaveCount(0);
  // 拖播放头到最后：状态与 delta 都回来（同源归约，不是重建）
  await page.getByTestId("timeline-jump-end").click();
  await expect(doneChips).toHaveCount(3);
  await expect(page.getByTestId("state-delta-pending_action").first()).toBeVisible();

  // Space 播放：从头推进
  await page.getByTestId("timeline-jump-start").click();
  await page.locator("#timeline-heading").click();
  await page.keyboard.press("Space");
  await expect(page.getByTestId("timeline-play")).toContainText("暂停");
  await expect(page.getByTestId("timeline-playhead-label")).not.toContainText("playhead 0/", {
    timeout: 5_000,
  });
});

test("U7 浏览器建条件边 → 缺分支撞出 ROUTE_INCOMPLETE 并定位到边", async ({ page }) => {
  await createReact(page);
  const canvas = page.getByTestId("graph-canvas");

  // 选中收口边 tools→finish（docId，D107），转为条件边
  await canvas.locator('.react-flow__edge[data-id="e_00000005"]').dispatchEvent("click");
  await page.getByRole("tab", { name: "边" }).click();
  await expect(page.getByTestId("edge-tab")).toContainText("e_00000005");
  await expect(page.getByTestId("edge-kind")).toHaveText("静态边");

  await page.getByTestId("edge-router-select").selectOption("next_action");
  await expect(page.getByTestId("edge-kind")).toHaveText("条件边");
  await expect(page.getByTestId("edge-route-target-tool")).toHaveValue("finish");
  await expect(page.getByTestId("edge-route-target-final")).toHaveValue("finish");

  // 删掉 final 分支：草稿允许保存，但 routes 不再恰好等于 labels（D48）
  await page.getByTestId("edge-route-remove-final").click();
  await expect(page.getByTestId("edge-routes-missing")).toContainText("缺 label：final");

  const diagnostic = page.getByTestId("diagnostic-ROUTE_INCOMPLETE");
  await expect(diagnostic).toBeVisible({ timeout: 10_000 });
  await expect(diagnostic).toContainText("final");

  // 保存草稿仍成功（Q1 §10.4：允许不合法草稿，拦截在运行）
  await page.getByTestId("save-graph-button").click();
  await expect(page.getByText("已保存为 v2")).toBeVisible();

  // 点诊断条目应把选中态还回这条边（D107：坐标是 docId，不是渲染 key）
  await canvas.click({ position: { x: 20, y: 20 } }); // 点空白清选中
  await expect(page.getByRole("tab", { name: "边" })).toHaveCount(0);
  await diagnostic.click();
  await page.getByRole("tab", { name: "边" }).click();
  await expect(page.getByTestId("edge-tab")).toContainText("e_00000005");

  // 补回分支后诊断消失
  await page.getByTestId("edge-route-add-select").selectOption("final");
  await expect(page.getByTestId("diagnostic-ROUTE_INCOMPLETE")).toHaveCount(0, { timeout: 10_000 });
});

test("U8 手动拖播放头不被新事件拽回，「回到 live」恢复跟随", async ({ page }) => {
  await createReact(page);
  await page.getByTestId("run-pacing-input").fill("400");
  await page.getByTestId("run-graph-button").click();

  const label = page.getByTestId("timeline-playhead-label");
  // 等运行真的在推进（跟随态下 playhead 会自己走）
  await expect(label).toContainText(/playhead [1-9][0-9]*\//, { timeout: 15_000 });

  await page.getByTestId("timeline-step-back").click(); // 手动 = 退出跟随
  const headOf = async () =>
    Number(/playhead (\d+)/.exec((await label.textContent()) ?? "")?.[1] ?? -1);
  const parked = await headOf();
  expect(parked).toBeGreaterThanOrEqual(0);

  await page.waitForTimeout(1_500); // 期间还有新事件进来
  expect(await headOf()).toBe(parked); // 播放头没被拽走
  const tailOf = async () =>
    Number(/\/(\d+)/.exec((await label.textContent()) ?? "")?.[1] ?? -1);
  expect(await tailOf()).toBeGreaterThan(parked); // lastSeq 确实前进了

  await page.getByTestId("timeline-follow").click();
  expect(await headOf()).toBe(await tailOf());
});

test("W7 多端口节点的每个端口都能起线", async ({ page }) => {
  await openTemplate(page, "template-blank", "blank");
  const canvas = page.getByTestId("graph-canvas");
  await dropLeftOfFinish(page, "part-model");
  await expect(canvas.locator(".react-flow__node")).toHaveCount(4);

  const rows = await handleRows(page);
  const modelOutputs = rows.filter((row) => row.startsWith("model") && row.includes("|R|"));
  const distinctY = new Set(modelOutputs.map((row) => Number(row.split("|").pop())));
  expect(modelOutputs.length).toBe(2);
  expect(distinctY.size).toBe(2);

  await dragHandle(
    page,
    canvas.locator('[data-handleid="pending_action"].react-flow__handle-right'),
    canvas.locator('[data-id="finish"] [data-handleid="answer"].react-flow__handle-left'),
  );
  await expect(page.getByTestId("connection-reason")).toContainText("类型不匹配");
});

test("W8/W9 提示条不引起画布位移 + 右栏互不挤压", async ({ page }) => {
  await openTemplate(page, "template-blank", "blank");
  const canvas = page.getByTestId("graph-canvas");
  const before = await canvas.boundingBox();
  expect(before).not.toBeNull();

  // 先做拖拽（页面刚稳定，端口命中最可靠），再验提示条没把画布顶下去
  await dropLeftOfFinish(page, "part-model");
  await dragHandle(
    page,
    canvas.locator('[data-handleid="pending_action"].react-flow__handle-right'),
    canvas.locator('[data-id="finish"] [data-handleid="answer"].react-flow__handle-left'),
  );
  await expect(page.getByTestId("connection-reason")).toBeVisible();
  const after = await canvas.boundingBox();
  expect(Math.round(after?.y ?? -1)).toBe(Math.round(before?.y ?? -2));
  expect(Math.round(after?.height ?? -1)).toBe(Math.round(before?.height ?? -2));

  // D82：折叠问题面板不吃掉检查器的点击区，展开后各自滚动
  const inspector = page.getByRole("region", { name: /检查器/ });
  const toggle = page.getByTestId("problems-toggle");
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await toggle.click();
  await expect(page.getByTestId("problems-body")).toHaveCount(0);
  await page.getByRole("tab", { name: "State" }).click();
  await expect(inspector).toBeVisible();
  await toggle.click();
  await expect(page.getByTestId("problems-body")).toBeVisible();
});
