"use client";

/**
 * 能力包编辑（Q14 §1.2，S14）。
 *
 * 包是纯数据：这里只编辑**声明**（工具、schema 本体、node 默认值、prompt 与档位），
 * `impl_ref` 必须是已注册工具名、`node_defaults` 的零件与字段必须存在——这两条由后端在
 * PUT 时判（422），前端不自己放宽，也不假装"存下来了"。
 * D154：`schemas` 存 **JSON Schema 本体**（不再是引用名），导出的包里因此能直接落本体。
 */

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import Link from "next/link";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { ApiClientError, api } from "@/lib/api";
import type { PackSummary } from "@/lib/types.generated";

interface ToolRow {
  id: string;
  schema_ref: string;
  impl_ref: string;
  side_effect: boolean;
  timeout_s: number;
}

interface DefaultRow {
  part: string;
  field: string;
  value: string;
}

interface SchemaRow {
  name: string;
  body: string;
}

interface PackDraft {
  slug: string;
  label: string;
  tools: ToolRow[];
  prompts: [string, string][];
  schemas: SchemaRow[];
  node_defaults: DefaultRow[];
  model_profiles: [string, string][];
}

const EMPTY: PackDraft = {
  slug: "",
  label: "",
  tools: [],
  prompts: [],
  schemas: [],
  node_defaults: [],
  model_profiles: [],
};

function parseValue(raw: string): unknown {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  try {
    return JSON.parse(trimmed) as unknown;
  } catch {
    return trimmed;
  }
}

function toBody(draft: PackDraft): Record<string, unknown> {
  const nodeDefaults: Record<string, Record<string, unknown>> = {};
  for (const row of draft.node_defaults) {
    if (!row.part || !row.field) continue;
    nodeDefaults[row.part] = { ...(nodeDefaults[row.part] ?? {}), [row.field]: parseValue(row.value) };
  }
  const schemas: Record<string, unknown> = {};
  for (const row of draft.schemas) {
    if (!row.name) continue;
    try {
      schemas[row.name] = JSON.parse(row.body) as unknown;
    } catch {
      schemas[row.name] = { parse_error: row.body };
    }
  }
  return {
    slug: draft.slug,
    label: draft.label,
    tools: draft.tools.map((tool) => ({
      id: tool.id,
      schema_ref: tool.schema_ref,
      impl_ref: tool.impl_ref,
      side_effect: tool.side_effect,
      timeout_s: tool.timeout_s,
    })),
    prompts: Object.fromEntries(draft.prompts.filter(([key]) => key)),
    schemas,
    node_defaults: nodeDefaults,
    guards: [],
    model_profiles: Object.fromEntries(draft.model_profiles.filter(([key]) => key)),
    retrieval: {},
    evaluation: {},
  };
}

function fromBody(body: Record<string, unknown>): PackDraft {
  const defaults = (body.node_defaults ?? {}) as Record<string, Record<string, unknown>>;
  const schemas = (body.schemas ?? {}) as Record<string, unknown>;
  return {
    slug: String(body.slug ?? ""),
    label: String(body.label ?? ""),
    tools: ((body.tools ?? []) as ToolRow[]).map((tool) => ({
      id: tool.id,
      schema_ref: tool.schema_ref,
      impl_ref: tool.impl_ref,
      side_effect: Boolean(tool.side_effect),
      timeout_s: Number(tool.timeout_s ?? 20),
    })),
    prompts: Object.entries((body.prompts ?? {}) as Record<string, string>),
    schemas: Object.entries(schemas).map(([name, value]) => ({
      name,
      body: JSON.stringify(value, null, 2),
    })),
    node_defaults: Object.entries(defaults).flatMap(([part, fields]) =>
      Object.entries(fields).map(([field, value]) => ({
        part,
        field,
        value: JSON.stringify(value),
      })),
    ),
    model_profiles: Object.entries((body.model_profiles ?? {}) as Record<string, string>),
  };
}

