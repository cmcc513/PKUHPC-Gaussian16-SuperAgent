-- Task identity: user-visible short name and task type detected from input.gjf.

ALTER TABLE runs ADD COLUMN name TEXT NOT NULL DEFAULT '';
ALTER TABLE runs ADD COLUMN task_type TEXT NOT NULL DEFAULT '';
