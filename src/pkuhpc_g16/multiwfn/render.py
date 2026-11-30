"""Static figures for wavefunction analysis results.

The interactive orbital isosurface lives in the results sub-page (3Dmol); these
PNGs exist so the agent can *show* something in the conversation and so results
survive in the project folder.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from .artifacts import CubeData, read_cube
from .fchk import FchkInfo

BOHR_TO_ANGSTROM = 0.529177210903
COVALENT = {
    "H": 0.31, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57, "P": 1.07, "S": 1.05,
    "Cl": 1.02, "Br": 1.20, "I": 1.39, "B": 0.84, "Si": 1.11,
}
ELEMENTS = (
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
    "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr "
    "Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn"
).split()


def _matplotlib():
    import matplotlib

    matplotlib.use("Agg", force=True)
    from matplotlib import font_manager, rcParams

    installed = {entry.name for entry in font_manager.fontManager.ttflist}
    families = [
        name
        for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC", "DejaVu Sans")
        if name in installed
    ]
    rcParams["font.family"] = families or ["sans-serif"]
    rcParams["axes.unicode_minus"] = False
    import matplotlib.pyplot as plt

    return plt


def atoms_of(fchk_info: FchkInfo) -> list[tuple[str, tuple[float, float, float]]]:
    atoms: list[tuple[str, tuple[float, float, float]]] = []
    for number, coords in zip(fchk_info.atomic_numbers, fchk_info.coords_bohr):
        symbol = ELEMENTS[number - 1] if 1 <= number <= len(ELEMENTS) else f"Z{number}"
        atoms.append((symbol, tuple(value * BOHR_TO_ANGSTROM for value in coords)))
    return atoms


def _draw_molecule(axes, atoms, *, dark: bool = False) -> None:
    colors = {"H": "#e6edf3" if dark else "#d0d7de", "C": "#8b949e", "O": "#ff7b72", "N": "#79c0ff"}
    for symbol, (x, y, z) in atoms:
        axes.scatter([x], [y], [z], s=180, color=colors.get(symbol, "#d29922"), depthshade=False)
        axes.text(x, y, z, symbol, fontsize=8, ha="center", va="center", color="black")
    for index, (symbol_a, a) in enumerate(atoms):
        for symbol_b, b in atoms[index + 1 :]:
            distance = sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5
            if distance <= COVALENT.get(symbol_a, 1.5) + COVALENT.get(symbol_b, 1.5) + 0.35:
                axes.plot([a[0], b[0]], [a[1], b[1]], [a[2], b[2]], color="#8b949e", linewidth=1.4)


def render_qtaim(data: dict[str, Any], fchk_info: FchkInfo, path: Path) -> Path:
    plt = _matplotlib()
    atoms = atoms_of(fchk_info)
    figure = plt.figure(figsize=(6.6, 5.4), dpi=160)
    axes = figure.add_subplot(projection="3d")
    _draw_molecule(axes, atoms)
    bcps = data.get("bcp") or []
    if bcps:
        axes.scatter(
            [cp["x"] * BOHR_TO_ANGSTROM for cp in bcps],
            [cp["y"] * BOHR_TO_ANGSTROM for cp in bcps],
            [cp["z"] * BOHR_TO_ANGSTROM for cp in bcps],
            s=70,
            color="#1f6feb",
            marker="x",
            depthshade=False,
            label="BCP (3,-1)",
        )
        axes.legend(loc="upper right", fontsize=8)
    axes.set_title(
        f"QTAIM：{len(bcps)} 个键临界点 / {data.get('cp_count', 0)} 个临界点", fontsize=11
    )
    axes.set_xlabel("x / Å")
    axes.set_ylabel("y / Å")
    axes.set_zlabel("z / Å")
    _save(figure, path)
    return path


def render_charges(data: dict[str, Any], fchk_info: FchkInfo, path: Path) -> Path:
    plt = _matplotlib()
    atoms = atoms_of(fchk_info)
    charges = {int(item["atom"]): float(item["charge"]) for item in data.get("atoms") or []}
    values = [charges.get(index + 1, 0.0) for index in range(len(atoms))]
    figure = plt.figure(figsize=(6.6, 5.4), dpi=160)
    axes = figure.add_subplot(projection="3d")
    coords = [coords for _symbol, coords in atoms]
    scatter = axes.scatter(
        [c[0] for c in coords],
        [c[1] for c in coords],
        [c[2] for c in coords],
        c=values,
        cmap="coolwarm",
        s=220,
        depthshade=False,
    )
    for index, (symbol, (x, y, z)) in enumerate(atoms):
        axes.text(x, y, z, f"{symbol}{index + 1}", fontsize=7, ha="center", va="bottom")
    figure.colorbar(scatter, ax=axes, shrink=0.7, label="charge / e")
    axes.set_title(f"{data.get('scheme', '')} 原子电荷", fontsize=11)
    axes.set_xlabel("x / Å")
    axes.set_ylabel("y / Å")
    axes.set_zlabel("z / Å")
    _save(figure, path)
    return path


def _planar_axis(atoms) -> tuple[str, int]:
    """Pick the axis along which the molecule is flattest, and the slice index."""
    import numpy as np

    coords = np.array([coords for _symbol, coords in atoms], dtype=float) if atoms else np.zeros((1, 3))
    spread = coords.max(axis=0) - coords.min(axis=0) if len(coords) > 1 else np.ones(3)
    axis = int(np.argmin(spread))
    return "xyz"[axis], axis


def render_orbital_slice(cube: CubeData, label: str, path: Path, *, atoms=None) -> Path:
    import numpy as np

    plt = _matplotlib()
    nx, ny, nz = cube.counts
    values = np.array(cube.values, dtype=float).reshape(nx, ny, nz)
    if atoms:
        _axis_name, axis = _planar_axis(atoms)
    else:
        axis = 2
    lengths = [abs(cube.axes[i][1 + i]) for i in range(3)]
    origin = [value * BOHR_TO_ANGSTROM for value in cube.origin]
    if axis == 2:
        plane = values[:, :, nz // 2]
        xlabel, ylabel = "x / Å", "y / Å"
        x = origin[0] + np.arange(nx) * lengths[0] * BOHR_TO_ANGSTROM
        y = origin[1] + np.arange(ny) * lengths[1] * BOHR_TO_ANGSTROM
        plane = plane.T
    elif axis == 1:
        plane = values[:, ny // 2, :]
        xlabel, ylabel = "x / Å", "z / Å"
        x = origin[0] + np.arange(nx) * lengths[0] * BOHR_TO_ANGSTROM
        y = origin[2] + np.arange(nz) * lengths[2] * BOHR_TO_ANGSTROM
        plane = plane.T
    else:
        plane = values[nx // 2, :, :]
        xlabel, ylabel = "y / Å", "z / Å"
        x = origin[1] + np.arange(ny) * lengths[1] * BOHR_TO_ANGSTROM
        y = origin[2] + np.arange(nz) * lengths[2] * BOHR_TO_ANGSTROM
        plane = plane.T
    limit = float(np.abs(plane).max() or 1.0)
    figure, axes = plt.subplots(figsize=(6.2, 5.0), dpi=160)
    levels = [value * limit for value in (-0.32, -0.18, -0.08, 0.08, 0.18, 0.32)]
    contour = axes.contourf(x, y, plane, levels=levels, cmap="RdBu_r", extend="both")
    axes.contour(x, y, plane, levels=levels, colors="black", linewidths=0.4)
    figure.colorbar(contour, ax=axes, shrink=0.8, label="ψ / a.u.")
    axes.set_title(f"{label} 波函数切片（红线为正相位）", fontsize=11)
    axes.set_xlabel(xlabel)
    axes.set_ylabel(ylabel)
    axes.set_aspect("equal", adjustable="box")
    _save(figure, path)
    return path


def _save(figure, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    figure.tight_layout()
    figure.savefig(path)
    import matplotlib.pyplot as plt

    plt.close(figure)


def render_for_recipe(
    recipe,
    data: dict[str, Any],
    fchk_info: FchkInfo,
    folder: Path,
    *,
    atoms_from=None,
) -> list[str]:
    """Create the figures that make sense for this recipe."""
    images: list[str] = []
    if recipe.kind == "qtaim":
        images.append(str(render_qtaim(data, fchk_info, folder / "qtaim.png")))
    elif recipe.kind == "charges":
        images.append(str(render_charges(data, fchk_info, folder / "charges.png")))
    elif recipe.kind == "orbitals":
        atoms = atoms_of(fchk_info)
        for item in (data.get("cubes") or [])[:2]:
            source = getattr(atoms_from, "workdir", None)
            if source is None:
                continue
            cube_path = Path(source) / item["file"]
            if not cube_path.exists():
                continue
            cube = read_cube(cube_path)
            target = folder / f"orbital-{item['label'].replace('+', 'p').replace('-', 'm')}.png"
            images.append(str(render_orbital_slice(cube, item["label"], target, atoms=atoms)))
    return images
