-- 003：中断载荷存放列（Q1 D37，可空 JSON，无需 DEFAULT）
ALTER TABLE runs ADD COLUMN pending_interrupt TEXT
