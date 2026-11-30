"""Reading and writing Gaussian input files and plain structures.

The parser keeps the original text so unsupported sections (gen basis sets,
ModRedundant blocks, Link1 fragments) survive a round trip unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from ..domain.models import Atom, Structure, sha256_text

ELEMENTS = (
    "H He Li Be B C N O F Ne Na Mg Al Si P S Cl Ar K Ca Sc Ti V Cr Mn Fe Co Ni Cu Zn "
    "Ga Ge As Se Br Kr Rb Sr Y Zr Nb Mo Tc Ru Rh Pd Ag Cd In Sn Sb Te I Xe Cs Ba La Ce Pr "
    "Nd Pm Sm Eu Gd Tb Dy Ho Er Tm Yb Lu Hf Ta W Re Os Ir Pt Au Hg Tl Pb Bi Po At Rn"
).split()

ATOMIC_NUMBER = {symbol: index + 1 for index, symbol in enumerate(ELEMENTS)}
ATOMIC_NUMBER.update({symbol.lower(): z for symbol, z in list(ATOMIC_NUMBER.items())})
ATOMIC_MASS = {
    "H": 1.008, "C": 12.011, "N": 14.007, "O": 15.999, "F": 18.998, "P": 30.974,
    "S": 32.06, "Cl": 35.45, "Br": 79.904, "I": 126.904, "B": 10.81, "Si": 28.085,
}

# Approximate gas-phase atom energies (Hartree) used only by the offline
# Gaussian emulator, never by real calculations.
EMULATED_ATOM_ENERGY = {
    "H": -0.500, "C": -37.850, "N": -54.500, "O": -75.000, "F": -99.700,
    "P": -341.200, "S": -398.100, "Cl": -460.100, "Br": -2574.000, "I": -6917.000,
    "B": -24.600, "Si": -289.000, "Li": -7.480, "Na": -162.200, "Mg": -200.000,
    "K": -599.900, "Ca": -677.700, "Fe": -1263.000, "Zn": -1778.000,
}

_ROUTE_RE = re.compile(r"^\s*#")
_CHARGE_RE = re.compile(r"^\s*(-?\d+)\s+(\d+)\s*$")
_ATOM_RE = re.compile(
    r"^\s*([A-Za-z]{1,2})\s+"
    r"(-?\d+(?:\.\d*)?(?:[eEdD][-+]?\d+)?)\s+"
    r"(-?\d+(?:\.\d*)?(?:[eEdD][-+]?\d+)?)\s+"
    r"(-?\d+(?:\.\d*)?(?:[eEdD][-+]?\d+)?)\s*$"
)
_XYZ_COUNT_RE = re.compile(r"^\s*(\d+)\s*$")


@dataclass
class GaussianInput:
    link0: dict[str, str] = field(default_factory=dict)
    route: str = ""
    route_lines: list[str] = field(default_factory=list)
    title: str = ""
    title_lines: list[str] = field(default_factory=list)
    charge: int = 0
    multiplicity: int = 1
    atoms: list[Atom] = field(default_factory=list)
    modredundant: list[str] = field(default_factory=list)
    trailing_sections: list[str] = field(default_factory=list)
    raw: str = ""
    source_format: str = "gjf"
    issues: list[str] = field(default_factory=list)

    @property
    def job_types(self) -> list[str]:
        route = self.route.lower()
        types: list[str] = []
        if re.search(r"\bopt\b|opt=", route):
            types.append("optimization")
        if "freq" in route:
            types.append("frequencies")
        if re.search(r"\birc\b", route):
            types.append("irc")
        if re.search(r"\btd\b|\bcis\b", route):
            types.append("excited-states")
        if re.search(r"\bnmr\b|\bgiao\b", route):
            types.append("nmr")
        if not types:
            types.append("single-point")
        return types

    def to_structure(self, name: str = "structure") -> Structure:
        text = format_gaussian_input(self)
        return Structure(
            id="",
            project_id="",
            name=name,
            source_format=self.source_format,
            source_text=text,
            atoms=list(self.atoms),
            charge=self.charge,
            multiplicity=self.multiplicity,
            sha256=sha256_text(text),
        )


def parse_gjf(text: str, source_format: str = "gjf") -> GaussianInput:
    """Parse the first job of a Gaussian input file."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    lines = normalized.split("\n")
    issues: list[str] = []
    link0: dict[str, str] = {}
    index = 0
    while index < len(lines):
        line = lines[index]
        stripped = line.strip()
        if not stripped:
            index += 1
            continue
        if stripped.startswith("%"):
            key, _, value = stripped[1:].partition("=")
            link0[key.strip().lower()] = value.strip()
            index += 1
            continue
        if stripped.startswith("!"):
            index += 1
            continue
        break

    # route section
    route_lines: list[str] = []
    while index < len(lines) and (lines[index].strip() == "" or lines[index].lstrip().startswith("#")):
        if lines[index].strip():
            route_lines.append(lines[index].strip())
        index += 1
    if not route_lines:
        issues.append("找不到以 # 开头的 route 段")
    while index < len(lines) and lines[index].strip() == "":
        index += 1

    # title
    title_lines: list[str] = []
    while index < len(lines) and lines[index].strip() != "":
        title_lines.append(lines[index].rstrip())
        index += 1
    while index < len(lines) and lines[index].strip() == "":
        index += 1

    # charge and multiplicity
    charge, multiplicity = 0, 1
    if index < len(lines) and _CHARGE_RE.match(lines[index]):
        match = _CHARGE_RE.match(lines[index])
        charge, multiplicity = int(match.group(1)), int(match.group(2))
        index += 1
    else:
        issues.append("找不到“电荷 多重度”行")

    # atoms
    atoms: list[Atom] = []
    while index < len(lines):
        line = lines[index]
        if line.strip() == "":
            break
        match = _ATOM_RE.match(line)
        if match and match.group(1) in ATOMIC_NUMBER:
            symbol = match.group(1)
            symbol = symbol[0].upper() + symbol[1:].lower()
            atoms.append(
                Atom(
                    symbol,
                    float(match.group(2).replace("D", "E").replace("d", "e")),
                    float(match.group(3).replace("D", "E").replace("d", "e")),
                    float(match.group(4).replace("D", "E").replace("d", "e")),
                )
            )
        else:
            issues.append(f"无法识别的坐标行（第 {index + 1} 行）：{line.strip()[:60]}")
            break
        index += 1
    if not atoms:
        issues.append("没有读到笛卡尔坐标；Z-Matrix 输入需在表单外编辑")
    while index < len(lines) and lines[index].strip() == "":
        index += 1

    # remaining sections
    trailing: list[list[str]] = []
    current: list[str] = []
    while index < len(lines):
        if lines[index].strip() == "":
            if current:
                trailing.append(current)
                current = []
        else:
            current.append(lines[index].rstrip())
        index += 1
    if current:
        trailing.append(current)
    modredundant: list[str] = []
    extra: list[str] = []
    for block in trailing:
        first = block[0].strip()
        if re.match(r"^[BXADL]\s+\d+", first) or re.match(r"^[BXADL]\s+\d+\s+[BXADL]", first):
            modredundant.extend(block)
        elif re.match(r"^[A-Za-z][A-Za-z0-9]*\s*$", first) and any(
            "=" in l or " " in l.strip() for l in block[1:]
        ):
            extra.append("\n".join(block))
        else:
            extra.append("\n".join(block))

    return GaussianInput(
        link0=link0,
        route=" ".join(route_lines),
        route_lines=route_lines,
        title=" ".join(t.strip() for t in title_lines).strip(),
        title_lines=title_lines,
        charge=charge,
        multiplicity=multiplicity,
        atoms=atoms,
        modredundant=modredundant,
        trailing_sections=extra,
        raw=normalized,
        source_format=source_format,
        issues=issues,
    )


