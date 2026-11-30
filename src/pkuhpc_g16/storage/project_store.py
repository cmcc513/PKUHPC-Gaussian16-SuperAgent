"""Per-project SQLite store and file layout."""

from __future__ import annotations

import dataclasses
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from ..domain.models import (
    ApprovalRecord,
    Atom,
    ChatAttachment,
    ChatMessage,
    Conversation,
    FileRecord,
    GaussianOptions,
    Observation,
    PlanRevision,
    Project,
    MultiwfnCall,
    ResourceRequest,
    RunRecord,
    RunState,
    GaussianStage,
    ScienceState,
    Structure,
    SubmissionIntent,
    TaskRecord,
    TransferRecord,
    json_dumps,
    json_loads,
    new_id,
    utcnow,
)
from .database import Database

PROJECT_DB = "project.sqlite3"


class ProjectStore:
    def __init__(self, database: Database, project: Project):
        self.db = database
        self.project = project
        self.root = Path(project.root_dir)

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    @classmethod
    def create(cls, root_dir: str | Path, name: str, description: str = "") -> "ProjectStore":
        root = Path(root_dir)
        root.mkdir(parents=True, exist_ok=True)
        for sub in ("structures", "runs", "reports", "exports", "tmp"):
            (root / sub).mkdir(exist_ok=True)
        project = Project(
            id=new_id("prj"),
            name=name,
            root_dir=str(root),
            description=description,
        )
        database = Database(root / PROJECT_DB)
        store = cls(database, project)
        with database.transaction() as conn:
            conn.executemany(
                "INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)",
                [
                    ("id", project.id),
                    ("name", project.name),
                    ("description", project.description),
                    ("created_at", project.created_at),
                    ("updated_at", project.updated_at),
                ],
            )
        return store

    @classmethod
    def open(cls, root_dir: str | Path) -> "ProjectStore":
        root = Path(root_dir)
        path = root / PROJECT_DB
        if not path.exists():
            raise FileNotFoundError(f"项目目录中没有 {PROJECT_DB}：{root}")
        database = Database(path)
        rows = {row["key"]: row["value"] for row in database.query("SELECT key, value FROM meta")}
        project = Project(
            id=rows.get("id", new_id("prj")),
            name=rows.get("name", root.name),
            root_dir=str(root),
            description=rows.get("description", ""),
            remote_workspace=rows.get("remote_workspace", ""),
            created_at=rows.get("created_at", utcnow()),
            updated_at=rows.get("updated_at", utcnow()),
        )
        store = cls(database, project)
        store._backfill_run_names()
        return store

    def _backfill_run_names(self) -> None:
        """Give pre-migration runs a short display name derived from their plan."""
        rows = self.db.query(
            "SELECT r.id AS id, r.job_name AS job_name, p.name AS plan_name"
            " FROM runs r LEFT JOIN plans p ON p.id = r.plan_id"
            " WHERE COALESCE(TRIM(r.name), '') = ''"
        )
        if not rows:
            return
        with self.db.transaction() as conn:
            for row in rows:
                base = (row["plan_name"] or "").split(" · ")[0].strip()
                conn.execute(
                    "UPDATE runs SET name=? WHERE id=?",
                    (base or row["job_name"], row["id"]),
                )

    def close(self) -> None:
        self.db.close()

    @property
    def closed(self) -> bool:
        """True after ``close()``; stale UI callbacks use this to bail out quietly."""
        return self.db.closed

    def _set_meta(self, key: str, value: str) -> None:
        self.project.updated_at = utcnow()
        with self.db.transaction() as conn:
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES(?, ?)", (key, value))
            conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('updated_at', ?)", (self.project.updated_at,))

    def abspath(self, relative: str) -> Path:
        return (self.root / relative).resolve()

    def relpath(self, path: str | Path) -> str:
        return Path(path).resolve().relative_to(self.root.resolve()).as_posix()

    # ------------------------------------------------------------------
    # structures
    # ------------------------------------------------------------------
    def add_structure(
        self,
        name: str,
        source_format: str,
        source_text: str,
        atoms: list[Atom],
        charge: int = 0,
        multiplicity: int = 1,
        sha256: str = "",
    ) -> Structure:
        structure = Structure(
            id=new_id("str"),
            project_id=self.project.id,
            name=name,
            source_format=source_format,
            source_text=source_text,
            atoms=list(atoms),
            charge=charge,
            multiplicity=multiplicity,
            sha256=sha256,
        )
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO structures(id, name, source_format, source_text, atoms_json, charge, multiplicity, sha256, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?)",
                (
                    structure.id,
                    structure.name,
                    structure.source_format,
                    structure.source_text,
                    json_dumps([dataclasses.asdict(a) for a in structure.atoms]),
                    structure.charge,
                    structure.multiplicity,
                    structure.sha256,
                    structure.created_at,
                ),
            )
        return structure

    def get_structure(self, structure_id: str) -> Structure:
        row = self.db.query_one("SELECT * FROM structures WHERE id = ?", (structure_id,))
        if row is None:
            raise KeyError(f"结构不存在：{structure_id}")
        return _structure_from_row(row, self.project.id)

    def list_structures(self) -> list[Structure]:
        rows = self.db.query("SELECT * FROM structures ORDER BY rowid")
        return [_structure_from_row(row, self.project.id) for row in rows]

    def find_structure_by_name(self, name: str) -> Structure | None:
        row = self.db.query_one("SELECT * FROM structures WHERE name = ? ORDER BY created_at DESC LIMIT 1", (name,))
        return _structure_from_row(row, self.project.id) if row else None

    # ------------------------------------------------------------------
    # plans and tasks
    # ------------------------------------------------------------------
    def add_plan(self, plan: PlanRevision) -> PlanRevision:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO plans(id, name, revision, structure_id, options_json, resources_json, cluster_id,"
                " username, remote_base, literature_json, notes, parent_revision, snapshot_hash, created_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    plan.id,
                    plan.name,
                    plan.revision,
                    plan.structure_id,
                    json_dumps(plan.options.to_dict()),
                    json_dumps(plan.resources.to_dict()),
                    plan.cluster_id,
                    plan.username,
                    plan.remote_base,
                    json_dumps(plan.literature),
                    plan.notes,
                    plan.parent_revision,
                    plan.snapshot_hash,
                    plan.created_at,
                ),
            )
        return plan

    def update_plan(self, plan: PlanRevision) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE plans SET name=?, options_json=?, resources_json=?, cluster_id=?, username=?, remote_base=?,"
                " literature_json=?, notes=?, snapshot_hash=? WHERE id=?",
                (
                    plan.name,
                    json_dumps(plan.options.to_dict()),
                    json_dumps(plan.resources.to_dict()),
                    plan.cluster_id,
                    plan.username,
                    plan.remote_base,
                    json_dumps(plan.literature),
                    plan.notes,
                    plan.snapshot_hash,
                    plan.id,
                ),
            )

    def next_revision(self, name: str) -> int:
        row = self.db.query_one("SELECT MAX(revision) AS rev FROM plans WHERE name = ?", (name,))
        return int(row["rev"] or 0) + 1 if row else 1

    def get_plan(self, plan_id: str) -> PlanRevision:
        row = self.db.query_one("SELECT * FROM plans WHERE id = ?", (plan_id,))
        if row is None:
            raise KeyError(f"方案不存在：{plan_id}")
        return _plan_from_row(row, self.project.id)

    def latest_plan(self) -> PlanRevision | None:
        row = self.db.query_one("SELECT * FROM plans ORDER BY rowid DESC LIMIT 1")
        return _plan_from_row(row, self.project.id) if row else None

    def list_plans(self) -> list[PlanRevision]:
        rows = self.db.query("SELECT * FROM plans ORDER BY rowid DESC")
        return [_plan_from_row(row, self.project.id) for row in rows]

    def add_task(self, plan_id: str, name: str, kind: str = "calculation", depends_on: str | None = None) -> TaskRecord:
        task = TaskRecord(id=new_id("task"), project_id=self.project.id, plan_id=plan_id, name=name, kind=kind, depends_on=depends_on)
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO tasks(id, plan_id, name, kind, depends_on, created_at) VALUES(?,?,?,?,?,?)",
                (task.id, task.plan_id, task.name, task.kind, task.depends_on, task.created_at),
            )
        return task

    def get_task(self, task_id: str) -> TaskRecord:
        row = self.db.query_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            raise KeyError(f"任务不存在：{task_id}")
        return TaskRecord(
            id=row["id"],
            project_id=self.project.id,
            plan_id=row["plan_id"],
            name=row["name"],
            kind=row["kind"],
            depends_on=row["depends_on"],
            created_at=row["created_at"],
        )

    def list_tasks(self) -> list[TaskRecord]:
        return [
            TaskRecord(
                id=row["id"],
                project_id=self.project.id,
                plan_id=row["plan_id"],
                name=row["name"],
                kind=row["kind"],
                depends_on=row["depends_on"],
                created_at=row["created_at"],
            )
            for row in self.db.query("SELECT * FROM tasks ORDER BY created_at")
        ]

    # ------------------------------------------------------------------
    # intents / runs
    # ------------------------------------------------------------------
    def create_intent(self, task_id: str, plan_id: str, snapshot_hash: str) -> SubmissionIntent:
        existing = self.find_intent(task_id, snapshot_hash)
        if existing:
            return existing
        intent = SubmissionIntent(
            id=new_id("int"),
            project_id=self.project.id,
            task_id=task_id,
            plan_id=plan_id,
            snapshot_hash=snapshot_hash,
        )
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO intents(id, task_id, plan_id, snapshot_hash, state, run_id, created_at) VALUES(?,?,?,?,?,?,?)",
                (intent.id, intent.task_id, intent.plan_id, intent.snapshot_hash, intent.state, intent.run_id, intent.created_at),
            )
        return intent

    def find_intent(self, task_id: str, snapshot_hash: str) -> SubmissionIntent | None:
        row = self.db.query_one(
            "SELECT * FROM intents WHERE task_id = ? AND snapshot_hash = ?", (task_id, snapshot_hash)
        )
        if row is None:
            return None
        return SubmissionIntent(
            id=row["id"],
            project_id=self.project.id,
            task_id=row["task_id"],
            plan_id=row["plan_id"],
            snapshot_hash=row["snapshot_hash"],
            state=row["state"],
            run_id=row["run_id"],
            created_at=row["created_at"],
        )

    def update_intent(self, intent: SubmissionIntent) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE intents SET state=?, run_id=? WHERE id=?",
                (intent.state, intent.run_id, intent.id),
            )

    def next_attempt(self, task_id: str) -> int:
        row = self.db.query_one("SELECT MAX(attempt) AS a FROM runs WHERE task_id = ?", (task_id,))
        return int(row["a"] or 0) + 1 if row else 1

    def add_run(self, run: RunRecord) -> RunRecord:
        run.project_id = self.project.id
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO runs(id, task_id, plan_id, attempt, snapshot_hash, cluster_id, username, job_name,"
                " remote_dir, local_dir, state, job_id, scheduler_raw, gaussian_stage, science_state, exit_code,"
                " queue_reason, last_error, created_at, updated_at, last_seen_at, name, task_type,"
                " elapsed, nproc, mem, partition, qos, cost)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run.id,
                    run.task_id,
                    run.plan_id,
                    run.attempt,
                    run.snapshot_hash,
                    run.cluster_id,
                    run.username,
                    run.job_name,
                    run.remote_dir,
                    run.local_dir,
                    run.state.value,
                    run.job_id,
                    run.scheduler_raw,
                    run.gaussian_stage.value,
                    run.science_state.value,
                    run.exit_code,
                    run.queue_reason,
                    run.last_error,
                    run.created_at,
                    run.updated_at,
                    run.last_seen_at,
                    run.name,
                    run.task_type,
                    run.elapsed,
                    run.nproc,
                    run.mem,
                    run.partition,
                    run.qos,
                    run.cost,
                ),
            )
        (self.root / run.local_dir).mkdir(parents=True, exist_ok=True)
        return run

    def update_run(self, run: RunRecord) -> None:
        run.updated_at = utcnow()
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE runs SET state=?, job_id=?, scheduler_raw=?, gaussian_stage=?, science_state=?, exit_code=?,"
                " queue_reason=?, last_error=?, updated_at=?, last_seen_at=?, remote_dir=?, job_name=?,"
                " name=?, task_type=?, elapsed=?, nproc=?, mem=?, partition=?, qos=?, cost=? WHERE id=?",
                (
                    run.state.value,
                    run.job_id,
                    run.scheduler_raw,
                    run.gaussian_stage.value,
                    run.science_state.value,
                    run.exit_code,
                    run.queue_reason,
                    run.last_error,
                    run.updated_at,
                    run.last_seen_at,
                    run.remote_dir,
                    run.job_name,
                    run.name,
                    run.task_type,
                    run.elapsed,
                    run.nproc,
                    run.mem,
                    run.partition,
                    run.qos,
                    run.cost,
                    run.id,
                ),
            )

    def set_run_name(self, run_id: str, name: str) -> RunRecord:
        cleaned = " ".join((name or "").split())[:80]
        if not cleaned:
            raise ValueError("任务名称不能为空")
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE runs SET name=?, updated_at=? WHERE id=?",
                (cleaned, utcnow(), run_id),
            )
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> RunRecord:
        row = self.db.query_one("SELECT * FROM runs WHERE id = ?", (run_id,))
        if row is None:
            raise KeyError(f"运行不存在：{run_id}")
        return _run_from_row(row, self.project.id)

    def list_runs(self, active_only: bool = False) -> list[RunRecord]:
        rows = self.db.query("SELECT * FROM runs ORDER BY rowid DESC")
        runs = [_run_from_row(row, self.project.id) for row in rows]
        return [r for r in runs if r.state.active] if active_only else runs

    def latest_run_for_task(self, task_id: str) -> RunRecord | None:
        row = self.db.query_one("SELECT * FROM runs WHERE task_id = ? ORDER BY attempt DESC LIMIT 1", (task_id,))
        return _run_from_row(row, self.project.id) if row else None

    # ------------------------------------------------------------------
    # files, transfers, observations
    # ------------------------------------------------------------------
    def upsert_file(self, run_id: str, role: str, local_relpath: str, remote_relpath: str, size: int = 0, sha256: str = "") -> FileRecord:
        existing = self.db.query_one("SELECT * FROM files WHERE run_id = ? AND role = ?", (run_id, role))
        record = FileRecord(
            id=existing["id"] if existing else new_id("file"),
            project_id=self.project.id,
            run_id=run_id,
            role=role,
            local_relpath=local_relpath,
            remote_relpath=remote_relpath,
            size=size,
            sha256=sha256,
        )
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO files(id, run_id, role, local_relpath, remote_relpath, size, sha256, updated_at)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (record.id, run_id, role, local_relpath, remote_relpath, size, sha256, record.updated_at),
            )
        return record

    def list_files(self, run_id: str) -> list[FileRecord]:
        rows = self.db.query("SELECT * FROM files WHERE run_id = ?", (run_id,))
        return [
            FileRecord(
                id=row["id"],
                project_id=self.project.id,
                run_id=row["run_id"],
                role=row["role"],
                local_relpath=row["local_relpath"],
                remote_relpath=row["remote_relpath"],
                size=row["size"],
                sha256=row["sha256"],
                updated_at=row["updated_at"],
            )
            for row in rows
        ]

    def get_file(self, run_id: str, role: str) -> FileRecord | None:
        for record in self.list_files(run_id):
            if record.role == role:
                return record
        return None

    def upsert_transfer(self, transfer: TransferRecord) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO transfers(id, run_id, direction, local_relpath, remote_relpath, offset, total,"
                " status, error, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (
                    transfer.id,
                    transfer.run_id,
                    transfer.direction,
                    transfer.local_relpath,
                    transfer.remote_relpath,
                    transfer.offset,
                    transfer.total,
                    transfer.status,
                    transfer.error,
                    transfer.updated_at,
                ),
            )

    def list_transfers(self, run_id: str | None = None) -> list[TransferRecord]:
        sql = "SELECT * FROM transfers" + (" WHERE run_id = ?" if run_id else "")
        params = (run_id,) if run_id else ()
        return [
            TransferRecord(
                id=row["id"],
                project_id=self.project.id,
                run_id=row["run_id"],
                direction=row["direction"],
                local_relpath=row["local_relpath"],
                remote_relpath=row["remote_relpath"],
                offset=row["offset"],
                total=row["total"],
                status=row["status"],
                error=row["error"],
                updated_at=row["updated_at"],
            )
            for row in self.db.query(sql, params)
        ]

    def replace_observations(self, run_id: str, observations: Iterable[Observation]) -> None:
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM observations WHERE run_id = ?", (run_id,))
            for obs in observations:
                conn.execute(
                    "INSERT INTO observations(id, run_id, quantity, value, unit, raw_value, raw_unit, section, line,"
                    " parser_version, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        obs.id,
                        run_id,
                        obs.quantity,
                        obs.value,
                        obs.unit,
                        obs.raw_value,
                        obs.raw_unit,
                        obs.section,
                        obs.line,
                        obs.parser_version,
                        obs.created_at,
                    ),
                )

    def add_observations(self, run_id: str, observations: Iterable[Observation]) -> None:
        """Insert observations without touching rows written by other parsers."""
        with self.db.transaction() as conn:
            for obs in observations:
                conn.execute(
                    "INSERT INTO observations(id, run_id, quantity, value, unit, raw_value, raw_unit, section, line,"
                    " parser_version, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        obs.id,
                        run_id,
                        obs.quantity,
                        obs.value,
                        obs.unit,
                        obs.raw_value,
                        obs.raw_unit,
                        obs.section,
                        obs.line,
                        obs.parser_version,
                        obs.created_at,
                    ),
                )

    def delete_observations_like(self, run_id: str, prefix: str) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "DELETE FROM observations WHERE run_id = ? AND quantity LIKE ?", (run_id, f"{prefix}%")
            )

    def list_observations(self, run_id: str) -> list[Observation]:
        return [
            Observation(
                id=row["id"],
                project_id=self.project.id,
                run_id=row["run_id"],
                quantity=row["quantity"],
                value=row["value"],
                unit=row["unit"],
                raw_value=row["raw_value"],
                raw_unit=row["raw_unit"],
                section=row["section"],
                line=row["line"],
                parser_version=row["parser_version"],
                created_at=row["created_at"],
            )
            for row in self.db.query("SELECT * FROM observations WHERE run_id = ? ORDER BY line", (run_id,))
        ]

    # ------------------------------------------------------------------
    # events, checks, approvals
    # ------------------------------------------------------------------
    def log_event(self, actor: str, action: str, object_type: str, object_id: str, result: str, detail: dict[str, Any] | None = None) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO events(actor, action, object_type, object_id, result, detail_json, at) VALUES(?,?,?,?,?,?,?)",
                (actor, action, object_type, object_id, result, json_dumps(detail or {}), utcnow()),
            )

    def list_events(self, limit: int = 200) -> list[dict[str, Any]]:
        rows = self.db.query("SELECT * FROM events ORDER BY id DESC LIMIT ?", (limit,))
        return [
            {
                "id": row["id"],
                "actor": row["actor"],
                "action": row["action"],
                "object_type": row["object_type"],
                "object_id": row["object_id"],
                "result": row["result"],
                "detail": json_loads(row["detail_json"], {}),
                "at": row["at"],
            }
            for row in rows
        ]

    def add_check(self, run_id: str, name: str, state: ScienceState, detail: str = "") -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO checks(id, run_id, name, state, detail, created_at) VALUES(?,?,?,?,?,?)",
                (f"{run_id}:{name}", run_id, name, state.value, detail, utcnow()),
            )

    def list_checks(self, run_id: str) -> list[dict[str, str]]:
        rows = self.db.query("SELECT * FROM checks WHERE run_id = ?", (run_id,))
        return [dict(row) for row in rows]

    def add_approval(self, plan_id: str, snapshot_hash: str, approved_by: str, budget: dict[str, Any]) -> ApprovalRecord:
        approval = ApprovalRecord(
            id=new_id("apr"),
            project_id=self.project.id,
            plan_id=plan_id,
            snapshot_hash=snapshot_hash,
            approved_by=approved_by,
            budget=budget,
        )
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO approvals(id, plan_id, snapshot_hash, approved_by, budget_json, created_at) VALUES(?,?,?,?,?,?)",
                (approval.id, plan_id, snapshot_hash, approved_by, json_dumps(budget), approval.created_at),
            )
        return approval

    def has_approval(self, plan_id: str, snapshot_hash: str) -> bool:
        row = self.db.query_one(
            "SELECT id FROM approvals WHERE plan_id = ? AND snapshot_hash = ? LIMIT 1", (plan_id, snapshot_hash)
        )
        return row is not None

    # ------------------------------------------------------------------
    # handoffs
    # ------------------------------------------------------------------
    def resolve_handoff(self, handoff_id: str, resolution: str = "resolved") -> None:
        """Mark a chat handoff card as handled so it stops rendering."""
        if not handoff_id:
            return
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO handoff_resolutions(id, resolution, resolved_at) VALUES(?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET resolution=excluded.resolution, "
                "resolved_at=excluded.resolved_at",
                (handoff_id, resolution, utcnow()),
            )

    def handoff_resolution(self, handoff_id: str) -> str:
        if not handoff_id:
            return ""
        row = self.db.query_one(
            "SELECT resolution FROM handoff_resolutions WHERE id = ?", (handoff_id,)
        )
        return str(row["resolution"]) if row is not None else ""

    # ------------------------------------------------------------------
    # conversations
    # ------------------------------------------------------------------
    def create_conversation(self, title: str, model_config_id: str = "") -> Conversation:
        conversation = Conversation(
            id=new_id("conv"),
            project_id=self.project.id,
            title=title,
            model_config_id=model_config_id,
        )
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO conversations(id, title, draft, model_config_id, search_enabled, thinking_effort,"
                " autonomy, context_limit, summary, summary_upto_seq, created_at, last_activity_at)"
                " VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    conversation.id,
                    conversation.title,
                    conversation.draft,
                    conversation.model_config_id,
                    0,
                    conversation.thinking_effort,
                    conversation.autonomy,
                    conversation.context_limit,
                    conversation.summary,
                    conversation.summary_upto_seq,
                    conversation.created_at,
                    conversation.last_activity_at,
                ),
            )
        return conversation

    def list_conversations(self) -> list[Conversation]:
        rows = self.db.query("SELECT * FROM conversations ORDER BY last_activity_at DESC, rowid DESC")
        return [_conversation_from_row(row) for row in rows]

    def get_conversation(self, conversation_id: str) -> Conversation:
        row = self.db.query_one("SELECT * FROM conversations WHERE id = ?", (conversation_id,))
        if row is None:
            raise KeyError(f"对话不存在：{conversation_id}")
        return _conversation_from_row(row)

    def rename_conversation(self, conversation_id: str, title: str) -> None:
        with self.db.transaction() as conn:
            conn.execute("UPDATE conversations SET title = ? WHERE id = ?", (title, conversation_id))

    def update_conversation(self, conversation: Conversation) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE conversations SET title=?, draft=?, model_config_id=?, search_enabled=?, thinking_effort=?,"
                " autonomy=?, context_limit=?, summary=?, summary_upto_seq=?, last_activity_at=? WHERE id=?",
                (
                    conversation.title,
                    conversation.draft,
                    conversation.model_config_id,
                    1 if conversation.search_enabled else 0,
                    conversation.thinking_effort,
                    conversation.autonomy,
                    conversation.context_limit,
                    conversation.summary,
                    conversation.summary_upto_seq,
                    conversation.last_activity_at,
                    conversation.id,
                ),
            )

    def delete_conversation(self, conversation_id: str) -> None:
        self._delete_attachment_files(conversation_id)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM attachments WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))

    def _delete_attachment_files(self, conversation_id: str) -> None:
        for attachment in self.list_attachments(conversation_id):
            try:
                self.abspath(attachment.relpath).unlink(missing_ok=True)
            except OSError:
                pass

    def clear_conversation(self, conversation_id: str) -> None:
        self._delete_attachment_files(conversation_id)
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
            conn.execute("DELETE FROM attachments WHERE conversation_id = ?", (conversation_id,))
            conn.execute(
                "UPDATE conversations SET summary='', summary_upto_seq=0, last_activity_at=? WHERE id=?",
                (utcnow(), conversation_id),
            )

    # ------------------------------------------------------------------
    # chat attachments
    # ------------------------------------------------------------------
    def add_attachment(self, attachment: ChatAttachment) -> ChatAttachment:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO attachments(id, conversation_id, message_id, name, kind, mime, size, "
                "relpath, sha256, pages, char_count, note, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    attachment.id,
                    attachment.conversation_id,
                    attachment.message_id,
                    attachment.name,
                    attachment.kind,
                    attachment.mime,
                    attachment.size,
                    attachment.relpath,
                    attachment.sha256,
                    attachment.pages,
                    attachment.char_count,
                    attachment.note,
                    attachment.created_at,
                ),
            )
        return attachment

    def get_attachment(self, attachment_id: str) -> ChatAttachment:
        row = self.db.query_one("SELECT * FROM attachments WHERE id = ?", (attachment_id,))
        if row is None:
            raise KeyError(f"未知附件：{attachment_id}")
        return _attachment_from_row(row)

    def find_attachment(self, conversation_id: str, reference: str) -> ChatAttachment | None:
        """Resolve an attachment by id, exact name, or unique name fragment."""
        reference = (reference or "").strip()
        if not reference:
            return None
        try:
            attachment = self.get_attachment(reference)
        except KeyError:
            attachment = None
        if attachment is not None and attachment.conversation_id == conversation_id:
            return attachment
        rows = self.db.query(
            "SELECT * FROM attachments WHERE conversation_id = ? ORDER BY created_at", (conversation_id,)
        )
        items = [_attachment_from_row(row) for row in rows]
        for item in reversed(items):
            if item.name == reference:
                return item
        matches = [item for item in items if reference.lower() in item.name.lower()]
        return matches[-1] if len(matches) == 1 else None

    def list_attachments(self, conversation_id: str, message_id: str = "") -> list[ChatAttachment]:
        if message_id:
            rows = self.db.query(
                "SELECT * FROM attachments WHERE conversation_id = ? AND message_id = ? ORDER BY created_at",
                (conversation_id, message_id),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM attachments WHERE conversation_id = ? ORDER BY created_at",
                (conversation_id,),
            )
        return [_attachment_from_row(row) for row in rows]

    def link_attachments(self, message_id: str, attachment_ids: list[str]) -> None:
        if not attachment_ids:
            return
        with self.db.transaction() as conn:
            for attachment_id in attachment_ids:
                conn.execute(
                    "UPDATE attachments SET message_id = ? WHERE id = ?", (message_id, attachment_id)
                )

    def _attachments_by_message(self, conversation_id: str) -> dict[str, list[dict]]:
        rows = self.db.query(
            "SELECT * FROM attachments WHERE conversation_id = ? AND message_id != '' "
            "ORDER BY created_at",
            (conversation_id,),
        )
        grouped: dict[str, list[dict]] = {}
        for row in rows:
            item = _attachment_from_row(row)
            grouped.setdefault(item.message_id, []).append(
                {
                    "id": item.id,
                    "name": item.name,
                    "kind": item.kind,
                    "mime": item.mime,
                    "size": item.size,
                    "pages": item.pages,
                    "char_count": item.char_count,
                    "note": item.note,
                }
            )
        return grouped

    def delete_attachment(self, attachment_id: str) -> bool:
        try:
            attachment = self.get_attachment(attachment_id)
        except KeyError:
            return False
        with self.db.transaction() as conn:
            conn.execute("DELETE FROM attachments WHERE id = ?", (attachment_id,))
        try:
            self.abspath(attachment.relpath).unlink(missing_ok=True)
        except OSError:
            pass
        return True

    def set_conversation_summary(self, conversation_id: str, summary: str, upto_seq: int) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE conversations SET summary=?, summary_upto_seq=? WHERE id=?",
                (summary, upto_seq, conversation_id),
            )

    def duplicate_conversation(self, conversation_id: str) -> Conversation:
        source = self.get_conversation(conversation_id)
        copy = self.create_conversation(f"{source.title}（副本）", source.model_config_id)
        copy.search_enabled = source.search_enabled
        copy.thinking_effort = source.thinking_effort
        copy.autonomy = source.autonomy
        copy.context_limit = source.context_limit
        copy.summary = source.summary
        copy.summary_upto_seq = source.summary_upto_seq
        self.update_conversation(copy)
        for message in self.list_messages(conversation_id):
            self.append_message(
                copy.id,
                message.role,
                message.content,
                status=message.status,
                provider=message.provider,
                model=message.model,
                tool_calls=message.tool_calls,
                reasoning_content=message.reasoning_content,
            )
        return copy

    def next_message_seq(self, conversation_id: str) -> int:
        row = self.db.query_one(
            "SELECT MAX(seq) AS s FROM messages WHERE conversation_id = ?", (conversation_id,)
        )
        return int(row["s"] or 0) + 1 if row else 1

    def append_message(
        self,
        conversation_id: str,
        role: str,
        content: str,
        status: str = "done",
        provider: str = "",
        model: str = "",
        tool_calls: list[dict[str, Any]] | None = None,
        reasoning_content: str = "",
    ) -> ChatMessage:
        message = ChatMessage(
            id=new_id("msg"),
            conversation_id=conversation_id,
            seq=self.next_message_seq(conversation_id),
            role=role,
            content=content,
            status=status,
            provider=provider,
            model=model,
            tool_calls=tool_calls or [],
            reasoning_content=reasoning_content,
        )
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT INTO messages(id, conversation_id, seq, role, content, status, provider, model,"
                " tool_calls_json, reasoning_content, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    message.id,
                    conversation_id,
                    message.seq,
                    message.role,
                    message.content,
                    message.status,
                    message.provider,
                    message.model,
                    json_dumps(message.tool_calls),
                    message.reasoning_content,
                    message.created_at,
                ),
            )
            conn.execute(
                "UPDATE conversations SET last_activity_at = ? WHERE id = ?", (utcnow(), conversation_id)
            )
        return message

    def update_message(self, message: ChatMessage) -> None:
        with self.db.transaction() as conn:
            conn.execute(
                "UPDATE messages SET content=?, status=?, tool_calls_json=?, reasoning_content=? WHERE id=?",
                (message.content, message.status, json_dumps(message.tool_calls), message.reasoning_content, message.id),
            )

    def list_messages(self, conversation_id: str) -> list[ChatMessage]:
        rows = self.db.query(
            "SELECT * FROM messages WHERE conversation_id = ? ORDER BY seq", (conversation_id,)
        )
        grouped = self._attachments_by_message(conversation_id)
        messages: list[ChatMessage] = []
        for row in rows:
            message = _message_from_row(row)
            message.attachments = grouped.get(message.id, [])
            messages.append(message)
        return messages

    # ------------------------------------------------------------------
    # exports
    # ------------------------------------------------------------------
    def export_path(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_. " else "_" for c in name).strip() or "export"
        return self.root / "exports" / safe

    def report_path(self, name: str) -> Path:
        safe = "".join(c if c.isalnum() or c in "-_. " else "_" for c in name).strip() or "report"
        return self.root / "reports" / safe

    # ------------------------------------------------------------------
    # Multiwfn calls
    # ------------------------------------------------------------------
    def upsert_multiwfn_call(self, call: MultiwfnCall) -> MultiwfnCall:
        with self.db.transaction() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO multiwfn_calls(id, project_id, run_id, recipe_id, recipe_version,"
                " multiwfn_version, workdir, params_json, input_relpath, input_sha256, status, stdout_relpath,"
                " result_json, error, started_at, finished_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    call.id,
                    call.project_id,
                    call.run_id,
                    call.recipe_id,
                    call.recipe_version,
                    call.multiwfn_version,
                    call.workdir,
                    call.params_json,
                    call.input_relpath,
                    call.input_sha256,
                    call.status,
                    call.stdout_relpath,
                    call.result_json,
                    call.error,
                    call.started_at,
                    call.finished_at,
                ),
            )
        return call

    def get_multiwfn_call(self, call_id: str) -> MultiwfnCall | None:
        row = self.db.query_one("SELECT * FROM multiwfn_calls WHERE id = ?", (call_id,))
        return _multiwfn_call_from_row(row) if row else None

    def list_multiwfn_calls(self, run_id: str = "", limit: int = 50) -> list[MultiwfnCall]:
        if run_id:
            rows = self.db.query(
                "SELECT * FROM multiwfn_calls WHERE run_id = ? ORDER BY started_at DESC LIMIT ?",
                (run_id, limit),
            )
        else:
            rows = self.db.query(
                "SELECT * FROM multiwfn_calls ORDER BY started_at DESC LIMIT ?", (limit,)
            )
        return [_multiwfn_call_from_row(row) for row in rows]


