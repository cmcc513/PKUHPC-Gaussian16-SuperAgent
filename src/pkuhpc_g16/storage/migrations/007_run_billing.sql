-- Run-level machine-time billing facts: requested resources, scheduler runtime and
-- the estimated fee (kept on the run so the monitor can show it without re-reading
-- the plan, which may have been revised after submission).
ALTER TABLE runs ADD COLUMN elapsed TEXT NOT NULL DEFAULT '';
ALTER TABLE runs ADD COLUMN nproc INTEGER NOT NULL DEFAULT 0;
ALTER TABLE runs ADD COLUMN mem TEXT NOT NULL DEFAULT '';
ALTER TABLE runs ADD COLUMN partition TEXT NOT NULL DEFAULT '';
ALTER TABLE runs ADD COLUMN qos TEXT NOT NULL DEFAULT '';
ALTER TABLE runs ADD COLUMN cost REAL NOT NULL DEFAULT 0;
