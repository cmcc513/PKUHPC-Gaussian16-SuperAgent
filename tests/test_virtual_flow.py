"""End-to-end M1/M2/M3 flows against the virtual cluster."""

from __future__ import annotations

import json
import posixpath

import pytest

from pkuhpc_g16.clusters.slurm import SlurmAdapter, SubmissionUnverified
from pkuhpc_g16.domain.errors import PreflightFailed
from pkuhpc_g16.domain.models import (
    GaussianOptions,
    GaussianStage,
    ResourceRequest,
    RunState,
    ScienceState,
    TaskKind,
    rmsd,
)
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.remote import files
from pkuhpc_g16.workflows.service import WorkflowError

from conftest import complete_run

ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


def butane_xyz(name: str = "anti") -> str:
    return (ROOT / "examples" / f"butane-{name}.xyz").read_text(encoding="utf-8")


def water_xyz_text() -> str:
    return (ROOT / "examples" / "water.xyz").read_text(encoding="utf-8")


def add_structure(service, text: str, name: str):
    structure = parse_structure(text, name)
    return service.add_structure(
        structure.name,
        structure.source_format,
        structure.source_text,
        structure.atoms,
        structure.charge,
        structure.multiplicity,
    )


def make_plan(service, structure, name: str, kind: TaskKind, nproc: int = 2):
    return service.create_plan(
        name=name,
        structure_id=structure.id,
        options=GaussianOptions(task_kind=kind, nproc=nproc, mem="2GB", title=name),
        resources=ResourceRequest(nproc=nproc, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )


async def submit_approved(service, plan):
    preview = service.preview(plan.id)
    assert preview.ok, [i.message for i in preview.blocking_issues]
    service.approve(plan.id, preview.snapshot_hash)
    return await service.submit(plan.id, preview.snapshot_hash)


async def test_batch_add_and_submit_uses_one_user_approval(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan_a = make_plan(service, structure, "batch a", TaskKind.SINGLE_POINT)
    plan_b = make_plan(service, structure, "batch b", TaskKind.SINGLE_POINT)

    service.add_to_batch(plan_a.id)
    service.add_to_batch(plan_b.id)
    assert service.batch_plan_ids() == [plan_a.id, plan_b.id]

    service.remove_from_batch(plan_a.id)
    assert service.batch_plan_ids() == [plan_b.id]
    service.add_to_batch(plan_a.id)

    results = await service.submit_batch()
    assert len(results) == 2
    assert all(result.get("job_id") for result in results), results
    assert service.batch_plan_ids() == []
    assert len(service.store.list_runs()) == 2


async def test_water_single_point_m2_loop(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "water sp", TaskKind.SINGLE_POINT)
    run = await submit_approved(service, plan)
    assert run.job_id, run.last_error
    run = await complete_run(service, run)
    assert run.state is RunState.COMPLETED
    assert run.gaussian_stage is GaussianStage.NORMAL_TERMINATION

    records = await service.sync(run)
    roles = {record.role for record in records}
    assert {"log", "stdout"} <= roles
    all_roles = {record.role for record in hpc.store.list_files(run.id)}
    assert {"log", "stdout", "input", "script"} <= all_roles
    script_record = next(record for record in hpc.store.list_files(run.id) if record.role == "script")
    assert script_record.size > 0 and len(script_record.sha256) == 64
    report = service.parse(run)
    assert report.job is not None
    assert report.job.normal_termination
    assert report.job.energy_hartree == pytest.approx(-76.000000391, rel=1e-6)
    assert run.science_state is ScienceState.PASSED
    observations = {obs.quantity: obs for obs in hpc.store.list_observations(run.id)}
    assert observations["electronic_energy"].unit == "hartree"
    assert observations["electronic_energy"].line > 0


async def test_duplicate_submit_reuses_intent(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "water sp", TaskKind.SINGLE_POINT)
    first = await submit_approved(service, plan)
    second = await service.submit(plan.id, first.snapshot_hash)
    assert second.id == first.id
    assert len(hpc.cluster.jobs) == 1
    assert len(hpc.store.list_runs()) == 1


async def test_submission_requires_matching_snapshot(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "water sp", TaskKind.SINGLE_POINT)
    service.preview(plan.id)
    with pytest.raises(PreflightFailed):
        await service.submit(plan.id, "not-the-snapshot")


async def test_lost_receipt_is_reconciled_by_job_name(hpc, water_xyz, monkeypatch):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "lost receipt", TaskKind.SINGLE_POINT)
    real_submit = SlurmAdapter.submit

    async def lost(self, transport, remote_dir, script_name, job_name):
        await real_submit(self, transport, remote_dir, script_name, job_name)
        raise SubmissionUnverified(job_name, "simulated lost receipt")

    monkeypatch.setattr(SlurmAdapter, "submit", lost)
    run = await submit_approved(service, plan)
    assert run.job_id
    assert run.state is not RunState.SUBMIT_UNVERIFIED
    assert len(hpc.cluster.jobs) == 1


async def test_mem_disabled_cluster_is_adapted_on_first_submit(hpc, water_xyz):
    """未名一号报 “--mem is disabled!”：关掉内存申请、重写脚本并重新提交。"""
    service = hpc.service
    cluster = hpc.settings.cluster("pku-wmsk1")
    assert cluster.supports_mem is True
    hpc.cluster.refuse_mem = True
    structure = add_structure(service, water_xyz, "water")
    plan = service.create_plan(
        name="mem adapt",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wmsk1",
        username="demo",
    )
    run = await submit_approved(service, plan)
    assert run.job_id, run.last_error
    assert run.state is not RunState.SUBMIT_UNVERIFIED
    assert hpc.settings.cluster("pku-wmsk1").supports_mem is False
    script = (hpc.store.abspath(run.local_dir) / "run.sbatch").read_text(encoding="utf-8")
    assert "#SBATCH --mem" not in script
    assert "#SBATCH -n 2" in script
    assert len(hpc.cluster.jobs) == 1


async def test_mem_disabled_cluster_without_directive_submits_directly(hpc, water_xyz):
    service = hpc.service
    hpc.cluster.refuse_mem = True
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "wm1 sp", TaskKind.SINGLE_POINT)
    run = await submit_approved(service, plan)
    assert run.job_id, run.last_error


