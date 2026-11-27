-- Handoffs the user already approved or dismissed, so their chat card stops reappearing.

CREATE TABLE IF NOT EXISTS handoff_resolutions (
    id TEXT PRIMARY KEY,
    resolution TEXT NOT NULL DEFAULT 'resolved',
    resolved_at TEXT NOT NULL
);
