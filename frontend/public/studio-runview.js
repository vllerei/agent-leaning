/*
 * Studio RunView：把 RunEvent 归约成一条运行时间线。
 *
 * 纪律：
 * - 只读派生，不碰 DOM；渲染在 studio-timeline.js；
 * - 实时 SSE 与 trace 回放走同一个 fromTrace/apply；
 * - 事件缺字段不猜语义，宁可少显示也不造假。
 */
(function () {
  'use strict';

  const MAX_EVENTS = 2000;
  const MAX_STREAM = 4000;
  const MAX_STATE_PER_CHANNEL = 60;

  const STATUS_LABEL = {
    running: '运行中',
    awaiting_input: '等待审批',
    completed: '已完成',
    failed: '失败',
    cancelled: '已取消',
    ended: '已结束',
  };

  function create(meta) {
    const info = meta || {};
    return {
      header: {
        runId: info.runId || '',
        mode: info.mode || 'mock',
        graphId: info.graphId || '',
        revision: info.revision || 0,
        model: info.model || '',
        scenarioId: info.scenarioId || '',
        status: 'running',
        startedAt: info.startedAt || '',
        endedAt: '',
        durationMs: null,
        usage: null,
        warningCount: 0,
        mockSource: '',
        task: '',
        error: '',
        replay: Boolean(info.replay),
      },
      occurrences: [],
      steps: [],
      tools: [],
      routes: [],
      guards: [],
      interrupts: [],
      state: {},
      events: [],
      artifacts: { answer: '', plan: [], stepResults: [], warnings: [] },
    };
  }

  function keyOf(event) {
    return `${event.node_id || '__run__'}#${event.iteration || 1}`;
  }

  function ensureOccurrence(view, event) {
    const key = keyOf(event);
    let occurrence = view.occurrences.find((item) => item.key === key);
    if (!occurrence) {
      occurrence = {
        key,
        nodeId: event.node_id || '',
        iteration: event.iteration || 1,
        partId: event.part_id || '',
        attempt: event.attempt || 1,
        revisionRound: event.revision_round || 1,
        status: 'running',
        startedAt: event.ts || '',
        endedAt: '',
        durationMs: null,
        inputs: {},
        outputs: {},
        error: null,
        action: null,
        command: null,
        stream: '',
        seq: event.seq || 0,
        attempts: [],
      };
      view.occurrences.push(occurrence);
    }
    if (!occurrence.partId && event.part_id) occurrence.partId = event.part_id;
    occurrence.attempt = event.attempt || occurrence.attempt || 1;
    occurrence.revisionRound = Math.max(
      occurrence.revisionRound || 1,
      event.revision_round || 1,
    );
    occurrence.seq = occurrence.seq || event.seq || 0;
    return occurrence;
  }

  function currentStep(view) {
    for (let index = view.steps.length - 1; index >= 0; index -= 1) {
      const step = view.steps[index];
      if (step.kind === 'step' && step.status === 'running') return step;
    }
    for (let index = view.steps.length - 1; index >= 0; index -= 1) {
      if (view.steps[index].kind === 'step') return view.steps[index];
    }
    return null;
  }

  function addStep(view, step) {
    view.steps.push({ tools: [], status: 'running', ...step });
    return view.steps[view.steps.length - 1];
  }

  function apply(view, event) {
    if (!view || !event) return view;
    view.events.push(event);
    if (view.events.length > MAX_EVENTS) view.events.splice(0, view.events.length - MAX_EVENTS);
    const type = event.event;
    const payload = event.payload || {};
    const header = view.header;
    const nodeId = event.node_id || '';
    const iteration = event.iteration || 1;

    if (type === 'run_start') {
      header.mode = payload.mode || header.mode;
      header.graphId = payload.graph_id || header.graphId;
      header.revision = payload.revision || header.revision;
      header.task = payload.input_preview || header.task;
      header.status = 'running';
      if (!header.startedAt) header.startedAt = event.ts || '';
      return view;
    }

    if (type === 'node_start') {
      const occurrence = ensureOccurrence(view, event);
      occurrence.status = 'running';
      occurrence.startedAt = event.ts || occurrence.startedAt;
      occurrence.inputs = payload.inputs || occurrence.inputs;
      occurrence.attempts.push({ attempt: event.attempt || 1, ts: event.ts || '' });
      return view;
    }

    if (type === 'token') {
      const occurrence = ensureOccurrence(view, event);
      occurrence.stream += String(payload.text || '');
      if (occurrence.stream.length > MAX_STREAM) {
        occurrence.stream = occurrence.stream.slice(-MAX_STREAM);
      }
      return view;
    }

    if (type === 'node_end') {
      const occurrence = ensureOccurrence(view, event);
      occurrence.status = 'ok';
      occurrence.endedAt = event.ts || '';
      occurrence.durationMs = payload.duration_ms ?? null;
      occurrence.outputs = payload.outputs || occurrence.outputs;
      occurrence.stream = '';
      if (event.part_id === 'model' && occurrence.outputs.pending_action) {
        occurrence.action = occurrence.outputs.pending_action;
      }
      if (event.part_id === 'command') {
        occurrence.command = {
          stdout: occurrence.outputs.stdout || '',
          stderr: occurrence.outputs.stderr || '',
          exitCode: occurrence.outputs.exit_code,
          ok: occurrence.outputs.ok,
          answer: occurrence.outputs.answer || '',
        };
      }
      if (event.part_id === 'agent') {
        view.artifacts.answer = String(occurrence.outputs.answer || view.artifacts.answer || '');
        view.artifacts.plan = occurrence.outputs.plan_steps || view.artifacts.plan;
        view.artifacts.stepResults = occurrence.outputs.step_results || view.artifacts.stepResults;
      }
      if (event.part_id === 'terminal') {
        view.artifacts.answer = String(occurrence.outputs.answer || view.artifacts.answer || '');
      }
      return view;
    }

    if (type === 'node_error') {
      const occurrence = ensureOccurrence(view, event);
      occurrence.status = 'error';
      occurrence.endedAt = event.ts || '';
      occurrence.error = {
        code: payload.error_code || '',
        type: payload.error_type || '',
        message: payload.message || '节点执行失败',
        policy: payload.error_policy || '',
      };
      header.error = occurrence.error.message;
      return view;
    }

    if (type === 'tool_call') {
      const step = currentStep(view);
      const entry = {
        callId: payload.call_id || `call_${event.seq}`,
        tool: payload.tool || 'tool',
        args: payload.args || {},
        nodeId,
        iteration,
        stepIndex: step ? step.index : null,
        status: 'running',
        startedAt: event.ts || '',
        durationMs: null,
        ok: null,
        result: null,
        error: null,
        seq: event.seq || 0,
      };
      view.tools.push(entry);
      if (step) step.tools.push(entry.callId);
      return view;
    }

    if (type === 'tool_result') {
      let entry = view.tools.find((item) => item.callId === payload.call_id);
      if (!entry) {
        entry = {
          callId: payload.call_id || `call_${event.seq}`,
          tool: payload.tool || 'tool',
          args: {},
          nodeId,
          iteration,
          stepIndex: null,
          startedAt: event.ts || '',
          seq: event.seq || 0,
        };
        view.tools.push(entry);
      }
      entry.status = payload.ok === false ? 'error' : 'ok';
      entry.ok = payload.ok !== false;
      entry.result = payload.result;
      entry.error = payload.error || null;
      entry.durationMs = payload.duration_ms ?? null;
      return view;
    }

    if (type === 'route_decision') {
      view.routes.push({
        seq: event.seq || 0,
        nodeId,
        router: payload.router || '',
        label: payload.label || '',
        reason: payload.reason || '',
        alternatives: payload.alternatives || [],
      });
      return view;
    }

    if (type === 'guard_result') {
      view.guards.push({
        seq: event.seq || 0,
        kind: 'guard',
        nodeId,
        ok: payload.ok !== false,
        issues: payload.issues || [],
        revision: payload.revision || 0,
        maxRevisions: payload.max_revisions,
      });
      return view;
    }

    if (type === 'interrupt') {
      header.status = 'awaiting_input';
      view.interrupts.push({
        seq: event.seq || 0,
        id: payload.interrupt_id || '',
        nodeId: payload.node_id || nodeId,
        schema: payload.schema || {},
        payload: payload.payload || {},
        decision: '',
        note: '',
        status: 'pending',
        decidedAt: '',
      });
      return view;
    }

    if (type === 'resume') {
      const decision = payload.decision || {};
      const pending = [...view.interrupts].reverse().find((item) => item.status === 'pending');
      if (pending) {
        pending.decision = decision.decision || '已提交';
        pending.note = decision.note || '';
        pending.status = 'decided';
        pending.decidedAt = event.ts || '';
      }
      header.status = 'running';
      return view;
    }

    if (type === 'mock_generated') {
      header.mockSource = payload.source || '';
      return view;
    }

    if (type === 'state_delta') {
      const changes = payload.changes || {};
      for (const [channel, change] of Object.entries(changes)) {
        const list = view.state[channel] || (view.state[channel] = []);
        list.push({
          seq: event.seq || 0,
          writer: change.writer || '',
          before: change.before,
          after: change.after,
        });
        if (list.length > MAX_STATE_PER_CHANNEL) {
          list.splice(0, list.length - MAX_STATE_PER_CHANNEL);
        }
      }
      return view;
    }

    if (type === 'log') {
      const level = payload.level || 'info';
      if (level === 'error' && payload.message) header.error = payload.message;
      const phase = typeof payload.phase === 'string' ? payload.phase : '';
      if (phase === 'agent_triage') {
        addStep(view, {
          kind: 'triage',
          label: '任务分级',
          route: payload.route || '',
          reason: payload.reason || '',
          thought: payload.thought || '',
          content: payload.content || '',
          status: 'done',
          seq: event.seq || 0,
        });
      } else if (phase === 'agent_greeting' || phase === 'agent_direct' || phase === 'agent_tool') {
        addStep(view, {
          kind: 'direct',
          label:
            phase === 'agent_greeting'
              ? '寒暄'
              : phase === 'agent_tool'
                ? '工具快路径'
                : '直接回答',
          thought: payload.thought || '',
          content: payload.content || '',
          status: 'done',
          seq: event.seq || 0,
        });
      } else if (phase === 'agent_plan') {
        addStep(view, {
          kind: 'plan',
          label: '规划',
          thought: payload.thought || '',
          content: payload.content || '',
          stepCount: payload.step_count || 0,
          status: 'done',
          seq: event.seq || 0,
        });
        view.artifacts.planText = payload.content || '';
      } else if (phase === 'agent_step_start') {
        addStep(view, {
          kind: 'step',
          label: `步骤 ${Number(payload.step_index || 0) + 1}/${payload.step_total || '?'}`,
          index: Number(payload.step_index || 0),
          total: payload.step_total || null,
          goal: payload.goal || payload.content || '',
          thought: '',
          content: '',
          action: '',
          toolCalls: 0,
          status: 'running',
          seq: event.seq || 0,
          startedAt: event.ts || '',
        });
      } else if (phase === 'agent_step') {
        const step = view.steps.find(
          (item) => item.kind === 'step' && item.index === Number(payload.step_index || 0),
        );
        if (step) {
          if (payload.thought) step.thought = payload.thought;
          if (payload.content) step.content = payload.content;
          if (payload.action) step.action = payload.action;
          if (payload.tool_calls != null) step.toolCalls = payload.tool_calls;
          if (['final', 'tool_limit', 'tool_duplicate'].includes(payload.action)) {
            step.status = payload.action === 'final' ? 'done' : 'error';
            step.endedAt = event.ts || '';
          }
        }
      } else if (phase === 'agent_summary') {
        addStep(view, {
          kind: 'summary',
          label: '汇总',
          thought: payload.thought || '',
          content: payload.content || '',
          status: 'done',
          seq: event.seq || 0,
        });
        view.artifacts.answer = String(payload.content || view.artifacts.answer || '');
      } else if (phase === 'agent_revise') {
        view.guards.push({
          seq: event.seq || 0,
          kind: 'revision',
          nodeId,
          ok: false,
          issues: payload.issues || [],
          revision: payload.revision || 0,
          content: payload.content || '',
        });
      }
      return view;
    }

    if (type === 'run_end') {
      return finish(view, payload);
    }

    return view;
  }

  function finish(view, payload) {
    if (!view) return view;
    const data = payload || {};
    view.header.status = data.status || view.header.status || 'ended';
    view.header.endedAt = data.ended_at || new Date().toISOString();
    view.header.durationMs = data.duration_ms ?? view.header.durationMs;
    view.header.warningCount = data.warning_count ?? view.header.warningCount;
    view.header.usage = data.usage || view.header.usage;
    if (data.error) view.header.error = data.error;
    return view;
  }

  function fromTrace(events, meta) {
    const info = Object.assign({}, meta || {}, { replay: true });
    const view = create(info);
    for (const event of events || []) apply(view, event);
    if (!view.header.runId && events && events.length) view.header.runId = events[0].run_id || '';
    view.header.replay = true;
    if (view.header.status === 'running') view.header.status = 'ended';
    return view;
  }

  function statusLabel(status) {
    return STATUS_LABEL[status] || status || '未知';
  }

  window.StudioRunView = {
    create,
    apply,
    finish,
    fromTrace,
    statusLabel,
    MAX_EVENTS,
  };
})();
