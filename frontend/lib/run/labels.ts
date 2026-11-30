const LABELS: Record<string, string> = {
  running: "运行中",
  completed: "已完成",
  failed: "失败",
  cancelled: "已取消",
  awaiting_input: "等待审批",
  pending: "待运行",
};

export function runStatusLabel(status: string | null | undefined): string {
  if (!status) return "待运行";
  return LABELS[status] ?? status;
}
