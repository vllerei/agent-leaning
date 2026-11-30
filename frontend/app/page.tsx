import { redirect } from "next/navigation";

/**
 * 打开网站就是工作台：服务端直接选最近一张图并重定向。
 * 不再经过首页/落地页；评委和用户一进来就能看到节点图。
 */
export const dynamic = "force-dynamic";

const API_ORIGIN =
  process.env.API_ORIGIN ?? process.env.NEXT_PUBLIC_API_ORIGIN ?? "http://127.0.0.1:8000";

type GraphList = { graphs?: Array<{ graph_id: string }> };

async function latestGraphId(): Promise<string> {
  try {
    const response = await fetch(`${API_ORIGIN}/api/graphs?limit=100`, {
      cache: "no-store",
    });
    if (response.ok) {
      const body = (await response.json()) as GraphList;
      if (body.graphs?.some((item) => item.graph_id === "workbench")) return "workbench";
      if (body.graphs?.length) return body.graphs[0].graph_id;
    }
  } catch {
    /* 后端不可达：仍然尝试打开默认工作台 */
  }
  try {
    const created = await fetch(`${API_ORIGIN}/api/graphs`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      cache: "no-store",
      body: JSON.stringify({
        template: "default_agent",
        graph_id: "workbench",
        label: "默认 Agent",
      }),
    });
    if (created.ok) {
      const record = (await created.json()) as { graph_id: string };
      return record.graph_id;
    }
  } catch {
    /* 下面回落到固定 id，让 studio 自己显示连接错误 */
  }
  return "workbench";
}

export default async function WorkspacePage() {
  const graphId = await latestGraphId();
  redirect(`/graphs/${encodeURIComponent(graphId)}`);
}
