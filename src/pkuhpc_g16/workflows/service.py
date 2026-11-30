"""End-to-end workflow: preview, submit, monitor, sync, parse, compare."""

from __future__ import annotations

import json
import posixpath
import re
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any, Callable

from .. import billing
from ..clusters.slurm import MemOptionDisabled, SlurmAdapter, render_job_script
from ..domain.errors import AppError, PreflightFailed
from ..domain.models import (
    Atom,
    ComparisonEntry,
    ComparisonResult,
    FileRecord,
    GaussianEnvironment,
    GaussianOptions,
    GaussianReport,
    GaussianStage,
    Observation,
    PlanPreview,
    PlanRevision,
    PreflightIssue,
    ResourceRequest,
    RunRecord,
    RunState,
    Severity,
    Structure,
    TaskKind,
    new_id,
    sha256_text,
    short_id,
    utcnow,
)
from ..gaussian import compare as science
from ..gaussian.environment import (
    ProbeResult,
    VerificationResult,
    install as install_gaussian_files,
    probe as probe_environment,
    verify_installation,
)
from ..gaussian.gjf import chk_name_of, describe_job, parse_gjf
from ..gaussian.input_builder import InputBuildError, build_input, normalise_custom_input, preflight
from ..gaussian.parser import parse_gaussian_log
from ..remote import files
from ..remote.connections import ConnectionManager
from ..remote.transport import Transport
from ..settings import AppSettings
from ..storage.project_store import ProjectStore

LOG_NAME = "gaussian.log"
INPUT_NAME = "input.gjf"
SCRIPT_NAME = "run.sbatch"


class ApprovalRequired(AppError):
    def __init__(self, snapshot_hash: str):
        super().__init__(
            category="approval",
            message="该快照尚未获得批准",
            object=snapshot_hash[:12],
            next_step="在方案预览中确认任务、资源和科学条件后批准提交。",
        )
        self.snapshot_hash = snapshot_hash


class WorkflowError(AppError):
    def __init__(self, message: str, object: str = "", next_step: str = "", detail: str = ""):
        super().__init__(
            category="workflow",
            message=message,
            object=object,
            next_step=next_step,
            detail=detail,
        )


