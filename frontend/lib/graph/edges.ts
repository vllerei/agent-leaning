/**
 * 边渲染口径与自检（Q9 D107 / D108）。
 *
 * 契约与诊断里的边身份一律是文档 `EdgeSpec.id`（D107）；ReactFlow 一根边只能有一个目标，
 * 所以条件边按分支展开成 `${id}:${label}` 的**渲染 key**，仅在前端内部使用。
 * `edgeHealthCheck` 用来发现"画布边层比文档少边"这类渲染事故（D108）。
 */

import type { GraphDocument } from "@/lib/types.generated";

export const RENDER_KEY_SEPARATOR = ":";

export function branchRenderKey(edgeId: string, label: string): string {
  return `${edgeId}${RENDER_KEY_SEPARATOR}${label}`;
}

/** 输出：文档展开成画布应有的渲染 key 列表（顺序与文档一致）。 */
export function expectedRenderKeys(document: GraphDocument | null | undefined): string[] {
  const keys: string[] = [];
  for (const edge of document?.edges ?? []) {
    if (edge.router && edge.routes) {
      for (const label of Object.keys(edge.routes)) keys.push(branchRenderKey(edge.id, label));
      continue;
    }
    if (edge.target) keys.push(edge.id);
  }
  return keys;
}

export interface EdgeHealth {
  ok: boolean;
  missing: string[];
  extra: string[];
}

/** 用"应有 key 列表"直接比对（画布侧用，避免再从文档展开一次）。 */
export function edgeHealthCheckFrom(expected: string[], renderedKeys: string[]): EdgeHealth {
  const rendered = new Set(renderedKeys);
  const expectedSet = new Set(expected);
  return {
    ok: expected.length === renderedKeys.length && expected.every((key) => rendered.has(key)),
    missing: expected.filter((key) => !rendered.has(key)),
    extra: renderedKeys.filter((key) => !expectedSet.has(key)),
  };
}

export function edgeHealthCheck(
  document: GraphDocument | null | undefined,
  renderedKeys: string[],
): EdgeHealth {
  const expected = expectedRenderKeys(document);
  const rendered = new Set(renderedKeys);
  const expectedSet = new Set(expected);
  return {
    ok: expected.length === renderedKeys.length && expected.every((key) => rendered.has(key)),
    missing: expected.filter((key) => !rendered.has(key)),
    extra: renderedKeys.filter((key) => !expectedSet.has(key)),
  };
}
