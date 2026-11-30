"use client";

import { use } from "react";
import { useSearchParams } from "next/navigation";

/**
 * 编辑器直接挂载独立原型（public/studio.html）。
 *
 * 原型保留自己的布局、动效与按钮；数据层通过 /studio-api 同源流式代理接真实后端。
 * 旧的 React 编辑器不再进入这条路由。
 */
export default function GraphStudioPage({
  params,
}: {
  params: Promise<{ graphId: string }>;
}) {
  const { graphId } = use(params);
  const searchParams = useSearchParams();
  const runId = searchParams?.get("run") || "";
  // 静态 studio.html 改动频繁；带版本号避免浏览器一直用旧缓存。
  const src = `/studio.html?v=20261130-13&graph=${encodeURIComponent(graphId)}${
    runId ? `&run=${encodeURIComponent(runId)}` : ""
  }`;
  return (
    <iframe
      data-testid="studio-frame"
      title="Agent Builder Studio"
      src={src}
      className="h-screen w-full border-0 bg-white"
    />
  );
}
