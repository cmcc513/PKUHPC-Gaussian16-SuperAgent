"""MultiwfnService and the six agent tools, driven by the fake binary."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.multiwfn import locator
from pkuhpc_g16.multiwfn.service import SCHEME_RECIPES, MultiwfnError, MultiwfnService
from pkuhpc_g16.remote.virtual import synthetic_fchk

FIXTURES = Path(__file__).parent / "fixtures" / "multiwfn"
FAKE_EXE = FIXTURES / "fake_multiwfn.py"


@pytest.fixture
def fake_multiwfn(hpc, monkeypatch, tmp_path):
    """A configured Multiwfn that never leaves the machine."""
    hpc.settings.multiwfn.enabled = True
    hpc.settings.multiwfn.exe_path = str(FAKE_EXE)

    def fake_probe(config, *, timeout=10.0, use_cache=True):
        if not config.enabled:
            return locator.MultiwfnInfo(enabled=False, error="not_enabled", detail="未启用 Multiwfn")
        return locator.MultiwfnInfo(
            enabled=True,
            exe_path=str(config.exe_path or FAKE_EXE),
            version="2026.11.29",
            dll_ok=True,
            error="ok",
            nthreads=config.nthreads,
        )

    monkeypatch.setattr(locator, "probe", fake_probe)

    from pkuhpc_g16.multiwfn import service as service_module

    original = service_module.run_recipe

    def run_with_launcher(*args, **kwargs):
        kwargs.setdefault("launcher", [sys.executable])
        return original(*args, **kwargs)

    monkeypatch.setattr(service_module, "run_recipe", run_with_launcher)
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "orbitals")
    return tmp_path


def attach_multiwfn(hpc, exe: Path = FAKE_EXE) -> MultiwfnService:
    hpc.settings.multiwfn.enabled = True
    hpc.settings.multiwfn.exe_path = str(exe)
    return MultiwfnService(hpc.settings, hpc.service)


def write_fchk(tmp_path: Path, charge: int = 0) -> Path:
    gjf = (
        f"%chk=t.chk\n%nprocshared=2\n%mem=2GB\n#p B3LYP/6-31G(d) sp\n\nt\n\n"
        f"{charge} 1\nO 0.0 0.0 0.0\nH 0.757 0.586 0.0\nH -0.757 0.586 0.0\n\n"
    )
    target = tmp_path / "local.fchk"
    target.write_text(synthetic_fchk("#emulated checkpoint\n" + gjf), encoding="utf-8")
    return target


async def test_orbitals_analysis_records_call_and_images(hpc, fake_multiwfn):
    service = attach_multiwfn(hpc)
    fchk = write_fchk(fake_multiwfn)
    result = await service.analyze(
        "orbitals.cube", fchk_path=str(fchk), params={"orbitals": "HOMO,LUMO", "quality": "low"}
    )
    assert result.call.status == "ok", result.call.error
    assert [item["label"] for item in result.data["cubes"]] == ["HOMO", "LUMO"]
    assert result.data["gap"] == pytest.approx(0.67, abs=1e-6)
    assert len(result.images) == 2
    for image in result.images:
        assert (hpc.service.store.root / image).exists()
    assert service.history()[0].id == result.call.id
    payload = service.read_output(result.call.id, 1, 5)
    assert payload["total_lines"] > 5


async def test_qtaim_analysis_enforces_nuclear_cp_count(hpc, fake_multiwfn, monkeypatch):
    service = attach_multiwfn(hpc)
    fchk = write_fchk(fake_multiwfn)
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "qtaim")
    result = await service.analyze("qtaim.topology", fchk_path=str(fchk))
    assert result.call.status == "ok", result.call.error
    assert result.data["nuclear_cps"] == 3
    assert len(result.data["bcp"]) == 2
    assert result.data["bcp"][0]["rho"] == pytest.approx(0.25)
    assert result.images and result.images[0].endswith("qtaim.png")


async def test_charge_analysis_and_sum_invariant(hpc, fake_multiwfn, monkeypatch):
    service = attach_multiwfn(hpc)
    fchk = write_fchk(fake_multiwfn)
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "charges")
    result = await service.analyze("charges.mulliken", fchk_path=str(fchk))
    assert result.call.status == "ok", result.call.error
    assert len(result.data["atoms"]) == 3
    assert "校验通过" in " ".join(result.notes)

    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "charges_bad")
    bad = await service.analyze("charges.mulliken", fchk_path=str(fchk))
    assert bad.call.status == "failed"
    assert "总电荷" in bad.call.error


async def test_charge_scheme_mapping(hpc, fake_multiwfn):
    service = attach_multiwfn(hpc)
    assert service.recipe_for_scheme("hirshfeld").id == "charges.hirshfeld"
    assert SCHEME_RECIPES["mulliken"] == "charges.mulliken"
    with pytest.raises(MultiwfnError):
        service.recipe_for_scheme("npa")


async def test_gate_raises_before_any_work(hpc):
    hpc.settings.multiwfn.enabled = False
    service = MultiwfnService(hpc.settings, hpc.service)
    with pytest.raises(locator.MultiwfnUnavailable) as excinfo:
        await service.analyze("orbitals.cube", fchk_path=str(write_fchk(Path(hpc.tmp_path))))
    assert excinfo.value.category == "multiwfn_unavailable"


async def test_draft_or_unknown_recipe_is_refused(hpc, fake_multiwfn):
    service = attach_multiwfn(hpc)
    with pytest.raises(MultiwfnError, match="尚未启用"):
        service.recipe("dos.spectrum")


async def test_run_id_requires_downloaded_fchk(hpc, fake_multiwfn):
    service = attach_multiwfn(hpc)
    run = await submit_water(hpc)
    with pytest.raises(MultiwfnError, match="还没有本地 fchk"):
        service.resolve_input(run_id=run.id)


async def submit_water(hpc):
    xyz = (Path("examples") / "water.xyz").read_text(encoding="utf-8")
    parsed = parse_structure(xyz, "water")
    structure = hpc.service.add_structure(
        parsed.name, parsed.source_format, parsed.source_text, parsed.atoms, parsed.charge, parsed.multiplicity
    )
    plan = hpc.service.create_plan(
        name="water",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB", title="water"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = hpc.service.preview(plan.id)
    hpc.service.approve(plan.id, preview.snapshot_hash)
    run = await hpc.service.submit(plan.id, preview.snapshot_hash)
    for _ in range(6):
        run = await hpc.service.refresh(run)
        if run.state.terminal:
            break
    return run


async def test_prepare_fchk_then_analyse_the_run(hpc, fake_multiwfn, monkeypatch):
    service = attach_multiwfn(hpc)
    run = await submit_water(hpc)
    record = await hpc.service.prepare_fchk(run)
    assert record.size > 0 and record.sha256
    again = await hpc.service.prepare_fchk(run)
    assert again.id == record.id
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "charges")
    result = await service.analyze("charges.mulliken", run_id=run.id)
    assert result.call.status == "ok"
    observations = [item.quantity for item in hpc.store.list_observations(run.id)]
    assert any(name.startswith("multiwfn.charges") for name in observations)


async def test_prepare_fchk_rejects_a_run_without_chk(hpc):
    from pkuhpc_g16.workflows.service import WorkflowError

    run = await submit_water(hpc)
    input_path = hpc.service.store.abspath(f"{run.local_dir}/input.gjf")
    text = input_path.read_text(encoding="utf-8")
    input_path.write_text("\n".join(line for line in text.splitlines() if not line.startswith("%chk")), encoding="utf-8")
    with pytest.raises(WorkflowError, match="%chk"):
        await hpc.service.prepare_fchk(run)


# -- agent tools ----------------------------------------------------------
async def test_tools_report_status_and_setup_gate(hpc, fake_multiwfn):
    context = AgentContext(service=hpc.service, settings=hpc.settings, credentials=None)
    registry = ToolRegistry(context)
    ok = await registry.execute("multiwfn_status", {})
    assert ok.ok and "2026.11.29" in ok.content
    assert ok.data["charge_schemes"] == sorted(SCHEME_RECIPES)
    hpc.settings.multiwfn.enabled = False
    blocked = await registry.execute("multiwfn_qtaim", {"fchk_path": str(write_fchk(fake_multiwfn))})
    assert blocked.ok is False
    assert blocked.data["requires_setup"] is True
    assert locator.UNAVAILABLE_TEXT in blocked.content


async def test_tools_need_run_or_path(hpc, fake_multiwfn):
    context = AgentContext(service=hpc.service, settings=hpc.settings, credentials=None)
    registry = ToolRegistry(context)
    missing = await registry.execute("multiwfn_orbitals", {})
    assert missing.ok is False and missing.data["requires_input"] is True


async def test_tools_run_all_three_analyses(hpc, fake_multiwfn, monkeypatch):
    context = AgentContext(service=hpc.service, settings=hpc.settings, credentials=None)
    registry = ToolRegistry(context)
    fchk = write_fchk(fake_multiwfn)
    orbitals = await registry.execute(
        "multiwfn_orbitals", {"fchk_path": str(fchk), "orbitals": "HOMO,LUMO", "quality": "low"}
    )
    assert orbitals.ok, orbitals.content
    assert orbitals.data["cubes"][0]["label"] == "HOMO"
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "qtaim")
    qtaim = await registry.execute("multiwfn_qtaim", {"fchk_path": str(fchk)})
    assert qtaim.ok, qtaim.content
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", "hirshfeld")
    charges = await registry.execute("multiwfn_charges", {"fchk_path": str(fchk), "scheme": "hirshfeld"})
    assert charges.ok, charges.content
    read = await registry.execute(
        "multiwfn_read_output", {"call_id": charges.data["call_id"], "start_line": 1, "max_lines": 3}
    )
    assert read.ok and read.data["total_lines"] >= 1


async def test_prepare_fchk_tool_reports_size(hpc, fake_multiwfn):
    context = AgentContext(service=hpc.service, settings=hpc.settings, credentials=None)
    registry = ToolRegistry(context)
    run = await submit_water(hpc)
    result = await registry.execute("prepare_fchk", {"run_id": run.id})
    assert result.ok, result.content
    assert result.data["size"] > 0 and result.data["sha256"]
    assert Path(result.data["fchk_path"]).exists()
    other = await registry.execute("prepare_fchk", {})
    assert other.ok is False


async def test_unknown_charge_scheme_is_rejected(hpc, fake_multiwfn):
    context = AgentContext(service=hpc.service, settings=hpc.settings, credentials=None)
    registry = ToolRegistry(context)
    result = await registry.execute("multiwfn_charges", {"fchk_path": str(write_fchk(fake_multiwfn)), "scheme": "npa"})
    assert result.ok is False
    assert "暂不支持" in result.content or "只能" in result.content or "enum" in result.content.lower()
