"""Get a local ``.fchk`` for a finished Gaussian run, and read it back.

Two independent halves:

* :class:`FchkInput` / :func:`resolve_input` – accept either a run (whose fchk
  was downloaded through ``WorkflowService.prepare_fchk``) or any local
  wavefunction file, which is *referenced* (never copied) and hashed.
* :func:`parse_fchk` – the handful of fchk fields the invariants need
  (atoms, electrons, orbital energies).  Gaussian writes a line-oriented
  format, so a small reader is enough and keeps the app dependency-free.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

WAVEFUNCTION_SUFFIXES = (".fchk", ".fch", ".molden", ".wfn", ".wfx")
HASH_CHUNK = 1 << 20


class FchkError(ValueError):
    """Raised when a wavefunction file is missing, moved or unreadable."""


def sha256_stream(path: Path) -> str:
    """Hash a file in fixed-size chunks so a 300 MB fchk stays memory-flat."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(HASH_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


@dataclass
class FchkInput:
    path: Path
    sha256: str
    size: int
    source: str  # run | file
    run_id: str = ""
    note: str = ""

    @property
    def name(self) -> str:
        return self.path.name

    def to_dict(self) -> dict:
        return {
            "path": str(self.path),
            "sha256": self.sha256,
            "size": self.size,
            "source": self.source,
            "run_id": self.run_id,
            "name": self.name,
        }


def resolve_input(
    *,
    run_id: str = "",
    fchk_path: str = "",
    run_fchk_lookup=None,
) -> FchkInput:
    """Pick the wavefunction to analyse.

    ``run_fchk_lookup`` is ``WorkflowService.local_fchk`` and only consulted when
    ``run_id`` is given.  ``fchk_path`` wins when both are supplied, with a note
    explaining that so the caller can echo it to the user.
    """
    note = ""
    if fchk_path:
        if run_id:
            note = "同时给了 run_id 与 fchk_path，已按 fchk_path 指定的本地文件分析。"
        path = Path(fchk_path).expanduser()
        if not path.exists():
            raise FchkError(f"文件不存在：{path}")
        if path.is_dir():
            raise FchkError(f"这是一个目录，不是波函数文件：{path}")
        if path.suffix.lower() not in WAVEFUNCTION_SUFFIXES:
            allowed = "、".join(WAVEFUNCTION_SUFFIXES)
            raise FchkError(f"扩展名 {path.suffix or '(无)'} 不受支持（支持 {allowed}）")
        size = path.stat().st_size
        if size == 0:
            raise FchkError(f"文件是空的：{path}")
        return FchkInput(
            path=path,
            sha256=sha256_stream(path),
            size=size,
            source="file",
            note=note,
        )
    if run_id:
        if run_fchk_lookup is None:
            raise FchkError("没有可用的运行查询接口")
        path = run_fchk_lookup(run_id)
        if path is None:
            raise FchkError(
                "该运行还没有本地 fchk：请先执行「formchk 并下载 fchk」，或指定本地 fchk 文件。"
            )
        size = path.stat().st_size
        return FchkInput(
            path=Path(path),
            sha256=sha256_stream(path),
            size=size,
            source="run",
            run_id=run_id,
        )
    raise FchkError("必须给出 run_id 或 fchk_path 之一")


# ---------------------------------------------------------------------------
# fchk reader
# ---------------------------------------------------------------------------
_TITLE = re.compile(r"^\s*(?P<key>[A-Za-z][A-Za-z0-9 /().\-]*?)\s+(?P<kind>[IRC])\s+(?P<rest>.*)$")


@dataclass
class FchkInfo:
    path: Path
    title: str = ""
    natoms: int = 0
    atomic_numbers: list[int] = field(default_factory=list)
    coords_bohr: list[tuple[float, float, float]] = field(default_factory=list)
    charge: int = 0
    multiplicity: int = 1
    nalpha_electrons: int = 0
    nbeta_electrons: int = 0
    nbasisfunctions: int = 0
    alpha_energies: list[float] = field(default_factory=list)
    beta_energies: list[float] = field(default_factory=list)

    @property
    def nelectrons(self) -> int:
        return self.nalpha_electrons + self.nbeta_electrons

    @property
    def homo_index(self) -> int:
        """1-based index of the HOMO (alpha set)."""
        return max(1, self.nalpha_electrons)

    @property
    def total_charge(self) -> int:
        return int(round(sum(self.atomic_numbers) - self.nelectrons))

    def orbital_energy(self, index: int) -> float | None:
        if 1 <= index <= len(self.alpha_energies):
            return self.alpha_energies[index - 1]
        return None

    def homo_energy(self) -> float | None:
        return self.orbital_energy(self.homo_index)

    def lumo_energy(self) -> float | None:
        return self.orbital_energy(self.homo_index + 1)

    def label(self, index: int) -> str:
        homo = self.homo_index
        if index == homo:
            return "HOMO"
        if index == homo + 1:
            return "LUMO"
        if index < homo:
            return f"HOMO-{homo - index}"
        return f"LUMO+{index - homo - 1}"

    def to_dict(self) -> dict:
        return {
            "natoms": self.natoms,
            "charge": self.charge,
            "multiplicity": self.multiplicity,
            "nelectrons": self.nelectrons,
            "nbasisfunctions": self.nbasisfunctions,
            "nmo": len(self.alpha_energies),
            "homo_index": self.homo_index,
            "homo_energy": self.homo_energy(),
            "lumo_energy": self.lumo_energy(),
            "total_charge_from_orbitals": self.total_charge,
        }


