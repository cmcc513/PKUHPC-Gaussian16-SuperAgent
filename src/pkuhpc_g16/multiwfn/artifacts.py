"""Turn Multiwfn output files into structured results.

Every parser is strict on purpose: if the layout is not the recorded one it
raises or returns ``parsed=False`` instead of inventing numbers.  The caller
then shows the raw text and says the parse failed.
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

PARSER_VERSION = "1"
BOHR_TO_ANGSTROM = 0.529177210903

ORBITAL_EXPORT_RE = re.compile(
    r"Orbital\s+(\d+)\s+has been exported to\s+(\S+)", re.IGNORECASE
)
MULLIKEN_RE = re.compile(
    r"^\s*Atom\s+(\d+)\((\w+)\s*\)\s+Population:\s+(-?\d+\.\d+)\s+Net charge:\s+(-?\d+\.\d+)",
    re.MULTILINE,
)
MULLIKEN_TOTAL_RE = re.compile(r"Total net charge:\s+(-?\d+\.\d+)")
HIRSHFELD_RE = re.compile(
    r"Hirshfeld charge of atom\s+(\d+)\((\w+)\s*\)\s+is\s+(-?\d+\.\d+)", re.MULTILINE
)
HIRSHFELD_TOTAL_RE = re.compile(r"Summing up all charges:\s+(-?\d+\.\d+)")
CPPROP_HEADER_RE = re.compile(
    r"CP\s+(\d+),\s+Type\s+(\((?:3,[-+]\d)\))"
)
HESSIAN_RE = re.compile(r"Eigenvalues of Hessian:\s+(-?\d+\.\d+E?[-+]?\d*)\s+(-?\d+\.\d+E?[-+]?\d*)\s+(-?\d+\.\d+E?[-+]?\d*)")


class ArtifactError(ValueError):
    """Raised when a Multiwfn artefact cannot be understood."""


# ---------------------------------------------------------------------------
# cube files
# ---------------------------------------------------------------------------
@dataclass
class CubeData:
    natoms: int
    origin: tuple[float, float, float]
    axes: list[tuple[int, float, float, float]]
    atom_numbers: list[int] = field(default_factory=list)
    atom_coords_bohr: list[tuple[float, float, float]] = field(default_factory=list)
    values: list[float] = field(default_factory=list)

    @property
    def counts(self) -> tuple[int, int, int]:
        return tuple(int(axis[0]) for axis in self.axes)  # type: ignore[return-value]

    @property
    def npoints(self) -> int:
        nx, ny, nz = self.counts
        return nx * ny * nz


def read_cube(path: str | Path) -> CubeData:
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise ArtifactError(f"无法读取 cube 文件 {path.name}: {exc}") from exc
    if len(lines) < 8:
        raise ArtifactError(f"{path.name} 不是有效的 cube 文件（行数太少）")
    try:
        natoms = int(lines[2].split()[0])
        origin = tuple(float(v) for v in lines[2].split()[1:4])
        axes = [tuple([int(p[0])] + [float(v) for v in p[1:4]]) for p in (l.split() for l in lines[3:6])]
    except (IndexError, ValueError) as exc:
        raise ArtifactError(f"{path.name} 的 cube 头无法解析：{exc}") from exc
    atom_numbers: list[int] = []
    coords: list[tuple[float, float, float]] = []
    for offset in range(natoms):
        parts = lines[6 + offset].split()
        if len(parts) < 5:
            raise ArtifactError(f"{path.name} 的原子行不完整（第 {7 + offset} 行）")
        atom_numbers.append(int(parts[0]))
        coords.append((float(parts[2]), float(parts[3]), float(parts[4])))
    values: list[float] = []
    for line in lines[6 + natoms :]:
        for token in line.split():
            try:
                values.append(float(token))
            except ValueError:
                continue
    expected = math.prod(int(axis[0]) for axis in axes)
    if len(values) < expected:
        raise ArtifactError(
            f"{path.name} 的网格数据不完整：{len(values)}/{expected} 个点"
        )
    return CubeData(
        natoms=natoms,
        origin=origin,  # type: ignore[arg-type]
        axes=axes,  # type: ignore[arg-type]
        atom_numbers=atom_numbers,
        atom_coords_bohr=coords,
        values=values[:expected],
    )


def downsample_cube(cube: CubeData, max_points: int = 64) -> tuple[CubeData, tuple[int, int, int]]:
    """Thin the grid so 3Dmol stays responsive; the full file is kept for export."""
    if max_points < 2:
        raise ArtifactError("max_points 太小")
    steps = tuple(max(1, math.ceil(count / max_points)) for count in cube.counts)
    nx, ny, nz = cube.counts
    sx, sy, sz = steps
    if steps == (1, 1, 1):
        return cube, steps
    new_counts = (math.ceil(nx / sx), math.ceil(ny / sy), math.ceil(nz / sz))
    axes = [
        (new_counts[i], cube.axes[i][1] * steps[i], cube.axes[i][2] * steps[i], cube.axes[i][3] * steps[i])
        for i in range(3)
    ]
    values: list[float] = []
    # Gaussian ordering: x outer, then y, then z innermost.
    for ix in range(0, nx, sx):
        base_x = ix * ny * nz
        for iy in range(0, ny, sy):
            base_y = base_x + iy * nz
            values.extend(cube.values[base_y + iz] for iz in range(0, nz, sz))
    lighter = CubeData(
        natoms=cube.natoms,
        origin=cube.origin,
        axes=axes,  # type: ignore[arg-type]
        atom_numbers=cube.atom_numbers,
        atom_coords_bohr=cube.atom_coords_bohr,
        values=values,
    )
    return lighter, steps  # type: ignore[return-value]


def cube_text(cube: CubeData, comment: str = "") -> str:
    lines = [
        comment or "Multiwfn cube",
        f"Totally {cube.npoints} grid points",
        f"{cube.natoms:5d}{cube.origin[0]:12.6f}{cube.origin[1]:12.6f}{cube.origin[2]:12.6f}",
    ]
    for count, x, y, z in cube.axes:
        lines.append(f"{int(count):5d}{x:12.6f}{y:12.6f}{z:12.6f}")
    for number, (x, y, z) in zip(cube.atom_numbers, cube.atom_coords_bohr):
        lines.append(f"{number:5d}{float(number):12.6f}{x:12.6f}{y:12.6f}{z:12.6f}")
    row: list[str] = []
    for value in cube.values:
        row.append(f"{value:13.5E}")
        if len(row) == 6:
            lines.append("".join(row))
            row = []
    if row:
        lines.append("".join(row))
    return "\n".join(lines) + "\n"


def check_cube_matches(cube: CubeData, natoms: int, coords_bohr: list[tuple[float, float, float]]) -> str:
    """Return an error message when the cube does not describe the same molecule."""
    if cube.natoms != natoms:        return f"cube 里的原子数 {cube.natoms} 与波函数文件的 {natoms} 不一致"
    for index, (a, b) in enumerate(zip(cube.atom_coords_bohr, coords_bohr), start=1):
        if max(abs(a[i] - b[i]) for i in range(3)) > 2e-3:
            return f"cube 里第 {index} 个原子的坐标与波函数文件不一致（分析对象可能不匹配）"
    return ""


# ---------------------------------------------------------------------------
# orbital exports
# ---------------------------------------------------------------------------
def orbital_exports(text: str) -> list[dict]:
    """Map exported cube files to orbital indices from Multiwfn's own messages."""
    found: list[dict] = []
    for match in ORBITAL_EXPORT_RE.finditer(text or ""):
        found.append({"index": int(match.group(1)), "file": match.group(2)})
    return found


