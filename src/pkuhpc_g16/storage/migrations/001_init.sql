-- Project database schema.  Every project directory owns one of these files.
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS structures (
    id            TEXT PRIMARY KEY,
    name          TEXT NOT NULL,
    source_format TEXT NOT NULL,
    source_text   TEXT NOT NULL,
    atoms_json    TEXT NOT NULL,
    charge        INTEGER NOT NULL DEFAULT 0,
    multiplicity  INTEGER NOT NULL DEFAULT 1,
    sha256        TEXT NOT NULL,
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id               TEXT PRIMARY KEY,
    name             TEXT NOT NULL,
    revision         INTEGER NOT NULL,
    structure_id     TEXT NOT NULL REFERENCES structures(id),
    options_json     TEXT NOT NULL,
    resources_json   TEXT NOT NULL,
    cluster_id       TEXT NOT NULL,
    username         TEXT NOT NULL DEFAULT '',
    remote_base      TEXT NOT NULL DEFAULT '~/pkuhpc',
    literature_json  TEXT NOT NULL DEFAULT '[]',
    notes            TEXT NOT NULL DEFAULT '',
    parent_revision  INTEGER NOT NULL DEFAULT 0,
    snapshot_hash    TEXT NOT NULL DEFAULT '',
    created_at       TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id         TEXT PRIMARY KEY,
    plan_id    TEXT NOT NULL REFERENCES plans(id),
    name       TEXT NOT NULL,
    kind       TEXT NOT NULL DEFAULT 'calculation',
    depends_on TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS intents (
    id            TEXT PRIMARY KEY,
    task_id       TEXT NOT NULL REFERENCES tasks(id),
    plan_id       TEXT NOT NULL REFERENCES plans(id),
    snapshot_hash TEXT NOT NULL,
    state         TEXT NOT NULL DEFAULT 'ready',
    run_id        TEXT NOT NULL DEFAULT '',
    created_at    TEXT NOT NULL,
    UNIQUE(task_id, snapshot_hash)
);

CREATE TABLE IF NOT EXISTS runs (
    id             TEXT PRIMARY KEY,
    task_id        TEXT NOT NULL REFERENCES tasks(id),
    plan_id        TEXT NOT NULL REFERENCES plans(id),
    attempt        INTEGER NOT NULL,
    snapshot_hash  TEXT NOT NULL,
    cluster_id     TEXT NOT NULL,
    username       TEXT NOT NULL,
    job_name       TEXT NOT NULL,
    remote_dir     TEXT NOT NULL,
    local_dir      TEXT NOT NULL,
    state          TEXT NOT NULL,
    job_id         TEXT NOT NULL DEFAULT '',
    scheduler_raw  TEXT NOT NULL DEFAULT '',
    gaussian_stage TEXT NOT NULL DEFAULT 'unknown',
    science_state  TEXT NOT NULL DEFAULT 'pending',
    exit_code      TEXT NOT NULL DEFAULT '',
    queue_reason   TEXT NOT NULL DEFAULT '',
    last_error     TEXT NOT NULL DEFAULT '',
    created_at     TEXT NOT NULL,
    updated_at     TEXT NOT NULL,
    last_seen_at   TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS files (
    id            TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(id),
    role          TEXT NOT NULL,
    local_relpath TEXT NOT NULL DEFAULT '',
    remote_relpath TEXT NOT NULL DEFAULT '',
    size          INTEGER NOT NULL DEFAULT 0,
    sha256        TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS transfers (
    id            TEXT PRIMARY KEY,
    run_id        TEXT NOT NULL REFERENCES runs(id),
    direction     TEXT NOT NULL,
    local_relpath TEXT NOT NULL,
    remote_relpath TEXT NOT NULL,
    offset        INTEGER NOT NULL DEFAULT 0,
    total         INTEGER NOT NULL DEFAULT 0,
    status        TEXT NOT NULL DEFAULT 'pending',
    error         TEXT NOT NULL DEFAULT '',
    updated_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS observations (
    id             TEXT PRIMARY KEY,
    run_id         TEXT NOT NULL REFERENCES runs(id),
    quantity       TEXT NOT NULL,
    value          REAL,
    unit           TEXT NOT NULL,
    raw_value      TEXT NOT NULL DEFAULT '',
    raw_unit       TEXT NOT NULL DEFAULT '',
    section        TEXT NOT NULL DEFAULT '',
    line           INTEGER NOT NULL DEFAULT 0,
    parser_version TEXT NOT NULL DEFAULT '1',
    created_at     TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    actor       TEXT NOT NULL,
    action      TEXT NOT NULL,
    object_type TEXT NOT NULL,
    object_id   TEXT NOT NULL,
    result      TEXT NOT NULL,
    detail_json TEXT NOT NULL DEFAULT '{}',
    at          TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS conversations (
    id               TEXT PRIMARY KEY,
    title            TEXT NOT NULL,
    draft            TEXT NOT NULL DEFAULT '',
    model_config_id  TEXT NOT NULL DEFAULT '',
    search_enabled   INTEGER NOT NULL DEFAULT 0,
    created_at       TEXT NOT NULL,
    last_activity_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id              TEXT PRIMARY KEY,
    conversation_id TEXT NOT NULL REFERENCES conversations(id),
    seq             INTEGER NOT NULL,
    role            TEXT NOT NULL,
    content         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'done',
    provider        TEXT NOT NULL DEFAULT '',
    model           TEXT NOT NULL DEFAULT '',
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    created_at      TEXT NOT NULL,
    UNIQUE(conversation_id, seq)
);

CREATE TABLE IF NOT EXISTS approvals (
    id            TEXT PRIMARY KEY,
    plan_id       TEXT NOT NULL REFERENCES plans(id),
    snapshot_hash TEXT NOT NULL,
    approved_by   TEXT NOT NULL,
    budget_json   TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS checks (
    id         TEXT PRIMARY KEY,
    run_id     TEXT NOT NULL REFERENCES runs(id),
    name       TEXT NOT NULL,
    state      TEXT NOT NULL,
    detail     TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_runs_task ON runs(task_id);
CREATE INDEX IF NOT EXISTS idx_runs_state ON runs(state);
CREATE INDEX IF NOT EXISTS idx_files_run ON files(run_id);
CREATE INDEX IF NOT EXISTS idx_observations_run ON observations(run_id);
CREATE INDEX IF NOT EXISTS idx_messages_conversation ON messages(conversation_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_at ON events(at);