async def test_two_conformers_compare_gibbs(hpc):
    service = hpc.service
    anti = add_structure(service, butane_xyz("anti"), "butane anti")
    gauche = add_structure(service, butane_xyz("gauche"), "butane gauche")
    assert rmsd(anti.atoms, gauche.atoms) > 0.2
    runs = []
    for structure in (anti, gauche):
        plan = make_plan(service, structure, structure.name, TaskKind.OPT_FREQ, nproc=4)
        run = await submit_approved(service, plan)
        runs.append(await complete_run(service, run))
    for run in runs:
        await service.sync(run)
        report = service.parse(run)
        assert report.job is not None and report.job.normal_termination
        assert not report.job.imaginary_frequencies
        assert run.science_state is ScienceState.PASSED
    result = service.compare([run.id for run in runs])
    assert result.comparable, result.issues
    assert result.delta_g_kcal == pytest.approx(1.44, abs=0.15)
    assert result.entries[1].relative_gibbs_kcal == pytest.approx(result.delta_g_kcal)


async def test_same_conformer_is_flagged(hpc):
    service = hpc.service
    anti = add_structure(service, butane_xyz("anti"), "anti")
    gauche = add_structure(service, butane_xyz("gauche"), "gauche")
    hpc.cluster.forced_geometry = anti.atoms
    hpc.cluster.emulator_defaults = {"same_geometry": True}
    runs = []
    for structure in (anti, gauche):
        plan = make_plan(service, structure, structure.name, TaskKind.OPT_FREQ, nproc=4)
        run = await submit_approved(service, plan)
        runs.append(await complete_run(service, run))
    for run in runs:
        await service.sync(run)
        service.parse(run)
    result = service.compare([run.id for run in runs])
    assert not result.comparable
    assert any("同一构象" in issue for issue in result.issues)


async def test_frequency_failure_blocks_free_energy_ranking(hpc):
    service = hpc.service
    hpc.cluster.emulator_defaults = {"fail": "freq"}
    structure = add_structure(service, water_xyz_text(), "water")
    plan = make_plan(service, structure, "freq fail", TaskKind.OPT_FREQ)
    run = await submit_approved(service, plan)
    run = await complete_run(service, run)
    assert run.state in (RunState.FAILED, RunState.COMPLETED)
    await service.sync(run)
    report = service.parse(run)
    assert report.terminated == "error"
    assert run.science_state is ScienceState.FAILED


async def test_sync_uses_login_node_only(hpc, water_xyz, monkeypatch):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "fallback", TaskKind.SINGLE_POINT)
    run = await complete_run(service, await submit_approved(service, plan))

    async def broken(*args, **kwargs):
        raise WorkflowError("数据节点不可用")

    monkeypatch.setattr(hpc.manager, "get_data", broken)
    records = await service.sync(run)
    assert any(record.role == "log" for record in records)


async def test_download_resume_uses_partial_file(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "resume", TaskKind.SINGLE_POINT)
    run = await complete_run(service, await submit_approved(service, plan))
    login = await hpc.manager.get_login("pku-wm1", "demo")
    sftp = await login.sftp()
    remote = posixpath.join(run.remote_dir, "gaussian.log")
    data = await sftp.read_bytes(remote)
    info = await sftp.stat(remote)
    local = hpc.tmp_path / "resume" / "gaussian.log"
    local.parent.mkdir(parents=True)
    part = local.with_suffix(".log.part")
    part.write_bytes(data[:100])
    meta = part.with_suffix(".part.json")
    meta.write_text(
        json.dumps({"remote_path": remote, "remote_size": info.size, "remote_mtime": info.mtime}),
        encoding="utf-8",
    )
    size, checksum = await files.download_file(login, remote, local)
    assert size == len(data)
    assert local.read_bytes() == data
    assert not part.exists()


async def test_cancel_pending_job(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = make_plan(service, structure, "cancel", TaskKind.SINGLE_POINT)
    run = await submit_approved(service, plan)
    assert await service.cancel(run)
    assert run.state is RunState.CANCELLED


async def test_environment_missing_blocks_submit(hpc, water_xyz):
    service = hpc.service
    structure = add_structure(service, water_xyz, "water")
    plan = service.create_plan(
        name="student",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:10:00"),
        cluster_id="pku-wm1",
        username="student",
    )
    preview = service.preview(plan.id)
    service.approve(plan.id, preview.snapshot_hash)
    with pytest.raises(WorkflowError) as exc:
        await service.submit(plan.id, preview.snapshot_hash)
    assert "Gaussian" in str(exc.value)
