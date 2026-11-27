"""Task names, renaming and task types read from the submitted input file."""

from __future__ import annotations

from pathlib import Path

from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind
from pkuhpc_g16.gaussian.gjf import describe_job, parse_structure

from conftest import complete_run

ROOT = Path(__file__).resolve().parents[1]


def _structure(service):
    text = (ROOT / "examples" / "water.xyz").read_text(encoding="utf-8")
    parsed = parse_structure(text, "water")
    return service.add_structure(
        parsed.name,
        parsed.source_format,
        parsed.source_text,
        parsed.atoms,
        parsed.charge,
        parsed.multiplicity,
    )


def _plan(service, structure, name: str, kind: TaskKind = TaskKind.SINGLE_POINT):
    return service.create_plan(
        name=name,
        structure_id=structure.id,
        options=GaussianOptions(task_kind=kind, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )


def test_describe_job_reads_route_and_modredundant():
    base = "0 1\nH 0 0 0\n"
    assert describe_job(f"#p b3lyp/6-31g(d) sp\n\nt\n\n{base}\n") == "单点"
    assert describe_job(f"#p b3lyp/6-31g(d) opt\n\nt\n\n{base}\n") == "优化"
    assert describe_job(f"#p b3lyp/6-31g(d) opt freq\n\nt\n\n{base}\n") == "优化 + 频率"
    assert describe_job(f"#p b3lyp/6-31g(d) freq\n\nt\n\n{base}\n") == "频率"
    assert describe_job(f"#p b3lyp/6-31g(d) opt=(ts,calcfc) freq\n\nt\n\n{base}\n") == "过渡态优化 + 频率"
    assert describe_job(f"#p b3lyp/6-31g(d) irc=(calcfc)\n\nt\n\n{base}\n") == "IRC"
    assert describe_job(f"#p b3lyp/6-31g(d) td=(nstates=10)\n\nt\n\n{base}\n") == "TD-DFT"
    assert describe_job(f"#p b3lyp/6-31g(d) nmr=giao\n\nt\n\n{base}\n") == "NMR"
    scan = f"#p b3lyp/6-31g(d) opt=modredundant\n\nt\n\n{base}\nD 1 2 3 4 S 10 5.0\n"
    assert describe_job(scan) == "势能面扫描"
    frozen = f"#p b3lyp/6-31g(d) opt=modredundant\n\nt\n\n{base}\nD 1 2 3 4 F\n"
    assert describe_job(frozen) == "限制性优化"
    link1 = f"#p b3lyp/6-31g(d) opt\n\nt\n\n{base}\n--Link1--\n#p b3lyp/6-31g(d) freq\n\nt\n\n{base}\n"
    assert describe_job(link1).startswith("多步")


async def test_submit_names_task_and_reads_type_from_input(hpc):
    service = hpc.service
    structure = _structure(service)
    plan = _plan(service, structure, "water-sp · 优化 + 频率")
    preview = service.preview(plan.id)
    service.approve(plan.id, preview.snapshot_hash)
    run = await service.submit(plan.id, preview.snapshot_hash, approved_by="user")
    try:
        assert run.name == "water-sp"
        assert run.task_type == "单点"
        assert service.store.get_run(run.id).display_name == "water-sp"

        # The display type follows the actual input file, not the plan field.
        input_path = service.store.abspath(f"{run.local_dir}/input.gjf")
        original = input_path.read_text(encoding="utf-8")
        input_path.write_text(
            original.replace("#p B3LYP/6-31G(d) sp", "#p B3LYP/6-31G(d) opt freq"),
            encoding="utf-8",
        )
        assert service.task_type(run) == "优化 + 频率"
        input_path.write_text(original, encoding="utf-8")
    finally:
        await complete_run(service, run)


async def test_rename_run_and_agent_tool(hpc):
    service = hpc.service
    structure = _structure(service)
    plan = _plan(service, structure, "rename-me")
    preview = service.preview(plan.id)
    service.approve(plan.id, preview.snapshot_hash)
    run = await service.submit(plan.id, preview.snapshot_hash, approved_by="user")

    renamed = service.rename_run(run.id, "  水分子   单点  ")
    assert renamed.name == "水分子 单点"

    conversation = hpc.store.create_conversation("tasks")
    actions = []
    context = AgentContext(
        service,
        hpc.settings,
        MemoryCredentialStore(),
        conversation.id,
        "demo",
        ui_action=lambda action, payload: actions.append((action, payload)),
    )
    registry = ToolRegistry(context)
    listed = await registry.execute("list_runs", {})
    assert listed.ok
    assert any(row["name"] == "水分子 单点" for row in listed.data["runs"])
    assert any(row["task_type"] == "单点" for row in listed.data["runs"])

    result = await registry.execute("rename_run", {"run_id": run.id, "name": "watersp-1"})
    assert result.ok
    assert service.store.get_run(run.id).name == "watersp-1"
    assert actions[-1][0] == "focus_panel"
    await complete_run(service, run)
