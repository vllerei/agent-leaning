import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { SchemaForm } from "@/components/config/schema-form";
import { validateJsonConfig } from "@/components/config/json-editor";
import {
  advancedOverrides,
  advancedSummaryFields,
  fieldViews,
  localFieldErrors,
  sourceOf,
  valueOf,
  visibleFields,
} from "@/lib/config/schema";
import { deleteNodeConfig } from "@/lib/graph/edit";
import type { JsonSchema } from "@/lib/types.generated";

/**
 * S13 配置面板的口径测试（R2/R3 的单元层）：
 * 控件来自 schema、来源徽标来自后端三级结果、恢复默认是**删键**而不是写默认值。
 */

const schema = {
  type: "object",
  properties: {
    timeout_s: {
      type: "integer",
      default: 20,
      minimum: 1,
      maximum: 120,
      "x-ui": { mode: "simple", widget: "slider", order: 10, group: "basic", help: "单次工具调用超时" },
    },
    tool_allowlist: {
      type: "array",
      items: { type: "string" },
      default: [],
      // 真实零件就是这个口径：tool_allowlist 是 advanced（Q13 D146 讨论的正是它）
      "x-ui": { mode: "advanced", widget: "input", order: 20, group: "basic", help: null },
    },
    temperature: {
      type: "number",
      default: 0.2,
      "x-ui": { mode: "advanced", widget: "input", order: 5, group: null, help: null },
    },
    mode_hint: {
      type: "string",
      enum: ["friendly", "terse"],
      "x-ui": { mode: "advanced", widget: "select", order: 60, group: null, help: null },
    },
  },
  required: ["tool_allowlist"],
} as unknown as JsonSchema;

const EFFECTIVE = {
  tools: {
    config: { timeout_s: 35, tool_allowlist: ["echo"], temperature: 0.2 },
    sources: { timeout_s: "pack", tool_allowlist: "node", temperature: "default" },
  },
} as unknown as Record<string, Record<string, unknown>>;

describe("config/schema 纯逻辑", () => {
  it("按 x-ui.order 排序，简单模式只给非 advanced 字段", () => {
    const fields = fieldViews(schema);
    expect(fields.map((field) => field.name)).toEqual([
      "temperature",
      "timeout_s",
      "tool_allowlist",
      "mode_hint",
    ]);
    expect(visibleFields(fields, "simple").map((field) => field.name)).toEqual(["timeout_s"]);
    expect(visibleFields(fields, "advanced")).toHaveLength(4);
  });

  it("没写 x-ui 的字段算高级项（简单模式是'一眼看懂'，不是全暴露）", () => {
    const bare = {
      type: "object",
      properties: { raw: { type: "string" } },
    } as unknown as JsonSchema;
    const [field] = fieldViews(bare);
    expect(field?.mode).toBe("advanced");
    expect(field?.widget).toBe("input");
  });

  it("advancedOverrides 只数显式写了的", () => {
    const fields = fieldViews(schema);
    expect(advancedOverrides(fields, { temperature: 0.8 }).map((f) => f.name)).toEqual([
      "temperature",
    ]);
    expect(advancedOverrides(fields, {})).toHaveLength(0);
  });

  it("来源与生效值取自后端 effective_configs，不在前端重算", () => {
    expect(sourceOf(EFFECTIVE, "tools", "timeout_s")).toBe("pack");
    expect(valueOf(EFFECTIVE, "tools", "timeout_s")).toBe(35);
    expect(sourceOf(EFFECTIVE, "tools", "unknown_field")).toBeNull();
  });

  it("本地错误挡住类型/范围/枚举，但不替代后端", () => {
    const fields = fieldViews(schema);
    const timeout = fields.find((field) => field.name === "timeout_s")!;
    const hint = fields.find((field) => field.name === "mode_hint")!;
    const allow = fields.find((field) => field.name === "tool_allowlist")!;
    expect(localFieldErrors(timeout, "abc")).toContainEqual("timeout_s 需要数字");
    expect(localFieldErrors(timeout, 900)[0]).toContain("不能大于 120");
    expect(localFieldErrors(hint, "wild")).toHaveLength(1);
    expect(localFieldErrors(allow, [])).toHaveLength(0);
    expect(localFieldErrors({ ...allow, required: true }, undefined)).toContain(
      "tool_allowlist 是必填项",
    );
  });
});

describe("恢复默认 = 删键", () => {
  it("deleteNodeConfig 不写默认值，只移除键", () => {
    const document = {
      schema_version: 1,
      graph_id: "g",
      revision: 1,
      label: "L",
      nodes: [
        { id: "tools", part: "tool_executor", version: 1, config: { timeout_s: 30, tool_allowlist: ["echo"] } },
      ],
      edges: [],
    } as never;
    const next = deleteNodeConfig(document, "tools", "timeout_s");
    const config = next.nodes[0]?.config as Record<string, unknown>;
    expect(Object.prototype.hasOwnProperty.call(config, "timeout_s")).toBe(false);
    expect(config.tool_allowlist).toEqual(["echo"]);
  });
});

describe("D146：预填不算用户覆盖 + 高级字段只读摘要", () => {
  const fields = fieldViews(schema);

  it("模板预填且值未改的高级字段不进 N 计数；改过才进", () => {
    const prefilled = { tool_allowlist: ["echo"] };
    expect(advancedOverrides(fields, { tool_allowlist: ["echo"] }, prefilled)).toHaveLength(0);
    expect(
      advancedOverrides(fields, { tool_allowlist: ["echo", "search"] }, prefilled).map((f) => f.name),
    ).toEqual(["tool_allowlist"]);
  });

  it("简单模式给有值的高级字段露只读 chip，空值不占位", () => {
    const chips = advancedSummaryFields(fields, {
      tool_allowlist: ["echo"],
      temperature: 0.7,
      mode_hint: null,
    });
    expect(chips.map((field) => field.name).sort()).toEqual(["temperature", "tool_allowlist"]);
  });
});