# ----------------------------------------------------------------------
# row mapping
# ----------------------------------------------------------------------

def _multiwfn_call_from_row(row: sqlite3.Row) -> MultiwfnCall:
    return MultiwfnCall(
        id=row["id"],
        project_id=row["project_id"],
        run_id=row["run_id"],
        recipe_id=row["recipe_id"],
        recipe_version=row["recipe_version"],
        multiwfn_version=row["multiwfn_version"],
        workdir=row["workdir"],
        params_json=row["params_json"],
        input_relpath=row["input_relpath"],
        input_sha256=row["input_sha256"],
        status=row["status"],
        stdout_relpath=row["stdout_relpath"],
        result_json=row["result_json"],
        error=row["error"],
        started_at=row["started_at"],
        finished_at=row["finished_at"],
    )


def _structure_from_row(row: sqlite3.Row, project_id: str) -> Structure:
    atoms = [Atom(**a) for a in json_loads(row["atoms_json"], [])]
    return Structure(
        id=row["id"],
        project_id=project_id,
        name=row["name"],
        source_format=row["source_format"],
        source_text=row["source_text"],
        atoms=atoms,
        charge=row["charge"],
        multiplicity=row["multiplicity"],
        sha256=row["sha256"],
        created_at=row["created_at"],
    )