export default function PacksPage() {
  const queryClient = useQueryClient();
  const list = useQuery({ queryKey: ["packs"], queryFn: api.getPacks });
  const [slug, setSlug] = useState<string | null>(null);
  const [draft, setDraft] = useState<PackDraft>(EMPTY);
  const [flash, setFlash] = useState<string>("");

  const detail = useQuery({
    queryKey: ["pack", slug],
    queryFn: () => api.getPack(slug ?? ""),
    enabled: Boolean(slug),
  });

  useEffect(() => {
    if (detail.data) setDraft(fromBody(detail.data));
  }, [detail.data]);

  const save = useMutation({
    mutationFn: () => api.putPack(draft.slug, toBody(draft)),
    onSuccess: () => {
      setFlash(`已保存 ${draft.slug}`);
      void queryClient.invalidateQueries({ queryKey: ["packs"] });
      void queryClient.invalidateQueries({ queryKey: ["pack", draft.slug] });
      void queryClient.invalidateQueries({ queryKey: ["graph"] });
    },
    onError: (error: unknown) => {
      setFlash(
        error instanceof ApiClientError
          ? `${error.code}：${error.message}`
          : "保存失败，请检查包体格式",
      );
    },
  });

  return (
    <main className="flex min-h-screen flex-col gap-3 p-6">
      <header className="flex flex-wrap items-center gap-3">
        <Link href="/" className="text-xs text-slate-500 underline">
          返回工作区
        </Link>
        <h1 className="text-lg font-semibold text-slate-900">能力包</h1>
        <span className="text-[11px] text-slate-500" data-testid="packs-flash">
          {flash}
        </span>
        <Button
          size="sm"
          variant="outline"
          className="ml-auto"
          onClick={() => {
            setSlug(null);
            setDraft({ ...EMPTY });
          }}
          data-testid="pack-new"
        >
          新建包
        </Button>
      </header>

      <ul className="flex flex-wrap gap-2 text-xs">
        {(list.data?.packs ?? []).map((pack: PackSummary) => (
          <li key={pack.slug}>
            <button
              type="button"
              data-testid={`pack-open-${pack.slug}`}
              onClick={async () => {
                setSlug(pack.slug);
                await queryClient.invalidateQueries({ queryKey: ["pack", pack.slug] });
              }}
              className={
                pack.slug === slug
                  ? "rounded bg-slate-900 px-2 py-1 text-white"
                  : "rounded border border-slate-200 bg-white px-2 py-1 text-slate-600"
              }
            >
              {pack.label}
              <span className="ml-1 font-mono text-[10px] opacity-70">{pack.slug}</span>
            </button>
          </li>
        ))}
        {list.data && list.data.packs.length === 0 ? (
          <li className="text-slate-500" data-testid="packs-empty">
            还没有能力包：点右上「新建包」写第一个。
          </li>
        ) : null}
      </ul>

      <section className="flex flex-col gap-4 rounded-lg border border-slate-200 bg-white p-4">
        <div className="flex flex-wrap gap-2">
          <label className="flex flex-col gap-1 text-[11px] text-slate-600">
            slug
            <input
              data-testid="pack-slug"
              className="w-44 rounded border border-slate-200 px-2 py-1"
              value={draft.slug}
              onChange={(event) => setDraft({ ...draft, slug: event.target.value })}
            />
          </label>
          <label className="flex flex-col gap-1 text-[11px] text-slate-600">
            名称
            <input
              data-testid="pack-label"
              className="w-44 rounded border border-slate-200 px-2 py-1"
              value={draft.label}
              onChange={(event) => setDraft({ ...draft, label: event.target.value })}
            />
          </label>
        </div>

        <div className="flex flex-col gap-1" data-testid="pack-tools">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold text-slate-700">工具声明</h2>
            <button
              type="button"
              data-testid="pack-tool-add"
              className="rounded border border-slate-200 px-1.5 text-[11px]"
              onClick={() =>
                setDraft({
                  ...draft,
                  tools: [
                    ...draft.tools,
                    { id: "", schema_ref: "", impl_ref: "", side_effect: false, timeout_s: 20 },
                  ],
                })
              }
            >
              加工具
            </button>
          </div>
          {draft.tools.map((tool, index) => (
            <div key={index} className="flex flex-wrap items-center gap-1 text-[11px]">
              <input
                aria-label={`工具 id ${index}`}
                data-testid={`pack-tool-id-${index}`}
                className="w-24 rounded border border-slate-200 px-1 py-0.5"
                value={tool.id}
                onChange={(event) => {
                  const tools = [...draft.tools];
                  tools[index] = { ...tool, id: event.target.value };
                  setDraft({ ...draft, tools });
                }}
              />
              <input
                aria-label={`schema 引用 ${index}`}
                className="w-28 rounded border border-slate-200 px-1 py-0.5"
                placeholder="schema_ref"
                value={tool.schema_ref}
                onChange={(event) => {
                  const tools = [...draft.tools];
                  tools[index] = { ...tool, schema_ref: event.target.value };
                  setDraft({ ...draft, tools });
                }}
              />
              <input
                aria-label={`实现名 ${index}`}
                data-testid={`pack-tool-impl-${index}`}
                className="w-24 rounded border border-slate-200 px-1 py-0.5"
                placeholder="impl_ref"
                value={tool.impl_ref}
                onChange={(event) => {
                  const tools = [...draft.tools];
                  tools[index] = { ...tool, impl_ref: event.target.value };
                  setDraft({ ...draft, tools });
                }}
              />
              <label className="flex items-center gap-1">
                <input
                  type="checkbox"
                  checked={tool.side_effect}
                  onChange={(event) => {
                    const tools = [...draft.tools];
                    tools[index] = { ...tool, side_effect: event.target.checked };
                    setDraft({ ...draft, tools });
                  }}
                />
                有副作用
              </label>
              <input
                type="number"
                aria-label={`超时 ${index}`}
                className="w-16 rounded border border-slate-200 px-1 py-0.5"
                value={tool.timeout_s}
                onChange={(event) => {
                  const tools = [...draft.tools];
                  tools[index] = { ...tool, timeout_s: Number(event.target.value) || 20 };
                  setDraft({ ...draft, tools });
                }}
              />
              <button
                type="button"
                aria-label={`删除工具 ${index}`}
                data-testid={`pack-tool-remove-${index}`}
                className="rounded border border-slate-200 px-1.5"
                onClick={() => setDraft({ ...draft, tools: draft.tools.filter((_, at) => at !== index) })}
              >
                删
              </button>
            </div>
          ))}
        </div>

        <div className="flex flex-col gap-1" data-testid="pack-defaults">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold text-slate-700">节点默认值（node_defaults）</h2>
            <button
              type="button"
              data-testid="pack-default-add"
              className="rounded border border-slate-200 px-1.5 text-[11px]"
              onClick={() =>
                setDraft({
                  ...draft,
                  node_defaults: [...draft.node_defaults, { part: "", field: "", value: "" }],
                })
              }
            >
              加一条
            </button>
          </div>
          {draft.node_defaults.map((row, index) => (
            <div key={index} className="flex flex-wrap items-center gap-1 text-[11px]">
              <input
                aria-label={`零件 ${index}`}
                data-testid={`pack-default-part-${index}`}
                className="w-28 rounded border border-slate-200 px-1 py-0.5"
                placeholder="零件 id，如 model"
                value={row.part}
                onChange={(event) => {
                  const rows = [...draft.node_defaults];
                  rows[index] = { ...row, part: event.target.value };
                  setDraft({ ...draft, node_defaults: rows });
                }}
              />
              <input
                aria-label={`字段 ${index}`}
                data-testid={`pack-default-field-${index}`}
                className="w-28 rounded border border-slate-200 px-1 py-0.5"
                placeholder="字段，如 temperature"
                value={row.field}
                onChange={(event) => {
                  const rows = [...draft.node_defaults];
                  rows[index] = { ...row, field: event.target.value };
                  setDraft({ ...draft, node_defaults: rows });
                }}
              />
              <input
                aria-label={`值 ${index}`}
                data-testid={`pack-default-value-${index}`}
                className="w-28 rounded border border-slate-200 px-1 py-0.5 font-mono"
                placeholder="值（JSON 或裸字符串）"
                value={row.value}
                onChange={(event) => {
                  const rows = [...draft.node_defaults];
                  rows[index] = { ...row, value: event.target.value };
                  setDraft({ ...draft, node_defaults: rows });
                }}
              />
              <button
                type="button"
                aria-label={`删除默认值 ${index}`}
                data-testid={`pack-default-remove-${index}`}
                className="rounded border border-slate-200 px-1.5"
                onClick={() =>
                  setDraft({ ...draft, node_defaults: draft.node_defaults.filter((_, at) => at !== index) })
                }
              >
                删
              </button>
            </div>
          ))}
          <p className="text-[10px] text-slate-500">
            这是三级生效配置的中间一级：节点写了算节点的，没写才落到包的这条兜底（D29/D155）。
          </p>
        </div>

        <div className="flex flex-col gap-1" data-testid="pack-schemas">
          <div className="flex items-center justify-between">
            <h2 className="text-xs font-semibold text-slate-700">schema 本体</h2>
            <button
              type="button"
              data-testid="pack-schema-add"
              className="rounded border border-slate-200 px-1.5 text-[11px]"
              onClick={() =>
                setDraft({
                  ...draft,
                  schemas: [...draft.schemas, { name: "", body: '{\n  "type": "object"\n}' }],
                })
              }
            >
              加一个
            </button>
          </div>
          {draft.schemas.map((row, index) => (
            <div key={index} className="flex flex-col gap-1">
              <div className="flex items-center gap-1 text-[11px]">
                <input
                  aria-label={`schema 名 ${index}`}
                  data-testid={`pack-schema-name-${index}`}
                  className="w-40 rounded border border-slate-200 px-1 py-0.5"
                  placeholder="名字，如 approval_decision"
                  value={row.name}
                  onChange={(event) => {
                    const rows = [...draft.schemas];
                    rows[index] = { ...row, name: event.target.value };
                    setDraft({ ...draft, schemas: rows });
                  }}
                />
                <button
                  type="button"
                  aria-label={`删除 schema ${index}`}
                  data-testid={`pack-schema-remove-${index}`}
                  className="rounded border border-slate-200 px-1.5"
                  onClick={() => setDraft({ ...draft, schemas: draft.schemas.filter((_, at) => at !== index) })}
                >
                  删
                </button>
              </div>
              <textarea
                aria-label={`schema 本体 ${index}`}
                data-testid={`pack-schema-body-${index}`}
                className="min-h-20 rounded border border-slate-200 px-2 py-1 font-mono text-[11px]"
                value={row.body}
                onChange={(event) => {
                  const rows = [...draft.schemas];
                  rows[index] = { ...row, body: event.target.value };
                  setDraft({ ...draft, schemas: rows });
                }}
              />
            </div>
          ))}
          <p className="text-[10px] text-slate-500">
            D154：这里写的是 **JSON Schema 本体**。图里 `interrupts` 引用 `本包.slug.名字` 时，
            审批表单与运行期校验用的就是这份本体。
          </p>
        </div>

        <Button
          size="sm"
          onClick={() => save.mutate()}
          disabled={!draft.slug || save.isPending}
          data-testid="pack-save"
        >
          {save.isPending ? "保存中…" : "保存包（PUT /api/packs）"}
        </Button>
      </section>
    </main>
  );
}