class WorkflowService:
    def __init__(
        self,
        store: ProjectStore,
        settings: AppSettings,
        connections: ConnectionManager,
    ):
        self.store = store
        self.settings = settings
        self.connections = connections
        self._reports: dict[str, GaussianReport] = {}
        self._listeners: list[Callable[[str, dict[str, Any]], None]] = []
        self._batch: list[str] = []

    # -- events -----------------------------------------------------------
    def subscribe(self, listener: Callable[[str, dict[str, Any]], None]) -> None:
        self._listeners.append(listener)

    def _emit(self, event: str, payload: dict[str, Any]) -> None:
        for listener in list(self._listeners):
            try:
                listener(event, payload)
            except Exception:  # noqa: BLE001 - a broken view must not stop a run
                pass

    # -- structures and plans ---------------------------------------------
    def add_structure(
        self,
        name: str,
        source_format: str,
        source_text: str,
        atoms: list[Atom],
        charge: int = 0,
        multiplicity: int = 1,
    ) -> Structure:
        structure = self.store.add_structure(
            name=name,
            source_format=source_format,
            source_text=source_text,
            atoms=atoms,
            charge=charge,
            multiplicity=multiplicity,
            sha256=sha256_text(source_text),
        )
        self.store.log_event("user", "structure.add", "structure", structure.id, "ok", {"name": name})
        return structure

    def create_plan(
        self,
        *,
        name: str,
        structure_id: str,
        options: GaussianOptions,
        resources: ResourceRequest,
        cluster_id: str = "",
        username: str = "",
        literature: list[dict[str, Any]] | None = None,
        notes: str = "",
    ) -> PlanRevision:
        cluster_id = cluster_id or self.settings.last_cluster_id
        plan = PlanRevision(
            id=new_id("plan"),
            project_id=self.store.project.id,
            name=name,
            revision=self.store.next_revision(name),
            structure_id=structure_id,
            options=options,
            resources=resources,
            cluster_id=cluster_id,
            username=username or self.settings.remembered_username,
            remote_base=self.store.project.remote_workspace or self.settings.default_remote_base,
            literature=literature or [],
            notes=notes,
        )
        structure = self.store.get_structure(structure_id)
        plan.snapshot_hash = plan.compute_snapshot_hash(structure.sha256 or sha256_text(structure.source_text))
        self.store.add_plan(plan)
        self.store.log_event("user", "plan.create", "plan", plan.id, "ok", {"name": name, "rev": plan.revision})
        return plan

    def revise_plan(self, plan_id: str, **changes: Any) -> PlanRevision:
        parent = self.store.get_plan(plan_id)
        options = changes.get("options") or parent.options
        resources = changes.get("resources") or parent.resources
        revision = PlanRevision(
            id=new_id("plan"),
            project_id=parent.project_id,
            name=changes.get("name", parent.name),
            revision=self.store.next_revision(parent.name),
            structure_id=changes.get("structure_id", parent.structure_id),
            options=options,
            resources=resources,
            cluster_id=changes.get("cluster_id", parent.cluster_id),
            username=changes.get("username", parent.username),
            remote_base=changes.get("remote_base", parent.remote_base),
            literature=changes.get("literature", parent.literature),
            notes=changes.get("notes", parent.notes),
            parent_revision=parent.revision,
        )
        structure = self.store.get_structure(revision.structure_id)
        revision.snapshot_hash = revision.compute_snapshot_hash(
            structure.sha256 or sha256_text(structure.source_text)
        )
        self.store.add_plan(revision)
        self.store.log_event(
            "user", "plan.revise", "plan", revision.id, "ok", {"parent": plan_id, "rev": revision.revision}
        )
        return revision

    def set_custom_input(
        self,
        plan_id: str,
        input_text: str,
        *,
        name: str = "",
        nproc: int | None = None,
        mem: str = "",
        partition: str = "",
        qos: str = "",
        walltime: str = "",
        notes: str | None = None,
    ) -> PlanRevision:
        """Create a revision whose Gaussian input is the user's original text."""
        plan = self.store.get_plan(plan_id)
        text = normalise_custom_input(input_text)
        if not text:
            raise WorkflowError("原始输入为空")
        parsed = parse_gjf(text)
        if not parsed.route.strip():
            raise WorkflowError("原始输入缺少以 # 开头的 route 行")
        if not re.search(r"(?m)^\s*-?\d+\s+\d+\s*$", parsed.raw):
            raise WorkflowError("原始输入缺少“电荷 多重度”行")
        route = parsed.route
        method, basis = plan.options.method, plan.options.basis
        match = re.search(r"(?:^|\s)([A-Za-z0-9()+\-*_,]+)/([^\s]+)", route)
        if match:
            method, basis = match.group(1), match.group(2)
        lowered = route.lower()
        if "irc" in lowered:
            task_kind = TaskKind.IRC
        elif re.search(r"opt=\([^)]*\bts\b", lowered) or "opt=(ts" in lowered:
            task_kind = TaskKind.TS
        elif "freq" in lowered and re.search(r"\bopt\b|opt=", lowered):
            task_kind = TaskKind.OPT_FREQ
        elif "freq" in lowered:
            task_kind = TaskKind.FREQ
        elif re.search(r"\bopt\b|opt=", lowered):
            task_kind = TaskKind.OPT
        elif re.search(r"\btd\b|\bcis\b", lowered):
            task_kind = TaskKind.TD
        elif re.search(r"\bnmr\b|\bgiao\b", lowered):
            task_kind = TaskKind.NMR
        else:
            task_kind = TaskKind.SINGLE_POINT
        raw_nproc = parsed.link0.get("nprocshared", "").strip()
        if nproc is None and raw_nproc.isdigit():
            nproc = int(raw_nproc)
        raw_mem = parsed.link0.get("mem", "").strip()
        effective_nproc = int(nproc) if nproc is not None else plan.options.nproc
        effective_mem = mem.strip() or raw_mem or plan.options.mem
        options = replace(
            plan.options,
            task_kind=task_kind,
            method=method,
            basis=basis,
            charge=parsed.charge,
            multiplicity=parsed.multiplicity,
            nproc=effective_nproc,
            mem=effective_mem,
            custom_input=text,
            custom_route=route,
        )
        resources = replace(
            plan.resources,
            nproc=effective_nproc,
            mem=mem.strip() or plan.resources.mem,
            partition=partition.strip() or plan.resources.partition,
            qos=(qos or "").strip().lower() or plan.resources.qos,
            walltime=walltime.strip() or plan.resources.walltime,
        )
        return self.revise_plan(
            plan_id,
            name=name.strip() or plan.name,
            options=options,
            resources=resources,
            cluster_id=plan.cluster_id,
            username=plan.username,
            notes=plan.notes if notes is None else notes,
        )

    def preview(
        self,
        plan_id: str,
        *,
        environment: GaussianEnvironment | None = None,
        job_name: str | None = None,
    ) -> PlanPreview:
        plan = self.store.get_plan(plan_id)
        structure = self.store.get_structure(plan.structure_id)
        structure_sha = structure.sha256 or sha256_text(structure.source_text)
        plan.snapshot_hash = plan.compute_snapshot_hash(structure_sha)
        cluster = self.settings.cluster(plan.cluster_id)
        environment = environment or self.cached_environment(plan.cluster_id, plan.username)
        issues = preflight(
            plan,
            structure,
            cluster,
            gaussian_source=environment.source if environment and environment.available else "",
        )
        custom_input = normalise_custom_input(plan.options.custom_input)
        if custom_input:
            input_text = custom_input
        else:
            try:
                _, input_text = build_input(
                    plan.options,
                    structure.atoms,
                    chk_name=f"{_slug(plan.name)}-{short_id(plan.id)}",
                    title=plan.options.title or plan.name,
                )
            except InputBuildError as exc:
                input_text = ""
                issues.append(PreflightIssue(Severity.ERROR, "input", str(exc), "输入文件"))
        job_name = job_name or _job_name(plan)
        script_text = render_job_script(
            job_name=job_name,
            cluster=cluster,
            resources=plan.resources,
            options=plan.options,
            environment=environment,
            input_name=INPUT_NAME,
            output_name=LOG_NAME,
            scratch_dir="scratch",
        )
        self.store.update_plan(plan)
        return PlanPreview(
            plan_id=plan.id,
            snapshot_hash=plan.snapshot_hash,
            input_text=input_text,
            script_text=script_text,
            issues=issues,
            structure_sha=structure_sha,
        )

    def approve(self, plan_id: str, snapshot_hash: str, approved_by: str = "user", budget: dict | None = None):
        plan = self.store.get_plan(plan_id)
        approval = self.store.add_approval(plan_id, snapshot_hash, approved_by, budget or {})
        self.store.log_event(
            "user", "plan.approve", "plan", plan_id, "ok", {"snapshot": snapshot_hash[:12], "name": plan.name}
        )
        return approval

    # -- task identity ----------------------------------------------------
    def default_task_name(self, plan: PlanRevision) -> str:
        """Short default name: drop the generated "structure · task" suffix."""
        base = (plan.name or "").split(" · ")[0].strip() or plan.name.strip() or "任务"
        base = base[:40]
        existing = {(run.name or "").strip() for run in self.store.list_runs()}
        if base not in existing:
            return base
        index = 2
        while f"{base} #{index}" in existing:
            index += 1
        return f"{base} #{index}"

    def rename_run(self, run_id: str, name: str) -> RunRecord:
        run = self.store.set_run_name(run_id, name)
        self.store.log_event("user", "run.rename", "run", run.id, "ok", {"name": run.name})
        self._emit("run.updated", {"run": run})
        return run

    def task_type(self, run: RunRecord) -> str:
        """Job type read from the submitted input file; falls back to the plan."""
        path = self.store.abspath(f"{run.local_dir}/{INPUT_NAME}")
        if path.exists():
            try:
                label = describe_job(path.read_text(encoding="utf-8", errors="replace"))
            except OSError:
                label = ""
            if label:
                return label
        if run.task_type:
            return run.task_type
        try:
            return self.store.get_plan(run.plan_id).options.task_kind.label_zh
        except KeyError:
            return ""

    # -- batch ------------------------------------------------------------
    def batch_plan_ids(self) -> list[str]:
        valid: list[str] = []
        for plan_id in self._batch:
            try:
                self.store.get_plan(plan_id)
            except KeyError:
                continue
            if plan_id not in valid:
                valid.append(plan_id)
        self._batch = valid
        return list(valid)

    def add_to_batch(self, plan_id: str) -> PlanPreview:
        plan = self.store.get_plan(plan_id)
        preview = self.preview(plan.id)
        if not preview.ok:
            errors = [issue.message for issue in preview.issues if issue.severity.value == "error"]
            raise WorkflowError(
                "方案预检未通过，不能加入批次",
                object=plan.name,
                detail="；".join(errors[:5]),
            )
        if plan_id not in self._batch:
            self._batch.append(plan_id)
            self.store.log_event("user", "batch.add", "plan", plan_id, "ok", {"name": plan.name})
            self._emit("batch.changed", {"plan_ids": self.batch_plan_ids()})
        return preview

    def remove_from_batch(self, plan_id: str) -> bool:
        removed = False
        while plan_id in self._batch:
            self._batch.remove(plan_id)
            removed = True
        if removed:
            self.store.log_event("user", "batch.remove", "plan", plan_id, "ok", {})
            self._emit("batch.changed", {"plan_ids": self.batch_plan_ids()})
        return removed

    def clear_batch(self) -> None:
        if self._batch:
            self._batch.clear()
            self._emit("batch.changed", {"plan_ids": []})

    async def submit_batch(self, plan_ids: list[str] | None = None) -> list[dict[str, Any]]:
        ids = list(plan_ids) if plan_ids is not None else self.batch_plan_ids()
        results: list[dict[str, Any]] = []
        submitted: list[str] = []
        for plan_id in ids:
            try:
                plan = self.store.get_plan(plan_id)
                preview = self.preview(plan_id)
                if not preview.ok:
                    errors = [i.message for i in preview.issues if i.severity.value == "error"]
                    results.append(
                        {"plan_id": plan_id, "name": plan.name, "error": "预检未通过：" + "；".join(errors[:3])}
                    )
                    continue
                self.approve(plan_id, preview.snapshot_hash, approved_by="user")
                run = await self.submit(plan_id, preview.snapshot_hash, approved_by="user")
                if run.job_id:
                    submitted.append(plan_id)
                results.append(
                    {
                        "plan_id": plan_id,
                        "name": plan.name,
                        "run": run,
                        "run_id": run.id,
                        "job_id": run.job_id,
                        "state": run.state,
                    }
                )
            except Exception as exc:  # noqa: BLE001 - keep submitting the remaining batch
                results.append({"plan_id": plan_id, "error": str(exc)})
        if submitted:
            self._batch = [pid for pid in self._batch if pid not in submitted]
        self._emit(
            "batch.submitted",
            {"results": results, "plan_ids": self.batch_plan_ids()},
        )
        return results

    # -- environment ------------------------------------------------------
    def _env_key(self, cluster_id: str, username: str) -> str:
        return f"{cluster_id}:{username or self.settings.remembered_username}"

    def cached_environment(self, cluster_id: str, username: str) -> GaussianEnvironment | None:
        data = self.settings.gaussian_env_cache.get(self._env_key(cluster_id, username))
        return GaussianEnvironment.from_dict(data)

    def save_environment(self, cluster_id: str, username: str, environment: GaussianEnvironment) -> None:
        self.settings.gaussian_env_cache[self._env_key(cluster_id, username)] = environment.to_dict()
        self.settings.save()

    async def probe_environment(
        self,
        cluster_id: str,
        username: str,
        *,
        transport: Transport | None = None,
    ) -> ProbeResult:
        login = transport or await self.connections.get_login(cluster_id, username, "探测 Gaussian 环境")
        result = await probe_environment(login, self.settings.cluster(cluster_id))
        if result.chosen:
            self.save_environment(cluster_id, username, result.chosen)
        self.store.log_event(
            "user",
            "gaussian.probe",
            "cluster",
            cluster_id,
            "ok",
            {"candidates": [asdict(c) for c in result.candidates]},
        )
        return result

    async def install_gaussian(
        self,
        cluster_id: str,
        username: str,
        *,
        archive: Path | None = None,
        remote_archive: str | None = None,
        install_root: str = "~/g16/16.C.01",
        version: str = "16.C.01",
        expected_sha256: str = "",
        progress=None,
    ) -> tuple[GaussianEnvironment, str]:
        login = await self.connections.get_login(cluster_id, username, "安装 Gaussian")
        environment, env_path = await install_gaussian_files(
            login,
            archive=archive,
            remote_archive=remote_archive,
            install_root=install_root,
            version=version,
            expected_sha256=expected_sha256,
            progress=progress,
        )
        self.save_environment(cluster_id, username, environment)
        self.store.log_event(
            "user", "gaussian.install", "cluster", cluster_id, "ok", {"root": environment.root, "env": env_path}
        )
        return environment, env_path

    async def verify_gaussian(
        self,
        cluster_id: str,
        username: str,
        environment: GaussianEnvironment | None = None,
        *,
        use_scheduler: bool = True,
    ) -> VerificationResult:
        environment = environment or self.cached_environment(cluster_id, username)
        if environment is None:
            raise WorkflowError(
                "尚未探测到 Gaussian 环境",
                next_step="先在“连接与设置 → Gaussian 环境”中探测或安装。",
            )
        login = await self.connections.get_login(cluster_id, username, "验证 Gaussian")
        cluster = self.settings.cluster(cluster_id)
        mem_before = cluster.supports_mem
        result = await verify_installation(
            login,
            cluster,
            environment,
            username=username,
            use_scheduler=use_scheduler,
        )
        if cluster.supports_mem != mem_before:
            self.settings.save()
            self._emit("cluster.updated", {"cluster_id": cluster.id, "supports_mem": cluster.supports_mem})
        self.store.log_event(
            "user",
            "gaussian.verify",
            "cluster",
            cluster_id,
            "ok" if result.ok else "failed",
            {"job_id": result.job_id, "energy": result.energy_hartree, "message": result.message},
        )
        return result

    # -- submission -------------------------------------------------------
    async def submit(
        self,
        plan_id: str,
        snapshot_hash: str,
        *,
        approved_by: str = "user",
        budget: dict | None = None,
    ) -> RunRecord:
        plan = self.store.get_plan(plan_id)
        preview = self.preview(plan_id)
        if preview.snapshot_hash != snapshot_hash:
            raise PreflightFailed(["方案已变化（快照不一致），请重新预检并批准"])
        if not preview.ok:
            raise PreflightFailed([f"{i.field or i.code}: {i.message}" for i in preview.blocking_issues])
        if not self.store.has_approval(plan_id, snapshot_hash):
            raise ApprovalRequired(snapshot_hash)

        task = self._ensure_task(plan)
        intent = self.store.find_intent(task.id, snapshot_hash)
        if intent and intent.run_id:
            existing = self.store.get_run(intent.run_id)
            if existing.state is RunState.SUBMIT_UNVERIFIED:
                await self.reconcile(existing)
            return existing

        username = plan.username or self.settings.remembered_username
        if not username:
            raise WorkflowError("没有配置上机账号", next_step="在“连接与设置”中填写北大上机账号。")
        run_id = new_id("run")
        attempt = self.store.next_attempt(task.id)
        job_name = _job_name(plan, run_id)
        login = await self.connections.get_login(plan.cluster_id, username, f"提交 {plan.name}")

        environment = self.cached_environment(plan.cluster_id, username)
        if environment is None or not environment.available:
            probe = await self.probe_environment(plan.cluster_id, username, transport=login)
            if not probe.available:
                raise WorkflowError(
                    "没有可用的 Gaussian 16 环境",
                    next_step="在“连接与设置 → Gaussian 环境”中安装或选择已有安装。",
                    detail="；".join(probe.notes),
                )
            environment = probe.chosen
        preview = self.preview(plan_id, environment=environment, job_name=job_name)
        if not preview.ok:
            raise PreflightFailed([f"{i.field or i.code}: {i.message}" for i in preview.blocking_issues])

        remote_base = (plan.remote_base or self.settings.default_remote_base).rstrip("/")
        remote_dir = posixpath.join(remote_base, plan.project_id, run_id)
        remote_dir = await files.expand_remote_home(login, remote_dir)
        local_rel = f"runs/{short_id(run_id)}_{_slug(plan.name)}"
        run = RunRecord(
            id=run_id,
            project_id=plan.project_id,
            task_id=task.id,
            plan_id=plan.id,
            attempt=attempt,
            snapshot_hash=snapshot_hash,
            cluster_id=plan.cluster_id,
            username=username,
            job_name=job_name,
            remote_dir=remote_dir,
            local_dir=local_rel,
            state=RunState.SUBMITTING,
            name=self.default_task_name(plan),
            task_type=describe_job(preview.input_text),
            nproc=plan.resources.nproc,
            mem=plan.resources.mem,
            partition=plan.resources.partition,
            qos=plan.resources.qos,
        )
        self.store.add_run(run)
        intent = intent or self.store.create_intent(task.id, plan.id, snapshot_hash)
        intent.state = "submitting"
        intent.run_id = run_id
        self.store.update_intent(intent)

        local_dir = self.store.abspath(local_rel)
        local_dir.mkdir(parents=True, exist_ok=True)
        (local_dir / INPUT_NAME).write_text(preview.input_text, encoding="utf-8", newline="\n")
        (local_dir / SCRIPT_NAME).write_text(preview.script_text, encoding="utf-8", newline="\n")
        (local_dir / "plan.json").write_text(
            json.dumps(
                {
                    "plan_id": plan.id,
                    "revision": plan.revision,
                    "snapshot_hash": snapshot_hash,
                    "cluster_id": plan.cluster_id,
                    "job_name": job_name,
                    "options": plan.options.to_dict(),
                    "resources": plan.resources.to_dict(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self.store.upsert_file(run.id, "input", f"{local_rel}/{INPUT_NAME}", posixpath.join(remote_dir, INPUT_NAME))
        self.store.upsert_file(run.id, "script", f"{local_rel}/{SCRIPT_NAME}", posixpath.join(remote_dir, SCRIPT_NAME))

        try:
            sftp = await login.sftp()
            await files.ensure_dir(sftp, remote_dir)
            input_size, input_sha = await files.upload_file(
                login, local_dir / INPUT_NAME, posixpath.join(remote_dir, INPUT_NAME)
            )
            remote_hash = await files.remote_sha256(login, posixpath.join(remote_dir, INPUT_NAME))
            if remote_hash.lower() != input_sha.lower():
                raise PreflightFailed([f"上传后输入文件校验失败：{remote_hash} != {input_sha}"])
            self.store.upsert_file(
                run.id,
                "input",
                f"{local_rel}/{INPUT_NAME}",
                posixpath.join(remote_dir, INPUT_NAME),
                size=input_size,
                sha256=input_sha,
            )

            async def push_script(text: str) -> None:
                (local_dir / SCRIPT_NAME).write_text(text, encoding="utf-8", newline="\n")
                script_size, script_sha = await files.upload_file(
                    login, local_dir / SCRIPT_NAME, posixpath.join(remote_dir, SCRIPT_NAME)
                )
                remote_script_hash = await files.remote_sha256(login, posixpath.join(remote_dir, SCRIPT_NAME))
                if remote_script_hash.lower() != script_sha.lower():
                    raise PreflightFailed([f"上传后脚本校验失败：{remote_script_hash} != {script_sha}"])
                self.store.upsert_file(
                    run.id,
                    "script",
                    f"{local_rel}/{SCRIPT_NAME}",
                    posixpath.join(remote_dir, SCRIPT_NAME),
                    size=script_size,
                    sha256=script_sha,
                )

            await push_script(preview.script_text)
            adapter = SlurmAdapter(self.settings.cluster(plan.cluster_id))
            try:
                job_id = await adapter.submit(login, remote_dir, SCRIPT_NAME, job_name)
            except MemOptionDisabled as exc:
                # 集群禁用 --mem（内存随核心数分配）：关掉该集群的内存申请再重试一次。
                cluster = self.settings.cluster(plan.cluster_id)
                if not cluster.supports_mem:
                    raise
                cluster.supports_mem = False
                self.settings.save()
                retry_preview = self.preview(plan_id, environment=environment, job_name=job_name)
                await push_script(retry_preview.script_text)
                self.store.log_event(
                    "app",
                    "cluster.mem_disabled",
                    "cluster",
                    cluster.id,
                    "ok",
                    {"job_name": job_name, "detail": exc.detail[:200]},
                )
                self._emit("cluster.updated", {"cluster_id": cluster.id, "supports_mem": False})
                job_id = await adapter.submit(login, remote_dir, SCRIPT_NAME, job_name)
            run.job_id = job_id
            run.state = RunState.PENDING
            run.scheduler_raw = "PENDING"
            intent.state = "submitted"
            self.store.update_intent(intent)
            self.store.update_run(run)
            self.store.log_event(
                "user", "run.submit", "run", run.id, "ok", {"job_id": job_id, "job_name": job_name}
            )
            self._emit("run.submitted", {"run": run})
            return run
        except AppError as exc:
            if isinstance(exc, PreflightFailed):
                run.state = RunState.FAILED
                run.last_error = exc.user_text()
                self.store.update_run(run)
                raise
            run.state = RunState.SUBMIT_UNVERIFIED
            run.last_error = exc.user_text()
            intent.state = "unverified"
            self.store.update_intent(intent)
            self.store.update_run(run)
            self.store.log_event("user", "run.submit", "run", run.id, "unverified", {"error": str(exc)})
            await self.reconcile(run)
            self._emit("run.submit_unverified", {"run": run})
            return run
        except Exception as exc:  # noqa: BLE001 - network failures are expected
            run.state = RunState.SUBMIT_UNVERIFIED
            run.last_error = str(exc)
            intent.state = "unverified"
            self.store.update_intent(intent)
            self.store.update_run(run)
            await self.reconcile(run)
            return run

    def _ensure_task(self, plan: PlanRevision):
        for task in self.store.list_tasks():
            if task.plan_id == plan.id:
                return task
        return self.store.add_task(plan.id, plan.name)

    async def reconcile(self, run: RunRecord) -> RunRecord:
        """Look for a job whose receipt was lost, using the unique job name."""
        try:
            login = await self.connections.get_login(run.cluster_id, run.username, "核实提交")
        except Exception as exc:  # noqa: BLE001
            run.last_error = str(exc)
            self.store.update_run(run)
            return run
        adapter = SlurmAdapter(self.settings.cluster(run.cluster_id))
        matches = await adapter.find_jobs_by_name(login, run.job_name, run.username)
        if matches:
            match = matches[0]
            run.job_id = match.job_id
            run.state = match.state
            run.scheduler_raw = match.raw
            intent = self.store.find_intent(run.task_id, run.snapshot_hash)
            if intent:
                intent.state = "submitted"
                self.store.update_intent(intent)
            self.store.update_run(run)
            self.store.log_event(
                "user", "run.reconcile", "run", run.id, "ok", {"job_id": match.job_id, "state": match.raw}
            )
            self._emit("run.reconciled", {"run": run})
        return run

    async def refresh(self, run: RunRecord) -> RunRecord:
        if run.state.terminal and run.gaussian_stage in (
            GaussianStage.NORMAL_TERMINATION,
            GaussianStage.ERROR_TERMINATION,
        ):
            self.record_billing(run)
            return run
        login = await self.connections.get_login(run.cluster_id, run.username, "查询作业")
        adapter = SlurmAdapter(self.settings.cluster(run.cluster_id))
        status = await adapter.query(login, run.job_id) if run.job_id else None
        run.last_seen_at = utcnow()
        if status and status.found:
            run.state = status.state
            run.scheduler_raw = status.raw
            run.queue_reason = status.reason
            run.exit_code = status.exit_code or run.exit_code
            run.elapsed = status.elapsed or run.elapsed
        elif run.job_id:
            # job left the queue; decide from the log
            stage = await self._remote_stage(login, run)
            if stage is GaussianStage.NORMAL_TERMINATION:
                run.state = RunState.COMPLETED
            elif stage is GaussianStage.ERROR_TERMINATION:
                run.state = RunState.FAILED
            elif not run.state.terminal:
                run.last_error = "调度器已无该作业，日志尚未结束；运行状态待核实"
                run.state = RunState.UNKNOWN
        stage = await self._remote_stage(login, run)
        run.gaussian_stage = stage
        if run.state.terminal and not run.elapsed and run.job_id:
            # sacct keeps finished jobs for a while; grab the runtime before it vanishes.
            try:
                finished = await adapter.query(login, run.job_id)
            except Exception:  # noqa: BLE001 - billing must never break polling
                finished = None
            if finished is not None and finished.elapsed:
                run.elapsed = finished.elapsed
        self.store.update_run(run)
        self.record_billing(run)
        self._emit("run.updated", {"run": run})
        return run

    def record_billing(self, run: RunRecord) -> bool:
        """Estimate the run's machine-time fee once it is terminal.

        Idempotent: the ledger keeps one entry per run id, so every poll can call it.
        """
        if not run.state.terminal:
            return False
        try:
            estimate = billing.estimate_cost(
                run.cluster_id,
                partition=run.partition,
                qos=run.qos,
                nproc=run.nproc,
                mem=run.mem,
                seconds=billing.parse_elapsed_seconds(run.elapsed),
            )
            if not estimate.seconds:
                estimate.note = "；".join(
                    part for part in (estimate.note, "调度器没有返回运行时长，本次未计费") if part
                )
            recorded = billing.record_run_cost(
                self.settings,
                run_id=run.id,
                cluster_id=run.cluster_id,
                username=run.username,
                name=run.display_name,
                project=self.store.project.name,
                estimate=estimate,
                state=run.state.value,
                when=run.updated_at,
            )
        except Exception:  # noqa: BLE001 - billing is advisory and must not break a run
            return False
        if not recorded:
            return False
        if estimate.unit_price and abs(run.cost - estimate.cost) > 1e-9:
            run.cost = estimate.cost
            self.store.update_run(run)
        self.store.log_event(
            "system",
            "run.billing",
            "run",
            run.id,
            "ok",
            {"cost": estimate.cost, "seconds": estimate.seconds, "cores": estimate.billing_cores},
        )
        self._emit(
            "billing.updated",
            {
                "run_id": run.id,
                "cluster_id": run.cluster_id,
                "cost": estimate.cost,
                "account": billing.account_report(self.settings, run.cluster_id, run.username),
            },
        )
        return True

    async def _remote_stage(self, transport: Transport, run: RunRecord) -> GaussianStage:
        path = posixpath.join(run.remote_dir, LOG_NAME)
        sftp = await transport.sftp()
        info = await sftp.stat(path)
        if info is None or info.size == 0:
            return GaussianStage.STARTING if run.state is RunState.RUNNING else GaussianStage.UNKNOWN
        start = max(0, info.size - 16384)
        tail = (await sftp.read_bytes(path, offset=start, length=16384)).decode("utf-8", errors="replace")
        return detect_stage(tail)

    async def cancel(self, run: RunRecord, username: str = "") -> bool:
        login = await self.connections.get_login(run.cluster_id, username or run.username, "取消作业")
        adapter = SlurmAdapter(self.settings.cluster(run.cluster_id))
        if run.job_id:
            result = await adapter.cancel(login, run.job_id)
            if not result.ok:
                run.last_error = result.combined
        status = await adapter.query(login, run.job_id) if run.job_id else None
        if status and status.found:
            run.state = status.state
            run.elapsed = status.elapsed or run.elapsed
        elif not run.state.terminal:
            run.state = RunState.CANCELLED
        self.store.update_run(run)
        self.record_billing(run)
        self.store.log_event("user", "run.cancel", "run", run.id, "ok", {"job_id": run.job_id})
        self._emit("run.updated", {"run": run})
        return run.state is RunState.CANCELLED

    async def sync(self, run: RunRecord, *, include_chk: bool = False) -> list[FileRecord]:
        transport: Transport
        notes: list[str] = []
        transport = await self.connections.get_login(run.cluster_id, run.username, "下载结果")
        local_dir = self.store.abspath(run.local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)
        remote_files = {
            "log": LOG_NAME,
            "stdout": f"slurm-{run.job_id}.out" if run.job_id else "",
            "stderr": f"slurm-{run.job_id}.err" if run.job_id else "",
        }
        if include_chk:
            chk_name = self.local_chk_name(run)
            if chk_name:
                remote_files["chk"] = chk_name
        records: list[FileRecord] = []
        for role, name in remote_files.items():
            if not name:
                continue
            remote_path = posixpath.join(run.remote_dir, name)
            local_path = local_dir / name
            try:
                size, checksum = await files.download_file(transport, remote_path, local_path)
            except FileNotFoundError:
                continue
            except Exception as exc:  # noqa: BLE001 - a failed extra file must not lose the log
                notes.append(f"{name} 下载失败：{exc}")
                continue
            records.append(
                self.store.upsert_file(
                    run.id,
                    role,
                    f"{run.local_dir}/{name}",
                    remote_path,
                    size=size,
                    sha256=checksum,
                )
            )
        if not any(record.role == "log" for record in records):
            raise WorkflowError(
                "没有下载到 Gaussian 日志",
                object=run.job_name,
                next_step="确认作业已开始并在远端运行目录中生成 gaussian.log。",
                detail="；".join(notes),
            )
        self.store.log_event("user", "run.sync", "run", run.id, "ok", {"files": [r.role for r in records]})
        self._emit("run.synced", {"run": run, "files": records})
        return records

    def local_input_text(self, run: RunRecord) -> str:
        """Contents of the submitted ``input.gjf`` (local copy written at submit time)."""
        path = self.store.abspath(f"{run.local_dir}/{INPUT_NAME}")
        if path.exists():
            try:
                return path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                return ""
        record = self.store.get_file(run.id, "input")
        if record and record.local_relpath:
            candidate = self.store.abspath(record.local_relpath)
            if candidate.exists():
                return candidate.read_text(encoding="utf-8", errors="replace")
        return ""

    def local_chk_name(self, run: RunRecord) -> str:
        """File name written by ``%chk=`` in this run's input (``""`` when absent)."""
        return chk_name_of(self.local_input_text(run))

    def local_fchk(self, run_id: str) -> Path | None:
        """Where the downloaded ``input.fchk`` lives for a run, if it exists."""
        record = self.store.get_file(run_id, "fchk")
        if record and record.local_relpath:
            candidate = self.store.abspath(record.local_relpath)
            if candidate.exists():
                return candidate
        run = self.store.get_run(run_id)
        if run is None:
            return None
        candidate = self.store.abspath(f"{run.local_dir}/input.fchk")
        return candidate if candidate.exists() else None

    async def prepare_fchk(
        self,
        run: RunRecord,
        *,
        force: bool = False,
        on_progress: Callable[[str, int, int], None] | None = None,
    ) -> FileRecord:
        """Run ``formchk`` on the cluster and download ``input.fchk``.

        No size threshold and no second confirmation: the user (or the agent)
        asked for the wavefunction, so it is fetched and the caller reports the
        size afterwards.
        """

        def report(stage: str, done: int = 0, total: int = 0) -> None:
            if on_progress is not None:
                try:
                    on_progress(stage, done, total)
                except Exception:  # noqa: BLE001 - progress must never break the transfer
                    pass

        if not run.state.terminal:
            raise WorkflowError(
                "作业还没有结束",
                object=run.display_name,
                next_step="等任务结束后再提取 fchk（未结束的作业没有完整 chk）。",
            )
        if not run.job_id:
            raise WorkflowError(
                "该运行没有作业号",
                object=run.display_name,
                next_step="先同步提交结果，确认作业号后再提取 fchk。",
            )
        input_text = self.local_input_text(run)
        chk_name = chk_name_of(input_text)
        if not chk_name:
            raise WorkflowError(
                "该作业没有写 chk 文件，需重算并保留 %chk",
                object=run.display_name,
                next_step="在方案里改用带 %chk 的输入（默认方案已带），重新提交后再提取 fchk。",
                detail=f"input.gjf 中没有 %chk 行（本地副本：{run.local_dir}/{INPUT_NAME}）",
            )
        local_dir = self.store.abspath(run.local_dir)
        local_dir.mkdir(parents=True, exist_ok=True)
        target = local_dir / "input.fchk"
        existing = self.store.get_file(run.id, "fchk")
        if existing and target.exists() and target.stat().st_size > 0 and not force:
            return existing

        environment = self.cached_environment(run.cluster_id, run.username)
        activation = environment.activation_command() if environment else ""
        report("正在连接集群")
        transport = await self.connections.get_login(run.cluster_id, run.username, "提取 fchk")
        remote_fchk = posixpath.join(run.remote_dir, "input.fchk")
        quoted_dir = _shell_quote(run.remote_dir)
        quoted_chk = _shell_quote(chk_name)
        command = f"cd {quoted_dir} && {activation} && formchk {quoted_chk} input.fchk" if activation else (
            f"cd {quoted_dir} && formchk {quoted_chk} input.fchk"
        )
        report("正在 formchk")
        result = await transport.run(command)
        if not result.ok:
            detail = (result.stderr or result.stdout or "").strip()
            if "not found" in detail.lower() or "command not found" in detail.lower():
                next_step = "先在「连接与设置 → Gaussian 环境」探测或安装 Gaussian（formchk 随安装提供）。"
            else:
                next_step = "确认作业确实生成了 chk（job 正常结束），并检查远端磁盘空间。"
            raise WorkflowError(
                "formchk 失败",
                object=f"{run.display_name}（{chk_name}）",
                next_step=next_step,
                detail=detail[-2000:] or f"命令：{command}",
            )
        sftp = await transport.sftp()
        info = await sftp.stat(remote_fchk)
        if info is None or info.size <= 0:
            raise WorkflowError(
                "formchk 没有生成 input.fchk",
                object=run.display_name,
                next_step="检查远端 chk 是否完整；必要时重跑作业保留 %chk。",
                detail=(result.stdout or result.stderr or "")[-2000:],
            )
        total = info.size
        report("正在下载 fchk", 0, total)

        def progress(update) -> None:
            report("正在下载 fchk", int(update.transferred), int(update.total or total))

        size, checksum = await files.download_file(
            transport, remote_fchk, target, progress=progress
        )
        report("已下载 fchk", size, total)
        record = self.store.upsert_file(
            run.id,
            "fchk",
            f"{run.local_dir}/input.fchk",
            remote_fchk,
            size=size,
            sha256=checksum,
        )
        self.store.log_event(
            "user", "run.fchk", "run", run.id, "ok", {"size": size, "chk": chk_name}
        )
        self._emit("run.fchk", {"run": run, "file": record})
        return record

    def local_log(self, run: RunRecord) -> Path | None:
        record = self.store.get_file(run.id, "log")
        if record:
            path = self.store.abspath(record.local_relpath)
            if path.exists():
                return path
        candidate = self.store.abspath(f"{run.local_dir}/{LOG_NAME}")
        return candidate if candidate.exists() else None

    def parse(self, run: RunRecord) -> GaussianReport:
        path = self.local_log(run)
        if path is None:
            raise WorkflowError(
                "本地还没有日志",
                object=run.job_name,
                next_step="先同步该运行的 Gaussian 日志。",
            )
        report = parse_gaussian_log(path)
        self._reports[run.id] = report
        plan = self.store.get_plan(run.plan_id)
        checks = science.evaluate(
            report,
            task_kind=plan.options.task_kind,
            charge=plan.options.charge,
            multiplicity=plan.options.multiplicity,
        )
        state = science.overall_state(checks)
        run.science_state = state
        detected = self.task_type(run)
        if detected:
            run.task_type = detected
        run.gaussian_stage = (
            GaussianStage.NORMAL_TERMINATION
            if report.terminated == "normal"
            else GaussianStage.ERROR_TERMINATION
            if report.terminated == "error"
            else GaussianStage.UNKNOWN
        )
        self.store.update_run(run)
        for check in checks:
            self.store.add_check(run.id, check.name, check.state, check.detail)
        observations = _observations_from_report(run, report)
        self.store.replace_observations(run.id, observations)
        self.store.log_event(
            "user", "run.parse", "run", run.id, "ok", {"science": state.value, "checks": [c.to_dict() for c in checks]}
        )
        self._emit("run.parsed", {"run": run, "report": report, "checks": checks})
        return report

    def report(self, run: RunRecord) -> GaussianReport | None:
        if run.id in self._reports:
            return self._reports[run.id]
        path = self.local_log(run)
        if path is None:
            return None
        try:
            report = parse_gaussian_log(path)
        except ValueError:
            return None
        self._reports[run.id] = report
        return report

    def comparison_entries(self, run_ids: list[str]) -> list[ComparisonEntry]:
        entries: list[ComparisonEntry] = []
        for run_id in run_ids:
            run = self.store.get_run(run_id)
            report = self.report(run)
            label = run.display_name
            if report is None:
                entries.append(ComparisonEntry(run_id=run.id, label=label))
                continue
            plan = self.store.get_plan(run.plan_id)
            log_path = str(self.local_log(run) or "")
            entry = science.entry_from_report(
                report,
                run_id=run.id,
                label=label,
                route=plan.options.method + "/" + plan.options.basis,
                log_path=log_path,
            )
            entries.append(entry)
        return entries

    def compare(self, run_ids: list[str], reference_index: int = 0) -> ComparisonResult:
        entries = self.comparison_entries(run_ids)
        result = science.compare(entries, reference_index)
        self.store.log_event(
            "user",
            "run.compare",
            "project",
            self.store.project.id,
            "ok",
            {"runs": run_ids, "comparable": result.comparable},
        )
        return result

    async def sync_and_parse(self, run: RunRecord, *, include_chk: bool = False) -> GaussianReport:
        await self.sync(run, include_chk=include_chk)
        return self.parse(run)


def _slug(value: str) -> str:
    text = re.sub(r"[^A-Za-z0-9]+", "-", value).strip("-").lower()
    return text[:40] or "job"


def _shell_quote(value: str) -> str:
    """Single-quote a remote path so spaces and ``$`` stay literal."""
    return "'" + str(value).replace("'", "'\"'\"'") + "'"


def _job_name(plan: PlanRevision, run_id: str = "") -> str:
    suffix = short_id(run_id) if run_id else "plan"
    return f"pkuhpc-{_slug(plan.name)}-{suffix}"[:64]


def detect_stage(tail: str) -> GaussianStage:
    if "Normal termination of Gaussian" in tail:
        return GaussianStage.NORMAL_TERMINATION
    if "Error termination" in tail:
        return GaussianStage.ERROR_TERMINATION
    if "Harmonic frequencies" in tail:
        return GaussianStage.FREQ
    if re.search(r"Step number\s+\d+|Optimization completed", tail):
        return GaussianStage.OPT
    if "SCF Done" in tail:
        return GaussianStage.SCF
    if "Entering Link" in tail or "Gaussian 16" in tail:
        return GaussianStage.STARTING
    return GaussianStage.UNKNOWN


def _observations_from_report(run: RunRecord, report: GaussianReport) -> list[Observation]:
    job = report.job
    if job is None:
        return []
    items: list[Observation] = []

    def add(quantity: str, value: float | None, unit: str, section: str = "", line: int = 0):
        if value is None:
            return
        items.append(
            Observation(
                id=new_id("obs"),
                project_id=run.project_id,
                run_id=run.id,
                quantity=quantity,
                value=value,
                unit=unit,
                raw_value=f"{value:.8f}",
                raw_unit=unit,
                section=section,
                line=line,
                parser_version=report.parser_version,
            )
        )

    add("electronic_energy", job.energy_hartree, "hartree", "scf", job.scf_energies[-1].line if job.scf_energies else 0)
    if job.thermochemistry:
        add("zpe_correction", job.thermochemistry.zpe_correction_hartree, "hartree", "thermochemistry", job.thermochemistry.lines.get("zpe", 0))
        add(
            "gibbs_free_energy",
            job.thermochemistry.sum_electronic_thermal_gibbs_hartree,
            "hartree",
            "thermochemistry",
            job.thermochemistry.lines.get("sum_g", 0),
        )
        add("temperature", job.thermochemistry.temperature_k, "K", "thermochemistry")
        add("zero_point_energy", job.thermochemistry.zpe_j_per_mol, "J/mol", "thermochemistry")
    if job.orbitals and job.orbitals.gap_ev is not None:
        add("homo_lumo_gap", job.orbitals.gap_ev, "eV", "orbitals")
    if job.dipole_debye is not None:
        add("dipole", job.dipole_debye, "debye", "dipole")
    add("imaginary_frequencies", float(len(job.imaginary_frequencies)), "count", "frequencies", job.frequency_line)
    return items
