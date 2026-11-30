"use client";

import { useEffect, useMemo, useState } from "react";

import { useRunStore } from "@/lib/store/run";

/**
 * live token 视图（Q15 §2.2 D165）：把 `token` 事件逐字追加出来，节拍 30ms。
 *
 * 只服务 real 运行——Mock 的文本是一次性生成的，逐字放出来会把"这是生成的"这件事演成
 * "这是流式的"，那种观感是假话。所以没有 token 事件时这个组件不出现（由调用方判断）。
 *
 * 时间线不跟着逐字成 span（D165）：token 聚合进节点 span，这里只是当前节点的一份现场输出。
 */

export interface TokenStreamProps {
  /** 只看这个节点的输出；null = 整次运行的全部 token。 */
  nodeId: string | null;
}

export function TokenStream({ nodeId }: TokenStreamProps) {
  const events = useRunStore((state) => state.events);
  const mock = useRunStore((state) => state.record?.mode === "mock");

  const chunks = useMemo(() => {
    if (mock) return [];
    return events
      .filter((event) => event.event === "token" && (!nodeId || event.node_id === nodeId))
      .map((event) => String((event.payload as { text?: unknown }).text ?? ""));
  }, [events, nodeId, mock]);

  const full = chunks.join("");
  // D174：live 是逐字多块 → 30ms  drip；回放只有**一条聚合**（全文在里面）→ 直接显示全文。
  // 拿一整段全文去逐字放 30ms 会把回放页变成打字机表演，而那句话本来就是"已经说完了"。
  const drip = chunks.length > 1;

  const [shown, setShown] = useState("");

  useEffect(() => {
    if (full.length === 0) {
      setShown("");
      return undefined;
    }
    if (!drip || full.length <= shown.length) {
      setShown(full);
      return undefined;
    }
    const timer = window.setInterval(() => {
      setShown((prev) => (prev.length >= full.length ? prev : full.slice(0, prev.length + 1)));
    }, 30);
    return () => window.clearInterval(timer);
  }, [full, shown.length, drip]);

  if (full.length === 0) return null;
  const remaining = Math.max(0, full.length - shown.length);

  return (
    <div className="flex flex-col gap-1" data-testid="token-stream">
      <div className="flex items-center justify-between text-[10px] text-slate-500">
        <span>{drip ? "模型输出流（real · live 逐字 30ms）" : "模型输出（回放读聚合 token，全文直显）"}</span>
        <span data-testid="token-stream-remaining">
          {remaining > 0 ? `还有 ${remaining} 字` : "已收完"}
        </span>
      </div>
      <pre className="max-h-32 overflow-auto rounded border border-slate-200 bg-white p-2 font-mono text-[11px] whitespace-pre-wrap">
        {shown}
      </pre>
    </div>
  );
}