def format_gaussian_input(data: GaussianInput) -> str:
    lines: list[str] = []
    for key, value in data.link0.items():
        lines.append(f"%{key}={value}")
    lines.extend(data.route_lines or [data.route])
    lines.append("")
    lines.extend(data.title_lines or [data.title or "Gaussian 16 job"])
    lines.append("")
    lines.append(f"{data.charge} {data.multiplicity}")
    for atom in data.atoms:
        lines.append(atom.as_xyz(6))
    lines.append("")
    if data.modredundant:
        lines.extend(data.modredundant)
        lines.append("")
    for section in data.trailing_sections:
        lines.extend(section.splitlines())
        lines.append("")
    return "\n".join(lines)


def chk_name_of(input_text: str) -> str:
    """Return the file name written by ``%chk=`` (not the full path), or ``""``.

    Gaussian puts the checkpoint next to the working directory, so only the last
    path component matters.  ``%chk`` may be quoted or use Windows separators.
    """
    match = re.search(r"(?im)^\s*%chk\s*=\s*(.+?)\s*$", input_text or "")
    if not match:
        return ""
    raw = match.group(1).strip().strip('"').strip("'")
    name = raw.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1].strip()
    return name


def describe_job(input_text: str) -> str:
    """Short Chinese label for the job type actually written in a Gaussian input.

    The label is derived from the input file (`route` + ModRedundant section),
    not from the plan's form fields, because the raw input can be edited.
    """
    if not (input_text or "").strip():
        return ""
    data = parse_gjf(input_text)
    route = (data.route or "").lower()
    if not route:
        return ""
    parts: list[str] = []
    mod_lines = [line.upper() for line in data.modredundant]
    is_scan = any(re.search(r"\bS\b\s+\d+", line) for line in mod_lines)
    if "irc" in route:
        parts.append("IRC")
    elif re.search(r"opt=\([^)]*\bts\b", route) or "opt=(ts" in route:
        parts.append("过渡态优化")
    elif re.search(r"\bopt\b|opt=", route):
        if "modredundant" in route:
            parts.append("势能面扫描" if is_scan else "限制性优化")
        elif re.search(r"(?:^|\s)scan\b|scan=", route):
            parts.append("刚性扫描")
        else:
            parts.append("优化")
    elif re.search(r"(?:^|\s)scan\b|scan=", route):
        parts.append("刚性扫描")
    elif re.search(r"\btd\b|\bcis\b", route):
        parts.append("TD-DFT")
    elif re.search(r"\bnmr\b|\bgiao\b", route):
        parts.append("NMR")
    if "freq" in route or re.search(r"\bfreq\b", route):
        parts.append("频率")
    if not parts:
        parts.append("单点")
    label = " + ".join(parts)
    if "--link1--" in (input_text or "").lower():
        label = "多步 · " + label
    return label