# ---------------------------------------------------------------------------
# QTAIM
# ---------------------------------------------------------------------------
CP_TYPE_LABELS = {1: "(3,-3)", 2: "(3,-1)", 3: "(3,+1)", 4: "(3,+3)"}


def parse_cps_txt(path: str | Path) -> list[dict]:
    """``CPs.txt``: count, then ``index x y z typecode`` in Bohr."""
    lines = Path(path).read_text(encoding="utf-8", errors="replace").splitlines()
    if not lines:
        raise ArtifactError("CPs.txt 是空的")
    try:
        declared = int(lines[0].split()[0])
    except (IndexError, ValueError) as exc:
        raise ArtifactError("CPs.txt 第一行不是临界点数量") from exc
    points: list[dict] = []
    for raw in lines[1:]:
        parts = raw.split()
        if len(parts) < 5:
            continue
        try:
            index = int(parts[0])
            x, y, z = (float(parts[i]) for i in (1, 2, 3))
            code = int(parts[4])
        except ValueError:
            continue
        points.append(
            {
                "index": index,
                "x": x,
                "y": y,
                "z": z,
                "type": CP_TYPE_LABELS.get(code, f"code-{code}"),
            }
        )
    if not points:
        raise ArtifactError("CPs.txt 里没有可解析的临界点")
    if declared and declared != len(points):
        raise ArtifactError(f"CPs.txt 声明 {declared} 个临界点，实际解析到 {len(points)} 个")
    return points


BPCP_CP_RE = re.compile(
    r"^\s*(\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(\((?:3,[-+]\d)\))(.*)$"
)
ATOM_PAIR_RE = re.compile(r"(\d+)\(\s*([A-Za-z]{1,3})\s*\)")


