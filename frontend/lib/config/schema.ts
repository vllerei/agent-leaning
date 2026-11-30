import type { JsonSchema, XUi } from "@/lib/types.generated";

/**
 * 配置面板的纯逻辑（Q12 §2.2，S13）。
 *
 * 一切字段与控件都从零件的 `config_schema`（含 `x-ui`）推导，不在前端写死字段名：
 * 零件加一个参数，面板就该多一个参数。这里只做**视图模型**，不碰 React、也不碰 store。
 */

export type ConfigMode = "simple" | "advanced";
export type ConfigSource = "node" | "pack" | "default";
export type ConfigValue = string | number | boolean | unknown[] | Record<string, unknown> | null;
export type Widget = XUi["widget"];

export interface FieldView {
  name: string;
  schema: JsonSchema;
  widget: Widget;
  mode: ConfigMode;
  group: string | null;
  help: string | null;
  order: number;
  required: boolean;
  /** oneOf 时按当前值挑中的那一支；其余类型就是 schema 本身。 */
  active: JsonSchema;
}

const DEFAULT_XUI: XUi = {
  mode: "advanced",
  widget: "input",
  order: 999,
  group: null,
  help: null,
};

export function schemaType(schema: JsonSchema): string | null {
  const type = schema.type;
  if (Array.isArray(type)) return (type as string[])[0] ?? null;
  return (type as string | null) ?? null;
}

/** 输出：oneOf 里与当前值最匹配的一支（没有就第一支）。 */
function pickBranch(schema: JsonSchema, value: unknown): JsonSchema {
  const branches = schema.oneOf ?? schema.anyOf;
  if (!branches || branches.length === 0) return schema;
  const actual = Array.isArray(value) ? "array" : value === null ? "null" : typeof value;
  return (
    branches.find((branch) => {
      const type = schemaType(branch);
      return type === null ? false : type === actual;
    }) ?? branches[0]!
  );
}

/**
 * 输出：按 `x-ui.order` 排好序的字段视图。
 *
 * 没写 `x-ui` 的字段一律当高级项（Q3 §5：默认不暴露在简单模式），
 * 因为简单模式的意义就是"只给看懂一次执行所需的那几格"。
 */
export function fieldViews(
  schema: JsonSchema | null | undefined,
  config: Record<string, unknown> = {},
): FieldView[] {
  const properties = schema?.properties;
  if (!properties) return [];
  const required = new Set(schema?.required ?? []);
  return Object.entries(properties)
    .map(([name, field]) => {
      // D154 之后 `XUi` 进入 input 流（pack 也能带 schema 本体），生成物里这些键变成可选；
      // 视图模型这一侧一律给全值，避免每个组件都要再兜一次 undefined
      const xui: XUi = {
        mode: field["x-ui"]?.mode ?? DEFAULT_XUI.mode,
        widget: field["x-ui"]?.widget ?? DEFAULT_XUI.widget,
        order: field["x-ui"]?.order ?? DEFAULT_XUI.order,
        group: field["x-ui"]?.group ?? null,
        help: field["x-ui"]?.help ?? null,
      };
      const active = pickBranch(field, config[name]);
      return {
        name,
        schema: field,
        active,
        // 这些字段在 input 流的 XUi 上是可选的，视图模型这一侧一律补全
        widget: xui.widget ?? DEFAULT_XUI.widget,
        mode: xui.mode ?? DEFAULT_XUI.mode,
        group: xui.group ?? null,
        help: xui.help ?? null,
        order: xui.order ?? DEFAULT_XUI.order,
        required: required.has(name),
      };
    })
    .sort((a, b) => a.order - b.order || a.name.localeCompare(b.name));
}

/** 输出：按模式过滤后的字段（简单模式只给非 advanced 项）。 */
export function visibleFields(fields: FieldView[], mode: ConfigMode): FieldView[] {
  return mode === "simple" ? fields.filter((field) => field.mode !== "advanced") : fields;
}

function sameValue(a: unknown, b: unknown): boolean {
  if (a === b) return true;
  try {
    return JSON.stringify(a) === JSON.stringify(b);
  } catch {
    return false;
  }
}

