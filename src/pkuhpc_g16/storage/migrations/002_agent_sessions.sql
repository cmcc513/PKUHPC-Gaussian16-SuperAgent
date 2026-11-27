-- Agent session, thinking and context-management columns.

ALTER TABLE conversations ADD COLUMN thinking_effort TEXT NOT NULL DEFAULT 'auto';
ALTER TABLE conversations ADD COLUMN context_limit INTEGER NOT NULL DEFAULT 0;
ALTER TABLE conversations ADD COLUMN summary TEXT NOT NULL DEFAULT '';
ALTER TABLE conversations ADD COLUMN summary_upto_seq INTEGER NOT NULL DEFAULT 0;

ALTER TABLE messages ADD COLUMN reasoning_content TEXT NOT NULL DEFAULT '';
