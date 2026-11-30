"use client";

/**
 * 只读回放页（Q10 §2.2，S7 的 S10 半边）。
 *
 * 三条纪律：
 * - 画布渲染的是**这份快照自己的图**（`POST /runs/{id}/restore`），不是当前草稿；
 * - 事件来自 `GET /runs/{id}/trace`，**不建 SSE**，播放头纯手动（Q9 D105 口径）；
 * - 与当前图不兼容时只禁 resume，回放照常（Q10 §2.2）。
 */

import { useQuery } from "@tanstack/react-query";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";

import { GraphCanvas } from "@/components/canvas/graph-canvas";
import { Inspector } from "@/components/inspector/inspector";
import { RunTimeline } from "@/components/timeline/run-timeline";
import { Button } from "@/components/ui/button";
import { ApiClientError, api } from "@/lib/api";
import type { CatalogSnapshot } from "@/lib/graph/validate";
import { layoutPositions } from "@/lib/graph/layout";
import { reduceRunView, resolveClosure } from "@/lib/run/reducer";
import { useRunStore } from "@/lib/store/run";
import { useSelectionStore } from "@/lib/store/selection";
import type { GraphDocument, RunEvent, RunStatus } from "@/lib/types.generated";

function parseTrace(text: string): RunEvent[] {
  return text
    .split("\n")
    .filter((line) => line.trim())
    .map((line) => JSON.parse(line) as RunEvent);
}