def _plan_from_row(row: sqlite3.Row, project_id: str) -> PlanRevision:
    return PlanRevision(
        id=row["id"],
        project_id=project_id,
        name=row["name"],
        revision=row["revision"],
        structure_id=row["structure_id"],
        options=GaussianOptions.from_dict(json_loads(row["options_json"], {})),
        resources=ResourceRequest.from_dict(json_loads(row["resources_json"], {})),
        cluster_id=row["cluster_id"],
        username=row["username"],
        remote_base=row["remote_base"],
        literature=json_loads(row["literature_json"], []),
        notes=row["notes"],
        parent_revision=row["parent_revision"],
        snapshot_hash=row["snapshot_hash"],
        created_at=row["created_at"],
    )


def _run_from_row(row: sqlite3.Row, project_id: str = "") -> RunRecord:
    return RunRecord(
        id=row["id"],
        project_id=project_id,
        task_id=row["task_id"],
        plan_id=row["plan_id"],
        attempt=row["attempt"],
        snapshot_hash=row["snapshot_hash"],
        cluster_id=row["cluster_id"],
        username=row["username"],
        job_name=row["job_name"],
        remote_dir=row["remote_dir"],
        local_dir=row["local_dir"],
        state=RunState(row["state"]),
        job_id=row["job_id"],
        scheduler_raw=row["scheduler_raw"],
        gaussian_stage=GaussianStage(row["gaussian_stage"]),
        science_state=ScienceState(row["science_state"]),
        exit_code=row["exit_code"],
        queue_reason=row["queue_reason"],
        last_error=row["last_error"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        last_seen_at=row["last_seen_at"],
        name=row["name"] if "name" in row.keys() else "",
        task_type=row["task_type"] if "task_type" in row.keys() else "",
        elapsed=row["elapsed"] if "elapsed" in row.keys() else "",
        nproc=int(row["nproc"]) if "nproc" in row.keys() else 0,
        mem=row["mem"] if "mem" in row.keys() else "",
        partition=row["partition"] if "partition" in row.keys() else "",
        qos=row["qos"] if "qos" in row.keys() else "",
        cost=float(row["cost"]) if "cost" in row.keys() else 0.0,
    )


def _conversation_from_row(row: sqlite3.Row) -> Conversation:
    return Conversation(
        id=row["id"],
        project_id="",
        title=row["title"],
        draft=row["draft"],
        model_config_id=row["model_config_id"],
        search_enabled=bool(row["search_enabled"]),
        thinking_effort=row["thinking_effort"] or "auto",
        autonomy=row["autonomy"] or "manual",
        context_limit=int(row["context_limit"] or 0),
        summary=row["summary"] or "",
        summary_upto_seq=int(row["summary_upto_seq"] or 0),
        created_at=row["created_at"],
        last_activity_at=row["last_activity_at"],
    )


def _attachment_from_row(row: sqlite3.Row) -> ChatAttachment:
    return ChatAttachment(
        id=row["id"],
        conversation_id=row["conversation_id"],
        name=row["name"],
        kind=row["kind"],
        mime=row["mime"],
        size=row["size"],
        relpath=row["relpath"],
        sha256=row["sha256"] or "",
        message_id=row["message_id"] or "",
        pages=row["pages"] or 0,
        char_count=row["char_count"] or 0,
        note=row["note"] or "",
        created_at=row["created_at"],
    )


def _message_from_row(row: sqlite3.Row) -> ChatMessage:
    return ChatMessage(
        id=row["id"],
        conversation_id=row["conversation_id"],
        seq=row["seq"],
        role=row["role"],
        content=row["content"],
        status=row["status"],
        provider=row["provider"],
        model=row["model"],
        tool_calls=json_loads(row["tool_calls_json"], []),
        reasoning_content=row["reasoning_content"] or "",
        created_at=row["created_at"],
    )