describe("D142：JSON 编辑器的本地校验", () => {
  it("语法错给出行列，字段级错误映射到所在行与字段", () => {
    const broken = validateJsonConfig('{\n  "timeout_s": 30,\n', schema);
    expect(broken).toHaveLength(1);
    expect(broken[0]?.message).toContain("JSON 语法错误");

    const typed = validateJsonConfig('{\n  "timeout_s": 900,\n  "tool_allowlist": ["echo"]\n}', schema);
    expect(typed.map((issue) => [issue.line, issue.field])).toEqual([[2, "timeout_s"]]);
    expect(typed[0]?.message).toContain("不能大于 120");
  });

  it("未声明的键与表达式记号都被拒（禁表达式）", () => {
    const unknown = validateJsonConfig('{"nope": 1}', schema);
    expect(unknown[0]?.message).toContain("不是这个零件声明的配置项");

    const expression = validateJsonConfig('{"timeout_s": "eval(30)"}', schema);
    expect(expression.some((issue) => issue.message.includes("表达式"))).toBe(true);

    const template = validateJsonConfig('{"tool_allowlist": ["{{tool}}"]}', schema);
    expect(template[0]?.message).toContain("表达式");
  });

  it("合法 JSON 没问题：应用按钮才可用", () => {
    expect(validateJsonConfig('{"timeout_s": 30, "tool_allowlist": ["echo"]}', schema)).toEqual([]);
    expect(validateJsonConfig("", schema)).toEqual([]);
    expect(validateJsonConfig("[1,2]", schema)[0]?.message).toContain("必须是 JSON 对象");
  });
});

describe("滑块步长跟类型走", () => {
  it("浮点滑块的步长跟类型走：0.9 不会被吸成 1", () => {
    const floatSchema = {
      type: "object",
      properties: {
        ratio: {
          type: "number",
          default: 0.5,
          minimum: 0,
          maximum: 1,
          "x-ui": { mode: "simple", widget: "slider", order: 10, group: null, help: null },
        },
        count: {
          type: "integer",
          default: 2,
          minimum: 1,
          maximum: 10,
          "x-ui": { mode: "simple", widget: "slider", order: 20, group: null, help: null },
        },
      },
    } as unknown as JsonSchema;
    render(
      <SchemaForm
        schema={floatSchema}
        config={{}}
        nodeId="n"
        mode="simple"
        onChange={() => undefined}
        onReset={() => undefined}
      />,
    );
    expect(screen.getByTestId("config-field-ratio").getAttribute("step")).toBe("0.1");
    expect(screen.getByTestId("config-field-count").getAttribute("step")).toBe("1");
  });
});

describe("SchemaForm 渲染", () => {
  it("未设置显示默认值与来源徽标；高级预填在简单模式只露 chip", () => {
    render(
      <SchemaForm
        schema={schema}
        config={{ tool_allowlist: ["echo"] }}
        effective={EFFECTIVE}
        nodeId="tools"
        mode="simple"
        onChange={() => undefined}
        onReset={() => undefined}
      />,
    );
    // timeout_s 没写 → 「未设置（默认 35）」，来源是 pack（R5 的徽标 pack）
    expect(screen.getByTestId("config-unset").textContent).toContain("默认 35");
    expect(screen.getByTestId("config-source-pack")).toHaveTextContent("能力包");
    // D146：tool_allowlist 是高级字段，简单模式只给只读 chip，不给输入框也不给徽标
    expect(screen.getByTestId("config-chip-tool_allowlist").textContent).toContain("echo");
    expect(screen.queryByTestId("config-field-tool_allowlist")).toBeNull();
    expect(screen.queryByTestId("config-source-node")).toBeNull();
    expect(screen.queryByTestId("config-field-temperature")).toBeNull();
  });

  it("滑块改动回调带数字，恢复默认回调带字段名", () => {
    const onChange = vi.fn();
    const onReset = vi.fn();
    render(
      <SchemaForm
        schema={schema}
        config={{ timeout_s: 30 }}
        effective={EFFECTIVE}
        nodeId="tools"
        mode="simple"
        onChange={onChange}
        onReset={onReset}
      />,
    );
    fireEvent.change(screen.getByTestId("config-field-timeout_s"), { target: { value: "45" } });
    expect(onChange).toHaveBeenCalledWith("timeout_s", 45);
    fireEvent.click(screen.getByTestId("config-reset-timeout_s"));
    expect(onReset).toHaveBeenCalledWith("timeout_s");
    expect(screen.getByTestId("config-value")).toHaveTextContent("30");
  });

  it("高级模式露全部字段，enum 用下拉", () => {
    render(
      <SchemaForm
        schema={schema}
        config={{}}
        effective={EFFECTIVE}
        nodeId="tools"
        mode="advanced"
        onChange={() => undefined}
        onReset={() => undefined}
      />,
    );
    expect(screen.getByTestId("config-field-temperature")).toBeInTheDocument();
    expect(screen.getByTestId("config-field-mode_hint").tagName).toBe("SELECT");
    expect(screen.getByTestId("config-field-timeout_s").tagName).toBe("INPUT");
  });
});