def parse_structure(text: str, name: str = "structure") -> Structure:
    """Parse XYZ, SDF/MOL, GJF/COM or Gaussian log geometry."""
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    stripped = normalized.lstrip()
    if stripped.startswith("$$$$") or stripped.startswith("\n$$$$"):
        normalized = normalized.lstrip()
    if _XYZ_COUNT_RE.match(normalized.split("\n", 1)[0]) and len(normalized.split("\n")) > 2:
        lines = normalized.split("\n")
        count = int(lines[0].strip())
        atoms: list[Atom] = []
        for line in lines[2 : 2 + count]:
            match = _ATOM_RE.match(line)
            if not match:
                break
            symbol = match.group(1)
            atoms.append(
                Atom(
                    symbol[0].upper() + symbol[1:].lower(),
                    float(match.group(2)),
                    float(match.group(3)),
                    float(match.group(4)),
                )
            )
        if len(atoms) != count:
            raise ValueError("XYZ 文件的原子数与首行不一致")
        return Structure(
            id="",
            project_id="",
            name=name,
            source_format="xyz",
            source_text=normalized if normalized.endswith("\n") else normalized + "\n",
            atoms=atoms,
            sha256=sha256_text(normalized),
        )
    if "V2000" in normalized or "V3000" in normalized:
        return _parse_sdf(normalized, name)
    if stripped.startswith("#") or "%chk" in normalized.lower() or "V2000" in normalized:
        gjf = parse_gjf(normalized)
        if not gjf.atoms:
            raise ValueError("；".join(gjf.issues) or "GJF 中没有坐标")
        return gjf.to_structure(name)
    # a Gaussian log fragment: take the last standard orientation block
    atoms = _last_orientation(normalized)
    if atoms:
        return Structure(
            id="",
            project_id="",
            name=name,
            source_format="log",
            source_text=normalized,
            atoms=atoms,
            sha256=sha256_text(normalized),
        )
    raise ValueError("无法识别的结构格式；请使用 XYZ、SDF、GJF/COM 或 Gaussian 日志")


