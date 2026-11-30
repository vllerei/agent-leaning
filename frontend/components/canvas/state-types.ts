/**
 * 端口/通道的类型视觉常量（Q4 §4.3）。
 * 选组件常量而不是 tailwind 主题，避免把 StateType 六色污染全局 theme。
 * Q1 §15.1：不能只靠颜色区分，因此每个类型同时带文字标签与图符号。
 */

import type { StateTypeName } from "@/lib/types.generated";

export interface StateTypeStyle {
  /** handle 背景与描边色。 */
  dot: string;
  /** 文字标签底色。 */
  chip: string;
  /** 短标签（不能只靠颜色）。 */
  glyph: string;
}

export const STATE_TYPE_STYLES: Record<StateTypeName, StateTypeStyle> = {
  string: { dot: "bg-sky-500", chip: "bg-sky-50 text-sky-800", glyph: "txt" },
  number: { dot: "bg-emerald-500", chip: "bg-emerald-50 text-emerald-800", glyph: "num" },
  boolean: { dot: "bg-amber-500", chip: "bg-amber-50 text-amber-800", glyph: "bool" },
  object: { dot: "bg-violet-500", chip: "bg-violet-50 text-violet-800", glyph: "obj" },
  list: { dot: "bg-cyan-500", chip: "bg-cyan-50 text-cyan-800", glyph: "list" },
  messages: { dot: "bg-rose-500", chip: "bg-rose-50 text-rose-800", glyph: "msg" },
};

export function styleFor(stateType: StateTypeName | undefined): StateTypeStyle {
  return STATE_TYPE_STYLES[stateType ?? "string"] ?? STATE_TYPE_STYLES.string;
}
