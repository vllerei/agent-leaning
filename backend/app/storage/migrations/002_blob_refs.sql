-- 002：blob 引用关系表（Q1 D21，GC 按引用差集）
CREATE TABLE blob_refs (
  hash TEXT NOT NULL,
  owner_kind TEXT NOT NULL,
  owner_id TEXT NOT NULL,
  PRIMARY KEY (hash, owner_kind, owner_id)
);

CREATE INDEX idx_blob_refs_hash ON blob_refs(hash)
