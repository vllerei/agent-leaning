"use client";

import { SchemaForm, type SchemaFormProps } from "@/components/config/schema-form";

/** 高级模式壳（Q12 §2.2）：全量字段，包括简单模式刻意藏起来的那些。 */
export function AdvancedForm(props: Omit<SchemaFormProps, "mode">) {
  return <SchemaForm {...props} mode="advanced" />;
}