def parse_bpcp(path: str | Path) -> list[dict]:
    """``bpcp.txt`` CP table: adds connected atoms on top of :func:`parse_cps_txt`."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    if "Information of all CPs" not in text:
        raise ArtifactError("bpcp.txt 缺少临界点信息段")
    points: list[dict] = []
    in_table = False
    for raw in text.splitlines():
        if "Information of all CPs" in raw:
            in_table = True
            continue
        if not in_table:
            continue
        if raw.strip().startswith("-----") or raw.strip().startswith("Index"):
            if points and raw.strip().startswith("-----"):
                break
            continue
        match = BPCP_CP_RE.match(raw)
        if not match:
            continue
        atoms = [
            {"index": int(number), "element": element}
            for number, element in ATOM_PAIR_RE.findall(match.group(6) or "")
        ]
        points.append(
            {
                "index": int(match.group(1)),
                "x": float(match.group(2)),
                "y": float(match.group(3)),
                "z": float(match.group(4)),
                "type": match.group(5),
                "atoms": atoms,
            }
        )
    if not points:
        raise ArtifactError("bpcp.txt 里没有临界点")
    return points


def parse_cp_props(path: str | Path) -> list[dict]:
    """``*CPprop.txt``: ρ, ∇²ρ, ε and Hessian eigenvalues for every CP."""
    text = Path(path).read_text(encoding="utf-8", errors="replace")
    blocks: list[dict] = []
    current: dict | None = None
    for raw in text.splitlines():
        header = CPPROP_HEADER_RE.search(raw)
        if header:
            if current is not None:
                blocks.append(current)
            current = {"index": int(header.group(1)), "type": header.group(2)}
            continue
        if current is None:
            continue
        stripped = raw.strip()
        if stripped.startswith("Connected atoms"):
            current["atoms"] = [
                {"index": int(number), "element": element}
                for number, element in ATOM_PAIR_RE.findall(stripped)
            ]
        elif stripped.startswith("Corresponding nucleus"):
            atoms = ATOM_PAIR_RE.findall(stripped)
            if atoms:
                current["nucleus"] = {"index": int(atoms[0][0]), "element": atoms[0][1]}
        elif stripped.startswith("Density of all electrons"):
            current["rho"] = _float_after(stripped)
        elif stripped.startswith("Laplacian of electron density"):
            current["laplacian"] = _float_after(stripped)
        elif stripped.startswith("Ellipticity of electron density"):
            current["ellipticity"] = _float_after(stripped)
        elif stripped.startswith("Eigenvalues of Hessian"):
            hessian = HESSIAN_RE.search(stripped)
            if hessian:
                current["hessian"] = [float(hessian.group(i)) for i in (1, 2, 3)]
    if current is not None:
        blocks.append(current)
    if not blocks:
        raise ArtifactError("CPprop.txt 里没有可解析的临界点属性")
    return blocks


def _float_after(text: str) -> float | None:
    match = re.search(r":\s*(-?\d+\.\d+(?:E[-+]?\d+)?)", text)
    return float(match.group(1)) if match else None


# ---------------------------------------------------------------------------
# charges
# ---------------------------------------------------------------------------
def parse_charges_mulliken(text: str) -> tuple[list[dict], float | None]:
    atoms: list[dict] = []
    for match in MULLIKEN_RE.finditer(text or ""):
        atoms.append(
            {
                "atom": int(match.group(1)),
                "element": match.group(2),
                "population": float(match.group(3)),
                "charge": float(match.group(4)),
            }
        )
    total = MULLIKEN_TOTAL_RE.search(text or "")
    if not atoms:
        raise ArtifactError("没有找到 Mulliken 电荷表")
    return atoms, (float(total.group(1)) if total else None)


def parse_charges_hirshfeld(text: str) -> tuple[list[dict], float | None]:
    atoms: list[dict] = []
    for match in HIRSHFELD_RE.finditer(text or ""):
        atoms.append(
            {
                "atom": int(match.group(1)),
                "element": match.group(2),
                "charge": float(match.group(3)),
            }
        )
    total = HIRSHFELD_TOTAL_RE.search(text or "")
    if not atoms:
        raise ArtifactError("没有找到 Hirshfeld 电荷表")
    return atoms, (float(total.group(1)) if total else None)


CHARGE_PARSERS = {
    "charges_mulliken": parse_charges_mulliken,
    "charges_hirshfeld": parse_charges_hirshfeld,
}


def parse_orbitals_summary(text: str) -> dict:
    """HOMO/LUMO energies that Multiwfn echoes when it returns to the main menu."""
    result: dict = {}
    homo = re.search(r"Orbital\s+(\d+)\s+is HOMO,\s*energy:\s*(-?\d+\.\d+)", text or "")
    lumo = re.search(r"Orbital\s+(\d+)\s+is LUMO,\s*energy:\s*(-?\d+\.\d+)", text or "")
    gap = re.search(r"HOMO-LUMO gap:\s*(-?\d+\.\d+)", text or "")
    if homo:
        result["homo_index"] = int(homo.group(1))
        result["homo_energy"] = float(homo.group(2))
    if lumo:
        result["lumo_index"] = int(lumo.group(1))
        result["lumo_energy"] = float(lumo.group(2))
    if gap:
        result["gap"] = float(gap.group(1))
    return result
