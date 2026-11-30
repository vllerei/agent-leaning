"use client";

import {
  Background,
  BackgroundVariant,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesInitialized,
  useNodesState,
  useReactFlow,
  useUpdateNodeInternals,
  type Connection,
  type Edge,
  type EdgeTypes,
  type Node,
  type NodeTypes,
} from "@xyflow/react";
import { useEffect, useMemo, useRef, useState } from "react";

import { AgentEdge, type AgentEdgeData } from "@/components/canvas/edge-layer";
import { AgentNode, type AgentNodeData } from "@/components/canvas/agent-node";
import { AnchorNode, type AnchorNodeData } from "@/components/canvas/anchor-node";
import { END, START } from "@/lib/graph/edit";
import { branchRenderKey, edgeHealthCheckFrom } from "@/lib/graph/edges";
import {
  canConnect,
  type CatalogSnapshot,
  type ConnectionAttempt,
  type ConnectionVerdict,
} from "@/lib/graph/validate";
import type { ClosureView, EdgeRunView, NodeRunView } from "@/lib/run/reducer";
import type { Point } from "@/lib/graph/layout";
import type { Diagnostic, GraphDocument, NodeSummary } from "@/lib/types.generated";

/**
 * 画布容器（Q5 §9.2、Q6 §1.1）。连线校验（D70 回纯）：isValidConnection 只返回 boolean
 * 控制可连性与颜色；拒绝原因在 onConnectStart 记起点 + onConnectEnd 落点确定时纯计算一次。
 * 其余：调色板拖入（HTML5 dataTransfer + screenToFlowPosition，R11）、锚点可见（D68）、
 * 诊断高亮、运行覆盖层（S5）。
 */

const ANCHOR_GAP = 240;
/** D111 门控用的空数组常量：必须是同一引用，否则每次渲染都会让 ReactFlow 重新计算。 */
const EMPTY_EDGES: CanvasEdge[] = [];

const nodeTypes = { agent: AgentNode, anchor: AnchorNode } satisfies NodeTypes;
const edgeTypes = { agent: AgentEdge } satisfies EdgeTypes;

type CanvasNode = Node<AgentNodeData, "agent"> | Node<AnchorNodeData, "anchor">;
type CanvasEdge = Edge<AgentEdgeData, "agent">;

function partIndex(catalog: CatalogSnapshot | undefined): Record<string, NodeSummary> {
  const index: Record<string, NodeSummary> = {};
  for (const part of catalog?.nodes ?? []) index[`${part.id}@${part.version}`] = part;
  return index;
}

function resolvePart(
  part: string,
  version: number | null | undefined,
  index: Record<string, NodeSummary>,
): NodeSummary | undefined {
  if (version != null) return index[`${part}@${version}`];
  return (
    Object.values(index)
      .filter((item) => item.id === part)
      .sort((a, b) => b.version - a.version)[0]
  );
}

function finitePoint(point: Point | undefined): Point | null {
  if (!point) return null;
  const { x, y } = point;
  return Number.isFinite(x) && Number.isFinite(y) ? { x, y } : null;
}

function anchorPositions(positions: Record<string, Point>) {
  const values = Object.values(positions)
    .map((point) => finitePoint(point))
    .filter((point): point is Point => point !== null);
  if (values.length === 0) {
    return { start: { x: -ANCHOR_GAP, y: 0 }, end: { x: ANCHOR_GAP, y: 0 } };
  }
  const xs = values.map((point) => point.x);
  const ys = values.map((point) => point.y);
  return {
    start: { x: Math.min(...xs) - ANCHOR_GAP, y: Math.min(...ys) },
    end: { x: Math.max(...xs) + ANCHOR_GAP, y: Math.max(...ys) },
  };
}