/**
 * 输出：简单模式下该显示只读摘要 chip 的高级字段（有值才露，空值不占地方）。
 *
 * D146：`tool_allowlist` 这类高级参数不适合给小白编辑，但"这张图允许哪些工具"是必须看得见的
 * 事实——所以只读 chip，不给输入框。
 */
export function advancedSummaryFields(
  fields: FieldView[],
  effective: Record<string, unknown> | undefined,
): FieldView[] {
  return fields.filter((field) => {
    if (field.mode !== "advanced") return false;
    const value = effective?.[field.name];
    return value !== undefined && value !== null && value !== "" &&
      !(Array.isArray(value) && value.length === 0);
  });
}

/**
 * 输出：用户**显式覆盖**的高级字段（D146：排除模板/包预填）。
 *
 * "预填"按会话基线判定：文档载入那一刻就带着的键、且值没被改过，不算用户的覆盖——
 * 否则每开一张 linear 都被提示"有 1 个高级参数仍在生效"，用户既没填过也删不掉。
 */
export function advancedOverrides(
  fields: FieldView[],
  config: Record<string, unknown> = {},
  prefilled: Record<string, unknown> = {},
): FieldView[] {
  return fields.filter((field) => {
    if (field.mode !== "advanced") return false;
    if (!Object.prototype.hasOwnProperty.call(config, field.name)) return false;
    if (
      Object.prototype.hasOwnProperty.call(prefilled, field.name) &&
      sameValue(prefilled[field.name], config[field.name])
    ) {
      return false;
    }
    return true;
  });
}

/** 输出：该字段生效值与来源；来源枚举冻结 default|pack|node（D29）。 */
export function sourceOf(
  effective: Record<string, Record<string, unknown>> | undefined,
  nodeId: string,
  field: string,
): ConfigSource | null {
  const sources = effective?.[nodeId]?.sources as Record<string, ConfigSource> | undefined;
  return sources ? (sources[field] ?? null) : null;
}

export function valueOf(
  effective: Record<string, Record<string, unknown>> | undefined,
  nodeId: string,
  field: string,
): ConfigValue | undefined {
  const config = effective?.[nodeId]?.config as Record<string, ConfigValue> | undefined;
  return config ? (config[field] ?? undefined) : undefined;
}

/**
 * 输出：本地轻量校验错误（不替代后端 L1，只为"填进去就知道错了"）。
 *
 * 后端才是权威：保存草稿不阻塞、运行才拦（Q12 R4）。这里只挡明显不合类型的输入。
 */
export function localFieldErrors(field: FieldView, value: unknown): string[] {
  const errors: string[] = [];
  const active = field.active;
  const type = schemaType(active);
  if (value === null || value === undefined || value === "") {
    if (field.required) errors.push(`${field.name} 是必填项`);
    return errors;
  }
  if (type === "number" || type === "integer") {
    const numeric = typeof value === "number" ? value : Number(value);
    if (!Number.isFinite(numeric)) {
      errors.push(`${field.name} 需要数字`);
      return errors;
    }
    if (type === "integer" && !Number.isInteger(numeric)) errors.push(`${field.name} 需要整数`);
    if (active.minimum != null && numeric < active.minimum)
      errors.push(`${field.name} 不能小于 ${active.minimum}`);
    if (active.maximum != null && numeric > active.maximum)
      errors.push(`${field.name} 不能大于 ${active.maximum}`);
    return errors;
  }
  if (type === "string") {
    const text = String(value);
    if (active.maxLength != null && text.length > active.maxLength)
      errors.push(`${field.name} 最长 ${active.maxLength} 字`);
    if (active.pattern && !new RegExp(active.pattern).test(text))
      errors.push(`${field.name} 格式不符（${active.pattern}）`);
  }
  if (active.enum && !active.enum.map(String).includes(String(value))) {
    errors.push(`${field.name} 只能是 ${active.enum.map(String).join(" / ")}`);
  }
  return errors;
}
