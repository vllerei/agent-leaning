"use client";

import { SchemaForm, type SchemaFormProps } from "@/components/config/schema-form";

/**
 * 简单模式壳（Q12 §2.2）：只渲染 `x-ui.mode !== "advanced"` 的字段。
 *
 * 单独成件是因为"简单/高级"是两套面向不同读者的措辞，不是一套 UI 换个 class：
 * 简单模式要能一眼看懂这一步在干什么，高级模式才给全部参数。
 */
export function SimpleForm(props: Omit<SchemaFormProps, "mode">) {
  return <SchemaForm {...props} mode="simple" />;
}
