"""Headless acceptance runner for the virtual cluster.

Examples:
    pkuhpc-g16-cli --demo water
    pkuhpc-g16-cli --demo butane --project C:\\tmp\\butane
    pkuhpc-g16-cli --demo install --archive C:\\path\\g16.tbz
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import tarfile
import tempfile
from pathlib import Path
from types import SimpleNamespace

from .domain.models import GaussianOptions, ResourceRequest, TaskKind
from .gaussian.gjf import parse_structure
from .paths import resource_root
from .remote.auth import AuthBroker, ScriptedAuthHandler
from .remote.connections import ConnectionManager
from .remote.virtual import VirtualTransportFactory, reset_virtual_cluster
from .settings import AppSettings
from .storage.project_store import ProjectStore
from .workflows.service import WorkflowService


def _context(project_dir: Path, username: str = "demo", password: str = "pku-demo", otp: str = "123456"):
    cluster = reset_virtual_cluster()
    cluster.pending_ticks = 1
    cluster.running_ticks = 1
    settings = AppSettings()
    settings.virtual_mode = True
    settings.last_cluster_id = "pku-wm1"
    settings.remembered_username = username
    settings.save = lambda *args, **kwargs: None  # type: ignore[assignment]
    store = (
        ProjectStore.open(project_dir)
        if (project_dir / "project.sqlite3").exists()
        else ProjectStore.create(project_dir, project_dir.name or "验收项目")
    )
    handler = ScriptedAuthHandler([password, otp] * 40)
    broker = AuthBroker(handler)
    manager = ConnectionManager(
        settings,
        broker,
        virtual_factory=VirtualTransportFactory(cluster, broker),
    )
    service = WorkflowService(store, settings, manager)
    return SimpleNamespace(
        cluster=cluster,
        store=store,
        settings=settings,
        handler=handler,
        broker=broker,
        manager=manager,
        service=service,
    )


def _add_structure(service: WorkflowService, text: str, name: str):
    structure = parse_structure(text, name)
    return service.add_structure(
        structure.name,
        structure.source_format,
        structure.source_text,
        structure.atoms,
        structure.charge,
        structure.multiplicity,
    )


async def _complete(service: WorkflowService, run, attempts: int = 10):
    for _ in range(attempts):
        run = await service.refresh(run)
        if run.state.terminal:
            return run
    raise RuntimeError(f"作业未在 {attempts} 次刷新内结束：{run.state}")


async def _submit(service: WorkflowService, structure, name: str, kind: TaskKind, nproc: int = 2):
    plan = service.create_plan(
        name=name,
        structure_id=structure.id,
        options=GaussianOptions(task_kind=kind, nproc=nproc, mem="2GB", title=name),
        resources=ResourceRequest(nproc=nproc, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = service.preview(plan.id)
    if not preview.ok:
        raise RuntimeError("预检失败：" + "；".join(i.message for i in preview.blocking_issues))
    service.approve(plan.id, preview.snapshot_hash)
    run = await service.submit(plan.id, preview.snapshot_hash)
    return await _complete(service, run)


async def demo_water(project_dir: Path) -> dict:
    ctx = _context(project_dir)
    text = (resource_root() / "templates" / "water.xyz").read_text(encoding="utf-8")
    structure = _add_structure(ctx.service, text, "water")
    run = await _submit(ctx.service, structure, "water single point", TaskKind.SINGLE_POINT)
    await ctx.service.sync(run)
    report = ctx.service.parse(run)
    job = report.job
    result = {
        "demo": "water",
        "project": str(project_dir),
        "job_id": run.job_id,
        "state": run.state.value,
        "terminated": report.terminated,
        "energy_hartree": job.energy_hartree if job else None,
        "science": run.science_state.value,
    }
    ctx.store.close()
    return result


async def demo_butane(project_dir: Path) -> dict:
    ctx = _context(project_dir)
    runs = []
    for conformer in ("anti", "gauche"):
        text = (resource_root() / "templates" / f"butane-{conformer}.xyz").read_text(encoding="utf-8")
        structure = _add_structure(ctx.service, text, f"butane {conformer}")
        run = await _submit(ctx.service, structure, f"butane {conformer}", TaskKind.OPT_FREQ, 4)
        await ctx.service.sync(run)
        ctx.service.parse(run)
        runs.append(run)
    comparison = ctx.service.compare([run.id for run in runs])
    result = {
        "demo": "butane",
        "project": str(project_dir),
        "runs": [{"job_id": run.job_id, "state": run.state.value, "science": run.science_state.value} for run in runs],
        "comparable": comparison.comparable,
        "delta_g_kcal": comparison.delta_g_kcal,
        "issues": comparison.issues,
        "evidence": [
            {"label": entry.label, "gibbs": entry.gibbs_hartree, "log": entry.log_path, "line": entry.log_line}
            for entry in comparison.entries
        ],
    }
    ctx.store.close()
    return result


def _synthetic_tarball(path: Path) -> Path:
    with tarfile.open(path, "w:bz2") as tar:

        def add(name: str, data: bytes, mode: int = 0o755):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))

        add("g16/g16", b"#!/bin/bash\n# Gaussian 16, Revision C.01\nexit 0\n")
        add(
            "g16/bsd/g16.profile",
            b"GAUSS_EXEDIR=$g16root/g16\nexport GAUSS_EXEDIR\nPATH=$GAUSS_EXEDIR:$PATH\nexport PATH\n",
        )
        add("g16/bsd/install", b"#!/bin/bash\necho installed\n")
    return path


async def demo_install(project_dir: Path, archive: Path | None) -> dict:
    ctx = _context(project_dir, username="student")
    if archive is None:
        archive = _synthetic_tarball(Path(tempfile.mkdtemp()) / "g16.tbz")
        note = "使用模拟安装包（仅虚拟集群）"
    else:
        note = str(archive)
    environment, env_path = await ctx.service.install_gaussian(
        "pku-wm1", "student", archive=archive, install_root="~/g16/16.C.01"
    )
    verification = await ctx.service.verify_gaussian("pku-wm1", "student")
    result = {
        "demo": "install",
        "project": str(project_dir),
        "archive": note,
        "source": environment.source,
        "version": environment.version,
        "root": environment.root,
        "env_file": env_path,
        "verified": verification.ok,
        "job_id": verification.job_id,
        "energy_hartree": verification.energy_hartree,
        "message": verification.message,
    }
    ctx.store.close()
    return result


async def _run(args) -> dict:
    project_dir = Path(args.project) if args.project else Path(tempfile.mkdtemp()) / "pkuhpc-acceptance"
    project_dir.mkdir(parents=True, exist_ok=True)
    if args.demo == "water":
        return await demo_water(project_dir)
    if args.demo == "butane":
        return await demo_butane(project_dir)
    archive = Path(args.archive) if args.archive else None
    return await demo_install(project_dir, archive)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="PKUHPC-Gaussian16-SuperAgent 离线验收")
    parser.add_argument("--demo", choices=["water", "butane", "install"], default="water")
    parser.add_argument("--project", help="项目目录（默认临时目录）")
    parser.add_argument("--archive", help="真实 g16.tbz 路径（install 演示）")
    parser.add_argument("--json", action="store_true", help="只输出 JSON")
    args = parser.parse_args(argv)
    result = asyncio.run(_run(args))
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print("=== PKUHPC-Gaussian16-SuperAgent 离线验收 ===")
        for key, value in result.items():
            print(f"{key}: {value}")
    if result.get("demo") == "water":
        return 0 if result.get("terminated") == "normal" and result.get("energy_hartree") is not None else 1
    if result.get("demo") == "butane":
        return 0 if result.get("comparable") else 1
    return 0 if result.get("verified") else 1


if __name__ == "__main__":
    raise SystemExit(main())
