"""Geometry tools for transition-state work: measure, edit, interpolate, render.

Everything here works on plain ``Atom`` lists and 1-based atom indices (the same
numbering Gaussian uses in ModRedundant lines).  Edits return new atom lists so a
structure version is never mutated in place.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..domain.models import Atom

BOND_TOLERANCE = 0.05
ANGLE_TOLERANCE = 2.0

COVALENT_RADII = {
    "H": 0.31, "B": 0.84, "C": 0.76, "N": 0.71, "O": 0.66, "F": 0.57,
    "Si": 1.11, "P": 1.07, "S": 1.05, "Cl": 1.02, "Br": 1.20, "I": 1.39,
    "Li": 1.28, "Na": 1.66, "Mg": 1.41, "K": 2.03, "Ca": 1.76, "Fe": 1.32,
    "Zn": 1.22, "Cu": 1.32, "Se": 1.20, "As": 1.19,
}

ELEMENT_COLORS = {
    "H": "#f4f4f4", "B": "#ffb5b5", "C": "#3b3b3b", "N": "#3050f8",
    "O": "#ff0d0d", "F": "#90e050", "Si": "#f0c8a0", "P": "#ff8000",
    "S": "#ffff30", "Cl": "#1ff01f", "Br": "#a62929", "I": "#940094",
}

# ModRedundant action letters we understand: bond, angle, dihedral, linear angle.
ACTION_ATOMS = {"B": 2, "A": 3, "D": 4, "L": 3}

_MOD_RE = re.compile(
    r"^\s*(?P<action>[BXADL])\s+(?P<atoms>\d+(?:[ \t]+\d+){1,3})(?![\d.])"
    r"(?P<rest>.*)$",
    re.IGNORECASE,
)
_MOD_SHORT_RE = re.compile(r"^\s*(?P<atoms>\d+\s+\d+)(?P<rest>\s+[FA]\b.*)$", re.IGNORECASE)
_SCAN_RE = re.compile(r"(?P<kind>[SB])\s+(?P<steps>\d+)\s+(?P<step>[-+]?\d+(?:\.\d*)?)", re.IGNORECASE)
_NUMBER_RE = re.compile(r"^[-+]?\d*\.?\d+$")


class GeometryError(ValueError):
    """A geometry request the workbench refuses or cannot satisfy."""


@dataclass
class Constraint:
    """One ModRedundant line, parsed."""

    action: str
    atoms: tuple[int, ...]
    value: float | None = None
    frozen: bool = False
    scan: tuple[str, int, float] | None = None
    raw: str = ""

    @property
    def label(self) -> str:
        names = {"B": "键长", "A": "键角", "D": "二面角", "L": "线性角", "X": "自定义"}
        unit = "Å" if self.action in {"B", "X"} else "°"
        atoms = "-".join(str(index) for index in self.atoms)
        value = f" = {self.value:g}{unit}" if self.value is not None else ""
        extra = "（冻结）" if self.frozen else ""
        if self.scan:
            extra += f"（扫描 {self.scan[1]} 步 × {self.scan[2]:g}）"
        return f"{names.get(self.action, self.action)} {atoms}{value}{extra}"

    def as_line(self) -> str:
        atoms = " ".join(str(index) for index in self.atoms)
        parts = [self.action, atoms]
        if self.value is not None:
            parts.append(f"{self.value:.4f}")
        if self.scan:
            parts.append(f"{self.scan[0]} {self.scan[1]} {self.scan[2]:g}")
        if self.frozen:
            parts.append("F")
        return " ".join(parts)


def parse_modredundant(lines: Iterable[str]) -> list[Constraint]:
    """Parse ModRedundant lines, including the short ``4 13 F`` bond form."""
    constraints: list[Constraint] = []
    for raw in lines:
        text = (raw or "").strip()
        if not text or text.startswith("#"):
            continue
        text = text.split("!")[0].strip()
        match = _MOD_RE.match(text)
        if match:
            action = match.group("action").upper()
            indices = tuple(int(value) for value in match.group("atoms").split())
            if len(indices) != ACTION_ATOMS[action]:
                raise GeometryError(
                    f"ModRedundant 行 {raw!r} 的原子数与 {action} 不符（应为 {ACTION_ATOMS[action]} 个）"
                )
            rest = match.group("rest")
        else:
            short = _MOD_SHORT_RE.match(text)
            if not short:
                continue
            action = "B"
            indices = tuple(int(value) for value in short.group("atoms").split())
            rest = short.group("rest")
        value: float | None = None
        scan: tuple[str, int, float] | None = None
        tokens = rest.split()
        frozen = any(token.upper() == "F" for token in tokens)
        scan_match = _SCAN_RE.search(rest)
        if scan_match:
            scan = (scan_match.group("kind").upper(), int(scan_match.group("steps")), float(scan_match.group("step")))
            rest = rest[: scan_match.start()]
            tokens = rest.split()
        for token in tokens:
            if _NUMBER_RE.match(token):
                value = float(token)
                break
        constraints.append(Constraint(action, indices, value, frozen, scan, text))
    return constraints


def _vec(atom: Atom) -> tuple[float, float, float]:
    return (atom.x, atom.y, atom.z)


def _sub(a, b):
    return (a[0] - b[0], a[1] - b[1], a[2] - b[2])


def _add(a, b):
    return (a[0] + b[0], a[1] + b[1], a[2] + b[2])


def _scale(a, k):
    return (a[0] * k, a[1] * k, a[2] * k)


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm(a):
    return math.sqrt(_dot(a, a))


def _unit(a, label: str = "向量"):
    length = _norm(a)
    if length < 1e-8:
        raise GeometryError(f"{label}长度接近 0，无法确定方向")
    return _scale(a, 1.0 / length)


def _index(value: Any, count: int) -> int:
    try:
        index = int(value)
    except (TypeError, ValueError) as exc:
        raise GeometryError(f"原子编号必须是整数：{value!r}") from exc
    if not 1 <= index <= count:
        raise GeometryError(f"原子编号 {index} 超出范围（1–{count}）")
    return index - 1


def bond_length(a: Atom, b: Atom) -> float:
    return _norm(_sub(_vec(b), _vec(a)))


def bond_angle(a: Atom, b: Atom, c: Atom) -> float:
    v1 = _sub(_vec(a), _vec(b))
    v2 = _sub(_vec(c), _vec(b))
    if _norm(v1) < 1e-8 or _norm(v2) < 1e-8:
        raise GeometryError("键角定义中有重合原子")
    cosine = _dot(v1, v2) / (_norm(v1) * _norm(v2))
    return math.degrees(math.acos(max(-1.0, min(1.0, cosine))))


def dihedral_angle(a: Atom, b: Atom, c: Atom, d: Atom) -> float:
    b0 = _sub(_vec(a), _vec(b))
    b1 = _sub(_vec(c), _vec(b))
    b2 = _sub(_vec(d), _vec(c))
    if _norm(b1) < 1e-8:
        raise GeometryError("二面角定义中 b、c 原子重合")
    b1u = _unit(b1)
    v = _sub(b0, _scale(b1u, _dot(b0, b1u)))
    w = _sub(b2, _scale(b1u, _dot(b2, b1u)))
    if _norm(v) < 1e-8 or _norm(w) < 1e-8:
        raise GeometryError("二面角定义中有三点共线，无法定义平面")
    x = _dot(v, w)
    y = _dot(_cross(b1u, v), w)
    return math.degrees(math.atan2(y, x))


def value_of(atoms: Sequence[Atom], constraint: Constraint) -> float | None:
    """Current value of a constraint, or ``None`` when it cannot be measured."""
    try:
        if constraint.action == "B":
            i, j = (_index(value, len(atoms)) for value in constraint.atoms)
            return bond_length(atoms[i], atoms[j])
        if constraint.action in {"A", "L"}:
            i, j, k = (_index(value, len(atoms)) for value in constraint.atoms)
            return bond_angle(atoms[i], atoms[j], atoms[k])
        if constraint.action == "D":
            i, j, k, l = (_index(value, len(atoms)) for value in constraint.atoms)
            return dihedral_angle(atoms[i], atoms[j], atoms[k], atoms[l])
    except GeometryError:
        return None
    return None


def _replace(atoms: Sequence[Atom], positions: dict[int, tuple[float, float, float]]) -> list[Atom]:
    result: list[Atom] = []
    for index, atom in enumerate(atoms):
        x, y, z = positions.get(index, (atom.x, atom.y, atom.z))
        result.append(Atom(atom.symbol, x, y, z))
    return result


def translate(atoms: Sequence[Atom], indices: Iterable[int], vector: Sequence[float]) -> list[Atom]:
    dx, dy, dz = (float(value) for value in vector)
    moved = {
        _index(index, len(atoms)): (_add(_vec(atoms[_index(index, len(atoms))]), (dx, dy, dz)))
        for index in indices
    }
    return _replace(atoms, moved)


def rotate(
    atoms: Sequence[Atom],
    indices: Iterable[int],
    point_a: Sequence[float],
    point_b: Sequence[float],
    angle_deg: float,
) -> list[Atom]:
    """Rotate the given atoms around the axis ``point_a → point_b`` (Rodrigues)."""
    axis = _unit(_sub(tuple(point_b), tuple(point_a)), "旋转轴")
    theta = math.radians(angle_deg)
    cos_t, sin_t = math.cos(theta), math.sin(theta)
    moved: dict[int, tuple[float, float, float]] = {}
    for raw in indices:
        index = _index(raw, len(atoms))
        relative = _sub(_vec(atoms[index]), tuple(point_a))
        rotated = _add(
            _add(_scale(relative, cos_t), _scale(_cross(axis, relative), sin_t)),
            _scale(axis, _dot(axis, relative) * (1 - cos_t)),
        )
        moved[index] = _add(rotated, tuple(point_a))
    return _replace(atoms, moved)


def _bonded(a: Atom, b: Atom) -> bool:
    limit = 1.25 * (
        COVALENT_RADII.get(a.symbol.capitalize(), 0.77)
        + COVALENT_RADII.get(b.symbol.capitalize(), 0.77)
    )
    return bond_length(a, b) <= limit


def bonded_fragment(
    atoms: Sequence[Atom], start: int, *, exclude: Iterable[int] = ()
) -> list[int]:
    """Atoms bonded to ``start`` (1-based, transitively), never crossing ``exclude``.

    This is what makes "rotate the methyl group" work: the atoms that move with the
    terminal atom are found from the geometry instead of being listed by hand.
    """
    blocked = {_index(value, len(atoms)) for value in exclude}
    first = _index(start, len(atoms))
    seen = {first}
    frontier = [first]
    while frontier:
        current = frontier.pop()
        for candidate in range(len(atoms)):
            if candidate in seen or candidate in blocked:
                continue
            if _bonded(atoms[current], atoms[candidate]):
                seen.add(candidate)
                frontier.append(candidate)
    return [index + 1 for index in sorted(seen)]


def set_bond(
    atoms: Sequence[Atom],
    i: int,
    j: int,
    target: float,
    carry: Iterable[int] = (),
    *,
    auto_fragment: bool = True,
) -> tuple[list[Atom], float, float]:
    """Move atom ``j`` and its fragment along ``i → j`` so the distance becomes ``target``."""
    if target <= 0:
        raise GeometryError("目标键长必须为正")
    a = _index(i, len(atoms))
    b = _index(j, len(atoms))
    before = bond_length(atoms[a], atoms[b])
    direction = _unit(_sub(_vec(atoms[b]), _vec(atoms[a])), "i→j 方向")
    delta = _scale(direction, target - before)
    moving = [b + 1]
    if auto_fragment:
        moving = bonded_fragment(atoms, j, exclude=[i])
    moving.extend(int(value) for value in carry)
    moved = {
        _index(value, len(atoms)): _add(_vec(atoms[_index(value, len(atoms))]), delta)
        for value in dict.fromkeys(moving)
        if _index(value, len(atoms)) != a
    }
    result = _replace(atoms, moved)
    return result, before, bond_length(result[a], result[b])


def set_angle(
    atoms: Sequence[Atom],
    i: int,
    j: int,
    k: int,
    target: float,
    carry: Iterable[int] = (),
    *,
    auto_fragment: bool = True,
) -> tuple[list[Atom], float, float]:
    """Rotate atom ``k`` (plus ``carry``) around ``j`` so angle i-j-k becomes ``target``."""
    a = _index(i, len(atoms))
    b = _index(j, len(atoms))
    c = _index(k, len(atoms))
    if not 0 < target < 180:
        raise GeometryError("目标键角必须在 0–180° 之间；近线性角请改用 L（线性角）约束")
    before = bond_angle(atoms[a], atoms[b], atoms[c])
    v1 = _sub(_vec(atoms[a]), _vec(atoms[b]))
    v2 = _sub(_vec(atoms[c]), _vec(atoms[b]))
    axis = _cross(v1, v2)
    if _norm(axis) < 1e-8:
        raise GeometryError("i、j、k 三点共线，无法用旋转调整键角")
    moving = bonded_fragment(atoms, k, exclude=[j]) if auto_fragment else [c + 1]
    moving.extend(_index(raw, len(atoms)) + 1 for raw in carry)
    result = rotate(atoms, moving, _vec(atoms[b]), _add(_vec(atoms[b]), axis), target - before)
    after = bond_angle(result[a], result[b], result[c])
    if abs(after - target) > abs(before - target) + 1e-6:
        result = rotate(atoms, moving, _vec(atoms[b]), _add(_vec(atoms[b]), axis), before - target)
        after = bond_angle(result[a], result[b], result[c])
    return result, before, after


def set_dihedral(
    atoms: Sequence[Atom],
    i: int,
    j: int,
    k: int,
    l: int,
    target: float,
    carry: Iterable[int] = (),
    *,
    auto_fragment: bool = True,
) -> tuple[list[Atom], float, float]:
    """Rotate atom ``l`` (plus ``carry``) around ``j → k`` so the dihedral becomes ``target``."""
    a = _index(i, len(atoms))
    b = _index(j, len(atoms))
    c = _index(k, len(atoms))
    d = _index(l, len(atoms))
    before = dihedral_angle(atoms[a], atoms[b], atoms[c], atoms[d])
    delta = ((target - before + 180.0) % 360.0) - 180.0
    moving = bonded_fragment(atoms, l, exclude=[k]) if auto_fragment else [d + 1]
    moving.extend(_index(raw, len(atoms)) + 1 for raw in carry)
    result = rotate(atoms, moving, _vec(atoms[b]), _vec(atoms[c]), delta)
    after = dihedral_angle(result[a], result[b], result[c], result[d])
    if abs(after - target) > abs(((before - target + 180.0) % 360.0) - 180.0) + 1e-6:
        result = rotate(atoms, moving, _vec(atoms[b]), _vec(atoms[c]), -delta)
        after = dihedral_angle(result[a], result[b], result[c], result[d])
    return result, before, after


def closest_contacts(atoms: Sequence[Atom], limit: int = 5) -> list[dict[str, Any]]:
    """Shortest non-bonded contacts, using covalent radii to skip real bonds."""
    contacts: list[dict[str, Any]] = []
    for i in range(len(atoms)):
        for j in range(i + 1, len(atoms)):
            distance = bond_length(atoms[i], atoms[j])
            radii = COVALENT_RADII.get(atoms[i].symbol, 0.77) + COVALENT_RADII.get(
                atoms[j].symbol, 0.77
            )
            if distance < radii * 1.15:
                continue
            contacts.append(
                {
                    "bonds": [i + 1, j + 1],
                    "elements": [atoms[i].symbol, atoms[j].symbol],
                    "distance": round(distance, 3),
                }
            )
    contacts.sort(key=lambda item: item["distance"])
    return contacts[: max(1, limit)]


def measure(
    atoms: Sequence[Atom],
    bonds: Iterable[Sequence[int]] = (),
    angles: Iterable[Sequence[int]] = (),
    dihedrals: Iterable[Sequence[int]] = (),
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for triple in bonds:
        indices = [int(value) for value in triple]
        if len(indices) != 2:
            raise GeometryError("bonds 每项需要 2 个原子编号")
        a, b = (_index(value, len(atoms)) for value in indices)
        rows.append(
            {
                "kind": "bond",
                "atoms": indices,
                "elements": [atoms[a].symbol, atoms[b].symbol],
                "value": round(bond_length(atoms[a], atoms[b]), 4),
                "unit": "Å",
            }
        )
    for triple in angles:
        indices = [int(value) for value in triple]
        if len(indices) != 3:
            raise GeometryError("angles 每项需要 3 个原子编号")
        a, b, c = (_index(value, len(atoms)) for value in indices)
        rows.append(
            {
                "kind": "angle",
                "atoms": indices,
                "elements": [atoms[a].symbol, atoms[b].symbol, atoms[c].symbol],
                "value": round(bond_angle(atoms[a], atoms[b], atoms[c]), 2),
                "unit": "°",
            }
        )
    for quad in dihedrals:
        indices = [int(value) for value in quad]
        if len(indices) != 4:
            raise GeometryError("dihedrals 每项需要 4 个原子编号")
        a, b, c, d = (_index(value, len(atoms)) for value in indices)
        rows.append(
            {
                "kind": "dihedral",
                "atoms": indices,
                "elements": [atoms[a].symbol, atoms[b].symbol, atoms[c].symbol, atoms[d].symbol],
                "value": round(dihedral_angle(atoms[a], atoms[b], atoms[c], atoms[d]), 2),
                "unit": "°",
            }
        )
    for row in rows:
        row["label"] = f"{row['kind']} {'-'.join(str(i) for i in row['atoms'])}"
    return rows


def kabsch_align(mobile: Sequence[Atom], reference: Sequence[Atom]) -> list[Atom]:
    """Rotate+translate ``mobile`` onto ``reference`` (no reflection)."""
    if len(mobile) != len(reference):
        raise GeometryError(f"原子数不一致（{len(mobile)} vs {len(reference)}），无法对齐")
    import numpy as np

    mob = np.array([_vec(atom) for atom in mobile], dtype=float)
    ref = np.array([_vec(atom) for atom in reference], dtype=float)
    mob_center = mob.mean(axis=0)
    ref_center = ref.mean(axis=0)
    mob0 = mob - mob_center
    ref0 = ref - ref_center
    covariance = mob0.T @ ref0
    u, _s, vt = np.linalg.svd(covariance)
    d = np.sign(np.linalg.det(vt.T @ u.T))
    correction = np.diag([1.0, 1.0, d])
    rotation = vt.T @ correction @ u.T
    rotated = mob0 @ rotation.T + ref_center
    return [
        Atom(atom.symbol, float(position[0]), float(position[1]), float(position[2]))
        for atom, position in zip(mobile, rotated)
    ]


def interpolate(
    reactant: Sequence[Atom],
    product: Sequence[Atom],
    fraction: float,
    mapping: Sequence[Sequence[int]] | None = None,
    *,
    align: bool = True,
) -> tuple[list[Atom], dict[str, Any]]:
    """Linear interpolation between two frames; the product is aligned first."""
    if not reactant or not product:
        raise GeometryError("反应物或产物为空")
    if mapping:
        pairs = [(int(pair[0]), int(pair[1])) for pair in mapping]
        for first, second in pairs:
            _index(first, len(reactant))
            _index(second, len(product))
    else:
        if len(reactant) != len(product):
            raise GeometryError(
                f"原子数不一致（{len(reactant)} vs {len(product)}）；请提供 mapping=[[反应物编号, 产物编号], …]"
            )
        pairs = [(index + 1, index + 1) for index in range(len(reactant))]
        symbols_r = [atom.symbol for atom in reactant]
        symbols_p = [atom.symbol for atom in product]
        if symbols_r != symbols_p:
            raise GeometryError(
                "原子顺序不一致（元素序列不同）；请提供 mapping，或先生成原子顺序一致的产物结构"
            )
    fraction = max(0.0, min(1.0, float(fraction)))
    indexed = [(_index(a, len(reactant)), _index(b, len(product))) for a, b in pairs]
    target = kabsch_align(product, reactant) if align else list(product)
    positions: dict[int, tuple[float, float, float]] = {}
    for first, second in indexed:
        a, b = reactant[first], target[second]
        positions[first] = (
            a.x + (b.x - a.x) * fraction,
            a.y + (b.y - a.y) * fraction,
            a.z + (b.z - a.z) * fraction,
        )
    moved = _replace(reactant, positions)
    displacements = [
        (bond_length(moved[first], reactant[first]), first + 1) for first, _ in indexed
    ]
    largest = max(displacements, key=lambda item: item[0]) if displacements else (0.0, 0)
    # A straight-line chord through a ~180° rotation collapses onto the rotation axis, so
    # the middle fraction can put two atoms on top of each other.  Flag it instead of
    # handing back an impossible geometry.
    closest = 99.0
    for i in range(len(moved)):
        for j in range(i + 1, len(moved)):
            closest = min(closest, bond_length(moved[i], moved[j]))
    return moved, {
        "fraction": round(fraction, 3),
        "atom_pairs": len(indexed),
        "aligned": bool(align),
        "max_displacement": round(largest[0], 3),
        "max_displacement_atom": largest[1],
        "min_pair_distance": round(closest, 3),
        "degenerate": closest < 0.65,
        "rmsd_endpoints": round(
            math.sqrt(sum(value**2 for value, _ in displacements) / len(displacements)), 3
        )
        if displacements
        else 0.0,
    }


def last_orientation_atoms(log_text: str) -> list[Atom]:
    """Final geometry from a Gaussian log, or ``[]`` when no orientation block exists."""
    from .gjf import last_orientation

    return last_orientation(log_text or "")


# -- ModRedundant audit ----------------------------------------------------


def parse_echoed_section(log_text: str) -> list[Constraint]:
    """Read the section Gaussian echoes after reading ModRedundant input."""
    marker = "The following ModRedundant input section has been read"
    lines = (log_text or "").split("\n")
    start = None
    for index, line in enumerate(lines):
        if marker in line:
            start = index + 1
    if start is None:
        return []
    collected: list[str] = []
    for line in lines[start:]:
        text = line.strip()
        if not text:
            break
        if re.match(r"^[BXADL]\s+\d", text, re.IGNORECASE) or re.match(r"^\d+\s+\d+", text):
            collected.append(text)
            continue
        if collected:
            break
    return parse_modredundant(collected)


def compare_constraints(
    requested: Sequence[Constraint],
    echoed: Sequence[Constraint],
    final_atoms: Sequence[Atom] | None = None,
    *,
    bond_tolerance: float = 0.05,
    angle_tolerance: float = 2.0,
) -> list[dict[str, Any]]:
    """Per-line audit: was it echoed, and does the geometry satisfy it?"""
    rows: list[dict[str, Any]] = []
    for position, wanted in enumerate(requested):
        echoed_row = echoed[position] if position < len(echoed) else None
        issues: list[str] = []
        if echoed_row is None:
            issues.append("日志里没有这一行（可能被截断或没被读入）")
        else:
            if echoed_row.action != wanted.action:
                issues.append(f"回显动作变成 {echoed_row.action}（请求 {wanted.action}）")
            elif tuple(echoed_row.atoms) != tuple(wanted.atoms):
                issues.append(
                    f"回显原子 {echoed_row.atoms}（请求 {wanted.atoms}）"
                )
            if wanted.frozen and not echoed_row.frozen:
                issues.append("请求的 F 没有出现在回显里——约束很可能没有生效")
        measured = value_of(final_atoms, wanted) if final_atoms else None
        if (
            measured is not None
            and wanted.value is not None
            and not wanted.scan
        ):
            tolerance = bond_tolerance if wanted.action == "B" else angle_tolerance
            deviation = abs(measured - wanted.value)
            if deviation > tolerance:
                unit = "Å" if wanted.action == "B" else "°"
                issues.append(
                    f"最终几何 {measured:.3f}{unit} 与目标 {wanted.value:.3f}{unit} 相差 "
                    f"{deviation:.3f}{unit}（容差 {tolerance:g}{unit}）"
                )
        rows.append(
            {
                "line": position + 1,
                "requested": wanted.as_line(),
                "label": wanted.label,
                "echoed": echoed_row.as_line() if echoed_row else "",
                "final_value": round(measured, 4) if measured is not None else None,
                "target": wanted.value,
                "ok": not issues,
                "issues": issues,
            }
        )
    if len(echoed) > len(requested):
        rows.append(
            {
                "line": len(requested) + 1,
                "requested": "",
                "label": "（额外回显）",
                "echoed": echoed[len(requested)].as_line(),
                "final_value": None,
                "target": None,
                "ok": False,
                "issues": [f"日志回显多出 {len(echoed) - len(requested)} 行"],
            }
        )
    return rows


# -- rendering -------------------------------------------------------------


def render_png(
    atoms: Sequence[Atom],
    path: str | Path,
    *,
    title: str = "",
    highlights: Sequence[Sequence[int]] = (),
    labels: Sequence[int] = (),
    width: float = 6.4,
    height: float = 5.2,
    dpi: int = 160,
    view: Sequence[float] = (20.0, -60.0),
) -> Path:
    """Ball-and-stick PNG so a human can judge a geometry at a glance."""
    if not atoms:
        raise GeometryError("结构为空，无法渲染")
    try:
        import matplotlib
    except Exception as exc:
        raise GeometryError("缺少 matplotlib，无法渲染结构图") from exc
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

    figure = plt.figure(figsize=(width, height), dpi=dpi)
    axes = figure.add_subplot(projection="3d")
    figure.patch.set_facecolor("white")

    coords = [_vec(atom) for atom in atoms]
    x = [c[0] for c in coords]
    y = [c[1] for c in coords]
    z = [c[2] for c in coords]

    highlighted = {frozenset(int(value) for value in pair) for pair in highlights}
    for i in range(len(atoms)):
        for j in range(i + 1, len(atoms)):
            distance = bond_length(atoms[i], atoms[j])
            radii = COVALENT_RADII.get(atoms[i].symbol, 0.77) + COVALENT_RADII.get(
                atoms[j].symbol, 0.77
            )
            if distance > radii * 1.3:
                continue
            is_highlight = frozenset((i + 1, j + 1)) in highlighted
            axes.plot(
                [coords[i][0], coords[j][0]],
                [coords[i][1], coords[j][1]],
                [coords[i][2], coords[j][2]],
                color="#c0392b" if is_highlight else "#7f8c8d",
                linewidth=3.4 if is_highlight else 1.8,
                zorder=1,
            )
    sizes = [
        260.0 if atom.symbol == "H" else (420.0 if atom.symbol in {"C", "N", "O", "F"} else 560.0)
        for atom in atoms
    ]
    colors = [ELEMENT_COLORS.get(atom.symbol, "#bbbbbb") for atom in atoms]
    axes.scatter(
        x, y, z, s=sizes, c=colors, edgecolors="#4d4d4d", linewidths=0.8, depthshade=False
    )
    for index in labels:
        position = _index(index, len(atoms))
        axes.text(
            coords[position][0],
            coords[position][1],
            coords[position][2],
            f" {index}",
            fontsize=8,
            color="#111111",
        )
    span = max(
        max(x) - min(x) if len(x) > 1 else 1.0,
        max(y) - min(y) if len(y) > 1 else 1.0,
        max(z) - min(z) if len(z) > 1 else 1.0,
    )
    center = (
        (max(x) + min(x)) / 2 if x else 0.0,
        (max(y) + min(y)) / 2 if y else 0.0,
        (max(z) + min(z)) / 2 if z else 0.0,
    )
    half = max(0.6, span / 2 + 0.45)
    axes.set_xlim(center[0] - half, center[0] + half)
    axes.set_ylim(center[1] - half, center[1] + half)
    axes.set_zlim(center[2] - half, center[2] + half)
    try:
        axes.set_box_aspect((1, 1, 1), zoom=1.7)
    except TypeError:  # matplotlib < 3.6
        axes.set_box_aspect((1, 1, 1))
    axes.view_init(elev=float(view[0]), azim=float(view[1]))
    axes.set_axis_off()
    axes.set_position([0.0, 0.0, 1.0, 0.93] if title else [0.0, 0.0, 1.0, 1.0])
    if title:
        figure.suptitle(str(title)[:120], fontsize=11, y=0.985)
    target = Path(path)
    figure.savefig(target, dpi=dpi, facecolor="white")
    plt.close(figure)
    return target
