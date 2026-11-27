"""Streaming Gaussian 16/09 log parser.

Only markers Gaussian prints deterministically are read.  Every value keeps the
line number it came from so the result page can jump back to the original text.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Iterable, Iterator, TextIO

from ..domain.models import (
    Atom,
    ExcitedState,
    Frequency,
    GaussianJob,
    GaussianReport,
    OrbitalSummary,
    ScfEnergy,
    formula_from_atoms,
)
from .gjf import ELEMENTS

PARSER_VERSION = "1.1"
HARTREE_TO_EV = 27.211386245988
HARTREE_TO_KCAL_MOL = 627.5094740631
MAX_FILE_BYTES = 2 * 1024**3

RE = {
    "version": re.compile(r"Gaussian (16|09), Revision\s+([A-Za-z][A-Za-z0-9.]*)"),
    "build": re.compile(r"^Gaussian (?:16|09):\s+(\S+)\s+(\S+)"),
    "charge": re.compile(r"^\s*Charge\s*=\s*(-?\d+)\s+Multiplicity\s*=\s*(\d+)"),
    "orientation": re.compile(r"^\s*(Input|Standard|Z-Matrix) orientation:"),
    "orientation_row": re.compile(
        r"^\s*(\d+)\s+(\d+)\s+(-?\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$"
    ),
    "scf_done": re.compile(
        r"^SCF Done:\s+E\(([^)]+)\)\s*=\s*(-?\d+\.\d+)\s+A\.U\.\s+after\s+(\d+)\s+cycles"
    ),
    "scf_failure": re.compile(r"Convergence failure after\s+(\d+)\s+cycles"),
    "final_energy": re.compile(
        r"^(Final energy|Total energy|G4\(0 K\)|G4 energy|G3\(0 K\)|CBS-QB3 \(0 K\)|CBS-QB3 energy|"
        r"CBS-QB3 enthalpy|CBS-QB3 free energy|CBS-4M \(0 K\))\s*=\s*(-?\d+\.\d+)"
    ),
    "oniom": re.compile(r"^ONIOM: extrapolated energy\s*=\s*(-?\d+\.\d+)"),
    "natoms": re.compile(r"NAtoms=\s*(\d+)"),
    "stoichiometry": re.compile(r"^Stoichiometry\s+(\S+)"),
    "point_group": re.compile(r"^Full point group\s+(\S+)"),
    "step": re.compile(r"^Step number\s+(\d+)\s+out of a maximum of\s+(\d+)"),
    "steps_exceeded": re.compile(r"^--\s*Number of steps exceeded,?\s*NStep=\s*(\d+)"),
    "orbital": re.compile(r"^(Alpha|Beta)\s+(occ|virt)\. eigenvalues\s+--\s*(.*)$"),
    "frequencies": re.compile(r"^Frequencies\s+--\s*(.*)$"),
    "red_masses": re.compile(r"^Red\. masses\s+--\s*(.*)$"),
    "frc_consts": re.compile(r"^Frc consts\s+--\s*(.*)$"),
    "ir_inten": re.compile(r"^IR Inten\s+--\s*(.*)$"),
    "low_frequencies": re.compile(r"^Low frequencies\s*---\s*(.*)$"),
    "imaginary_note": re.compile(r"^\*{6}\s+(\d+) imaginary frequencies"),
    "zpe": re.compile(r"^Zero-point correction=\s*(-?\d+\.\d+)"),
    "thermal_e": re.compile(r"^Thermal correction to Energy=\s*(-?\d+\.\d+)"),
    "thermal_h": re.compile(r"^Thermal correction to Enthalpy=\s*(-?\d+\.\d+)"),
    "thermal_g": re.compile(r"^Thermal correction to Gibbs Free Energy=\s*(-?\d+\.\d+)"),
    "sum_zpe": re.compile(r"^Sum of electronic and zero-point Energies=\s*(-?\d+\.\d+)"),
    "sum_e": re.compile(r"^Sum of electronic and thermal Energies=\s*(-?\d+\.\d+)"),
    "sum_h": re.compile(r"^Sum of electronic and thermal Enthalpies=\s*(-?\d+\.\d+)"),
    "sum_g": re.compile(r"^Sum of electronic and thermal Free Energies=\s*(-?\d+\.\d+)"),
    "zpe_j": re.compile(r"^Zero-point vibrational energy\s+(-?\d+\.\d+)\s+\(Joules\/Mol\)"),
    "zpe_kcal": re.compile(r"^(-?\d+\.\d+)\s+\(Kcal\/Mol\)"),
    "temperature": re.compile(r"^Temperature\s+(-?\d+\.\d+)\s+Kelvin\.\s+Pressure\s+(-?\d+\.\d+)\s+Atm"),
    "mass": re.compile(r"^Molecular mass:\s+(-?\d+\.\d+)\s+amu"),
    "rot_symmetry": re.compile(r"^Rotational symmetry number\s+(\d+)"),
    "dipole_header": re.compile(r"^Dipole moment"),
    "dipole": re.compile(
        r"^X=\s*(-?\d+\.\d+)\s+Y=\s*(-?\d+\.\d+)\s+Z=\s*(-?\d+\.\d+)\s+Tot=\s*(-?\d+\.\d+)"
    ),
    "mulliken_header": re.compile(r"^Mulliken charges"),
    "mulliken_row": re.compile(r"^(\d+)\s+([A-Z][a-z]?)\s+(-?\d+\.\d+)$"),
    "excited": re.compile(
        r"^Excited State\s+(\d+):\s+(.+?)\s+(-?\d+\.\d+)\s+eV\s+(-?\d+\.\d+)\s+nm\s+f=\s*(-?\d+\.\d+)"
    ),
    "normal": re.compile(r"^Normal termination of Gaussian (?:16|09) at\s+(.+)$"),
    "error": re.compile(r"^Error termination via Lnk1e in\s+(.+?)\s+at\s+(.+)$"),
    "cpu": re.compile(r"^Job cpu time:\s+(.+)$"),
    "elapsed": re.compile(r"^Elapsed time:\s+(.+)$"),
    "new_step": re.compile(r"^Link1:\s+Proceeding to internal job step number\s+(\d+)"),
    "link1_enter": re.compile(r"^Entering Link 1\s*="),
    "route_line": re.compile(r"^\s*#"),
}

_NUMBER_RE = re.compile(r"-?\d+(?:\.\d+)?(?:[eEdD][-+]?\d+)?")


def _to_numbers(text: str) -> list[float]:
    values = []
    for match in _NUMBER_RE.finditer(text or ""):
        try:
            values.append(float(match.group(0).replace("D", "E").replace("d", "e")))
        except ValueError:
            continue
    return values


def _is_decoration(text: str) -> bool:
    if not text:
        return True
    if re.fullmatch(r"[-=*~_#]{3,}", text):
        return True
    if re.match(r"^\d+/\d+=", text):
        return True
    if re.match(r"^\d+//", text):
        return True
    if text.startswith(("Leave Link", "(Enter", "MaxMem", "Will use")):
        return True
    return False


def _iter_text(text: str) -> Iterator[tuple[int, str]]:
    for index, line in enumerate(text.split("\n"), start=1):
        yield index, line.rstrip("\r")


def _iter_list(lines: Iterable[str]) -> Iterator[tuple[int, str]]:
    for index, line in enumerate(lines, start=1):
        yield index, line.rstrip("\r\n")


def _iter_stream(handle: TextIO, chunk_size: int = 1024 * 1024) -> Iterator[tuple[int, str]]:
    index = 0
    remainder = ""
    while True:
        chunk = handle.read(chunk_size)
        if not chunk:
            break
        remainder += chunk
        parts = remainder.split("\n")
        remainder = parts.pop()
        for line in parts:
            index += 1
            yield index, line.rstrip("\r")
    if remainder:
        index += 1
        yield index, remainder.rstrip("\r")


def count_lines(path: Path) -> int:
    count = 0
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            count += chunk.count(b"\n")
    return count


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class _JobBuilder:
    def __init__(self, index: int, link_step: int = 1):
        self.job = GaussianJob(index=index, link_step=link_step)
        self.pending_freq: list[float] = []
        self.red_masses: list[float] = []
        self.frc_consts: list[float] = []
        self.ir_intensities: list[float] = []
        self.alpha_occ: list[float] = []
        self.alpha_virt: list[float] = []
        self.beta_occ: list[float] = []
        self.beta_virt: list[float] = []
        self.route_open = False
        self.route_done = False
        self.title_done = False
        self.in_charges = False
        self.in_dipole = False
        self.orientation_stage = ""  # header | table | rows
        self.orientation_table_skip = 0
        self.orientation_atoms: list[Atom] = []

    def copy_context_from(self, other: "_JobBuilder") -> None:
        self.job.route = other.job.route
        self.job.title = other.job.title
        self.job.charge = other.job.charge
        self.job.multiplicity = other.job.multiplicity
        self.job.n_atoms = other.job.n_atoms
        self.job.formula = other.job.formula
        self.job.point_group = other.job.point_group
        self.route_done = True
        self.title_done = True

    def flush_frequencies(self) -> None:
        if not self.pending_freq:
            return
        for index, value in enumerate(self.pending_freq):
            self.job.frequencies.append(
                Frequency(
                    value_cm1=value,
                    intensity=self.ir_intensities[index] if index < len(self.ir_intensities) else None,
                    reduced_mass=self.red_masses[index] if index < len(self.red_masses) else None,
                    force_constant=self.frc_consts[index] if index < len(self.frc_consts) else None,
                )
            )
        self.pending_freq = []
        self.red_masses = []
        self.frc_consts = []
        self.ir_intensities = []

    def finalize(self) -> GaussianJob:
        self.flush_frequencies()
        job = self.job
        if not job.formula and job.geometry:
            job.formula = formula_from_atoms([a.symbol for a in job.geometry])
        if self.alpha_occ or self.alpha_virt or self.beta_occ or self.beta_virt:
            job.orbitals = _summarise_orbitals(
                self.alpha_occ or self.beta_occ,
                self.alpha_virt or self.beta_virt,
            )
        job.imaginary_frequencies = [f.value_cm1 for f in job.frequencies if f.value_cm1 < 0]
        return job


def _summarise_orbitals(occupied: list[float], virtual: list[float]) -> OrbitalSummary:
    summary = OrbitalSummary(occupied_count=len(occupied), virtual_count=len(virtual))
    if occupied:
        summary.homo_hartree = occupied[-1]
        summary.homo_ev = summary.homo_hartree * HARTREE_TO_EV
    if virtual:
        summary.lumo_hartree = virtual[0]
        summary.lumo_ev = summary.lumo_hartree * HARTREE_TO_EV
    if summary.homo_hartree is not None and summary.lumo_hartree is not None:
        summary.gap_ev = (summary.lumo_hartree - summary.homo_hartree) * HARTREE_TO_EV
    return summary


def parse_gaussian_log(
    source: str | Path | bytes | Iterable[str],
    *,
    path: str = "",
) -> GaussianReport:
    """Parse a log and return a report.  Raises ValueError when it is not a log."""
    hash_value = ""
    if isinstance(source, Path):
        size = source.stat().st_size
        if size > MAX_FILE_BYTES:
            raise ValueError("日志文件超过 2 GiB，请先裁剪或只解析相关段")
        iterator = _iter_stream(source.open("r", encoding="utf-8", errors="replace", newline=""))
        if size <= 256 * 1024**2:
            hash_value = file_sha256(source)
    elif isinstance(source, bytes):
        text = source.decode("utf-8", errors="replace")
        hash_value = hashlib.sha256(source).hexdigest()
        iterator = _iter_text(text)
    elif isinstance(source, str):
        hash_value = hashlib.sha256(source.encode("utf-8")).hexdigest()
        iterator = _iter_text(source)
    else:
        iterator = _iter_list(source)

    report = GaussianReport(path=path or (str(source) if isinstance(source, Path) else ""), sha256=hash_value)
    report.parser_version = PARSER_VERSION
    builders: list[_JobBuilder] = []
    current: _JobBuilder | None = None
    warnings: list[str] = []
    saw_route = False
    saw_version = False

    def start_job(link_step: int = 1) -> _JobBuilder:
        nonlocal current
        if current is not None:
            builders.append(current)
            previous = current
        else:
            previous = None
        builder = _JobBuilder(len(builders) + 1, link_step)
        if previous is not None:
            builder.copy_context_from(previous)
        current = builder
        return builder

    try:
        for number, raw in iterator:
            line = raw.rstrip()
            stripped = line.strip()
            if not stripped:
                if current is not None and current.route_open:
                    current.route_open = False
                    current.route_done = True
                continue

            match = RE["version"].search(line)
            if match:
                report.program = f"Gaussian {match.group(1)}"
                report.version = match.group(2)
                saw_version = True
                continue
            match = RE["build"].match(stripped)
            if match and not report.version:
                value = match.group(1)
                upper = value.upper()
                if "REV" in upper:
                    value = value[upper.index("REV") + 3 :]
                report.version = value
                continue

            match = RE["new_step"].match(stripped)
            if match:
                step = int(match.group(1))
                if current is None:
                    start_job(step)
                elif step > 1:
                    start_job(step)
                else:
                    current.job.link_step = step
                continue

            if RE["link1_enter"].match(stripped):
                if current is None or (current.job.route and current.job.scf_energies):
                    start_job()
                continue

            if current is None:
                if RE["route_line"].match(line):
                    start_job()
                    saw_route = True
                elif saw_version:
                    start_job()
                else:
                    continue
            job = current.job

            # -- route and title --------------------------------------
            if not current.route_done:
                if RE["route_line"].match(line):
                    current.route_open = True
                    saw_route = True
                    text = stripped
                    if text and not text.lower().startswith("#"):
                        text = "#" + text
                    job.route = (job.route + " " + text).strip() if job.route else text
                    continue
                if current.route_open:
                    current.route_open = False
                    current.route_done = True
                    # this line is normally the title; process it below
                elif not job.route:
                    # Real Gaussian prints Link 1 options before the route echo.
                    # Keep waiting for the route, but do not lose a route-less log.
                    if RE["charge"].match(line) or RE["natoms"].search(line):
                        current.route_done = True
                    else:
                        continue
            if current.route_done and not current.title_done:
                if RE["charge"].match(line):
                    current.title_done = True
                elif _is_decoration(stripped) or stripped.startswith("%"):
                    continue
                elif job.route and not stripped.startswith(("NAtoms", "Stoichiometry", "Symmetry", "Will use")):
                    job.title = stripped[:200]
                    current.title_done = True
                    continue

            match = RE["charge"].match(line)
            if match:
                job.charge = int(match.group(1))
                job.multiplicity = int(match.group(2))
                current.title_done = True
                continue
            match = RE["natoms"].search(line)
            if match:
                job.n_atoms = int(match.group(1))
                continue
            match = RE["stoichiometry"].match(stripped)
            if match:
                job.formula = match.group(1)
                continue
            match = RE["point_group"].match(stripped)
            if match:
                job.point_group = match.group(1)
                continue

            # -- geometry ---------------------------------------------
            if RE["orientation"].match(line):
                current.orientation_stage = "header"
                current.orientation_table_skip = 0
                current.orientation_atoms = []
                continue
            if current.orientation_stage == "header":
                if stripped.startswith("-----"):
                    current.orientation_table_skip += 1
                    if current.orientation_table_skip >= 2:
                        current.orientation_stage = "rows"
                continue
            if current.orientation_stage == "rows":
                match = RE["orientation_row"].match(line)
                if match:
                    atom_number = int(match.group(2))
                    symbol = ELEMENTS[atom_number - 1] if 0 < atom_number <= len(ELEMENTS) else "X"
                    current.orientation_atoms.append(
                        Atom(symbol, float(match.group(4)), float(match.group(5)), float(match.group(6)))
                    )
                    continue
                current.orientation_stage = ""
                if current.orientation_atoms:
                    job.geometry = current.orientation_atoms
                    job.geometry_line = number
                    current.orientation_atoms = []

            # -- energies ---------------------------------------------
            match = RE["scf_done"].match(stripped)
            if match:
                job.scf_energies.append(
                    ScfEnergy(float(match.group(2)), method=match.group(1), cycles=int(match.group(3)), line=number)
                )
                if job.scf_converged is not False:
                    job.scf_converged = True
                continue
            match = RE["scf_failure"].search(line)
            if match:
                job.scf_converged = False
                job.warnings.append(f"SCF 在 {match.group(1)} 圈后未收敛")
                continue
            if "Convergence criterion not met" in line:
                job.scf_converged = False
                continue
            match = RE["final_energy"].match(stripped)
            if match:
                job.final_energy_hartree = float(match.group(2))
                continue
            match = RE["oniom"].match(stripped)
            if match:
                job.final_energy_hartree = float(match.group(1))
                continue

            # -- optimisation -----------------------------------------
            match = RE["step"].match(stripped)
            if match:
                job.optimization_steps = int(match.group(1))
                job.optimization_max_steps = int(match.group(2))
                continue
            if stripped.startswith("Optimization completed") or "Stationary point found" in line:
                job.optimization_completed = True
                continue
            if stripped.startswith("Optimization stopped"):
                job.optimization_failure = "优化停止"
                continue
            match = RE["steps_exceeded"].match(stripped)
            if match:
                job.optimization_failure = f"超过最大优化步数 {match.group(1)}"
                continue

            # -- orbitals ---------------------------------------------
            match = RE["orbital"].match(stripped)
            if match:
                values = _to_numbers(match.group(3))
                target = {
                    ("Alpha", "occ"): current.alpha_occ,
                    ("Alpha", "virt"): current.alpha_virt,
                    ("Beta", "occ"): current.beta_occ,
                    ("Beta", "virt"): current.beta_virt,
                }[(match.group(1), match.group(2))]
                target.extend(values)
                continue

            # -- frequencies ------------------------------------------
            match = RE["frequencies"].match(stripped)
            if match:
                current.flush_frequencies()
                current.pending_freq = _to_numbers(match.group(1))
                job.frequency_line = job.frequency_line or number
                continue
            match = RE["red_masses"].match(stripped)
            if match and current.pending_freq:
                current.red_masses = _to_numbers(match.group(1))
                continue
            match = RE["frc_consts"].match(stripped)
            if match and current.pending_freq:
                current.frc_consts = _to_numbers(match.group(1))
                continue
            match = RE["ir_inten"].match(stripped)
            if match and current.pending_freq:
                current.ir_intensities = _to_numbers(match.group(1))
                continue
            match = RE["low_frequencies"].match(stripped)
            if match:
                values = [v for v in _to_numbers(match.group(1)) if abs(v) > 0.5]
                if values:
                    job.low_frequencies = values
                continue
            match = RE["imaginary_note"].match(stripped)
            if match:
                job.warnings.append(f"{match.group(1)} 个虚频")
                continue

            # -- thermochemistry --------------------------------------
            match = RE["zpe"].match(stripped)
            if match:
                job.thermochemistry.zpe_correction_hartree = float(match.group(1))
                job.thermochemistry.lines["zpe"] = number
                continue
            match = RE["thermal_e"].match(stripped)
            if match:
                job.thermochemistry.thermal_correction_energy_hartree = float(match.group(1))
                continue
            match = RE["thermal_h"].match(stripped)
            if match:
                job.thermochemistry.thermal_correction_enthalpy_hartree = float(match.group(1))
                continue
            match = RE["thermal_g"].match(stripped)
            if match:
                job.thermochemistry.thermal_correction_gibbs_hartree = float(match.group(1))
                continue
            match = RE["sum_zpe"].match(stripped)
            if match:
                job.thermochemistry.sum_electronic_zpe_hartree = float(match.group(1))
                job.thermochemistry.lines["sum_zpe"] = number
                continue
            match = RE["sum_e"].match(stripped)
            if match:
                job.thermochemistry.sum_electronic_thermal_energy_hartree = float(match.group(1))
                continue
            match = RE["sum_h"].match(stripped)
            if match:
                job.thermochemistry.sum_electronic_thermal_enthalpy_hartree = float(match.group(1))
                continue
            match = RE["sum_g"].match(stripped)
            if match:
                job.thermochemistry.sum_electronic_thermal_gibbs_hartree = float(match.group(1))
                job.thermochemistry.lines["sum_g"] = number
                continue
            match = RE["zpe_j"].match(stripped)
            if match:
                job.thermochemistry.zpe_j_per_mol = float(match.group(1))
                continue
            match = RE["zpe_kcal"].match(stripped)
            if match and job.thermochemistry.zpe_j_per_mol is not None and job.thermochemistry.zpe_kcal_per_mol is None:
                job.thermochemistry.zpe_kcal_per_mol = float(match.group(1))
                continue
            match = RE["temperature"].match(stripped)
            if match:
                job.thermochemistry.temperature_k = float(match.group(1))
                job.thermochemistry.pressure_atm = float(match.group(2))
                continue
            match = RE["mass"].match(stripped)
            if match:
                job.thermochemistry.molecular_mass_amu = float(match.group(1))
                continue
            match = RE["rot_symmetry"].match(stripped)
            if match:
                job.thermochemistry.rotational_symmetry = int(match.group(1))
                continue

            # -- dipole / charges -------------------------------------
            if RE["dipole_header"].match(stripped):
                current.in_dipole = True
                continue
            if current.in_dipole:
                match = RE["dipole"].match(stripped)
                current.in_dipole = False
                if match:
                    job.dipole_debye = float(match.group(4))
                    continue

            if RE["mulliken_header"].match(stripped):
                current.in_charges = True
                continue
            if current.in_charges:
                match = RE["mulliken_row"].match(stripped)
                if match:
                    job.mulliken_charges.append((int(match.group(1)), match.group(2), float(match.group(3))))
                    continue
                if re.fullmatch(r"\d+", stripped):
                    # Gaussian prints an atom-count header before the rows.
                    continue
                if stripped.startswith("Sum of Mulliken") or RE["mulliken_header"].match(stripped):
                    current.in_charges = False
                    continue
                # A second Mulliken table can follow without a Sum line; do not
                # let a stale block consume Normal termination or dipole lines.
                current.in_charges = False

            match = RE["excited"].match(stripped)
            if match:
                job.excited_states.append(
                    ExcitedState(
                        index=int(match.group(1)),
                        energy_ev=float(match.group(3)),
                        wavelength_nm=float(match.group(4)),
                        oscillator_strength=float(match.group(5)),
                        symmetry=match.group(2).strip(),
                        line=number,
                    )
                )
                continue

            match = RE["cpu"].match(stripped)
            if match:
                job.cpu_time = match.group(1)
                continue
            match = RE["elapsed"].match(stripped)
            if match:
                job.elapsed_time = match.group(1)
                continue
            match = RE["normal"].match(stripped)
            if match:
                job.normal_termination = True
                job.termination_time = match.group(1)
                continue
            match = RE["error"].match(stripped)
            if match:
                job.error_message = f"{match.group(1)} at {match.group(2)}"
                continue
            if stripped.startswith("Error termination request processed by link"):
                job.error_message = job.error_message or stripped[:200]
                continue
            if stripped.startswith("Warning!"):
                warnings.append(stripped[:200])
                continue
    finally:
        if isinstance(source, Path):
            iterator.close()  # type: ignore[union-attr]

    if current is not None:
        builders.append(current)

    if not builders or (not report.program and not saw_route and not any(b.job.scf_energies for b in builders)):
        raise ValueError("这不像 Gaussian 日志：没有找到 route、SCF 能量或几何结构")

    report.jobs = [builder.finalize() for builder in builders]
    report.warnings = warnings
    last = report.jobs[-1]
    if last.normal_termination and not last.error_message:
        report.terminated = "normal"
        report.complete = True
    elif any(job.error_message for job in report.jobs):
        report.terminated = "error"
    else:
        report.terminated = "incomplete"
    if isinstance(source, Path):
        report.line_count = count_lines(source)
    elif isinstance(source, str):
        report.line_count = source.count("\n") + 1
    return report
