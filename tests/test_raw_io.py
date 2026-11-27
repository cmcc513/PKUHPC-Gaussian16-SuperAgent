"""Raw Gaussian input revisions and raw output paging for the Agent."""

from __future__ import annotations

from pathlib import Path

from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind
from pkuhpc_g16.gaussian.gjf import parse_structure

from conftest import complete_run

ROOT = Path(__file__).resolve().parents[1]


def _water_structure(service):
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


def _plan(service, structure, name: str = "raw"):
    return service.create_plan(
        name=name,
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )


def _raw_water() -> str:
    return """%chk=raw-water.chk
%nprocshared=2
%mem=2GB
#p B3LYP/6-31G(d) sp int=ultrafine

raw water single point

0 1
O    0.000000    0.000000    0.000000
H    0.000000    0.000000    0.960000
H    0.928000    0.000000   -0.240000
"""


def test_custom_input_supports_scan_and_modredundant(hpc):
    service = hpc.service
    xyz = (ROOT / "examples" / "butane-anti.xyz").read_text(encoding="utf-8")
    structure = parse_structure(xyz, "butane")
    structure = service.add_structure(
        structure.name,
        structure.source_format,
        structure.source_text,
        structure.atoms,
        structure.charge,
        structure.multiplicity,
    )
    plan = _plan(service, structure, "scan")
    coords = "\n".join(xyz.splitlines()[2:])
    raw = f"""%nprocshared=2
%mem=2GB
#p B3LYP/6-31G(d) opt=(modredundant,maxcycles=20) freq int=ultrafine

constrained scan

0 1
{coords}

D 1 2 3 4 S 2 10.0
"""
    revision = service.set_custom_input(plan.id, raw)
    preview = service.preview(revision.id)
    assert revision.options.task_kind is TaskKind.OPT_FREQ
    assert preview.ok, [i.message for i in preview.issues]
    assert "D 1 2 3 4 S 2 10.0" in preview.input_text


def test_custom_input_without_nproc_and_mem_is_blocked(hpc):
    """Every gjf must state CPUs and memory, otherwise Gaussian uses the node defaults."""
    service = hpc.service
    structure = _water_structure(service)
    plan = _plan(service, structure, "missing link0")
    raw = _raw_water().replace("%nprocshared=2\n", "").replace("%mem=2GB\n", "")
    revision = service.set_custom_input(plan.id, raw)
    preview = service.preview(revision.id)
    codes = {issue.code for issue in preview.issues if issue.severity.value == "error"}
    assert {"custom_nproc_missing", "custom_mem_missing"} <= codes
    assert not preview.ok

    fixed = service.set_custom_input(revision.id, _raw_water())
    assert service.preview(fixed.id).ok


def test_custom_input_on_mem_disabled_cluster_does_not_block(hpc):
    service = hpc.service
    structure = _water_structure(service)
    plan = service.create_plan(
        name="wm2 mem",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
        resources=ResourceRequest(
            nproc=2, mem="4G", walltime="00:30:00", partition="C064M0256G"
        ),
        cluster_id="pku-wm2",
        username="demo",
    )
    raw = _raw_water().replace("%mem=2GB", "%mem=16GB")
    revision = service.set_custom_input(plan.id, raw)
    preview = service.preview(revision.id)
    assert preview.ok, [i.message for i in preview.issues]


def test_custom_input_revision_preserves_advanced_text(hpc):
    service = hpc.service
    structure = _water_structure(service)
    plan = _plan(service, structure)
    custom = _raw_water().replace(
        "B3LYP/6-31G(d) sp",
        "B3LYP/genecp sp",
    ) + """
C H O 0
6-31G(d)
****
"""
    revision = service.set_custom_input(plan.id, custom)
    assert revision.id != plan.id
    assert revision.options.custom_input.startswith("%chk=raw-water.chk")
    assert revision.options.basis == "genecp"
    assert revision.options.nproc == 2
    preview = service.preview(revision.id)
    assert preview.ok, [i.message for i in preview.issues]
    assert "C H O 0" in preview.input_text
    assert preview.input_text.endswith("\n\n")


async def test_agent_can_replace_raw_input_and_page_raw_output(hpc):
    service = hpc.service
    structure = _water_structure(service)
    plan = _plan(service, structure)
    service.add_to_batch(plan.id)
    conversation = hpc.store.create_conversation("raw io")
    context = AgentContext(service, hpc.settings, MemoryCredentialStore(), conversation.id, "demo")
    registry = ToolRegistry(context)

    written = await registry.execute("set_plan_input", {"plan_id": plan.id, "input_text": _raw_water()})
    assert written.ok, written.content
    new_plan_id = written.data["plan_id"]
    assert new_plan_id != plan.id
    assert service.batch_plan_ids() == [new_plan_id]

    read_back = await registry.execute("get_plan_input", {"plan_id": new_plan_id})
    assert read_back.ok
    assert read_back.data["custom_input"] is True
    assert "%chk=raw-water.chk" in read_back.data["input_text"]

    preview = service.preview(new_plan_id)
    service.approve(new_plan_id, preview.snapshot_hash)
    run = await service.submit(new_plan_id, preview.snapshot_hash, approved_by="user")
    run = await complete_run(service, run)
    await service.sync(run)

    read_output = await registry.execute(
        "read_run_file",
        {"run_id": run.id, "role": "log", "start_line": 1, "max_lines": 5},
    )
    assert read_output.ok, read_output.content
    assert read_output.data["end_line"] == 5
    assert "1:" in read_output.content
