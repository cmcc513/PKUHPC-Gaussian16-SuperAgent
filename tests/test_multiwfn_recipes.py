"""Recipes, fchk handling and artefact parsing (all offline)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pkuhpc_g16.multiwfn import artifacts, fchk, recipe
from pkuhpc_g16.remote.virtual import synthetic_fchk

FIXTURES = Path(__file__).parent / "fixtures" / "multiwfn"


def write_fchk(tmp_path: Path, charge: int = 0) -> Path:
    gjf = (
        f"%chk=test.chk\n%nprocshared=2\n%mem=2GB\n#p B3LYP/6-31G(d) sp\n\ntitle\n\n"
        f"{charge} 1\nO 0.0 0.0 0.0\nH 0.757 0.586 0.0\nH -0.757 0.586 0.0\n\n"
    )
    target = tmp_path / "input.fchk"
    target.write_text(synthetic_fchk("#emulated checkpoint\n" + gjf), encoding="utf-8")
    return target


# -- recipes --------------------------------------------------------------
def test_bundled_recipes_load_and_render():
    recipes = recipe.load_recipes()
    assert {"orbitals.cube", "qtaim.topology", "charges.mulliken", "charges.hirshfeld"} <= set(recipes)
    rendered = recipes["orbitals.cube"].render_stdin({"orbitals": "20-22", "quality": "medium"})
    assert rendered == ["200", "3", "20-22", "2", "1", "0", "q"]
    assert recipes["qtaim.topology"].render_stdin({})[0:4] == ["2", "2", "3", "4"]


def test_recipe_rejects_unknown_placeholder(tmp_path: Path):
    payload = {
        "id": "bad.recipe",
        "menu": ["1", "{missing}"],
        "outputs": [],
    }
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(recipe.RecipeError, match="未声明的占位符"):
        recipe.load_recipe_file(path)


def test_recipe_rejects_bad_enum_value(tmp_path: Path):
    recipes = recipe.load_recipes()
    with pytest.raises(recipe.RecipeError):
        recipes["orbitals.cube"].render_stdin({"orbitals": "21", "quality": "ultra"})


def test_recipe_token_guard_blocks_menu_injection():
    recipes = recipe.load_recipes()
    with pytest.raises(recipe.RecipeError):
        recipes["orbitals.cube"].render_stdin({"orbitals": "21; rm -rf /", "quality": "low"})


def test_draft_recipes_and_version_gate():
    rec = recipe.Recipe.from_dict(
        {"id": "x", "menu": ["1"], "draft": True, "multiwfn_version_min": "2027.01.01"}
    )
    assert rec.draft is True
    assert rec.check_version("2026.11.29") is False
    assert rec.check_version("2027.02.01") is True


# -- fchk -----------------------------------------------------------------
def test_chk_name_parsing():
    from pkuhpc_g16.gaussian.gjf import chk_name_of

    assert chk_name_of("%chk=water-1.chk\n#p sp") == "water-1.chk"
    assert chk_name_of('%chk="dir/with space/a.chk"') == "a.chk"
    assert chk_name_of(r"%chk=D:\tmp\b.chk") == "b.chk"
    assert chk_name_of("#p B3LYP/6-31G(d) sp") == ""


def test_parse_fchk_and_orbital_labels(tmp_path: Path):
    info = fchk.parse_fchk(write_fchk(tmp_path))
    assert info.natoms == 3
    assert info.nalpha_electrons == 5
    assert info.homo_index == 5
    assert info.label(5) == "HOMO"
    assert info.label(6) == "LUMO"
    assert info.label(4) == "HOMO-1"
    assert info.total_charge == 0


def test_orbital_selection_forms(tmp_path: Path):
    info = fchk.parse_fchk(write_fchk(tmp_path))
    assert fchk.parse_orbital_selection("HOMO,LUMO", info) == [5, 6]
    assert fchk.parse_orbital_selection("h-1,l+1", info) == [4, 7]
    assert fchk.parse_orbital_selection("3-4", info) == [3, 4]
    assert fchk.compress_ranges([3, 4, 5]) == "3-5"
    with pytest.raises(fchk.FchkError):
        fchk.parse_orbital_selection("99", info)


def test_resolve_input_validation(tmp_path: Path):
    good = write_fchk(tmp_path)
    resolved = fchk.resolve_input(fchk_path=str(good))
    assert resolved.source == "file" and resolved.size > 0 and len(resolved.sha256) == 64
    with pytest.raises(fchk.FchkError, match="文件不存在"):
        fchk.resolve_input(fchk_path=str(tmp_path / "nope.fchk"))
    with pytest.raises(fchk.FchkError, match="目录"):
        fchk.resolve_input(fchk_path=str(tmp_path))
    wrong = tmp_path / "note.txt"
    wrong.write_text("x", encoding="utf-8")
    with pytest.raises(fchk.FchkError, match="扩展名"):
        fchk.resolve_input(fchk_path=str(wrong))
    with pytest.raises(fchk.FchkError, match="run_id 或 fchk_path"):
        fchk.resolve_input()


# -- artefacts ------------------------------------------------------------
def test_cube_roundtrip_and_downsample(tmp_path: Path):
    source = FIXTURES / "sample.cube"
    cube = artifacts.read_cube(source)
    assert cube.natoms == 3
    assert cube.counts == (4, 4, 4)
    lighter, steps = artifacts.downsample_cube(cube, 2)
    assert steps == (2, 2, 2)
    assert lighter.counts == (2, 2, 2)
    text = artifacts.cube_text(lighter)
    reparsed = tmp_path / "small.cube"
    reparsed.write_text(text, encoding="utf-8")
    again = artifacts.read_cube(reparsed)
    assert again.counts == (2, 2, 2)


def test_cube_mismatch_is_reported():
    cube = artifacts.read_cube(FIXTURES / "sample.cube")
    assert artifacts.check_cube_matches(cube, 3, cube.atom_coords_bohr) == ""
    assert "原子数" in artifacts.check_cube_matches(cube, 4, cube.atom_coords_bohr)
    shifted = [(x + 1.0, y, z) for x, y, z in cube.atom_coords_bohr]
    assert "坐标" in artifacts.check_cube_matches(cube, 3, shifted)


def test_orbital_export_and_labels():
    text = " Orbital     21 has been exported to orb000021.cub in current folder\n"
    assert artifacts.orbital_exports(text) == [{"index": 21, "file": "orb000021.cub"}]
    summary = artifacts.parse_orbitals_summary(
        " Note: Orbital    21 is HOMO, energy:   -0.246939 a.u.\n"
        "       Orbital    22 is LUMO, energy:    0.003691 a.u.\n"
        "       HOMO-LUMO gap:    0.250630 a.u.\n"
    )
    assert summary["homo_index"] == 21 and summary["gap"] == pytest.approx(0.25063)


def test_qtaim_parsers():
    cps = artifacts.parse_cps_txt(FIXTURES / "CPs.txt")
    assert len(cps) == 5
    assert [cp["type"] for cp in cps] == ["(3,-3)", "(3,-3)", "(3,-3)", "(3,-1)", "(3,+1)"]
    bpcp = artifacts.parse_bpcp(FIXTURES / "bpcp.txt")
    assert bpcp[3]["type"] == "(3,-1)"
    assert [atom["element"] for atom in bpcp[3]["atoms"]] == ["O", "H"]
    props = artifacts.parse_cp_props(FIXTURES / "CPprop.txt")
    assert props[0]["rho"] == pytest.approx(0.25)
    assert props[0]["ellipticity"] == pytest.approx(0.0123)
    assert props[0]["hessian"] == [-0.7, -0.6, 0.5]


def test_charge_parsers():
    mulliken = (
        " Atom     1(O )    Population:  8.40000000    Net charge: -0.40000000\n"
        " Atom     2(H )    Population:  0.70000000    Net charge:  0.30000000\n"
        " Total net charge:   -0.10000000\n"
    )
    atoms, total = artifacts.parse_charges_mulliken(mulliken)
    assert [item["element"] for item in atoms] == ["O", "H"]
    assert total == pytest.approx(-0.1)
    hirshfeld = (
        " Hirshfeld charge of atom     1(O ) is -0.20000000\n"
        " Summing up all charges:   -0.20000000\n"
    )
    atoms, total = artifacts.parse_charges_hirshfeld(hirshfeld)
    assert atoms[0]["charge"] == pytest.approx(-0.2)
    with pytest.raises(artifacts.ArtifactError):
        artifacts.parse_charges_mulliken("nothing here")


def test_render_figures(tmp_path: Path):
    from pkuhpc_g16.multiwfn import render

    info = fchk.parse_fchk(write_fchk(tmp_path))
    qtaim_png = render.render_qtaim(
        {"bcp": [{"x": 0.5, "y": 0.2, "z": 0.1}], "cp_count": 5}, info, tmp_path / "q.png"
    )
    charges_png = render.render_charges(
        {"scheme": "mulliken", "atoms": [{"atom": 1, "element": "O", "charge": -0.4}]},
        info,
        tmp_path / "c.png",
    )
    cube = artifacts.read_cube(FIXTURES / "sample.cube")
    slice_png = render.render_orbital_slice(cube, "HOMO", tmp_path / "o.png", atoms=render.atoms_of(info))
    for path in (qtaim_png, charges_png, slice_png):
        assert path.exists() and path.stat().st_size > 1000
