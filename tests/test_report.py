"""Report generation checks."""

from __future__ import annotations

from pathlib import Path

from pkuhpc_g16.domain.models import (
    GaussianOptions,
    PlanRevision,
    Project,
    ResourceRequest,
    RunRecord,
    RunState,
    TaskKind,
)
from pkuhpc_g16.gaussian import compare as science
from pkuhpc_g16.gaussian.emulator import render_gaussian_log
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.gaussian.input_builder import build_input
from pkuhpc_g16.gaussian.parser import parse_gaussian_log
from pkuhpc_g16.report import render_markdown, write_csv, write_markdown

ROOT = Path(__file__).resolve().parents[1]


def _case(conformer: str):
    structure = parse_structure((ROOT / "examples" / f"butane-{conformer}.xyz").read_text(encoding="utf-8"))
    options = GaussianOptions(task_kind=TaskKind.OPT_FREQ, nproc=2, mem="2GB")
    _, text = build_input(options, structure.atoms, chk_name=conformer)
    log = render_gaussian_log(text)
    report = parse_gaussian_log(log)
    return structure, options, report


def test_markdown_contains_delta_g_and_evidence(tmp_path):
    anti_structure, options, anti = _case("anti")
    gauche_structure, _, gauche = _case("gauche")
    entries = [
        science.entry_from_report(anti, run_id="run_a", label="anti", log_path="runs/a/gaussian.log"),
        science.entry_from_report(gauche, run_id="run_b", label="gauche", log_path="runs/b/gaussian.log"),
    ]
    result = science.compare(entries)
    project = Project("prj", "测试项目", str(tmp_path))
    plan = PlanRevision(
        id="p",
        project_id="prj",
        name="丁烷",
        revision=2,
        structure_id="s",
        options=options,
        resources=ResourceRequest(nproc=2, mem="4G", walltime="01:00:00"),
        snapshot_hash="abc123",
        notes="测试假设",
    )
    runs = [
        RunRecord(
            id="run_a",
            project_id="prj",
            task_id="t1",
            plan_id="p",
            attempt=1,
            snapshot_hash="abc",
            cluster_id="virtual",
            username="demo",
            job_name="a",
            remote_dir="~/a",
            local_dir="runs/a",
            state=RunState.COMPLETED,
            job_id="1",
        ),
        RunRecord(
            id="run_b",
            project_id="prj",
            task_id="t2",
            plan_id="p",
            attempt=1,
            snapshot_hash="abc",
            cluster_id="virtual",
            username="demo",
            job_name="b",
            remote_dir="~/b",
            local_dir="runs/b",
            state=RunState.COMPLETED,
            job_id="2",
        ),
    ]
    text = render_markdown(
        project=project,
        plan=plan,
        structure=anti_structure,
        runs=runs,
        reports={"run_a": anti, "run_b": gauche},
        comparison=result,
    )
    assert "ΔG = G(B) − G(A)" in text
    assert "kcal/mol" in text
    assert "日志第" in text
    assert "abc123" in text
    assert "测试假设" in text
    path = write_markdown(tmp_path / "report.md", text)
    assert path.exists() and path.stat().st_size > 500
    csv_path = write_csv(tmp_path / "data.csv", result)
    assert csv_path.exists()
    assert "relative_G_kcal_per_mol" in csv_path.read_text(encoding="utf-8-sig")
