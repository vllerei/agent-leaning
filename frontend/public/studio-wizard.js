/* 新建 Agent 向导（M6）：目标 → 状态模式 → 工具 → 规则 → 生成参数。
 * 纯 UI：不创建图、不调后端；由 studio.html 拿到选择后应用。
 */
(function () {
  'use strict';

  const ARCHETYPES = [
    {
      id: 'qa',
      label: '问答 / 客服',
      desc: '任务进、回答出；适合 FAQ、客服、单轮问答。',
      patterns: ['conversation', 'tool_loop'],
    },
    {
      id: 'task',
      label: '多工具任务',
      desc: '规划、执行、工具循环、汇总；适合需要多步完成的任务。',
      patterns: ['task_steps', 'tool_loop', 'domain_object'],
    },
    {
      id: 'approval',
      label: '审批型运维',
      desc: '先执行/生成，再人工审批后收口；适合有副作用的操作。',
      patterns: ['approval', 'tool_loop'],
    },
    {
      id: 'batch',
      label: '批处理',
      desc: '同一任务批量跑，关注步数/工具预算；适合离线处理。',
      patterns: ['task_steps', 'budgeted', 'tool_loop'],
    },
  ];

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
      '&': '&amp;',
      '<': '&lt;',
      '>': '&gt;',
      '"': '&quot;',
      "'": '&#39;',
    })[ch]);
  }

  function injectStyle() {
    if (document.getElementById('studio-wizard-style')) return;
    const style = document.createElement('style');
    style.id = 'studio-wizard-style';
    style.textContent = `
      #studio-wizard{position:fixed;inset:0;z-index:200;background:rgba(15,23,42,.38);backdrop-filter:blur(4px);display:flex;align-items:center;justify-content:center;padding:18px}
      #studio-wizard .wz-card{width:min(680px,calc(100vw - 36px));max-height:calc(100vh - 36px);display:flex;flex-direction:column;background:#fff;border-radius:16px;box-shadow:0 40px 100px -50px rgba(15,23,42,.85);overflow:hidden}
      #studio-wizard .wz-head{display:flex;align-items:center;gap:8px;padding:12px 16px;border-bottom:1px solid #eef2f7}
      #studio-wizard .wz-head b{font-size:13px}
      #studio-wizard .wz-head span{font-size:9px;color:#94a3b8}
      #studio-wizard .wz-close{margin-left:auto;color:#94a3b8;font-size:16px}
      #studio-wizard .wz-progress{display:flex;gap:5px;padding:9px 16px 0}
      #studio-wizard .wz-dot{height:3px;flex:1;border-radius:99px;background:#eef2f7}
      #studio-wizard .wz-dot.is-on{background:#3b6ef6}
      #studio-wizard .wz-body{padding:12px 16px 6px;overflow:auto}
      #studio-wizard .wz-title{font-size:12px;font-weight:700;margin-bottom:2px}
      #studio-wizard .wz-sub{font-size:9.5px;color:#94a3b8;margin-bottom:9px;line-height:1.5}
      #studio-wizard .wz-grid{display:grid;grid-template-columns:1fr 1fr;gap:7px}
      #studio-wizard .wz-choice{text-align:left;border:1px solid #e3e9f2;background:#fff;border-radius:10px;padding:9px 10px;display:flex;flex-direction:column;gap:3px;min-height:64px}
      #studio-wizard .wz-choice:hover{border-color:#bfd0f5;background:#f8faff}
      #studio-wizard .wz-choice.is-on{border-color:#3b6ef6;background:#eef4ff;box-shadow:0 0 0 2px rgba(59,110,246,.12)}
      #studio-wizard .wz-choice b{font-size:10.5px;color:#0f172a}
      #studio-wizard .wz-choice span{font-size:8.5px;color:#94a3b8;line-height:1.45}
      #studio-wizard .wz-list{display:flex;flex-direction:column;gap:5px}
      #studio-wizard .wz-row{display:flex;gap:7px;align-items:flex-start;border:1px solid #eef2f7;border-radius:8px;padding:7px 8px;font-size:9.5px;color:#334155}
      #studio-wizard .wz-row span{display:block;font-size:8.5px;color:#94a3b8;line-height:1.4}
      #studio-wizard .wz-row .wz-badge{margin-left:auto;font-size:7.5px;color:#64748b;background:#f1f5f9;border-radius:4px;padding:0 4px;white-space:nowrap}
      #studio-wizard .wz-foot{display:flex;align-items:center;gap:7px;padding:10px 16px;border-top:1px solid #eef2f7;background:#fbfdff}
      #studio-wizard .wz-foot .wz-spacer{flex:1}
      #studio-wizard .wz-foot button{border:1px solid #e3e9f2;background:#fff;border-radius:7px;padding:6px 11px;font-size:10px;color:#475569}
      #studio-wizard .wz-foot button.primary{background:#3b6ef6;border-color:#3b6ef6;color:#fff;font-weight:650}
      #studio-wizard .wz-foot button:disabled{opacity:.45;cursor:not-allowed}
      #studio-wizard .wz-summary{font-size:9px;color:#94a3b8}
      #studio-wizard .wz-preview{margin-top:10px;border:1px solid #dbe7ff;background:#f8fbff;border-radius:9px;padding:8px 9px;display:flex;flex-direction:column;gap:3px}
      #studio-wizard .wz-preview b{font-size:9.5px;color:#1e3a8a}
      #studio-wizard .wz-preview span{font-size:8.5px;color:#64748b;line-height:1.5}
    `;
    document.head.appendChild(style);
  }

  function open(options) {
    injectStyle();
    const patterns = options.patterns || [];
    const tools = options.tools || [];
    const rules = options.rules || [];
    const state = {
      step: 0,
      archetype: 'task',
      patternId: '',
      packSlug: '',
      toolIds: new Set(),
      ruleIds: new Set(rules.filter((rule) => rule.id === 'answer_not_empty').map((rule) => rule.id)),
      maxSteps: 20,
      maxToolCalls: 8,
      guardEnabled: true,
    };

    return new Promise((resolve) => {
      const overlay = document.createElement('div');
      overlay.id = 'studio-wizard';
      document.body.appendChild(overlay);

      function close(result) {
        overlay.remove();
        resolve(result);
      }

      function archetype() {
        return ARCHETYPES.find((item) => item.id === state.archetype) || ARCHETYPES[1];
      }

      function matchingPatterns() {
        const ids = archetype().patterns;
        const filtered = patterns.filter((item) => ids.includes(item.id));
        return filtered.length ? filtered : patterns;
      }

      function previewHtml() {
        const topology = {
          qa: 'Agent 运行时 → 输出守卫 → 最终输出 / 失败收口',
          task: 'Agent 决策 ↔ 工具 → 输出守卫 → 最终输出 / 失败收口',
          approval: '规划 → 人工审批 → 执行 → 检查 → 输出守卫 → 成功 / 拒绝 / 失败收口',
          batch: 'Agent 决策 ↔ 工具 → 输出守卫 → 最终输出 / 失败收口',
        }[state.archetype] || '规划 → 执行 → 汇总 → 输出守卫';
        const toolText = state.toolIds.size ? [...state.toolIds].join('、') : '不绑定工具';
        const ruleText = state.ruleIds.size ? [...state.ruleIds].join('、') : '不额外绑定规则';
        return `<div class="wz-preview"><b>生成后会得到</b><span>${escapeHtml(topology)}</span><span>工具：${escapeHtml(toolText)} · 规则：${escapeHtml(ruleText)}</span><span>运行预算：最多 ${state.maxSteps} 步 / ${state.maxToolCalls} 次工具调用${state.guardEnabled ? ' · 带输出守卫' : ' · 无输出守卫'}</span><span>生成后会自动打开「运行自检」，缺什么可以按提示继续补。</span></div>`;
      }

      function render() {
        if (state.step === 1 && !matchingPatterns().some((item) => item.id === state.patternId)) {
          state.patternId = matchingPatterns()[0]?.id || '';
        }
        const total = 6;
        const body =
          state.step === 0
            ? `<div class="wz-title">这次要做一个什么 Agent？</div>
               <div class="wz-sub">先定目标形态；后面会继续细化工具、质量、预算和预览。领域模板是另一条路：它套用到当前图，向导则新建一张图。</div>
               <div class="wz-grid">${ARCHETYPES.map(
                 (item) => `<button class="wz-choice ${state.archetype === item.id ? 'is-on' : ''}" data-archetype="${item.id}"><b>${escapeHtml(item.label)}</b><span>${escapeHtml(item.desc)}</span></button>`,
               ).join('')}</div>`
            : state.step === 1
              ? `<div class="wz-title">状态怎么流转？</div>
                 <div class="wz-sub">选一个通道模式；生成时会把通道合并进图。之后还能在「状态通道 / 矩阵」里改。</div>
                 <div class="wz-grid">${matchingPatterns()
                   .map(
                     (item) => `<button class="wz-choice ${state.patternId === item.id ? 'is-on' : ''}" data-pattern="${escapeHtml(item.id)}"><b>${escapeHtml(item.label)}</b><span>${escapeHtml(item.description)}</span></button>`,
                   )
                   .join('')}</div>`
              : state.step === 2
                ? `<div class="wz-title">能用哪些工具？</div>
                   <div class="wz-sub">只勾选需要的；有副作用的工具会标出来，建议同时配审批。空 = 不绑定工具。</div>
                   <div class="wz-list">${tools
                     .map(
                       (tool) => `<label class="wz-row"><input type="checkbox" data-wz-tool="${escapeHtml(tool.id)}" ${state.toolIds.has(tool.id) ? 'checked' : ''}/><span><b>${escapeHtml(tool.title || tool.id)}</b> <span class="sp-code">${escapeHtml(tool.id)}</span><span>${escapeHtml(tool.description || '')}</span></span>${tool.side_effect ? '<span class="wz-badge">副作用</span>' : ''}</label>`,
                     )
                     .join('') || '<div class="wz-sub">工具目录还没加载完成。</div>'}</div>`
                : state.step === 3
                  ? `<div class="wz-title">什么算“答得好”？</div>
                     <div class="wz-sub">规则会绑定到输出守卫；不合格会走 fail 分支或被修订。守卫不是装饰，它决定什么时候能收口。</div>
                     <label class="wz-row"><input type="checkbox" data-wz-guard ${state.guardEnabled ? 'checked' : ''}/><span><b>生成输出守卫</b><span>没有守卫时，模型说什么就直接返回</span></span><span class="wz-badge">推荐</span></label>
                     <div class="wz-list">${rules
                       .map(
                         (rule) => `<label class="wz-row"><input type="checkbox" data-wz-rule="${escapeHtml(rule.id)}" ${state.ruleIds.has(rule.id) ? 'checked' : ''}/><span><b>${escapeHtml(rule.title || rule.id)}</b> <span class="sp-code">${escapeHtml(rule.id)}</span><span>${escapeHtml(rule.description || '')}</span></span><span class="wz-badge">${escapeHtml(rule.kind)}</span></label>`,
                       )
                       .join('') || '<div class="wz-sub">规则库还没加载完成。</div>'}</div>`
                  : state.step === 4
                    ? `<div class="wz-title">给运行多少预算？</div>
                       <div class="wz-sub">预算不是越大越好：步数越多越慢，工具次数越多越贵。个人任务先给一个保守值。</div>
                       <div class="wz-list">
                         <label class="wz-row"><span><b>最多执行步数</b><span>超过后运行收口，不会死循环</span></span><input type="number" min="1" max="64" data-wz-steps value="${state.maxSteps}" style="width:64px" /></label>
                         <label class="wz-row"><span><b>最多工具调用</b><span>超过后停止调用工具，要求模型收口</span></span><input type="number" min="0" max="32" data-wz-tools value="${state.maxToolCalls}" style="width:64px" /></label>
                       </div>
                       <div class="wz-preview"><b>建议</b><span>问答/客服：8–12 步、4–8 次工具。多步任务：20 步、8–16 次工具。需要真实调用模型时，先在右上角配置模型。</span></div>`
                    : `<div class="wz-title">生成前确认</div>
                       <div class="wz-sub">确认这张图会得到什么；生成后仍可在画布和节点面板里改。</div>
                       ${previewHtml()}
                       <div class="wz-list">
                         <div class="wz-row"><span><b>目标形态</b><span>${escapeHtml(archetype().label)}</span></span></div>
                         <div class="wz-row"><span><b>输出质量</b><span>${state.guardEnabled ? '带输出守卫' : '无守卫'} · ${state.ruleIds.size} 条规则</span></span></div>
                         <div class="wz-row"><span><b>预算</b><span>${state.maxSteps} 步 / ${state.maxToolCalls} 次工具</span></span></div>
                       </div>`;
        overlay.innerHTML = `<div class="wz-card">
          <div class="wz-head"><b>新建 Agent</b><span>第 ${state.step + 1} / ${total} 步</span><button class="wz-close" aria-label="关闭">×</button></div>
          <div class="wz-progress">${Array.from({ length: total }, (_, index) => `<i class="wz-dot ${index <= state.step ? 'is-on' : ''}"></i>`).join('')}</div>
          <div class="wz-body">${body}</div>
          <div class="wz-foot">
            <span class="wz-summary">${escapeHtml(archetype().label)}${state.patternId ? ` · ${escapeHtml(state.patternId)}` : ''}${state.packSlug ? ` · ${escapeHtml(state.packSlug)}` : ''}</span>
            <span class="wz-spacer"></span>
            ${state.step > 0 ? '<button data-wz-prev>上一步</button>' : ''}
            ${state.step < total - 1
              ? '<button class="primary" data-wz-next>下一步</button>'
              : '<button class="primary" data-wz-finish>生成图</button>'}
          </div>
        </div>`;
        overlay.querySelector('.wz-close')?.addEventListener('click', () => close(null));
        overlay.onclick = (event) => {
          if (event.target === overlay) close(null);
        };
        for (const button of overlay.querySelectorAll('[data-archetype]')) {
          button.addEventListener('click', () => {
            state.archetype = button.dataset.archetype;
            state.patternId = '';
            render();
          });
        }
        for (const button of overlay.querySelectorAll('[data-wz-pack]')) {
          button.addEventListener('click', () => {
            state.packSlug = button.dataset.wzPack || '';
            render();
          });
        }
        for (const button of overlay.querySelectorAll('[data-pattern]')) {
          button.addEventListener('click', () => {
            state.patternId = button.dataset.pattern;
            render();
          });
        }
        for (const input of overlay.querySelectorAll('[data-wz-tool]')) {
          input.addEventListener('change', () => {
            if (input.checked) state.toolIds.add(input.dataset.wzTool);
            else state.toolIds.delete(input.dataset.wzTool);
          });
        }
        for (const input of overlay.querySelectorAll('[data-wz-rule]')) {
          input.addEventListener('change', () => {
            if (input.checked) state.ruleIds.add(input.dataset.wzRule);
            else state.ruleIds.delete(input.dataset.wzRule);
          });
        }
        overlay.querySelector('[data-wz-guard]')?.addEventListener('change', (event) => {
          state.guardEnabled = Boolean(event.target.checked);
        });
        overlay.querySelector('[data-wz-steps]')?.addEventListener('input', (event) => {
          state.maxSteps = Math.max(1, Math.min(64, Number(event.target.value) || 20));
        });
        overlay.querySelector('[data-wz-tools]')?.addEventListener('input', (event) => {
          state.maxToolCalls = Math.max(0, Math.min(32, Number(event.target.value) || 8));
        });
        overlay.querySelector('[data-wz-prev]')?.addEventListener('click', () => {
          state.step = Math.max(0, state.step - 1);
          render();
        });
        overlay.querySelector('[data-wz-next]')?.addEventListener('click', () => {
          state.step = Math.min(total - 1, state.step + 1);
          render();
        });
        overlay.querySelector('[data-wz-finish]')?.addEventListener('click', () => {
          if (!state.patternId) state.patternId = matchingPatterns()[0]?.id || '';
          close({
            archetype: state.archetype,
            patternId: state.patternId,
            packSlug: state.packSlug,
            toolIds: Array.from(state.toolIds),
            ruleIds: Array.from(state.ruleIds),
            guardEnabled: state.guardEnabled,
            maxSteps: state.maxSteps,
            maxToolCalls: state.maxToolCalls,
          });
        });
      }

      render();
    });
  }

  window.StudioWizard = { open, ARCHETYPES };
})();
