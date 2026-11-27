"""Transition-state geometry work: constraint traps, measuring, editing, auditing."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from pkuhpc_g16.agent.prompts import system_prompt
from pkuhpc_g16.agent.tools import AgentContext, ToolRegistry
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.models import Atom, GaussianOptions, ResourceRequest, TaskKind
from pkuhpc_g16.gaussian import geometry
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.gaussian.input_builder import modredundant_issues

from conftest import complete_run

ROOT = Path(__file__).resolve().parents[1]

LOG_WITH_ECHO = """
 Entering Gaussian System
 The following ModRedundant input section has been read:
B 1 2 F                                                                  F
B 2 3 F                                                                  F

 Charge =  0 Multiplicity = 1
 Standard orientation:
 ---------------------------------------------------------------------
 Center     Atomic      Atomic             Coordinates (Angstroms)
 Number     Number       Type             X            Y            Z
 ---------------------------------------------------------------------
      1          6           0   -1.932000   -0.089000   -0.184000
      2          6           0   -0.541000    0.521000   -0.112000
      3          6           0    0.541000   -0.521000   -0.390000
      4          6           0    1.932000    0.089000   -0.318000
 ---------------------------------------------------------------------
 Normal termination of Gaussian 16
"""


def _butane(hpc, name: str = "butane"):
    text = (ROOT / "examples" / "butane-anti.xyz").read_text(encoding="utf-8")
    parsed = parse_structure(text, name)
    return hpc.service.add_structure(
        parsed.name,
        parsed.source_format,
        parsed.source_text,
        parsed.atoms,
        0,
        1,
    )


def _registry(hpc) -> ToolRegistry:
    return ToolRegistry(AgentContext(hpc.service, hpc.settings, MemoryCredentialStore(), "", "demo"))


# -- P0: preflight traps ---------------------------------------------------


def test_numeric_value_with_f_is_blocked():
    atoms = [Atom("C", 0, 0, 0), Atom("C", 0, 0, 1.52)]
    issues = modredundant_issues(["B 1 2 1.35 F"], atoms)
    codes = {issue.code for issue in issues}
    assert "modred_frozen_value" in codes
    message = next(issue.message for issue in issues if issue.code == "modred_frozen_value")
    assert "1.3500" in message and "B 1 2 F" in message
    assert next(issue for issue in issues if issue.code == "modred_frozen_value").severity.value == "error"


def test_value_free_freeze_is_accepted():
    atoms = [Atom("C", 0, 0, 0), Atom("C", 0, 0, 1.52)]
    assert modredundant_issues(["B 1 2 F"], atoms) == []


def test_frozen_near_linear_angle_is_blocked_and_l_is_allowed():
    linear = [Atom("O", 0, 0, 0), Atom("C", 0, 0, 1.16), Atom("O", 0, 0, 2.32)]
    issues = modredundant_issues(["A 1 2 3 F"], linear)
    assert [issue.code for issue in issues] == ["modred_linear_angle"]
    assert issues[0].severity.value == "error"
    assert "L 1 2 3 F" in issues[0].message
    # the dedicated linear-angle action is the documented workaround
    assert modredundant_issues(["L 1 2 3 F"], linear) == []


def test_a_normal_bond_angle_is_not_flagged():
    water = [Atom("O", 0, 0, 0), Atom("H", 0, 0.757, 0.586), Atom("H", 0, -0.757, 0.586)]
    assert modredundant_issues(["A 1 2 3 F"], water) == []


def test_more_than_four_frozen_coordinates_warns():
    atoms = [Atom("C", 0, 0, 0), Atom("C", 0, 0, 1.52), Atom("C", 0, 1.2, 2.0), Atom("C", 0, 2.4, 1.4)]
    issues = modredundant_issues(["B 1 2 F", "B 2 3 F", "B 3 4 F", "D 1 2 3 4 F", "B 1 3 F"], atoms)
    assert [issue.code for issue in issues] == ["modred_many"]
    assert issues[0].severity.value == "warning"


@pytest.mark.parametrize(
    "constraint",
    ["B 4 13 1.3500 F", "A 1 2 3 F", "B 4 13 S 10 -0.1"],
)
def test_preview_blocks_or_allows_the_right_custom_inputs(hpc, constraint):
    structure = _butane(hpc)
    raw = (
        "%nprocshared=2\n%mem=2GB\n#p b3lyp/6-31g(d) opt=modredundant\n\n"
        "constrained\n\n0 1\n"
        + "\n".join(atom.as_xyz(6) for atom in structure.atoms)
        + f"\n\n{constraint}\n"
    )
    plan = hpc.service.create_plan(
        name="约束",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.OPT, nproc=2, mem="2GB", custom_input=raw),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = hpc.service.preview(plan.id)
    codes = {issue.code for issue in preview.issues}
    if constraint.endswith("F") and constraint.split()[0] == "A":
        # angle 1-2-3 of butane is ~111°, so this one is legitimate
        assert "modred_frozen_value" not in codes
    elif "1.3500" in constraint:
        assert "modred_frozen_value" in codes
        assert preview.ok is False


# -- P1: measure / edit / interpolate / render -----------------------------


async def test_measure_geometry_reports_values_and_contacts(hpc):
    structure = _butane(hpc)
    result = await _registry(hpc).execute(
        "measure_geometry",
        {
            "structure_id": structure.id,
            "bonds": [[1, 2]],
            "angles": [[1, 2, 3]],
            "dihedrals": [[1, 2, 3, 4]],
            "max_contacts": 3,
        },
    )
    assert result.ok, result.content
    values = {row["label"]: row["value"] for row in result.data["measurements"]}
    assert values["bond 1-2"] == pytest.approx(1.5203, abs=0.01)
    assert values["dihedral 1-2-3-4"] == pytest.approx(180.0, abs=0.5)
    assert result.data["contacts"][0]["distance"] < 2.5
    assert "bond 1-2" in result.content


async def test_measure_geometry_rejects_bad_indices(hpc):
    structure = _butane(hpc)
    result = await _registry(hpc).execute("measure_geometry", {"structure_id": structure.id, "bonds": [[1, 99]]})
    assert not result.ok and "超出范围" in result.content


async def test_edit_geometry_sets_bond_and_dihedral(hpc):
    structure = _butane(hpc)
    result = await _registry(hpc).execute(
        "edit_geometry",
        {
            "structure_id": structure.id,
            "name": "ts-guess",
            "edits": [
                {"kind": "bond", "atoms": [1, 2], "value": 1.42},
                {"kind": "dihedral", "atoms": [1, 2, 3, 4], "value": 90.0},
            ],
        },
    )
    assert result.ok, result.content
    edited = hpc.store.get_structure(result.data["structure_id"])
    assert edited.name == "ts-guess"
    assert geometry.bond_length(edited.atoms[0], edited.atoms[1]) == pytest.approx(1.42, abs=1e-6)
    assert geometry.dihedral_angle(*edited.atoms[:4]) == pytest.approx(90.0, abs=0.01)
    # the original structure is untouched
    original = hpc.store.get_structure(structure.id)
    assert geometry.bond_length(original.atoms[0], original.atoms[1]) == pytest.approx(1.5203, abs=0.01)


async def test_edit_geometry_carries_a_fragment(hpc):
    structure = _butane(hpc)
    result = await _registry(hpc).execute(
        "edit_geometry",
        {
            "structure_id": structure.id,
            "edits": [{"kind": "translate", "atoms": [4], "vector": [0.0, 0.0, 0.3], "carry": [12, 13, 14]}],
        },
    )
    assert result.ok, result.content
    edited = hpc.store.get_structure(result.data["structure_id"])
    assert edited.atoms[3].z == pytest.approx(structure.atoms[3].z + 0.3, abs=1e-6)
    assert edited.atoms[12].z == pytest.approx(structure.atoms[12].z + 0.3, abs=1e-6)
    assert edited.atoms[0].z == pytest.approx(structure.atoms[0].z, abs=1e-9)


def test_set_dihedral_moves_the_whole_terminal_fragment():
    atoms = parse_structure((ROOT / "examples" / "butane-anti.xyz").read_text(encoding="utf-8"), "anti").atoms
    assert geometry.bonded_fragment(atoms, 4, exclude=[3]) == [4, 12, 13, 14]
    moved, before, after = geometry.set_dihedral(atoms, 1, 2, 3, 4, 120.0)
    assert before == pytest.approx(180.0, abs=0.5)
    assert after == pytest.approx(120.0, abs=0.01)
    # the methyl group rotated rigidly: every C4–H and the C3–C4 bond is unchanged
    for atom in (11, 12, 13):
        assert geometry.bond_length(moved[3], moved[atom]) == pytest.approx(
            geometry.bond_length(atoms[3], atoms[atom]), abs=1e-6
        )
    assert geometry.bond_length(moved[2], moved[3]) == pytest.approx(
        geometry.bond_length(atoms[2], atoms[3]), abs=1e-6
    )


def test_set_dihedral_can_move_only_the_terminal_atom():
    atoms = parse_structure((ROOT / "examples" / "butane-anti.xyz").read_text(encoding="utf-8"), "anti").atoms
    moved, _before, after = geometry.set_dihedral(
        atoms, 1, 2, 3, 4, 120.0, auto_fragment=False
    )
    assert after == pytest.approx(120.0, abs=0.01)
    # without the fragment the C4–H bonds are left behind (what the flag is for)
    assert geometry.bond_length(moved[3], moved[11]) != pytest.approx(
        geometry.bond_length(atoms[3], atoms[11]), abs=1e-3
    )


async def test_edit_geometry_keeps_fragments_intact(hpc):
    structure = _butane(hpc)
    result = await _registry(hpc).execute(
        "edit_geometry",
        {"structure_id": structure.id, "edits": [{"kind": "dihedral", "atoms": [1, 2, 3, 4], "value": 120.0}]},
    )
    assert result.ok, result.content
    edited = hpc.store.get_structure(result.data["structure_id"])
    for atom in (11, 12, 13):
        assert geometry.bond_length(edited.atoms[3], edited.atoms[atom]) == pytest.approx(
            geometry.bond_length(structure.atoms[3], structure.atoms[atom]), abs=1e-6
        )


async def test_edit_geometry_reports_bad_edits(hpc):
    structure = _butane(hpc)
    registry = _registry(hpc)
    missing_value = await registry.execute(
        "edit_geometry", {"structure_id": structure.id, "edits": [{"kind": "bond", "atoms": [1, 2]}]}
    )
    assert not missing_value.ok and "参数有误" in missing_value.content

    unknown = await registry.execute(
        "edit_geometry", {"structure_id": structure.id, "edits": [{"kind": "stretch", "atoms": [1, 2]}]}
    )
    assert not unknown.ok and "不支持的编辑类型" in unknown.content


async def test_interpolate_path_creates_candidates(hpc):
    structure = _butane(hpc)
    product = hpc.service.add_structure(
        "gauche",
        "xyz",
        "",
        geometry.set_dihedral(structure.atoms, 1, 2, 3, 4, 60.0)[0],
        0,
        1,
    )
    result = await _registry(hpc).execute(
        "interpolate_path",
        {"reactant_structure_id": structure.id, "product_structure_id": product.id, "fractions": [0.4, 0.6]},
    )
    assert result.ok, result.content
    assert len(result.data["created"]) == 2
    for item in result.data["created"]:
        created = hpc.store.get_structure(item["structure_id"])
        assert len(created.atoms) == len(structure.atoms)
        assert item["max_displacement"] > 0


async def test_interpolate_path_flags_a_collapsed_path(hpc):
    structure = _butane(hpc)
    flipped = hpc.service.add_structure(
        "flipped", "xyz", "", geometry.set_dihedral(structure.atoms, 1, 2, 3, 4, 0.0)[0], 0, 1
    )
    result = await _registry(hpc).execute(
        "interpolate_path",
        {"reactant_structure_id": structure.id, "product_structure_id": flipped.id, "fractions": [0.5]},
    )
    assert not result.ok
    assert "塌缩" in result.content


async def test_interpolate_path_needs_matching_atom_counts(hpc):
    structure = _butane(hpc)
    water = parse_structure((ROOT / "examples" / "water.xyz").read_text(encoding="utf-8"), "water")
    other = hpc.service.add_structure("water", "xyz", water.source_text, water.atoms, 0, 1)
    result = await _registry(hpc).execute(
        "interpolate_path", {"reactant_structure_id": structure.id, "product_structure_id": other.id}
    )
    assert not result.ok and "原子数不一致" in result.content


async def test_render_structure_writes_a_png_and_shows_it(hpc):
    structure = _butane(hpc)
    result = await _registry(hpc).execute(
        "render_structure",
        {"structure_id": structure.id, "title": "TS 初猜", "highlights": [[1, 2]], "labels": [1, 2, 3, 4],
         "file_name": "ts-shape"},
    )
    assert result.ok, result.content
    relative = result.data["relative_images"][0]
    assert relative == "plots/ts-shape.png"
    data = hpc.store.abspath(relative).read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")


# -- P0: audit -------------------------------------------------------------


def test_parse_echoed_section_reads_the_log_block():
    echoed = geometry.parse_echoed_section(LOG_WITH_ECHO)
    assert [(item.action, item.atoms, item.frozen) for item in echoed] == [
        ("B", (1, 2), True),
        ("B", (2, 3), True),
    ]


def test_compare_constraints_flags_a_dropped_freeze():
    requested = geometry.parse_modredundant(["B 1 2 F", "B 2 3 F"])
    echoed = geometry.parse_modredundant(["B 1 2", "B 2 3 F"])
    atoms = geometry.last_orientation_atoms(LOG_WITH_ECHO)
    rows = geometry.compare_constraints(requested, echoed, atoms)
    assert rows[0]["ok"] is False
    assert any("F 没有出现在回显里" in issue for issue in rows[0]["issues"])
    assert rows[1]["ok"] is True


def test_compare_constraints_flags_an_unsatisfied_target():
    requested = geometry.parse_modredundant(["B 1 2 1.40 F"])
    echoed = geometry.parse_modredundant(["B 1 2 1.40 F"])
    atoms = geometry.last_orientation_atoms(LOG_WITH_ECHO)
    rows = geometry.compare_constraints(requested, echoed, atoms)
    assert rows[0]["ok"] is False
    assert any("最终几何" in issue for issue in rows[0]["issues"])


def test_compare_constraints_flags_extra_echo_lines():
    requested = geometry.parse_modredundant(["B 1 2 F"])
    echoed = geometry.parse_modredundant(["B 1 2 F", "B 2 3 F"])
    atoms = geometry.last_orientation_atoms(LOG_WITH_ECHO)
    rows = geometry.compare_constraints(requested, echoed, atoms)
    assert rows[-1]["ok"] is False
    assert "多出 1 行" in rows[-1]["issues"][0]


async def test_audit_constraints_reads_a_synced_run(hpc):
    structure = _butane(hpc)
    raw = (
        "%nprocshared=2\n%mem=2GB\n#p b3lyp/6-31g(d) opt=modredundant\n\n"
        "constrained\n\n0 1\n"
        + "\n".join(atom.as_xyz(6) for atom in structure.atoms)
        + "\n\nB 1 2 F\n"
    )
    plan = hpc.service.create_plan(
        name="约束优化",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.OPT, nproc=2, mem="2GB", custom_input=raw),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = hpc.service.preview(plan.id)
    assert preview.ok, [issue.message for issue in preview.issues]
    hpc.service.approve(plan.id, preview.snapshot_hash)
    run = await hpc.service.submit(plan.id, preview.snapshot_hash, approved_by="user")
    run = await complete_run(hpc.service, run)
    await hpc.service.sync(run)

    result = await _registry(hpc).execute("audit_constraints", {"run_id": run.id})
    assert result.ok, result.content
    assert result.data["requested"] == 1
    assert result.data["echoed"] == 1
    assert "B 1 2 F" in result.content


async def test_audit_constraints_explains_a_run_without_constraints(hpc):
    structure = _butane(hpc)
    plan = hpc.service.create_plan(
        name="普通优化",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.OPT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = hpc.service.preview(plan.id)
    hpc.service.approve(plan.id, preview.snapshot_hash)
    run = await hpc.service.submit(plan.id, preview.snapshot_hash, approved_by="user")
    run = await complete_run(hpc.service, run)
    await hpc.service.sync(run)
    result = await _registry(hpc).execute("audit_constraints", {"run_id": run.id})
    assert result.ok
    assert "没有 ModRedundant 约束" in result.content


async def test_audit_constraints_requires_a_log(hpc):
    structure = _butane(hpc)
    plan = hpc.service.create_plan(
        name="未同步",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.OPT, nproc=2, mem="2GB"),
        resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
        cluster_id="pku-wm1",
        username="demo",
    )
    preview = hpc.service.preview(plan.id)
    hpc.service.approve(plan.id, preview.snapshot_hash)
    run = await hpc.service.submit(plan.id, preview.snapshot_hash, approved_by="user")
    result = await _registry(hpc).execute("audit_constraints", {"run_id": run.id})
    assert not result.ok and "先 sync_run" in result.content


# -- prompts and registration ---------------------------------------------


def test_prompt_states_the_three_constraint_rules_and_tools():
    text = system_prompt(autonomy="manual")
    assert "不要冻结接近 180° 的键角" in text
    assert "B 4 13 1.35 F" in text
    assert "不超过 4 个" in text
    assert "预测卡" in text
    assert "半经验" in text and "PM7" in text
    for tool in ("measure_geometry", "edit_geometry", "interpolate_path", "render_structure", "audit_constraints"):
        assert tool in text


def test_geometry_tools_are_registered(hpc):
    names = {spec.name for spec in _registry(hpc).specs()}
    assert {
        "measure_geometry",
        "edit_geometry",
        "interpolate_path",
        "render_structure",
        "audit_constraints",
    } <= names


def test_math_functions_are_consistent():
    atoms = [Atom("C", 0, 0, 0), Atom("C", 0, 0, 1.5), Atom("O", 1.0, 0, 2.2), Atom("H", 1.2, 0.4, 2.9)]
    assert geometry.bond_length(atoms[0], atoms[1]) == pytest.approx(1.5)
    assert 0 < geometry.bond_angle(atoms[0], atoms[1], atoms[2]) < 180
    assert -180 <= geometry.dihedral_angle(*atoms) <= 180
    # rotating k around the axis perpendicular to i-j-k changes only the angle
    moved, before, after = geometry.set_angle(atoms, 1, 2, 3, 90.0)
    assert after == pytest.approx(90.0, abs=0.01)
    assert geometry.bond_length(moved[2], moved[1]) == pytest.approx(
        geometry.bond_length(atoms[2], atoms[1]), abs=1e-9
    )
