-- Agent permission mode per conversation: manual (approve every submit) or auto.

ALTER TABLE conversations ADD COLUMN autonomy TEXT NOT NULL DEFAULT 'manual';