def _read_values(lines: list[str], start: int, count: int | None, kind: str, rest: str = "") -> tuple[list[str], int]:
    """Read a scalar from ``rest`` or an array of ``count`` values after ``start``."""
    if count is None:
        # Scalar keys keep their value on the same line: ``Number of atoms  I  12``.
        head = rest.split() if rest else []
        return head[:1], start
    values: list[str] = []
    index = start
    if kind == "C":
        # Character arrays store one logical string per line.
        while index < len(lines) and len(values) < count:
            values.append(lines[index].rstrip())
            index += 1
        return values[:count], index
    while index < len(lines) and len(values) < count:
        line = lines[index]
        tokens = line.split()
        if not tokens:
            index += 1
            continue
        # A new key may follow a short array; never swallow it.
        if _TITLE.match(line) and line[0] not in " -+0123456789.":
            break
        values.extend(tokens)
        index += 1
    return values[:count], index


def parse_fchk(path: str | Path) -> FchkInfo:
    """Read the fields the invariants and labels need.  Raises :class:`FchkError`."""
    path = Path(path)
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise FchkError(f"无法读取 {path}：{exc}") from exc
    info = FchkInfo(path=path)
    wanted = {
        "number of atoms",
        "atomic numbers",
        "current cartesian coordinates",
        "charge",
        "multiplicity",
        "number of alpha electrons",
        "number of beta electrons",
        "number of basis functions",
        "alpha orbital energies",
        "beta orbital energies",
    }
    found: set[str] = set()
    index = 0
    while index < len(lines):
        line = lines[index]
        match = _TITLE.match(line)
        if not match:
            index += 1
            continue
        key = match.group("key").strip()
        lowered = key.lower()
        kind = match.group("kind")
        rest = match.group("rest").strip()
        if lowered == "title":
            info.title = rest
            index += 1
            continue
        if lowered not in wanted:
            index += 1
            continue
        found.add(lowered)
        count = None
        if rest.upper().startswith("N="):
            try:
                count = int(rest.split("=", 1)[1].strip().split()[0])
            except (IndexError, ValueError):
                count = None
        values, index = _read_values(lines, index + 1, count, kind, rest)
        if lowered == "number of atoms":
            info.natoms = int(float(values[0])) if values else 0
        elif lowered == "atomic numbers":
            info.atomic_numbers = [int(float(v)) for v in values]
        elif lowered == "current cartesian coordinates":
            numbers = [float(v) for v in values]
            info.coords_bohr = [
                (numbers[i], numbers[i + 1], numbers[i + 2]) for i in range(0, len(numbers) - 2, 3)
            ]
        elif lowered == "charge":
            info.charge = int(float(values[0])) if values else 0
        elif lowered == "multiplicity":
            info.multiplicity = int(float(values[0])) if values else 1
        elif lowered == "number of alpha electrons":
            info.nalpha_electrons = int(float(values[0])) if values else 0
        elif lowered == "number of beta electrons":
            info.nbeta_electrons = int(float(values[0])) if values else 0
        elif lowered == "number of basis functions":
            info.nbasisfunctions = int(float(values[0])) if values else 0
        elif lowered == "alpha orbital energies":
            info.alpha_energies = [float(v.replace("D", "E")) for v in values]
        elif lowered == "beta orbital energies":
            info.beta_energies = [float(v.replace("D", "E")) for v in values]
    if not info.natoms or not info.atomic_numbers:
        raise FchkError(f"{path.name} 看起来不是 Gaussian fchk（缺少原子信息）")
    if not info.alpha_energies:
        raise FchkError(f"{path.name} 里没有轨道能量，无法判断 HOMO/LUMO")
    return info


def parse_orbital_selection(selection: str, info: FchkInfo) -> list[int]:
    """Turn ``HOMO,LUMO`` / ``h-1`` / ``21-22`` into a sorted unique index list."""
    text = (selection or "").strip()
    if not text:
        text = "HOMO,LUMO"
    homo = info.homo_index
    nmo = len(info.alpha_energies)
    indices: list[int] = []
    for chunk in re.split(r"[,;\s]+", text.replace("，", ",")):
        if not chunk:
            continue
        token = chunk.strip().upper().replace(" ", "")
        range_match = re.fullmatch(r"(\d+)-(\d+)", token)
        if range_match:
            start, end = int(range_match.group(1)), int(range_match.group(2))
            if start > end:
                raise FchkError(f"轨道范围写反了：{chunk}")
            indices.extend(range(start, end + 1))
            continue
        shorthand = re.fullmatch(r"(H(?:OMO)?|L(?:UMO)?)([-+]\d+)?", token)
        if shorthand:
            base = shorthand.group(1).startswith("H")
            offset = int(shorthand.group(2) or 0)
            indices.append(homo + offset if base else homo + 1 + offset)
            continue
        if token.isdigit():
            indices.append(int(token))
            continue
        raise FchkError(f"无法理解轨道写法：{chunk}")
    unique: list[int] = []
    for value in indices:
        if value < 1 or value > nmo:
            raise FchkError(f"轨道序号 {value} 超出范围（该体系共有 {nmo} 个轨道，HOMO 是 {homo}）")
        if value not in unique:
            unique.append(value)
    if not unique:
        raise FchkError("没有解析出任何轨道，请写成 HOMO,LUMO 或 21-22 这样的形式")
    return sorted(unique)


def compress_ranges(indices: Iterable[int]) -> str:
    """``[20, 21, 22]`` → ``"20-22"`` so recipes get a compact expression."""
    ordered = sorted(set(indices))
    if not ordered:
        return ""
    parts: list[str] = []
    start = previous = ordered[0]
    for value in ordered[1:]:
        if value == previous + 1:
            previous = value
            continue
        parts.append(f"{start}-{previous}" if previous > start else str(start))
        start = previous = value
    parts.append(f"{start}-{previous}" if previous > start else str(start))
    return ",".join(parts)
