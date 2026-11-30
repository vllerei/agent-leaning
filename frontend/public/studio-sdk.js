/* Studio SDK：独立原型与真实后端之间的唯一数据层。
 *
 * 设计纪律：
 * - 所有请求都走同源 /studio-api（Next Route Handler 流式转发，避免 CORS 与 SSE 缓冲）；
 * - UI 只拿 GraphDocument / RunRequest / RunEvent 等契约对象，不自己拼 URL；
 * - 错误统一成 StudioError（status/code/message/details），UI 只负责展示。
 */
(function () {
  'use strict';

  class StudioError extends Error {
    constructor(status, body, fallback) {
      const error = body && body.error ? body.error : null;
      const message =
        (error && error.message) ||
        (typeof body === 'string' ? body : '') ||
        fallback ||
        `请求失败（HTTP ${status}）`;
      super(message);
      this.name = 'StudioError';
      this.status = status;
      this.code = error && error.code ? error.code : null;
      this.details = error && error.details ? error.details : body && body.detail ? body.detail : null;
      this.body = body;
    }
  }

  function create(base) {
    const root = String(base || '/studio-api').replace(/\/$/, '');

    // 游客态的写操作在服务端一定 403，但让浏览器去撞才知道是不行的：一次点击会先转圈、
    // 再吐一条后端英文错误码。这里按后端同一条策略本地短路，把结果变成一句人话。
    // 只是体验层——真正的闸门在 backend/app/main.py 的 demo 中间件。
    let demo = { enabled: false, canRun: false };

    function demoBlocked(method, path) {
      if (!demo.enabled) return false;
      if (method === 'GET' || method === 'HEAD') return false;
      if (path === '/api/graphs/validate') return false;
      if (demo.canRun) {
        if (method === 'POST' && /^\/api\/graphs\/[^/]+\/run$/.test(path)) return false;
        if (method === 'POST' && /^\/api\/runs\/[^/]+\/cancel$/.test(path)) return false;
      }
      return true;
    }

    async function request(method, path, payload) {
      if (demoBlocked(method, path)) {
        throw new StudioError(403, {
          error: {
            code: 'DEMO_LOCAL',
            message: demo.canRun
              ? '演示环境只开放试运行，这一项要在本地启动完整项目'
              : '只读演示：这一项要在本地启动完整项目',
          },
        });
      }
      const response = await fetch(`${root}${path}`, {
        method,
        headers: payload === undefined ? undefined : { 'Content-Type': 'application/json' },
        body: payload === undefined ? undefined : JSON.stringify(payload),
        cache: 'no-store',
      });
      const text = await response.text();
      let body = null;
      if (text) {
        try {
          body = JSON.parse(text);
        } catch {
          body = text;
        }
      }
      if (!response.ok) throw new StudioError(response.status, body, `${method} ${path} 失败`);
      return body;
    }

    return {
      root,
      request,
      /** bootstrap 拿到 demo 标记后调用；SDK 之后据此本地拦下游客必然 403 的写请求。 */
      setDemo: (enabled, canRun) => {
        demo = { enabled: Boolean(enabled), canRun: Boolean(enabled && canRun) };
      },
      /** 图 */
      getGraph: (graphId, revision) =>
        request(
          'GET',
          `/api/graphs/${encodeURIComponent(graphId)}${revision ? `?revision=${revision}` : ''}`,
        ),
      bootstrap: (graphId) =>
        request('GET', `/api/graphs/${encodeURIComponent(graphId)}/bootstrap`),
      listGraphs: () => request('GET', '/api/graphs'),
      saveGraph: (graphId, document, baseRevision) =>
        request('PUT', `/api/graphs/${encodeURIComponent(graphId)}`, {
          document,
          base_revision: baseRevision,
        }),
      validate: (document, level = 'full') =>
        request('POST', '/api/graphs/validate', { document, level }),
      smoke: (graphId) =>
        request('POST', `/api/graphs/${encodeURIComponent(graphId)}/smoke`),
      exportProject: (graphId) =>
        request('POST', `/api/graphs/${encodeURIComponent(graphId)}/export/project`),
      deleteGraphInfo: (graphId) =>
        request('GET', `/api/graphs/${encodeURIComponent(graphId)}/delete-info`),
      deleteGraph: (graphId, deleteRuns = false) =>
        request('DELETE', `/api/graphs/${encodeURIComponent(graphId)}?delete_runs=${deleteRuns ? 'true' : 'false'}`),
      readiness: (graphId, revision) =>
        request(
          'GET',
          `/api/graphs/${encodeURIComponent(graphId)}/readiness${revision ? `?revision=${revision}` : ''}`,
        ),
      listVersions: (graphId) =>
        request('GET', `/api/graphs/${encodeURIComponent(graphId)}/versions`),
      diff: (graphId, fromRevision, toRevision) =>
        request(
          'GET',
          `/api/graphs/${encodeURIComponent(graphId)}/diff?from_revision=${fromRevision}&to_revision=${toRevision}`,
        ),
      coverage: (graphId, runId) =>
        request(
          'GET',
          `/api/graphs/${encodeURIComponent(graphId)}/coverage${runId ? `?run_id=${encodeURIComponent(runId)}` : ''}`,
        ),

      /** 健康 / 目录 / 包 / 场景 */
      health: () => request('GET', '/api/health'),
      listParts: () => request('GET', '/api/parts'),
      listTools: () => request('GET', '/api/tools'),
      getTool: (id) => request('GET', `/api/tools/${encodeURIComponent(id)}`),
      testTool: (id, args) =>
        request('POST', `/api/tools/${encodeURIComponent(id)}/test`, { args: args || {} }),
      listMcpServers: () => request('GET', '/api/mcp/servers'),
      importMcpServer: (filename, content) =>
        request('POST', '/api/mcp/servers/import', { filename, content }),
      listMcpTools: (server) =>
        request('GET', `/api/mcp/servers/${encodeURIComponent(server)}/tools`),
      testMcpTool: (server, tool, args, timeoutS = 20) =>
        request('POST', `/api/mcp/servers/${encodeURIComponent(server)}/test`, {
          tool,
          arguments: args || {},
          timeout_s: timeoutS,
        }),
      listHooks: (graphId) => request('GET', `/api/graphs/${encodeURIComponent(graphId)}/hooks`),
      hookPolicy: () => request('GET', '/api/hooks/policy'),
      testHook: (graphId, body) => request('POST', `/api/graphs/${encodeURIComponent(graphId)}/hooks/test`, body),
      createHook: (graphId, body) => request('POST', `/api/graphs/${encodeURIComponent(graphId)}/hooks`, body),
      deleteHook: (graphId, hookId) => request('DELETE', `/api/graphs/${encodeURIComponent(graphId)}/hooks/${encodeURIComponent(hookId)}`),
      listSchedules: (graphId) => request('GET', `/api/graphs/${encodeURIComponent(graphId)}/schedules`),
      createSchedule: (graphId, body) => request('POST', `/api/graphs/${encodeURIComponent(graphId)}/schedules`, body),
      deleteSchedule: (graphId, scheduleId) => request('DELETE', `/api/graphs/${encodeURIComponent(graphId)}/schedules/${encodeURIComponent(scheduleId)}`),
      listMemory: (namespace = '', query = '', limit = 30) => {
        const params = new URLSearchParams();
        if (namespace) params.set('namespace', namespace);
        if (query) params.set('query', query);
        params.set('limit', String(limit));
        return request('GET', `/api/memory?${params.toString()}`);
      },
      saveMemory: (key, value, ttlDays = 0) =>
        request('POST', '/api/memory', { key, value, ttl_days: ttlDays }),
      deleteMemory: (key) =>
        request('DELETE', `/api/memory?key=${encodeURIComponent(key)}`),
      listSkills: () => request('GET', '/api/skills'),
      importSkill: (filename, content) =>
        request('POST', '/api/skills/import', { filename, content }),
      listWorkspace: (path = '', deep = false) =>
        request('GET', `/api/workspace/files?path=${encodeURIComponent(path)}&deep=${deep ? '1' : '0'}`),
      readWorkspaceFile: (path) => request('GET', `/api/workspace/file?path=${encodeURIComponent(path)}`),
      saveWorkspaceFile: (path, content) => request('PUT', '/api/workspace/file', { path, content }),
      importWorkspaceFile: (filename, content) =>
        request('POST', '/api/workspace/import', { filename, content }),
      listChannelPatterns: () => request('GET', '/api/channel-patterns'),
      listRules: () => request('GET', '/api/rules'),
      getRule: (id) => request('GET', `/api/rules/${encodeURIComponent(id)}`),
      testRule: (body) => request('POST', '/api/rules/test', body),
      listDomainPacks: () => request('GET', '/api/domain-packs'),
      getDomainPack: (slug) => request('GET', `/api/domain-packs/${encodeURIComponent(slug)}`),
      listDomainBlueprints: () => request('GET', '/api/domain-blueprints'),
      getDomainBlueprint: (id) =>
        request('GET', `/api/domain-blueprints/${encodeURIComponent(id)}`),
      systemStatus: () => request('GET', '/api/system/status'),
      runRetention: () => request('POST', '/api/retention/run'),
      getRealSettings: () => request('GET', '/api/settings/real'),
      saveRealSettings: (body) => request('PUT', '/api/settings/real', body),
      testRealSettings: (body) => request('POST', '/api/settings/real/test', body),
      listTemplates: () => request('GET', '/api/templates'),
      createGraph: (template) => request('POST', '/api/graphs', { template }),
      listPacks: () => request('GET', '/api/packs'),
      getPack: (slug) => request('GET', `/api/packs/${encodeURIComponent(slug)}`),
      putPack: (slug, pack) =>
        request('PUT', `/api/packs/${encodeURIComponent(slug)}`, pack),
      listScenarios: () => request('GET', '/api/scenarios'),
      getScenario: (id) => request('GET', `/api/scenarios/${encodeURIComponent(id)}`),
      putScenario: (id, body) =>
        request('PUT', `/api/scenarios/${encodeURIComponent(id)}`, body),
      deleteScenario: (id) =>
        request('DELETE', `/api/scenarios/${encodeURIComponent(id)}`),

      /** 运行 */
      startRun: (graphId, body) =>
        request('POST', `/api/graphs/${encodeURIComponent(graphId)}/run`, body),
      cancelRun: (runId) =>
        request('POST', `/api/runs/${encodeURIComponent(runId)}/cancel`),
      resumeRun: (runId, body) =>
        request('POST', `/api/runs/${encodeURIComponent(runId)}/resume`, body),
      getRun: (runId) => request('GET', `/api/runs/${encodeURIComponent(runId)}`),
      listRuns: (query = {}) => {
        const params = new URLSearchParams();
        Object.entries(query).forEach(([key, value]) => {
          if (value !== undefined && value !== null && value !== '') params.set(key, String(value));
        });
        const suffix = params.toString() ? `?${params.toString()}` : '';
        return request('GET', `/api/runs${suffix}`);
      },
      getTrace: (runId) => request('GET', `/api/runs/${encodeURIComponent(runId)}/trace`),
      async getTraceEvents(runId) {
        const response = await fetch(`${root}/api/runs/${encodeURIComponent(runId)}/trace`, {
          headers: { Accept: 'application/x-ndjson' },
          cache: 'no-store',
        });
        const text = await response.text();
        if (!response.ok) {
          let body = text;
          try {
            body = JSON.parse(text);
          } catch {
            /* 保持文本 */
          }
          throw new StudioError(response.status, body, '读取 trace 失败');
        }
        return text
          .split('\n')
          .map((line) => line.trim())
          .filter(Boolean)
          .map((line) => {
            try {
              return JSON.parse(line);
            } catch {
              return null;
            }
          })
          .filter(Boolean);
      },
      deleteRun: (runId) => request('DELETE', `/api/runs/${encodeURIComponent(runId)}`),
      pinRun: (runId, pinned) =>
        request('POST', `/api/runs/${encodeURIComponent(runId)}/pin`, { pinned }),
      restoreRun: (runId) =>
        request('POST', `/api/runs/${encodeURIComponent(runId)}/restore`),

      /** SSE：返回原始 Response，由调用方按帧解析 */
      openEvents(runId, afterSeq = 0, signal) {
        return fetch(
          `${root}/api/runs/${encodeURIComponent(runId)}/events?after_seq=${afterSeq}`,
          { headers: { Accept: 'text/event-stream' }, cache: 'no-store', signal },
        );
      },
    };
  }

  window.StudioSDK = { create, StudioError };
})();