export default function RunReplayPage() {
  const params = useParams<{ runId: string }>();
  const runId = params?.runId ?? "";
  const router = useRouter();

  const [flash, setFlash] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);
  // D126：载入快照图会基于它产生新 revision，必须先在界面上说清楚"不会修改历史"
  const [confirmRestore, setConfirmRestore] = useState(false);
  const [showDiff, setShowDiff] = useState(false);

  const detail = useQuery({
    queryKey: ["run", runId],
    queryFn: () => api.getRun(runId),
    enabled: Boolean(runId),
  });
  const restored = useQuery({
    queryKey: ["run", runId, "restore"],
    queryFn: () => api.restoreRun(runId),
    enabled: Boolean(runId),
  });
  const catalog = useQuery({ queryKey: ["parts"], queryFn: () => api.getParts() });
  const latest = useQuery({
    queryKey: ["graph", restored.data?.graph_id, "versions"],
    queryFn: () => api.getVersions(restored.data?.graph_id ?? ""),
    enabled: Boolean(restored.data),
  });
  const diff = useQuery({
    queryKey: ["run", runId, "diff"],
    queryFn: () =>
      api.getDiff(
        restored.data?.graph_id ?? "",
        restored.data?.revision ?? 1,
        latest.data?.latest_revision ?? 1,
      ),
    enabled: showDiff && Boolean(restored.data) && Boolean(latest.data),
  });

  const events = useRunStore((state) => state.events);
  const playhead = useRunStore((state) => state.playhead);
  const selectedNodeId = useSelectionStore((state) => state.selectedNodeId);
  const selectedEdgeId = useSelectionStore((state) => state.selectedEdgeId);
  const selectNode = useSelectionStore((state) => state.selectNode);
  const selectEdge = useSelectionStore((state) => state.selectEdge);

  const trace = useQuery({
    queryKey: ["run", runId, "trace"],
    queryFn: async () => parseTrace(await api.getTraceText(runId)),
    enabled: Boolean(runId) && !detail.data?.trace_deleted,
  });

  // 回放是纯手动：一次性灌入 trace，播放头停在最后一条（不跟随、不建 SSE）
  useEffect(() => {
    if (!trace.data) return;
    const lastSeq = trace.data[trace.data.length - 1]?.seq ?? 0;
    useRunStore.setState({
      runId,
      record: detail.data ? ({ ...detail.data, kind: "snapshot" } as never) : null,
      events: trace.data,
      lastSeq,
      playhead: lastSeq,
      following: false,
      playing: false,
      status: (detail.data?.status ?? null) as RunStatus | null,
      connection: "closed",
    });
  }, [trace.data, runId, detail.data]);

  const doc: GraphDocument | null = restored.data?.document ?? null;
  const positions = useMemo(() => (doc ? layoutPositions(doc) : {}), [doc]);
  const view = useMemo(() => reduceRunView(events, playhead), [events, playhead]);
  const closure = useMemo(
    () => resolveClosure(view, doc?.limits?.max_tool_calls),
    [view, doc],
  );
  const snapshot: CatalogSnapshot | undefined = useMemo(() => {
    if (!catalog.data) return undefined;
    return {
      nodes: catalog.data.nodes,
      routers: catalog.data.routers,
      standardChannels: catalog.data.standard_channels,
    };
  }, [catalog.data]);

  const selectedPart = snapshot?.nodes.find(
    (part) => part.id === doc?.nodes.find((node) => node.id === selectedNodeId)?.part,
  );
  const selectedEdge = (doc?.edges ?? []).find((edge) => edge.id === selectedEdgeId) ?? null;
  const latestRevision = latest.data?.latest_revision;
  const isHistorical =
    Boolean(restored.data && latestRevision && restored.data.revision < latestRevision);
  const incompatible = Boolean(restored.data && restored.data.compatible === false);

  if (detail.isPending || restored.isPending) {
    return (
      <div className="flex min-h-screen items-center justify-center text-sm text-slate-500">
        正在载入快照……
      </div>
    );
  }

  if (detail.isError || restored.isError) {
    const error = (detail.error ?? restored.error) as ApiClientError | null;
    return (
      <div className="flex min-h-screen flex-col items-center justify-center gap-3 px-6 text-center">
        <p className="text-sm text-error">{error?.message ?? "快照加载失败"}</p>
        <p className="max-w-md text-xs text-slate-500">
          trace 可能已被回收（30 天保留期，pinned 豁免）。回收只删文件与
          <code>checkpoint</code>，索引与快照身份仍在。
        </p>
        <Link href="/" className="rounded bg-slate-900 px-3 py-1.5 text-xs text-white">
          回工作区
        </Link>
      </div>
    );
  }

  const data = detail.data!;
  const restoreData = restored.data!;

  const togglePin = async () => {
    try {
      const result = await api.pinRun(runId, !data.pinned);
      setFlash(
        result.pinned
          ? `已 pin（${result.pinned_count}/${result.limit}，回收不会动它）`
          : "已取消 pin",
      );
      await Promise.all([detail.refetch(), restored.refetch()]);
    } catch (error) {
      setFlash(
        error instanceof ApiClientError
          ? `${error.code}：${error.message}`
          : "pin 状态更新失败",
      );
    }
  };

  const removeRun = async () => {
    try {
      await api.deleteRun(runId);
      router.push("/");
    } catch (error) {
      setFlash(
        error instanceof ApiClientError
          ? `${error.code}：${error.message}`
          : "删除失败",
      );
      setConfirmDelete(false);
    }
  };

  return (
    <div className="flex h-screen flex-col">
      <header className="flex min-h-topbar flex-wrap items-center gap-3 border-b border-slate-200 bg-white px-6 py-2">
        <Link href="/" className="text-xs text-slate-500 hover:text-slate-800">
          ← 工作区
        </Link>
        <span className="text-sm font-semibold text-slate-900">运行回放</span>
        <span className="font-mono text-xs text-slate-500" data-testid="replay-run-id">
          {runId}
        </span>
        <span
          className="rounded bg-slate-100 px-2 py-0.5 font-mono text-[11px] text-slate-700"
          data-testid="snapshot-header"
          title={`snapshot_identity=${restoreData.snapshot_identity}`}
        >
          config r{restoreData.revision} · {data.mode} ·{" "}
          {new Date(data.created_at).toLocaleString()} · {data.pinned ? "pinned" : "未 pin"} ·{" "}
          {data.status}
        </span>
        <span className="text-[11px] text-slate-500" data-testid="snapshot-parts">
          零件 {Object.entries(restoreData.parts_versions).map(([id, version]) => `${id}@${version}`).join(" / ")}
        </span>

        <div className="ml-auto flex flex-wrap items-center gap-2">
          <Button variant="outline" size="sm" data-testid="replay-pin" onClick={togglePin}>
            {data.pinned ? "取消 pin" : "pin 这份快照"}
          </Button>
          {data.pinned ? (
            <Button variant="outline" size="sm" disabled title="pinned 的运行不能删除（先取消 pin）">
              删除
            </Button>
          ) : confirmDelete ? (
            <Button variant="outline" size="sm" data-testid="replay-delete-confirm" onClick={removeRun}>
              确认删除
            </Button>
          ) : (
            <Button
              variant="outline"
              size="sm"
              data-testid="replay-delete"
              onClick={() => setConfirmDelete(true)}
            >
              删除
            </Button>
          )}
          <Button
            variant="outline"
            size="sm"
            data-testid="replay-resume"
            disabled
            title={
              incompatible
                ? "快照与当前图不兼容，禁止继续运行（Q10 §2.2）"
                : "审批在编辑器里进行：等待审批的运行打开图后即可提交回执（S12）"
            }
          >
            继续运行（resume）
          </Button>
          {confirmRestore ? (
            <span className="flex items-center gap-2" data-testid="restore-confirm">
              <span className="text-[11px] text-slate-600">
                将基于快照 r{restoreData.revision} 创建新 revision（不会修改历史）
              </span>
              <Button
                size="sm"
                data-testid="restore-confirm-yes"
                onClick={() =>
                  router.push(
                    `/graphs/${restoreData.graph_id}?restore=${encodeURIComponent(runId)}`,
                  )
                }
              >
                确认恢复
              </Button>
              <Button
                variant="ghost"
                size="sm"
                data-testid="restore-confirm-no"
                onClick={() => setConfirmRestore(false)}
              >
                取消
              </Button>
            </span>
          ) : (
            <Button
              variant="outline"
              size="sm"
              data-testid="replay-open-editor"
              onClick={() => setConfirmRestore(true)}
            >
              恢复到画布
            </Button>
          )}
        </div>
      </header>

      {data.trace_deleted || trace.isError ? (
        <p
          className="border-b border-error/30 bg-red-50 px-6 py-2 text-xs text-red-900"
          data-testid="replay-trace-gone"
        >
          trace 已被回收，回放不可用；快照身份与索引仍在（pinned 可永久保留）。
        </p>
      ) : null}

      {incompatible ? (
        <p
          className="border-b border-error/30 bg-red-50 px-6 py-2 text-xs text-red-900"
          data-testid="replay-incompatible"
        >
          这份快照与当前图不兼容：{restoreData.incompatible_reason}。回放仍可用，
          resume 已禁用。
        </p>
      ) : null}

      {isHistorical ? (
        <div
          className="flex flex-wrap items-center gap-3 border-b border-amber-300 bg-amber-50 px-6 py-2 text-xs text-amber-900"
          data-testid="replay-historical"
        >
          <span>
            历史快照：这份运行基于 r{restoreData.revision}，当前草稿已是 r{latestRevision}。
          </span>
          <Button
            variant="outline"
            size="sm"
            data-testid="replay-compare"
            onClick={() => setShowDiff((value) => !value)}
          >
            {showDiff ? "收起对比" : "与当前草稿对比"}
          </Button>
        </div>
      ) : null}

      {showDiff ? (
        <div className="max-h-40 shrink-0 overflow-y-auto border-b border-slate-200 bg-white px-6 py-2">
          {diff.isPending ? (
            <p className="text-[11px] text-slate-500">正在比较 r{restoreData.revision} 与当前版本……</p>
          ) : null}
          {diff.data && diff.data.entries.length === 0 ? (
            <p className="text-[11px] text-slate-500" data-testid="replay-diff-empty">
              两个 revision 的语义完全一致（只是运行时的场景不同）。
            </p>
          ) : null}
          {diff.data ? (
            <ul className="flex flex-col gap-1" data-testid="replay-diff">
              {diff.data.entries.map((entry) => (
                <li key={entry.path} className="text-[11px] text-slate-700">
                  <span className="font-mono">{entry.path}</span>
                  <span className="ml-2 rounded bg-slate-100 px-1 text-[10px]">{entry.change}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </div>
      ) : null}

      <div className="flex min-h-0 flex-1">
        <main className="flex min-w-0 flex-1 flex-col">
          {doc ? (
            <GraphCanvas
              document={doc}
              catalog={snapshot}
              positions={positions}
              diagnosticsByNode={{}}
              runNodes={view.nodes}
              runEdges={view.edges}
              closure={closure}
              readOnly
              selectedNodeId={selectedNodeId}
              selectedEdgeId={selectedEdgeId}
              onNodeMoved={() => undefined}
              onConnect={() => undefined}
              onConnectionVerdict={() => undefined}
              onDropPart={() => undefined}
              onSelectNode={selectNode}
              onSelectEdge={selectEdge}
              onRenameNode={() => undefined}
            />
          ) : null}
          <p className="sr-only" aria-live="polite" data-testid="replay-a11y">
            回放：{data.status}；共 {doc?.nodes.length ?? 0} 个节点，{events.length} 条事件，
            播放头停在 {playhead}。
          </p>
        </main>
        <aside className="hidden w-inspector shrink-0 flex-col gap-2 overflow-hidden border-l border-slate-200 bg-slate-50 p-3 xl:flex">
          <Inspector nodeId={selectedNodeId} view={view} part={selectedPart} edge={selectedEdge} />
          <p className="shrink-0 text-[10px] text-slate-400">
            只读回放：改图请到编辑器。点「恢复到画布」会把这份快照的图载入编辑器草稿（不自动保存）。
          </p>
        </aside>
      </div>

      <RunTimeline onSelectNode={selectNode} closure={closure} />

      {flash ? (
        <p
          role="status"
          className="fixed bottom-4 left-1/2 -translate-x-1/2 rounded bg-slate-900 px-3 py-1.5 text-xs text-white"
          data-testid="replay-flash"
        >
          {flash}
        </p>
      ) : null}
    </div>
  );
}
