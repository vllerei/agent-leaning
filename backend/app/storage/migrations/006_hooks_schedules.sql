CREATE TABLE IF NOT EXISTS hooks (
    id TEXT PRIMARY KEY,
    graph_id TEXT NOT NULL,
    event TEXT NOT NULL,
    url TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_hooks_graph_event ON hooks(graph_id, event, enabled);

CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY,
    graph_id TEXT NOT NULL,
    run_at TEXT NOT NULL,
    mode TEXT NOT NULL DEFAULT 'mock',
    input_json TEXT NOT NULL DEFAULT '{}',
    status TEXT NOT NULL DEFAULT 'pending',
    run_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(status, run_at);
