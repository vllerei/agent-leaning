/*
 * Studio Timeline：把 RunView 渲染成右侧运行时间线。
 * 只读；实时 SSE 与 trace 回放共用同一套渲染。
 */
(function () {
  'use strict';

  const PART_LABEL = {
    agent: 'Agent 运行时',
    model: '模型决策',
    tool_executor: '工具执行',
    command: '命令',
    guard: '输出守卫',
    human: '人工审批',
    terminal: '最终输出',
  };

  const TOOL_LABEL = {
    list_files: '查看目录',
    read_file: '读取文件',
    write_file: '写入文件',
    create_dir: '新建目录',
    check_project: '检查代码',
    calc: '计算',
    echo: '回显',
    docs_search: '检索文档',
    run_command: '运行命令',
    http_request: '请求接口',
  };

  const ROUTE_LABEL = {
    tool: '继续调用工具',
    final: '结束并回答',
    pass: '检查通过',
    fail: '检查未通过',
    retry: '重试',
    human: '等待人工审批',
  };

  const STATUS_CLASS = {
    running: 'is-running',
    awaiting_input: 'is-waiting',
    completed: 'is-ok',
    ok: 'is-ok',
    failed: 'is-error',
    error: 'is-error',
    cancelled: 'is-error',
    ended: 'is-idle',
  };

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    })[ch]);
  }

  function clip(value, size) {
    const text = String(value ?? '').replace(/\s+/g, ' ').trim();
    return text.length > size ? `${text.slice(0, size - 1)}…` : text;
  }

  function jsonPreview(value, size) {
    if (value == null) return '';
    if (typeof value === 'string') return clip(value, size);
    try {
      return clip(JSON.stringify(value), size);
    } catch {
      return '';
    }
  }

  function formatDuration(ms) {
    if (ms == null || !Number.isFinite(Number(ms))) return '';
    const value = Number(ms);
    return value < 1000 ? `${Math.round(value)}ms` : `${(value / 1000).toFixed(1)}s`;
  }

  function durationText(ms) {
    const text = formatDuration(ms);
    return text === '0ms' ? '' : text;
  }

  function formatBytes(value) {
    const size = Number(value);
    if (!Number.isFinite(size) || size < 0) return '';
    if (size < 1024) return `${size} B`;
    if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
    return `${(size / 1024 / 1024).toFixed(1)} MB`;
  }

  function asObject(value) {
    if (typeof value === 'string') {
      try {
        const parsed = JSON.parse(value);
        return parsed && typeof parsed === 'object' ? parsed : null;
      } catch {
        return null;
      }
    }
    return value && typeof value === 'object' ? value : null;
  }

  function actionOf(occurrence) {
    return asObject(occurrence.action) || asObject((occurrence.outputs || {}).pending_action);
  }

  function errorText(value) {
    if (value && typeof value === 'object') {
      return value.message || value.error || JSON.stringify(value);
    }
    return String(value ?? '');
  }

  function toolTitle(name) {
    return TOOL_LABEL[name] || name || '工具';
  }

  function toolArgsText(name, raw) {
    const args = raw && typeof raw === 'object' ? raw : {};
    const path = typeof args.path === 'string' ? args.path : '';
    if (name === 'list_files' || name === 'read_file' || name === 'write_file' || name === 'create_dir' || name === 'check_project') {
      return path || '.';
    }
    if (name === 'calc') return String(args.expression ?? '');
    if (name === 'docs_search') return String(args.query ?? '');
    if (name === 'run_command') return String(args.command ?? '');
    if (name === 'http_request') return `${args.method || 'GET'} ${args.url || ''}`.trim();
    return jsonPreview(args, 72);
  }

  function toolResultText(name, tool) {
    const args = tool.args && typeof tool.args === 'object' ? tool.args : {};
    if (tool.error) return { text: errorText(tool.error), tone: 'is-error' };
    const result = tool.result;
    if (result == null) return { text: '执行中…', tone: 'is-muted' };
    if (typeof result !== 'object') return { text: clip(String(result), 140), tone: '' };

    if (name === 'list_files') {
      const items = Array.isArray(result.items) ? result.items : [];
      const names = items.slice(0, 5).map((item) => String(item)).join('、');
      const more = items.length > 5 ? '…' : '';
      return {
        text: items.length
          ? `${result.path || args.path || '.'} 共 ${items.length} 项：${names}${more}`
          : `${result.path || args.path || '.'} 是空目录`,
        tone: '',
      };
    }
    if (name === 'read_file') {
      const content = typeof result.content === 'string' ? result.content : '';
      return {
        text: `读取 ${result.path || args.path || ''} · ${content.length} 字`,
        tone: '',
      };
    }
    if (name === 'write_file') {
      const path = result.path || args.path || '';
      const check = result.static_check;
      let text = `${result.created === false ? '已更新' : '已写入'} ${path}`;
      if (result.bytes != null) text += ` · ${formatBytes(result.bytes)}`;
      if (check && check.ok === false) {
        const issue = Array.isArray(check.issues) && check.issues.length ? check.issues[0] : null;
        text += ` · 检查发现 ${check.issues?.length || 0} 个问题`;
        if (issue?.message) text += `：${clip(issue.message, 90)}`;
        return { text, tone: 'is-error' };
      }
      if (check && check.ok === true) text += ' · 静态检查通过';
      return { text, tone: check?.ok === true ? 'is-ok' : '' };
    }
    if (name === 'create_dir') {
      const path = result.path || args.path || '';
      const state = result.created === false ? '已存在' : '已创建';
      return { text: `${state} ${path}${result.empty ? ' · 空目录' : ''}`, tone: '' };
    }
    if (name === 'check_project') {
      const issues = Array.isArray(result.issues) ? result.issues : [];
      const first = issues[0];
      return {
        text: `${result.files_checked || 0} 个文件 · ${result.ok ? '检查通过' : `${issues.length} 个问题`}${first?.message ? `：${clip(first.message, 100)}` : ''}`,
        tone: result.ok ? 'is-ok' : 'is-error',
      };
    }
    if (name === 'calc') {
      return { text: `${args.expression || ''} = ${result.value ?? jsonPreview(result, 80)}`, tone: '' };
    }
    if (name === 'docs_search') {
      const hits = Array.isArray(result.results) ? result.results.length : 0;
      return { text: `“${args.query || ''}” 命中 ${hits} 条`, tone: '' };
    }
    if (name === 'run_command') {
      const code = result.exit_code ?? '?';
      const output = String(result.stdout || result.stderr || '').trim().split('\n')[0] || '';
      return { text: `退出码 ${code}${output ? ` · ${clip(output, 90)}` : ''}`, tone: code === 0 ? 'is-ok' : 'is-error' };
    }
    return { text: jsonPreview(result, 140), tone: '' };
  }

  function routeLabel(label) {
    return ROUTE_LABEL[label] || label || '下一步';
  }

  function routeReason(reason) {
    const text = String(reason || '').trim();
    if (!text || /[=@]|pending_action|rule_result|->/.test(text)) return '';
    return clip(text, 80);
  }

  function statusLabel(view, status) {
    if (view && view.header.replay) return '回放';
    if (window.StudioRunView) return window.StudioRunView.statusLabel(status);
    return status || '未知';
  }

  function streamPreview(raw) {
    const source = String(raw || '');
    if (!source.trimStart().startsWith('{')) return source;
    const field = source.match(/"(thought|text|answer|content|code|description)"\s*:\s*"/);
    if (!field) {
      const tool = source.match(/"tool"\s*:\s*"([^"]+)"/);
      return tool ? `准备调用工具 ${tool[1]}…` : '模型推理中…';
    }
    const start = field.index + field[0].length;
    let out = '';
    for (let index = start; index < source.length; index += 1) {
      const ch = source[index];
      if (ch === '"') break;
      if (ch !== '\\') {
        out += ch;
        continue;
      }
      const next = source[index + 1];
      if (next === undefined) break;
      if (next === 'n') out += '\n';
      else if (next === 'r') out += '\r';
      else if (next === 't') out += '\t';
      else out += next;
      index += 1;
    }
    return out || '模型推理中…';
  }

  function injectStyle() {
    if (document.getElementById('studio-timeline-style')) return;
    const style = document.createElement('style');
    style.id = 'studio-timeline-style';
    style.textContent = `
      #studio-runview{margin:0 0 10px;border:1px solid #e8eef7;border-radius:12px;background:#fff;overflow:hidden}
      #studio-runview[hidden]{display:none}
      .tl-head{display:flex;align-items:center;gap:5px;flex-wrap:wrap;padding:8px 10px;border-bottom:1px solid #eef2f7;background:#fbfdff}
      .tl-status{font-size:11px;font-weight:650;border-radius:999px;padding:2px 7px;border:1px solid transparent}
      .tl-status.is-running{color:#1d4ed8;background:#eef4ff;border-color:#c7d8ff}
      .tl-status.is-waiting{color:#92400e;background:#fffbeb;border-color:#fde68a}
      .tl-status.is-ok{color:#047857;background:#ecfdf5;border-color:#a7f3d0}
      .tl-status.is-error{color:#b91c1c;background:#fef2f2;border-color:#fecaca}
      .tl-status.is-idle{color:#475569;background:#f1f5f9;border-color:#e2e8f0}
      .tl-chip{font-size:10px;color:#64748b;background:#f1f5f9;border-radius:5px;padding:1px 5px;white-space:nowrap}
      .tl-meta{font-size:10px;color:#94a3b8;white-space:nowrap}
      .tl-meta.is-error{color:#b91c1c}
      .tl-task{padding:7px 10px;border-bottom:1px solid #f1f5f9;font-size:11px;color:#64748b;line-height:1.45}
      .tl-task b{color:#334155;font-weight:600}
      .tl-body{padding:7px 9px 9px;display:flex;flex-direction:column;gap:5px}
      .tl-block{border:1px solid #eef2f7;border-radius:8px;background:#fff;padding:5px 7px}
      .tl-block.is-active{border-color:#c7d8ff;background:#f8fbff}
      .tl-block.is-error{border-color:#fecaca;background:#fff8f8}
      .tl-block.is-waiting{border-color:#fde68a;background:#fffdf5}
      .tl-block[data-node-id]:not([data-node-id=""]){cursor:pointer;transition:border-color .16s ease,box-shadow .16s ease,transform .16s ease}
      .tl-block[data-node-id]:not([data-node-id=""]):hover{border-color:#bfd0f5;box-shadow:0 8px 18px -18px rgba(59,110,246,.7);transform:translateY(-1px)}
      .tl-block.is-active[data-node-id]:not([data-node-id=""]){box-shadow:inset 3px 0 0 #3b6ef6}
      .tl-row{display:flex;align-items:center;gap:5px;min-width:0}
      .tl-dot{width:6px;height:6px;border-radius:50%;flex:none;background:#cbd5e1}
      .tl-dot.is-running{background:#3b6ef6;box-shadow:0 0 0 0 rgba(59,110,246,.3);animation:tlPulse 1.4s infinite}
      .tl-dot.is-ok{background:#10b981}
      .tl-dot.is-error{background:#ef4444}
      .tl-dot.is-waiting{background:#f59e0b}
      @keyframes tlPulse{0%,100%{box-shadow:0 0 0 0 rgba(59,110,246,.28)}50%{box-shadow:0 0 0 4px rgba(59,110,246,.04)}}
      .tl-title{font-size:12px;font-weight:650;color:#0f172a;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .tl-sub{font-size:10.5px;color:#94a3b8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .tl-thought{font-size:10.5px;color:#475569;line-height:1.55;background:#f8fafc;border-left:2px solid #c7d8ff;border-radius:0 5px 5px 0;padding:3px 6px;margin:4px 0 2px 11px;white-space:pre-wrap;word-break:break-word}
      .tl-thought b{color:#64748b;font-weight:600;margin-right:3px}
      .tl-badge{font-size:9.5px;color:#475569;background:#f1f5f9;border-radius:4px;padding:0 4px;white-space:nowrap}
      .tl-badge.is-ok{color:#047857;background:#ecfdf5}
      .tl-badge.is-error{color:#b91c1c;background:#fef2f2}
      .tl-spacer{flex:1;min-width:4px}
      .tl-time{font-size:9.5px;color:#94a3b8;white-space:nowrap}
      .tl-details{margin-top:4px;border-top:1px dashed #eef2f7;padding-top:3px}
      .tl-details>summary{font-size:10px;color:#7c9bff;cursor:pointer;list-style:none}
      .tl-details>summary::-webkit-details-marker{display:none}
      .tl-details>summary::before{content:'▸ ';color:#b6c2d4}
      .tl-details[open]>summary::before{content:'▾ '}
      .tl-text{font-size:11px;color:#475569;line-height:1.5;white-space:pre-wrap;word-break:break-word;margin-top:3px}
      .tl-text.mono{font-family:ui-monospace,Consolas,monospace;font-size:10px;color:#64748b}
      .tl-kv{display:flex;gap:4px;font-size:10px;color:#64748b;margin-top:2px}
      .tl-kv b{color:#334155;font-weight:600;flex:none}
      .tl-tool{margin-top:3px;border:1px solid #f1f5f9;border-radius:6px;padding:4px 6px;background:#fcfdff}
      .tl-tool .tl-row{gap:5px}
      .tl-tool-name{font-size:10px;font-weight:650;color:#1d4ed8;background:#eef4ff;border-radius:4px;padding:0 5px}
      .tl-tool-args,.tl-tool-result{font-size:10px;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .tl-tool-args{font-family:ui-monospace,Consolas,monospace}
      .tl-tool-result{color:#334155;margin-top:2px;white-space:normal;line-height:1.45}
      .tl-tool-result.is-error{color:#b91c1c}
      .tl-tool-result.is-ok{color:#047857}
      .tl-tool-result.is-muted{color:#94a3b8}
      .tl-route{display:flex;align-items:center;gap:5px;padding:2px 4px 2px 17px;font-size:10px;color:#64748b}
      .tl-route-arrow{color:#94a3b8;font-size:11px}
      .tl-route-label{font-weight:600;color:#475569}
      .tl-route-reason{color:#94a3b8;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .tl-empty{font-size:11px;color:#94a3b8;padding:8px 3px}
      .tl-state-row{display:flex;gap:5px;align-items:flex-start;padding:3px 0;font-size:10px}
      .tl-state-row b{color:#334155;font-weight:600;min-width:54px}
      .tl-state-row code{font-family:ui-monospace,Consolas,monospace;font-size:9.5px;color:#64748b;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
      .tl-event{display:flex;gap:5px;font-size:9.5px;color:#94a3b8;padding:1px 0}
      .tl-event b{color:#64748b;font-weight:600;min-width:58px}
      .tl-child{border-color:#dbeafe;background:#f8fbff}
      .tl-child button{font-size:9.5px;color:#1d4ed8;background:#eef4ff;border:1px solid #c7d8ff;border-radius:5px;padding:1px 5px}
    `;
    document.head.appendChild(style);
  }

  function usageText(usage) {
    if (!usage) return '';
    const prompt = Number(usage.prompt_tokens || 0);
    const completion = Number(usage.completion_tokens || 0);
    const cost = usage.cost_usd;
    const tokens = prompt || completion ? `↑${prompt} ↓${completion}` : '';
    const money = cost == null ? (usage.priced === false ? '成本未知' : '') : `$${Number(cost).toFixed(4)}`;
    return [tokens, money].filter(Boolean).join(' · ');
  }

  function blockClass(status) {
    if (status === 'running') return 'is-active';
    if (status === 'error') return 'is-error';
    if (status === 'awaiting_input') return 'is-waiting';
    return '';
  }

  function occurrenceBlock(view, occurrence) {
    const label = PART_LABEL[occurrence.partId] || occurrence.partId || '节点';
    const status = occurrence.status === 'running' ? 'running' : occurrence.status === 'error' ? 'error' : 'ok';
    const action = actionOf(occurrence);
    let sub = '';
    if (action && action.action === 'tool') {
      const argsText = toolArgsText(action.tool, action.args);
      sub = `决定调用「${toolTitle(action.tool)}」${argsText ? ` · ${argsText}` : ''}`;
    } else if (action) {
      sub = clip(action.text || action.thought || '生成最终答复', 80);
    } else if (occurrence.command) {
      sub = `退出码 ${occurrence.command.exitCode ?? '?'} · ${clip(occurrence.command.answer || occurrence.command.stdout, 60)}`;
    } else if (occurrence.error) {
      sub = occurrence.error.message;
    } else if (occurrence.status === 'running' && occurrence.stream) {
      sub = clip(streamPreview(occurrence.stream), 80);
    } else if (occurrence.partId === 'terminal') {
      const answer = String((occurrence.outputs || {}).answer || '');
      sub = answer ? `生成最终答复 · ${answer.length} 字` : '流程结束';
    }
    const thought = action && typeof action.thought === 'string' && action.thought.trim()
      ? `<div class="tl-thought"><b>思考</b>${escapeHtml(clip(action.thought, 360))}</div>`
      : '';
    const detailId = `tl-occ-${occurrence.key}`;
    const commandDetails = occurrence.command
      ? `<details class="tl-details" data-tl-key="${escapeHtml(detailId)}-cmd"><summary>命令输出 · 退出码 ${escapeHtml(String(occurrence.command.exitCode ?? '?'))}</summary>
          ${occurrence.command.stdout ? `<div class="tl-kv"><b>stdout</b></div><div class="tl-text mono">${escapeHtml(clip(occurrence.command.stdout, 600))}</div>` : ''}
          ${occurrence.command.stderr ? `<div class="tl-kv"><b>stderr</b></div><div class="tl-text mono" style="color:#b91c1c">${escapeHtml(clip(occurrence.command.stderr, 400))}</div>` : ''}
        </details>`
      : '';
    const error = occurrence.error
      ? `<div class="tl-text" style="color:#b91c1c">${escapeHtml(occurrence.error.code || occurrence.error.type)} · ${escapeHtml(occurrence.error.message)}</div>`
      : '';
    return `<div class="tl-block ${blockClass(status)}" data-tl-key="${escapeHtml(detailId)}" data-node-id="${escapeHtml(occurrence.nodeId || '')}">
      <div class="tl-row">
        <span class="tl-dot ${status === 'ok' ? 'is-ok' : `is-${status}`}"></span>
        <span class="tl-title">${escapeHtml(label)} · ${escapeHtml(occurrence.nodeId)}</span>
        ${occurrence.attempts.length > 1 ? `<span class="tl-badge">尝试 ${occurrence.attempts.length}</span>` : ''}
        ${occurrence.revisionRound > 1 ? `<span class="tl-badge">修订 ${occurrence.revisionRound}</span>` : ''}
        <span class="tl-spacer"></span>
        ${durationText(occurrence.durationMs) ? `<span class="tl-time">${durationText(occurrence.durationMs)}</span>` : ''}
      </div>
      ${sub ? `<div class="tl-sub" style="margin-left:11px">${escapeHtml(sub)}</div>` : ''}
      ${thought}
      ${error}
      ${commandDetails}
    </div>`;
  }

  function toolBlock(view, tool) {
    const argsText = toolArgsText(tool.tool, tool.args);
    const result = toolResultText(tool.tool, tool);
    const running = tool.status === 'running' && tool.result == null && !tool.error;
    const badge = running
      ? '<span class="tl-badge">执行中</span>'
      : tool.error
        ? '<span class="tl-badge is-error">失败</span>'
        : '';
    const rawArgs = tool.args && Object.keys(tool.args).length ? jsonPreview(tool.args, 700) : '';
    const rawResult = tool.result == null ? '' : jsonPreview(tool.result, 900);
    const details = rawArgs || rawResult
      ? `<details class="tl-details" data-tl-key="tool-${escapeHtml(tool.callId)}"><summary>原始数据</summary>
          ${rawArgs ? `<div class="tl-kv"><b>参数</b></div><div class="tl-text mono">${escapeHtml(rawArgs)}</div>` : ''}
          ${rawResult ? `<div class="tl-kv"><b>返回</b></div><div class="tl-text mono">${escapeHtml(rawResult)}</div>` : ''}
        </details>`
      : '';
    return `<div class="tl-tool" data-node-id="${escapeHtml(tool.nodeId || '')}">
      <div class="tl-row">
        <span class="tl-tool-name">${escapeHtml(toolTitle(tool.tool))}</span>
        <span class="tl-tool-args">${escapeHtml(clip(argsText, 80))}</span>
        <span class="tl-spacer"></span>
        ${badge}
        ${durationText(tool.durationMs) ? `<span class="tl-time">${durationText(tool.durationMs)}</span>` : ''}
      </div>
      ${result.text ? `<div class="tl-tool-result ${result.tone}">→ ${escapeHtml(clip(result.text, 180))}</div>` : ''}
      ${details}
    </div>`;
  }

  function stepBlock(view, step) {
    const status = step.status || 'done';
    const cls = blockClass(status === 'done' ? 'ok' : status);
    const tools = (step.tools || [])
      .map((callId) => view.tools.find((item) => item.callId === callId))
      .filter(Boolean);
    const thought = step.thought
      ? `<div class="tl-thought"><b>思考</b>${escapeHtml(step.thought)}</div>`
      : '';
    const body = [
      step.content ? `<div class="tl-text">${escapeHtml(step.content)}</div>` : '',
      tools.map((tool) => toolBlock(view, tool)).join(''),
    ].join('');
    const badge = step.action ? `<span class="tl-badge ${step.action === 'final' ? 'is-ok' : ''}">${escapeHtml(step.action)}</span>` : '';
    return `<div class="tl-block ${cls}" data-tl-key="step-${step.seq}" data-node-id="${escapeHtml(step.nodeId || '')}">
      <div class="tl-row">
        <span class="tl-dot ${status === 'running' ? 'is-running' : status === 'error' ? 'is-error' : 'is-ok'}"></span>
        <span class="tl-title">${escapeHtml(step.label)}${step.goal ? ` · ${escapeHtml(clip(step.goal, 30))}` : ''}</span>
        ${badge}
        <span class="tl-spacer"></span>
        ${step.toolCalls ? `<span class="tl-badge">工具 ${step.toolCalls}</span>` : ''}
      </div>
      ${thought}
      ${body ? `<details class="tl-details" data-tl-key="step-${step.seq}" ${status === 'running' ? 'open' : ''}><summary>展开步骤</summary>${body}</details>` : ''}
    </div>`;
  }

  function routeBlock(route) {
    const reason = routeReason(route.reason);
    return `<div class="tl-route">
      <span class="tl-route-arrow">↳</span>
      <span class="tl-route-label">${escapeHtml(routeLabel(route.label))}</span>
      ${reason ? `<span class="tl-route-reason">${escapeHtml(reason)}</span>` : ''}
    </div>`;
  }

  function guardBlock(guard) {
    if (guard.kind === 'revision') {
      return `<div class="tl-block is-waiting">
        <div class="tl-row"><span class="tl-dot is-waiting"></span><span class="tl-title">输出修订 · 第 ${guard.revision || 1} 轮</span></div>
        ${guard.content ? `<div class="tl-text">${escapeHtml(guard.content)}</div>` : ''}
      </div>`;
    }
    const issues = (guard.issues || [])
      .map((item) => `<div class="tl-text">${escapeHtml(item.message || item.code || '')}</div>`)
      .join('');
    return `<div class="tl-block ${guard.ok ? '' : 'is-waiting'}">
      <div class="tl-row"><span class="tl-dot ${guard.ok ? 'is-ok' : 'is-waiting'}"></span><span class="tl-title">输出守卫 · ${guard.ok ? '通过' : '未通过'}</span>${guard.revision ? `<span class="tl-badge">修订 ${guard.revision}</span>` : ''}</div>
      ${issues}
    </div>`;
  }

  function interruptBlock(interrupt) {
    const pending = interrupt.status === 'pending';
    const question = interrupt.payload?.question || interrupt.payload?.message || '';
    return `<div class="tl-block ${pending ? 'is-waiting' : ''}">
      <div class="tl-row"><span class="tl-dot ${pending ? 'is-waiting' : 'is-ok'}"></span><span class="tl-title">人工审批 · ${escapeHtml(interrupt.nodeId)}</span><span class="tl-badge">${pending ? '等待决定' : escapeHtml(interrupt.decision || '已提交')}</span></div>
      ${question ? `<div class="tl-sub" style="margin-left:11px">${escapeHtml(question)}</div>` : ''}
      ${interrupt.note ? `<div class="tl-sub" style="margin-left:11px">备注：${escapeHtml(interrupt.note)}</div>` : ''}
    </div>`;
  }

  function childRunBlock(event) {
    const payload = event.payload || {};
    const status = payload.child_status || '';
    const ok = status === 'completed';
    return `<div class="tl-block tl-child">
      <div class="tl-row"><span class="tl-dot ${ok ? 'is-ok' : 'is-running'}"></span><span class="tl-title">子 Agent · ${escapeHtml(payload.child_graph_id || '')}</span><span class="tl-badge ${ok ? 'is-ok' : ''}">${escapeHtml(status || '运行')}</span><span class="tl-spacer"></span><button data-child-run="${escapeHtml(payload.child_run_id || '')}">查看子运行</button></div>
      <div class="tl-sub" style="margin-left:11px">${escapeHtml(payload.child_run_id || '')}</div>
    </div>`;
  }

  function stateSection(view) {
    const channels = Object.keys(view.state);
    if (!channels.length) return '';
    const rows = [];
    for (const channel of channels) {
      const list = view.state[channel];
      const last = list[list.length - 1];
      rows.push(`<div class="tl-state-row"><b>${escapeHtml(channel)}</b><code>${escapeHtml(last.writer || '?')} · ${escapeHtml(jsonPreview(last.after, 90))}</code></div>`);
    }
    return `<details class="tl-details" data-tl-key="state"><summary>状态变化 · ${channels.length} 个通道</summary>${rows.join('')}</details>`;
  }

  function eventsSection(view) {
    const events = view.events.slice(-40);
    if (!events.length) return '';
    const rows = events
      .map((event) => `<div class="tl-event"><span>#${event.seq}</span><b>${escapeHtml(event.event)}</b><span>${escapeHtml(event.node_id || '')}</span></div>`)
      .join('');
    return `<details class="tl-details" data-tl-key="events"><summary>原始事件 · ${view.events.length}</summary>${rows}</details>`;
  }

  function paint(root, view) {
    if (!view) {
      root.innerHTML = '<div class="tl-empty">等待运行…</div>';
      return;
    }
    const header = view.header;
    const status = statusLabel(view, header.status);
    const statusClass = header.replay ? 'is-idle' : STATUS_CLASS[header.status] || 'is-idle';
    const usage = usageText(header.usage);
    const mockSource = { generated: '生成', scripted: '脚本', recorded: '录制' }[header.mockSource] || header.mockSource;
    const meta = [
      header.mode === 'real' ? '真实' : 'Mock',
      header.model || '',
      header.graphId ? `v${header.revision || '?'}` : '',
      header.scenarioId ? `场景 ${header.scenarioId}` : '',
      mockSource ? `Mock ${mockSource}` : '',
      formatDuration(header.durationMs),
      usage,
    ].filter(Boolean);

    const blocks = [];
    for (const occurrence of view.occurrences) {
      if (occurrence.partId === 'agent' && view.steps.length) continue;
      // 工具执行、守卫、人工审批已经有专门的可读卡片，不再重复整块节点原始输出。
      if (occurrence.partId === 'tool_executor' && !occurrence.error) continue;
      if (occurrence.partId === 'guard' || occurrence.partId === 'human') continue;
      blocks.push({ seq: occurrence.seq, html: occurrenceBlock(view, occurrence) });
    }
    for (const step of view.steps) {
      blocks.push({ seq: step.seq, html: stepBlock(view, step) });
    }
    for (const tool of view.tools) {
      if (tool.stepIndex == null) blocks.push({ seq: tool.seq, html: `<div class="tl-block">${toolBlock(view, tool)}</div>` });
    }
    const seenChildren = new Set();
    for (const event of view.events) {
      const payload = event.payload || {};
      if (event.event === 'log' && payload.child_run_id && !seenChildren.has(payload.child_run_id)) {
        seenChildren.add(payload.child_run_id);
        blocks.push({ seq: event.seq, html: childRunBlock(event) });
      }
    }
    for (const route of view.routes) blocks.push({ seq: route.seq, html: routeBlock(route) });
    for (const guard of view.guards) blocks.push({ seq: guard.seq, html: guardBlock(guard) });
    for (const interrupt of view.interrupts) blocks.push({ seq: interrupt.seq, html: interruptBlock(interrupt) });
    blocks.sort((a, b) => (Number(a.seq) || 0) - (Number(b.seq) || 0));
    const maxBlocks = 80;
    const omitted = Math.max(0, blocks.length - maxBlocks);
    const visible = omitted ? blocks.slice(-maxBlocks) : blocks;

    const body = visible.length
      ? `${omitted ? `<div class="tl-empty">更早 ${omitted} 个步骤已折叠（完整证据见「原始事件」）</div>` : ''}${visible.map((item) => item.html).join('')}`
      : '<div class="tl-empty">运行中，等待第一个事件…</div>';

    root.innerHTML = `<div class="tl-head">
        <span class="tl-status ${statusClass}">${escapeHtml(status)}</span>
        ${meta.map((item) => `<span class="tl-chip">${escapeHtml(item)}</span>`).join('')}
      </div>
      ${header.task ? `<div class="tl-task"><b>任务</b> ${escapeHtml(clip(header.task, 180))}</div>` : ''}
      ${header.error && (header.status === 'failed' || header.status === 'error') ? `<div class="tl-task"><b style="color:#b91c1c">错误</b> <span style="color:#b91c1c">${escapeHtml(clip(header.error, 200))}</span></div>` : ''}
      <div class="tl-body">${body}${stateSection(view)}${eventsSection(view)}</div>`;
  }

  function mount(root) {
    injectStyle();
    const scroller = root.closest('.chat-scroll');
    let stick = true;
    let lastView = null;
    let timer = 0;
    let lastPaint = 0;

    if (scroller) {
      scroller.addEventListener('scroll', () => {
        const distance = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight;
        stick = distance < 80;
      });
    }

    function preserveAndPaint(view) {
      const openKeys = new Set(
        Array.from(root.querySelectorAll('details[open][data-tl-key]')).map((el) => el.dataset.tlKey),
      );
      const prevTop = scroller ? scroller.scrollTop : 0;
      root.hidden = false;
      paint(root, view);
      for (const key of openKeys) {
        const el = root.querySelector(`details[data-tl-key="${CSS.escape(key)}"]`);
        if (el) el.open = true;
      }
      if (scroller) {
        if (stick || view?.header?.status === 'running') {
          requestAnimationFrame(() => {
            scroller.scrollTop = scroller.scrollHeight;
          });
        } else {
          scroller.scrollTop = prevTop;
        }
      }
    }

    function render(view) {
      lastView = view;
      const now = performance.now();
      const wait = Math.max(0, 100 - (now - lastPaint));
      if (wait === 0) {
        lastPaint = now;
        preserveAndPaint(view);
        return;
      }
      if (timer) return;
      timer = window.setTimeout(() => {
        timer = 0;
        lastPaint = performance.now();
        preserveAndPaint(lastView);
      }, wait);
    }

    function reset() {
      if (timer) {
        clearTimeout(timer);
        timer = 0;
      }
      lastView = null;
      stick = true;
      root.hidden = true;
      root.innerHTML = '';
    }

    return { render, reset };
  }

  window.StudioTimeline = { mount };
})();
