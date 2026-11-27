"""Input building and preflight checks."""

from __future__ import annotations

import pytest

from pkuhpc_g16.domain.models import (
    ClusterConfig,
    ClusterNode,
    GaussianOptions,
    NodeRole,
    PlanRevision,
    ResourceRequest,
    Structure,
    TaskKind,
    Atom,
)
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.gaussian.input_builder import (
    InputBuildError,
    build_input,
    build_route,
    preflight,
)
from pkuhpc_g16.settings import default_clusters


def mem_cluster() -> ClusterConfig:
    """A cluster that still writes ``#SBATCH --mem`` (未名一号 refuses it)."""
    return ClusterConfig(
        id="demo-mem",
        name="演示集群",
        login=ClusterNode(host="demo", role=NodeRole.LOGIN),
        supports_mem=True,
    )


WATER = [
    Atom("O", 0.0, 0.0, 0.1173),
    Atom("H", 0.0, 0.7572, -0.4692),
    Atom("H", 0.0, -0.7572, -0.4692),
]


def test_opt_freq_route_contains_expected_keywords():
    route, warnings = build_route(GaussianOptions(task_kind=TaskKind.OPT_FREQ))
    assert route.startswith("#p B3LYP/6-31G(d)")
    assert "opt=(maxcycles=100)" in route
    assert "freq" in route
    assert "int=ultrafine" in route
    assert warnings == []


def test_solvation_and_dispersion():
    options = GaussianOptions(
        task_kind=TaskKind.OPT,
        method="M06-2X",
        basis="6-311+G(d,p)",
        solvent="水",
        solvent_model="smd",
        dispersion="gd3bj",
    )
    route, _ = build_route(options)
    assert "scrf=(smd,solvent=Water)" in route
    assert "em=gd3bj" in route


def test_unknown_solvent_is_rejected_with_actionable_message():
    with pytest.raises(InputBuildError) as exc:
        build_route(GaussianOptions(solvent="unobtainium"))
    assert "extra_route" in str(exc.value)


def test_method_with_space_or_slash_is_rejected():
    with pytest.raises(InputBuildError):
        build_route(GaussianOptions(method="B3LYP D3"))
    with pytest.raises(InputBuildError):
        build_route(GaussianOptions(method="B3LYP/6-31G(d)"))


def test_scan_requires_modredundant():
    with pytest.raises(InputBuildError):
        build_route(GaussianOptions(task_kind=TaskKind.SCAN))
    route, _ = build_route(
        GaussianOptions(task_kind=TaskKind.SCAN, extra_modredundant="B 1 2 S 20 0.05")
    )
    assert "opt=modredundant" in route


def test_custom_route_requires_text():
    with pytest.raises(InputBuildError):
        build_route(GaussianOptions(task_kind=TaskKind.CUSTOM))
    route, _ = build_route(GaussianOptions(task_kind=TaskKind.CUSTOM, custom_route="#p hf/sto-3g"))
    assert route == "#p hf/sto-3g"


def test_input_file_layout():
    options = GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=4, mem="8GB")
    gjf, text = build_input(options, WATER, chk_name="water", title="water sp")
    lines = text.split("\n")
    assert lines[0] == "%chk=water.chk"
    assert "%nprocshared=4" in lines
    assert "%mem=8GB" in lines
    assert lines[4] == "#p B3LYP/6-31G(d) sp int=ultrafine"
    assert lines[6] == "water sp"
    assert lines[8] == "0 1"
    assert len(gjf.atoms) == 3
    assert text.endswith("\n\n")


def test_electron_parity_is_checked():
    structure = Structure("s", "p", "water", "xyz", "", WATER, charge=0, multiplicity=1)
    plan = PlanRevision(
        id="p",
        project_id="prj",
        name="bad spin",
        revision=1,
        structure_id="s",
        options=GaussianOptions(charge=0, multiplicity=2),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:10:00"),
    )
    issues = preflight(plan, structure, default_clusters()[0])
    assert any(i.code == "spin_parity" and i.blocking for i in issues)


def test_memory_below_gaussian_request_is_blocked():
    structure = Structure("s", "p", "water", "xyz", "", WATER, charge=0, multiplicity=1)
    plan = PlanRevision(
        id="p",
        project_id="prj",
        name="mem",
        revision=1,
        structure_id="s",
        options=GaussianOptions(mem="32GB", nproc=2),
        resources=ResourceRequest(nproc=2, mem="8G", walltime="00:10:00"),
    )
    issues = preflight(plan, structure, mem_cluster())
    assert any(i.code == "mem_budget" and i.blocking for i in issues)


def test_gaussian_mem_equal_to_request_has_no_headroom_warning():
    """``--mem`` already adds 25%; comparing the raw form value warned every time."""
    structure = Structure("s", "p", "water", "xyz", "", WATER, charge=0, multiplicity=1)
    plan = PlanRevision(
        id="p",
        project_id="prj",
        name="mem",
        revision=1,
        structure_id="s",
        options=GaussianOptions(mem="10GB", nproc=8),
        resources=ResourceRequest(nproc=8, mem="10GB", walltime="00:10:00"),
    )
    issues = preflight(plan, structure, mem_cluster())
    assert not [i for i in issues if i.code in ("mem_budget", "mem_headroom")]


def test_headroom_warning_still_fires_when_request_is_tight():
    structure = Structure("s", "p", "water", "xyz", "", WATER, charge=0, multiplicity=1)
    plan = PlanRevision(
        id="p",
        project_id="prj",
        name="mem",
        revision=1,
        structure_id="s",
        options=GaussianOptions(mem="10GB", nproc=8),
        resources=ResourceRequest(nproc=8, mem="8GB", walltime="00:10:00"),
    )
    issues = preflight(plan, structure, mem_cluster())
    assert any(i.code == "mem_headroom" for i in issues)


def test_mem_directive_is_skipped_on_clusters_that_refuse_it():
    structure = Structure("s", "p", "water", "xyz", "", WATER, charge=0, multiplicity=1)
    plan = PlanRevision(
        id="p",
        project_id="prj",
        name="mem",
        revision=1,
        structure_id="s",
        options=GaussianOptions(mem="32GB", nproc=2),
        resources=ResourceRequest(nproc=2, mem="8G", walltime="00:10:00"),
        cluster_id="pku-wm1",
    )
    cluster = default_clusters()[0]
    assert cluster.id == "pku-wm1" and cluster.supports_mem is False
    issues = preflight(plan, structure, cluster)
    assert not [i for i in issues if i.code in ("mem_budget", "mem_headroom")]
    assert any(i.code == "mem_disabled" for i in issues)


def test_xyz_roundtrip(water_xyz):
    structure = parse_structure(water_xyz)
    assert len(structure.atoms) == 3
    assert structure.source_format == "xyz"
    assert structure.formula == "H2O"


def test_task_kind_string_from_gui_is_normalised():
    options = GaussianOptions(task_kind="single_point")
    assert options.task_kind is TaskKind.SINGLE_POINT
    assert options.to_dict()["task_kind"] == "single_point"
