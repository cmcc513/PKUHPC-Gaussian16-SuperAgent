"""Build the offline sample project."""

from __future__ import annotations

from pathlib import Path

from .billing import estimate_cost
from .domain.models import (
    GaussianOptions,
    GaussianStage,
    PlanRevision,
    ResourceRequest,
    RunRecord,
    RunState,
    ScienceState,
    TaskKind,
    new_id,
    sha256_text,
    utcnow,
)
from .gaussian import compare as science
from .gaussian.emulator import render_gaussian_log
from .gaussian.gjf import describe_job, parse_structure
from .gaussian.input_builder import build_input
from .gaussian.parser import parse_gaussian_log
from .paths import resource_root, sample_project_dir
from .report import render_markdown, write_markdown
from .storage.project_store import ProjectStore
from .workflows.service import _observations_from_report


def ensure_sample_project() -> str:
    root = sample_project_dir()
    if (root / "project.sqlite3").exists():
        return str(root)
    store = build_sample_project(root)
    store.close()
    return str(root)


def build_sample_project(root: Path) -> ProjectStore:
    store = ProjectStore.create(root, "正丁烷构象比较（示例）", "离线示例：比较反式与邻位构象的自由能")
    structures = {}
    for conformer, title in (("anti", "butane anti"), ("gauche", "butane gauche")):
        text = (resource_root() / "templates" / f"butane-{conformer}.xyz").read_text(encoding="utf-8")
        structure = parse_structure(text, title)
        structures[conformer] = store.add_structure(
            title,
            structure.source_format,
            structure.source_text,
            structure.atoms,
            structure.charge,
            structure.multiplicity,
            sha256_text(structure.source_text),
        )
    water_text = (resource_root() / "templates" / "water.xyz").read_text(encoding="utf-8")
    water = parse_structure(water_text, "water")
    store.add_structure(
        "water", "xyz", water.source_text, water.atoms, 0, 1, sha256_text(water.source_text)
    )

    runs = []
    reports = {}
    for index, conformer in enumerate(("anti", "gauche"), start=1):
        structure = structures[conformer]
        options = GaussianOptions(
            task_kind=TaskKind.OPT_FREQ,
            method="B3LYP",
            basis="6-31G(d)",
            nproc=4,
            mem="4GB",
            title=f"butane {conformer}",
        )
        resources = ResourceRequest(
            nproc=4, mem="4G", walltime="02:00:00", partition="C064M0256G", qos="normal"
        )
        plan = PlanRevision(
            id=new_id("plan"),
            project_id=store.project.id,
            name=f"{structure.name} · 优化 + 频率",
            revision=1,
            structure_id=structure.id,
            options=options,
            resources=resources,
            # 示例数据挂在默认集群（未名二号）上，这样登录后任务监控里能看到它们；
            # 虚拟模式下连接本身仍然不联网。
            cluster_id="pku-wm2",
            username="demo",
            notes="示例：用同一方法比较反式与邻位构象的相对自由能。",
        )
        plan.snapshot_hash = plan.compute_snapshot_hash(structure.sha256)
        store.add_plan(plan)
        task = store.add_task(plan.id, plan.name)
        _, input_text = build_input(
            options, structure.atoms, chk_name=f"demo-{conformer}", title=plan.name
        )
        log_text = render_gaussian_log(input_text)
        report = parse_gaussian_log(log_text)
        local_rel = f"runs/demo-{conformer}"
        local_dir = store.abspath(local_rel)
        local_dir.mkdir(parents=True, exist_ok=True)
        (local_dir / "input.gjf").write_text(input_text, encoding="utf-8", newline="\n")
        (local_dir / "gaussian.log").write_text(log_text, encoding="utf-8", newline="\n")
        (local_dir / "run.sbatch").write_text(
            "#!/bin/bash\n#SBATCH -J pkuhpc-demo\n"
            "source ~/pkuhpc/g16-16.C.01.env\ng16 < input.gjf > gaussian.log\n",
            encoding="utf-8",
        )
        run = RunRecord(
            id=new_id("run"),
            project_id=store.project.id,
            task_id=task.id,
            plan_id=plan.id,
            attempt=1,
            snapshot_hash=plan.snapshot_hash,
            cluster_id="pku-wm2",
            username="demo",
            job_name=f"pkuhpc-demo-{conformer}",
            remote_dir=f"~/pkuhpc/{store.project.id}/demo-{conformer}",
            local_dir=local_rel,
            state=RunState.COMPLETED,
            job_id=str(9000 + index),
            gaussian_stage=GaussianStage.NORMAL_TERMINATION,
            science_state=ScienceState.PASSED,
            scheduler_raw="COMPLETED",
            created_at=utcnow(),
            updated_at=utcnow(),
            last_seen_at=utcnow(),
            name=f"butane-{conformer}",
            task_type=describe_job(input_text),
            elapsed="01:30:00",
            nproc=4,
            mem="4G",
            partition="C064M0256G",
            qos="normal",
            cost=estimate_cost(
                "pku-wm2",
                partition="C064M0256G",
                qos="normal",
                nproc=4,
                mem="4G",
                seconds=5400,
            ).cost,
        )
        store.add_run(run)
        store.update_run(run)
        store.upsert_file(
            run.id,
            "input",
            f"{local_rel}/input.gjf",
            f"{run.remote_dir}/input.gjf",
            size=len(input_text),
            sha256=sha256_text(input_text),
        )
        store.upsert_file(
            run.id,
            "log",
            f"{local_rel}/gaussian.log",
            f"{run.remote_dir}/gaussian.log",
            size=len(log_text),
            sha256=sha256_text(log_text),
        )
        checks = science.evaluate(
            report, task_kind=options.task_kind, charge=0, multiplicity=1
        )
        for check in checks:
            store.add_check(run.id, check.name, check.state, check.detail)
        store.replace_observations(run.id, _observations_from_report(run, report))
        runs.append(run)
        reports[run.id] = report

    entries = [
        science.entry_from_report(
            reports[run.id],
            run_id=run.id,
            label=store.get_structure(store.get_plan(run.plan_id).structure_id).name,
            log_path=store.abspath(f"{run.local_dir}/gaussian.log").as_posix(),
        )
        for run in runs
    ]
    comparison = science.compare(entries)
    conversation = store.create_conversation("丁烷构象比较")
    store.append_message(
        conversation.id,
        "user",
        "比较正丁烷反式和邻位构象的自由能，用 B3LYP/6-31G(d)。",
    )
    store.append_message(
        conversation.id,
        "assistant",
        "方案：两个构象都用 B3LYP/6-31G(d) 做 opt+freq，气相，298.15 K，4 核 4 GB。"
        "预检通过后会分别提交；只有两个运行都正常终止、无虚频且条件一致时才计算 ΔG。",
    )
    delta_text = (
        f"ΔG = G(邻位) − G(反式) = {comparison.delta_g_kcal:.2f} kcal/mol"
        if comparison.delta_g_kcal is not None
        else "ΔG 不可用"
    )
    store.append_message(
        conversation.id,
        "assistant",
        f"两个示例运行已完成。{delta_text}。\n"
        "反式 run_1：G = {g1:.8f} Eh（gaussian.log 第 {l1} 行）；"
        "邻位 run_2：G = {g2:.8f} Eh（第 {l2} 行）。\n"
        "两个结构都无虚频、正常终止，条件一致，可以比较。".format(
            g1=reports[runs[0].id].job.thermochemistry.sum_electronic_thermal_gibbs_hartree,
            l1=reports[runs[0].id].job.thermochemistry.lines.get("sum_g", 0),
            g2=reports[runs[1].id].job.thermochemistry.sum_electronic_thermal_gibbs_hartree,
            l2=reports[runs[1].id].job.thermochemistry.lines.get("sum_g", 0),
        ),
    )
    method_conversation = store.create_conversation("方法调研")
    store.append_message(
        method_conversation.id,
        "assistant",
        "本示例使用 B3LYP/6-31G(d) 仅为演示。正式研究应确认方法、基组、溶剂模型和色散校正，"
        "并检查频率是否全部为实频；低频软模式要单独复核。",
    )
    report_text = render_markdown(
        project=store.project,
        plan=store.get_plan(runs[0].plan_id),
        structure=store.get_structure(store.get_plan(runs[0].plan_id).structure_id),
        runs=runs,
        reports=reports,
        comparison=comparison,
    )
    write_markdown(store.report_path("示例报告.md"), report_text)
    store.log_event("system", "sample.create", "project", store.project.id, "ok", {"runs": [r.id for r in runs]})
    store.close()
    return ProjectStore.open(root)
