-- Wavefunction analysis records (Multiwfn is run locally, not on the cluster)
CREATE TABLE multiwfn_calls (
  id TEXT PRIMARY KEY,
  project_id TEXT NOT NULL,
  run_id TEXT NOT NULL DEFAULT '',
  recipe_id TEXT NOT NULL,
  recipe_version INTEGER NOT NULL DEFAULT 1,
  multiwfn_version TEXT NOT NULL DEFAULT '',
  workdir TEXT NOT NULL DEFAULT '',
  params_json TEXT NOT NULL DEFAULT '{}',
  input_relpath TEXT NOT NULL DEFAULT '',
  input_sha256 TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'running',
  stdout_relpath TEXT NOT NULL DEFAULT '',
  result_json TEXT NOT NULL DEFAULT '{}',
  error TEXT NOT NULL DEFAULT '',
  started_at TEXT NOT NULL,
  finished_at TEXT NOT NULL DEFAULT ''
);
CREATE INDEX idx_multiwfn_calls_run ON multiwfn_calls(run_id);
CREATE INDEX idx_multiwfn_calls_project ON multiwfn_calls(project_id, started_at);
