-- 005：graph 定义改为文件单一真相源（Q5 O1 / D60）
-- graph 内容不再是 blob；blobs/blob_refs 只服务 pack 与导出大对象（S11 起）。
-- content_hash = sha256(graph 文件字节），与原 blob_hash 同族但语义改为「文件内容摘要」。
ALTER TABLE graphs RENAME COLUMN blob_hash TO content_hash;
DELETE FROM blob_refs WHERE owner_kind = 'graph'