export interface GraphCanvasProps {
  document: GraphDocument;
  catalog?: CatalogSnapshot;
  positions: Record<string, Point>;
  diagnosticsByNode: Record<string, Diagnostic[]>;
  /** 运行覆盖层（S5）：来自事件归约，不改 GraphDocument。 */
  runNodes?: Record<string, NodeRunView>;
  runEdges?: Record<string, EdgeRunView>;
  /** 收口原因（Q9 D104）：进循环徽标文案。 */
  closure?: ClosureView | null;
  readOnly: boolean;
  selectedNodeId: string | null;
  selectedEdgeId: string | null;
  onNodeMoved: (nodeId: string, position: Point) => void;
  onConnect: (attempt: ConnectionAttempt) => void;
  onConnectionVerdict: (verdict: ConnectionVerdict) => void;
  onDropPart: (partId: string, position: Point) => void;
  onSelectNode: (nodeId: string | null) => void;
  onSelectEdge: (edgeId: string | null) => void;
  onRenameNode: (nodeId: string, title: string) => void;
}

function CanvasInner({
  document: graphDocument,
  catalog,
  positions,
  diagnosticsByNode,
  runNodes,
  runEdges,
  closure,
  readOnly,
  selectedNodeId,
  selectedEdgeId,
  onNodeMoved,
  onConnect,
  onConnectionVerdict,
  onDropPart,
  onSelectNode,
  onSelectEdge,
  onRenameNode,
}: GraphCanvasProps) {
  const { screenToFlowPosition, fitView } = useReactFlow();
  // D111：nodes（含 handleBounds）没测完之前**不渲染边**——首帧竞态是 F7 偶发缺边的根因，
  // 门控比"下一帧复核 + updateNodeInternals 重试"确定。编辑态与回放态共用这一个门。
  const nodesInitialized = useNodesInitialized();
  const updateNodeInternals = useUpdateNodeInternals();
  // 门控只用于消除首帧竞态：万一某个节点始终测不到尺寸（nodesInitialized 卡在 false），
  // 也必须放行，否则整层边永久不出现——那比原来的偶发缺边更糟。
  const [gateLifted, setGateLifted] = useState(false);
  const [internalsFlushed, setInternalsFlushed] = useState(false);
  // 渲染自检结果写在容器 data 属性上：E2E 与 devtools 都能直接看到（D108）
  const [edgeHealth, setEdgeHealth] = useState<string>("ok");
  const [nodes, setNodes, onNodesChange] = useNodesState<CanvasNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<CanvasEdge>([]);
  const nodeIds = graphDocument.nodes.map((node) => node.id).join(",");
  // 稳定的数组引用：只有节点集合真的变了才重算，避免每次渲染都刷内部状态
  const nodeIdsForInternals = useMemo(
    () => graphDocument.nodes.map((node) => node.id).concat(START, END).join(","),
    [graphDocument.nodes],
  );
  // Q11 D120：放行条件是数据驱动的——要么 React Flow 说节点初始化完了，要么每个节点的盒子
  // 几何都已量出（measured 有宽高）。不再用固定 600ms 定时放行：那个魔法数字既不是"够慢"也不是
  // "够了"，慢机器上照样放行半成品，快机器上白等一整层边。
  const geometryReady =
    nodes.length > 0 &&
    nodes.every((node) => Boolean(node.measured?.width && node.measured?.height));
  /** 端口真的可用：盒子量完 **且** 那次 updateNodeInternals 已经落到 DOM（E2E 的等待信号）。 */
  const handlesReady = (nodesInitialized || geometryReady) && internalsFlushed;

  // React Flow 的 fitView 只在挂载时取景一次：从调色板拖入新节点后，节点可能落在视口外
  // （画布变矮、fitView 缩放变大时尤其明显），所以节点集合变化时重新取景。
  useEffect(() => {
    void fitView({ duration: 120 });
  }, [nodeIds, fitView]);

  useEffect(() => {
    const index = partIndex(catalog);
    const anchors = anchorPositions(positions);
    const partNodes: CanvasNode[] = graphDocument.nodes.map((instance) => ({
      id: instance.id,
      type: "agent",
      position: finitePoint(positions[instance.id]) ?? { x: 0, y: 0 },
      selected: instance.id === selectedNodeId,
      draggable: !readOnly,
      data: {
        instance,
        part: resolvePart(instance.part, instance.version, index),
        readOnly,
        diagnostics: diagnosticsByNode[instance.id] ?? [],
        run: runNodes?.[instance.id],
        onRename: (title: string) => onRenameNode(instance.id, title),
      },
    }));
    const anchorNodes: CanvasNode[] = [
      {
        id: START,
        type: "anchor",
        position: anchors.start,
        draggable: false,
        deletable: false,
        selected: selectedNodeId === START,
        data: { anchor: "start", readOnly },
      },
      {
        id: END,
        type: "anchor",
        position: anchors.end,
        draggable: false,
        deletable: false,
        selected: selectedNodeId === END,
        data: { anchor: "end", readOnly },
      },
    ];
    setNodes([...partNodes, ...anchorNodes]);
  }, [
    catalog,
    diagnosticsByNode,
    graphDocument.nodes,
    onRenameNode,
    positions,
    readOnly,
    runNodes,
    selectedNodeId,
    setNodes,
  ]);

  useEffect(() => {
    const next: CanvasEdge[] = [];
    for (const edge of graphDocument.edges) {
      const loopMax = edge.loop?.max_iterations ?? null;
      if (edge.router && edge.routes) {
        for (const [label, target] of Object.entries(edge.routes)) {
          next.push({
            id: branchRenderKey(edge.id, label),
            source: edge.source,
            target,
            type: "agent",
            selected: selectedEdgeId === edge.id,
            data: {
              label,
              loopMax,
              // 每个分支各自的活动状态：走到的亮、未走的灰（Q7 §3.4）
              status: runEdges?.[`${edge.id}:${label}`]?.status ?? null,
              nodesReady: handlesReady,
            },
          });
        }
        continue;
      }
      if (!edge.target) continue;
      next.push({
        id: edge.id,
        source: edge.source,
        target: edge.target,
        type: "agent",
        selected: selectedEdgeId === edge.id,
        data: {
          label: null,
          loopMax,
          // 没跑过就没有"第几圈"可说：只在回环目标节点真的运行过时显示计数
          loopIteration: loopMax ? (runNodes?.[edge.target]?.iteration ?? null) : null,
          closure: closure?.kind ?? null,
          status: runEdges?.[edge.id]?.status ?? null,
          nodesReady: handlesReady,
        },
      });
    }
    setEdges(next);
  }, [graphDocument, runEdges, runNodes, closure, selectedEdgeId, handlesReady, setEdges]);

  // D108 自检（只观测，不再兜底）：节点初始化完成后比对一次渲染结果与文档期望
  const expectedEdgeKeys = useMemo(() => {
    const keys: string[] = [];
    for (const edge of graphDocument.edges ?? []) {
      if (edge.router && edge.routes) {
        for (const label of Object.keys(edge.routes)) keys.push(branchRenderKey(edge.id, label));
        continue;
      }
      if (edge.target) keys.push(edge.id);
    }
    return keys;
  }, [graphDocument]);

  useEffect(() => {
    if (!(nodesInitialized || geometryReady)) {
      setInternalsFlushed(false);
      return;
    }
    // handleBounds 测完的那一刻刷一次内部状态：EdgeWrapper 是 memo 的，
    // 锚点节点测量完成后备边不会自动重绘（F7 的真实机制：缺的是 __start__/__end__ 两条）。
    updateNodeInternals(nodeIdsForInternals.split(","));
    setGateLifted(true);
    // "就绪"要等到这次刷新真的落到 DOM 上再说：否则 E2E 在 measured 翻转、internals 还在重测
    // 的那一帧按下，端口照样抓空（W8/W9 的剩余一次红就是这个窗口）。
    const frame = requestAnimationFrame(() => setInternalsFlushed(true));
    return () => cancelAnimationFrame(frame);
  }, [nodesInitialized, geometryReady, updateNodeInternals, nodeIdsForInternals]);

  // D108 自检：只观测，不兜底。放行后再比对一次 DOM 与文档期望。
  useEffect(() => {
    if (!gateLifted) {
      setEdgeHealth(`pending:${expectedEdgeKeys.length}`);
      return;
    }
    let frame = 0;
    const attempts = { count: 0 };
    const probe = () => {
      const rendered = Array.from(
        document.querySelectorAll('[data-testid="graph-canvas"] .react-flow__edge'),
      )
        .map((el) => el.getAttribute("data-id"))
        .filter((value): value is string => Boolean(value));
      const health = edgeHealthCheckFrom(expectedEdgeKeys, rendered);
      setEdgeHealth(health.ok ? "ok" : `missing:${health.missing.join(",")}`);
      if (health.ok) return;
      // D111 的门控只挡住"节点完全没测"的那一类：锚点的 handleBounds 还会晚一帧到位，
      // 而 EdgeWrapper 是 memo 的，不会自己补画。这里由**自检结果**触发有限次刷新
      // （最多 2 次），不是无脑轮询。是否需要请见 Q10 报告待追认项。
      if (attempts.count < 2) {
        attempts.count += 1;
        updateNodeInternals(nodeIdsForInternals.split(","));
      } else if (process.env.NODE_ENV !== "production") {
        console.warn("[graph-canvas] 边层与文档不一致", health);
      }
      frame = requestAnimationFrame(probe);
    };
    frame = requestAnimationFrame(probe);
    return () => cancelAnimationFrame(frame);
  }, [
    gateLifted,
    expectedEdgeKeys,
    edges,
    updateNodeInternals,
    nodeIdsForInternals,
  ]);

  const attemptOf = (connection: Connection): ConnectionAttempt => ({
    source: connection.source,
    sourceHandle: connection.sourceHandle ?? null,
    target: connection.target,
    targetHandle: connection.targetHandle ?? null,
  });

  // 连线起点（D70）：ref 而非 state，起拖不触发渲染
  const pendingFrom = useRef<{ nodeId: string; handleId: string | null } | null>(null);

  return (
    <div
      className="h-full min-h-[320px] w-full"
      data-testid="graph-canvas"
      data-edge-health={edgeHealth}
      data-nodes-ready={String(handlesReady)}
      onDragOver={(event) => event.preventDefault()}
      onDrop={(event) => {
        event.preventDefault();
        const partId = event.dataTransfer.getData("application/x-agent-part");
        if (!partId) return;
        onDropPart(partId, screenToFlowPosition({ x: event.clientX, y: event.clientY }));
      }}
    >
      <ReactFlow
        nodes={nodes}
        edges={gateLifted ? edges : EMPTY_EDGES}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onNodesChange={onNodesChange}
        onEdgesChange={onEdgesChange}
        fitView
        nodesDraggable={!readOnly}
        nodesConnectable={!readOnly}
        elementsSelectable
        deleteKeyCode={null}
        isValidConnection={(connection) =>
          canConnect(graphDocument, catalog, attemptOf(connection as Connection)).ok
        }
        onConnectStart={(_event, params) => {
          pendingFrom.current =
            params.handleType === "source" && params.nodeId
              ? { nodeId: params.nodeId, handleId: params.handleId ?? null }
              : null;
        }}
        onConnectEnd={(_event, connectionState) => {
          const from = pendingFrom.current;
          pendingFrom.current = null;
          const to = connectionState?.toNode?.id ?? null;
          if (!from || !to) {
            // 落点不在端口上：没有确定的目标，只清提示条，不猜原因
            onConnectionVerdict({ ok: true, reason: null });
            return;
          }
          onConnectionVerdict(
            canConnect(graphDocument, catalog, {
              source: from.nodeId,
              sourceHandle: from.handleId,
              target: to,
              targetHandle: connectionState?.toHandle?.id ?? null,
            }),
          );
        }}
        proOptions={{ hideAttribution: true }}
        onNodeClick={(_event, node) => onSelectNode(node.id)}
        onEdgeClick={(_event, edge) => onSelectEdge(edge.id.split(":")[0])}
        onPaneClick={() => {
          onSelectNode(null);
          onSelectEdge(null);
        }}
        onNodeDragStop={(_event, node) => {
          if (node.id === START || node.id === END) return;
          onNodeMoved(node.id, node.position);
        }}
        onConnect={(connection) => onConnect(attemptOf(connection))}
      >
        <Background variant={BackgroundVariant.Dots} gap={18} size={1} color="#d8e1ef" />
      </ReactFlow>
    </div>
  );
}

export function GraphCanvas(props: GraphCanvasProps) {
  return (
    <ReactFlowProvider>
      <CanvasInner {...props} />
    </ReactFlowProvider>
  );
}
