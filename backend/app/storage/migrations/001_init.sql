-- 001：初始四表（graphs 此时不含 updated_at / packs，runs 不含生命周期列）
CREATE TABLE graphs (
  graph_id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  label TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  blob_hash TEXT NOT NULL,
  created_at TEXT NOT NULL,
  PRIMARY KEY (graph_id, revision)
);

CREATE TABLE runs (
  run_id TEXT PRIMARY KEY,
  graph_id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  config_hash TEXT NOT NULL,
  state_schema_hash TEXT NOT NULL,
  parts_versions TEXT NOT NULL,
  mode TEXT NOT NULL,
  scenario_hash TEXT NOT NULL,
  trace_hash TEXT,
  status TEXT NOT NULL,
  pinned INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX idx_runs_graph ON runs(graph_id, created_at DESC);
CREATE INDEX idx_runs_pinned ON runs(pinned, created_at);

CREATE TABLE blobs (
  hash TEXT PRIMARY KEY,
  path TEXT NOT NULL,
  size INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE packs (
  slug TEXT PRIMARY KEY,
  config_hash TEXT NOT NULL,
  blob_hash TEXT NOT NULL,
  updated_at TEXT NOT NULL
)
