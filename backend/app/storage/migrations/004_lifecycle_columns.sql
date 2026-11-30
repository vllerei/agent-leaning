-- 004：生命周期列（Q1 D8 / D10 / D20）
-- graphs.updated_at 走「加可空列 → 回填 created_at → 重建表施加 NOT NULL」三步；
-- graphs.packs 带 DEFAULT 可直接加；runs 的两个标志列带 DEFAULT 0 可直接加。
ALTER TABLE graphs ADD COLUMN updated_at TEXT;
ALTER TABLE graphs ADD COLUMN packs TEXT NOT NULL DEFAULT '[]';
UPDATE graphs SET updated_at = created_at WHERE updated_at IS NULL;

CREATE TABLE graphs_new (
  graph_id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  label TEXT NOT NULL,
  config_hash TEXT NOT NULL,
  blob_hash TEXT NOT NULL,
  packs TEXT NOT NULL DEFAULT '[]',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  PRIMARY KEY (graph_id, revision)
);

INSERT INTO graphs_new (
  graph_id, revision, label, config_hash, blob_hash, packs, created_at, updated_at
)
SELECT graph_id, revision, label, config_hash, blob_hash, packs, created_at, updated_at
FROM graphs;

DROP TABLE graphs;
ALTER TABLE graphs_new RENAME TO graphs;
CREATE INDEX idx_graphs_updated ON graphs(graph_id, updated_at DESC);

ALTER TABLE runs ADD COLUMN checkpoint_deleted INTEGER NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN trace_deleted INTEGER NOT NULL DEFAULT 0