def _parse_sdf(text: str, name: str) -> Structure:
    lines = text.split("\n")
    counts_index = next((i for i, line in enumerate(lines) if "V2000" in line or "V3000" in line), None)
    if counts_index is None:
        raise ValueError("SDF 缺少 counts 行")
    if "V3000" in lines[counts_index]:
        return _parse_sdf_v3000(lines, counts_index, name, text)
    try:
        n_atoms = int(lines[counts_index][0:3])
    except ValueError as exc:
        raise ValueError("SDF counts 行无法解析") from exc
    atoms: list[Atom] = []
    for offset in range(1, n_atoms + 1):
        line = lines[counts_index + offset]
        x = float(line[0:10])
        y = float(line[10:20])
        z = float(line[20:30])
        symbol = line[31:34].strip()
        if symbol not in ATOMIC_NUMBER:
            raise ValueError(f"SDF 中的元素 {symbol!r} 无法识别")
        atoms.append(Atom(symbol, x, y, z))
    charge = 0
    multiplicity = 1
    for line in lines[counts_index + n_atoms + 1 :]:
        if line.startswith("M  CHG"):
            parts = line.split()
            for i in range(2, len(parts) - 1, 2):
                charge += int(parts[i + 1])
        if line.strip() == "M  END":
            break
    return Structure(
        id="",
        project_id="",
        name=name,
        source_format="sdf",
        source_text=text,
        atoms=atoms,
        charge=charge,
        multiplicity=multiplicity,
        sha256=sha256_text(text),
    )


def _parse_sdf_v3000(lines: list[str], counts_index: int, name: str, text: str) -> Structure:
    atoms: list[Atom] = []
    start = next(i for i in range(counts_index, len(lines)) if lines[i].startswith("M  V30 BEGIN ATOM"))
    for line in lines[start + 1 :]:
        if line.startswith("M  V30 END ATOM"):
            break
        parts = line.replace("M  V30", "").split()
        if len(parts) >= 8 and parts[1] in ATOMIC_NUMBER:
            atoms.append(Atom(parts[1], float(parts[2]), float(parts[3]), float(parts[4])))
    if not atoms:
        raise ValueError("SDF V3000 中没有原子")
    return Structure(
        id="",
        project_id="",
        name=name,
        source_format="sdf",
        source_text=text,
        atoms=atoms,
        sha256=sha256_text(text),
    )


def _last_orientation(text: str) -> list[Atom]:
    atoms: list[Atom] = []
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line.strip() in ("Standard orientation:", "Input orientation:"):
            block: list[Atom] = []
            j = index + 1
            while j < len(lines) and "-----" not in lines[j]:
                j += 1
            j += 1
            while j < len(lines) and "-----" not in lines[j]:
                j += 1
            j += 1
            while j < len(lines) and "-----" not in lines[j]:
                parts = lines[j].split()
                if len(parts) >= 6:
                    symbol = ELEMENTS[int(parts[1]) - 1] if parts[1].isdigit() else parts[1]
                    block.append(Atom(symbol, float(parts[3]), float(parts[4]), float(parts[5])))
                j += 1
            if block:
                atoms = block
    return atoms


def last_orientation(text: str) -> list[Atom]:
    """Final geometry of a Gaussian log (last Standard/Input orientation block)."""
    return _last_orientation(text)


def load_structure(path: str | Path, name: str | None = None) -> Structure:
    file = Path(path)
    text = file.read_text(encoding="utf-8", errors="replace")
    return parse_structure(text, name or file.stem)


def write_xyz(structure: Structure, path: str | Path) -> None:
    Path(path).write_text(structure.to_xyz(), encoding="utf-8", newline="\n")
