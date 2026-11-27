"""Offline Gaussian 16 output emulator.

This is used only by the local virtual cluster (``virtual`` cluster id) so the
whole submit → monitor → download → parse path can be exercised without a real
supercomputer.  It writes the same marker lines that Gaussian 16 prints, so
the production parser is exercised unchanged.
"""

from __future__ import annotations

import datetime as dt
import hashlib
from dataclasses import dataclass
from typing import Iterable

from ..domain.models import Atom, dihedral, formula_from_atoms
from .gjf import ATOMIC_NUMBER, EMULATED_ATOM_ENERGY, parse_gjf

HARTREE_TO_KCAL = 627.5094740631


@dataclass
class EmulatorConfig:
    """Knobs used by tests to inject realistic failure modes."""

    fail: str = ""  # freq | scf | opt_not_converged | imaginary | truncated | ""
    energy_shift_hartree: float = 0.0
    forced_geometry: list[Atom] | None = None
    opt_steps: int = 3
    seed: int = 0
    revision: str = "C.01"


def _fmt_time(offset_seconds: int = 0) -> str:
    base = dt.datetime(2026, 11, 20, 9, 0, 0) + dt.timedelta(seconds=offset_seconds)
    return base.strftime("%a %b %d %H:%M:%S %Y")


def _stable_jitter(seed: str) -> float:
    digest = hashlib.sha256(seed.encode("utf-8")).digest()
    return int.from_bytes(digest[:4], "big") / 0xFFFFFFFF


def emulated_energy(atoms: Iterable[Atom], seed: int = 0) -> float:
    """A deterministic energy that behaves sensibly for conformer comparisons."""
    atom_list = list(atoms)
    base = sum(EMULATED_ATOM_ENERGY.get(a.symbol.capitalize(), -50.0) for a in atom_list)
    offset = 0.0
    if len(atom_list) >= 4:
        tors = dihedral(atom_list[0], atom_list[1], atom_list[2], atom_list[3])
        offset += 0.00002 * (180.0 - abs(tors))
    geometry_key = "|".join(f"{a.symbol}{a.x:.3f}{a.y:.3f}{a.z:.3f}" for a in atom_list)
    offset += (_stable_jitter(geometry_key + str(seed)) - 0.5) * 1e-6
    return base + offset


def _rotation_table(atoms: list[Atom]) -> str:
    lines = [
        "",
        " Standard orientation:",
        " ---------------------------------------------------------------------",
        " Center     Atomic      Atomic             Coordinates (Angstroms)",
        " Number     Number       Type             X           Y           Z",
        " ---------------------------------------------------------------------",
    ]
    for index, atom in enumerate(atoms, start=1):
        z = ATOMIC_NUMBER.get(atom.symbol.capitalize(), 0)
        lines.append(
            f"{index:7d}{z:11d}{0:12d}"
            f"{atom.x:14.6f}{atom.y:14.6f}{atom.z:14.6f}"
        )
    lines.append(" ---------------------------------------------------------------------")
    return "\n".join(lines)


def _mode_count(atoms: list[Atom]) -> int:
    n = len(atoms)
    if n <= 2:
        return max(1, 3 * n - 5)
    return max(1, 3 * n - 6)


def _frequencies(atoms: list[Atom], seed: int, imaginary: bool) -> list[float]:
    mode_count = _mode_count(atoms)
    values: list[float] = []
    for index in range(mode_count):
        value = 80.0 + (index + 1) * (1250.0 / mode_count) + _stable_jitter(f"{seed}-{index}") * 90.0
        if index == 0 and imaginary:
            value = -420.0 - _stable_jitter(f"{seed}-imag") * 200.0
        values.append(value)
    return values


def _frequency_block(values: list[float], seed: int) -> str:
    lines = [
        " Harmonic frequencies (cm**-1), IR intensities (KM/Mole), Raman scattering",
        " activities (A**4/AMU), depolarization ratios for plane and unpolarized",
        " incident light, reduced masses (AMU), force constants (mDyne/A),",
        " and normal coordinates:",
    ]
    for start in range(0, len(values), 3):
        chunk = values[start : start + 3]
        lines.append(
            "                     " + "".join(f"{start + i + 1:>22d}" for i in range(len(chunk)))
        )
        lines.append(
            " Frequencies -- " + "".join(f"{v:>20.4f}" for v in chunk)
        )
        lines.append(
            " Red. masses -- " + "".join(f"{1.0 + 0.1 * (start + i):>20.4f}" for i in range(len(chunk)))
        )
        lines.append(
            " Frc consts  -- " + "".join(f"{0.1 + 0.01 * (start + i):>20.4f}" for i in range(len(chunk)))
        )
        lines.append(
            " IR Inten    -- " + "".join(f"{_stable_jitter(f'{seed}-ir-{start + i}') * 100:>20.4f}" for i in range(len(chunk)))
        )
        lines.append("")
    return "\n".join(lines)


def _thermochemistry_lines(atoms: list[Atom], energy: float, seed: int) -> list[str]:
    modes = _mode_count(atoms)
    # Thermal corrections depend on composition, not conformation, so two
    # conformers of the same molecule get identical ZPE and entropy terms.
    thermal_seed = formula_from_atoms([a.symbol for a in atoms]) + f"-{len(atoms)}"
    zpe = 0.0009 * modes + _stable_jitter(f"{thermal_seed}-zpe") * 0.001
    thermal_e = zpe + 0.0015
    thermal_h = thermal_e + 0.0006
    thermal_g = thermal_e - 0.0200 - _stable_jitter(f"{thermal_seed}-g") * 0.002
    mass = sum(
        {"H": 1.008, "C": 12.011, "N": 14.007, "O": 15.999}.get(a.symbol.capitalize(), 12.0)
        for a in atoms
    )
    return [
        f" Temperature   {298.150:8.3f} Kelvin. Pressure   {1.000:8.5f} Atm",
        " ",
        f" Molecular mass:      {mass:8.4f} amu.",
        " Rotational symmetry number  1.",
        " Rotational constants (GHZ):           5.1234000           2.4567000           1.7890000",
        " ",
        f" Zero-point correction=                           {zpe:.6f} (Hartree/Particle)",
        f" Thermal correction to Energy=                    {thermal_e:.6f}",
        f" Thermal correction to Enthalpy=                  {thermal_h:.6f}",
        f" Thermal correction to Gibbs Free Energy=         {thermal_g:.6f}",
        f" Sum of electronic and zero-point Energies=      {energy + zpe:.6f}",
        f" Sum of electronic and thermal Energies=         {energy + thermal_e:.6f}",
        f" Sum of electronic and thermal Enthalpies=       {energy + thermal_h:.6f}",
        f" Sum of electronic and thermal Free Energies=    {energy + thermal_g:.6f}",
        " ",
        f" Zero-point vibrational energy      {zpe * 2625.4996 * 1000:15.6f} (Joules/Mol)",
        f"                                  {zpe * 627.5095:15.6f} (Kcal/Mol)",
    ]


def _td_lines(seed: int, nstates: int = 10) -> list[str]:
    lines = []
    for index in range(1, min(nstates, 10) + 1):
        ev = 2.5 + index * 0.42 + _stable_jitter(f"{seed}-td-{index}") * 0.1
        nm = 1239.84193 / ev
        lines.append(
            f" Excited State   {index:3d}:      Singlet-A  {ev:8.4f} eV {nm:8.2f} nm  f={0.02 * index:6.4f}  <S**2>={0.0000:.4f}"
        )
    return lines


def _header(data, atoms, charge, multiplicity, config: EmulatorConfig) -> list[str]:
    formula = formula_from_atoms([a.symbol for a in atoms])
    return [
        "",
        " Entering Gaussian System, Link 0=/opt/g16/g16",
        " ***************************************************************",
        " **********                Gaussian 16                 **********",
        " **********              Revision  C.01                **********",
        " ***************************************************************",
        f" Gaussian 16:  ES64L-G16Rev{config.revision}  20-Nov-2026",
        f" Gaussian 16, Revision  {config.revision}",
        " ",
        f" #p {data.route.lstrip('#').lstrip('p').strip()}",
        " ",
        " " + (data.title or "Gaussian 16 job"),
        " ",
        f" Charge = {charge:3d} Multiplicity = {multiplicity:3d}",
        " ",
        f" NAtoms=    {len(atoms):5d} NQM=        {len(atoms):5d} NQMF=       0 NMMI=      0 NMMIF=      0",
        f" Stoichiometry    {formula}",
        " ",
        f" Full point group                 C1      NOpIn=       1 No. of degrees of freedom: {3 * len(atoms):5d}",
        " ",
    ]


def render_gaussian_log(gjf_text: str, config: EmulatorConfig | None = None) -> str:
    config = config or EmulatorConfig()
    data = parse_gjf(gjf_text)
    atoms = list(config.forced_geometry or data.atoms)
    route_lower = data.route.lower()
    is_opt = bool("opt" in route_lower or "irc" in route_lower)
    is_freq = "freq" in route_lower
    is_td = "td" in route_lower or "cis" in route_lower
    energy = emulated_energy(atoms, config.seed) + config.energy_shift_hartree
    seed = hashlib.sha256(gjf_text.encode("utf-8")).hexdigest()[:12]
    charge = data.charge
    multiplicity = data.multiplicity
    method_label = "RB3LYP" if multiplicity == 1 else "UB3LYP"
    time_cursor = 0

    lines: list[str] = _header(data, atoms, charge, multiplicity, config)
    if data.modredundant:
        # Real Gaussian echoes the section it read; audit_constraints compares this with
        # the request, so the offline path must print it too.
        lines.extend(
            [" The following ModRedundant input section has been read:", *data.modredundant, ""]
        )
    if is_opt:
        lines.extend([" Link1: Proceeding to internal job step number  1.", ""])
        for step in range(1, config.opt_steps + 1):
            step_energy = energy + 0.012 / step
            time_cursor += 15
            lines.extend(
                [
                    f" Step number   {step} out of a maximum of  {100:3d}",
                    "",
                    _rotation_table(atoms),
                    "",
                    f" SCF Done:  E({method_label}) =  {step_energy:.9f}     A.U. after   12 cycles",
                    "             NFock= 12  Conv=0.12D-08     -V/T= 2.0045",
                    "",
                    "         Item               Value     Threshold  Converged?",
                    " Maximum Force            0.000012     0.000450     YES",
                    " RMS     Force            0.000008     0.000300     YES",
                    " Maximum Displacement     0.000103     0.001800     YES",
                    " RMS     Displacement     0.000061     0.001200     YES",
                    "",
                ]
            )
        if config.fail == "opt_not_converged":
            lines.extend(
                [
                    " Optimization stopped.",
                    "",
                    " -- Number of steps exceeded,  NStep=  100",
                    " Error termination request processed by link 9999.",
                    f" Error termination via Lnk1e in /opt/g16/l9999.exe at {_fmt_time(time_cursor + 10)}.",
                ]
            )
            return _maybe_truncate("\n".join(lines) + "\n", config)
        lines.extend(
            [
                " Optimization completed.",
                "    -- Stationary point found.",
                "",
                _rotation_table(atoms),
                "",
                f" SCF Done:  E({method_label}) =  {energy:.9f}     A.U. after   10 cycles",
                "",
            ]
        )
        if not is_freq:
            lines.append(f" Normal termination of Gaussian 16 at {_fmt_time(time_cursor + 12)}.")
    else:
        lines.extend(
            [
                _rotation_table(atoms),
                "",
                f" SCF Done:  E({method_label}) =  {energy:.9f}     A.U. after   10 cycles",
                "",
                " Dipole moment (field-independent basis, Debye):",
                "    X=     0.0000    Y=     0.0000    Z=     0.0000  Tot=     0.0000",
                "",
            ]
        )
        if not is_freq:
            if config.fail == "scf":
                lines.extend(
                    [
                        " Convergence failure after  128 cycles.",
                        " >>>>>>>>>> Convergence criterion not met.",
                        f" Error termination via Lnk1e in /opt/g16/l502.exe at {_fmt_time(time_cursor + 30)}.",
                    ]
                )
            else:
                lines.append(f" Normal termination of Gaussian 16 at {_fmt_time(time_cursor + 12)}.")

    if is_freq:
        time_cursor += 20
        lines.extend(
            [
                "",
                " Link1: Proceeding to internal job step number  2.",
                "",
                _rotation_table(atoms),
                "",
                f" SCF Done:  E({method_label}) =  {energy:.9f}     A.U. after   10 cycles",
                "",
                " Harmonic frequencies (cm**-1), IR intensities (KM/Mole), Raman scattering",
                " activities (A**4/AMU), depolarization ratios for plane and unpolarized",
                " incident light, reduced masses (AMU), force constants (mDyne/A),",
                " and normal coordinates:",
            ]
        )
        if config.fail == "scf":
            lines.extend(
                [
                    " Convergence failure after  128 cycles.",
                    "",
                    " >>>>>>>>>> Convergence criterion not met.",
                    f" Error termination via Lnk1e in /opt/g16/l502.exe at {_fmt_time(time_cursor + 30)}.",
                ]
            )
            return _maybe_truncate("\n".join(lines) + "\n", config)
        values = _frequencies(atoms, seed, imaginary=config.fail == "imaginary")
        lines.extend(["", _frequency_block(values, seed)])
        lines.extend(
            [
                "",
                " Low frequencies ---   -0.0001    0.0000    0.0000    0.0002    0.0003    0.0004",
                " Low frequencies ---   62.1234   87.4567  120.7890",
                " ",
            ]
        )
        if config.fail == "freq":
            lines.extend(
                [
                    " >>>>>>>>>> Convergence criterion not met.",
                    " >>>>>>>>>> Convergence failure -- symmetric matrix not positive definite.",
                    f" Error termination via Lnk1e in /opt/g16/l716.exe at {_fmt_time(time_cursor + 35)}.",
                ]
            )
            return _maybe_truncate("\n".join(lines) + "\n", config)
        lines.extend(_thermochemistry_lines(atoms, energy, seed))
        lines.append("")
        lines.extend(_charges(atoms))
        if is_td:
            lines.extend(_td_lines(seed))
        lines.append(f" Normal termination of Gaussian 16 at {_fmt_time(time_cursor + 40)}.")

    return _maybe_truncate("\n".join(lines) + "\n", config)


def _charges(atoms: list[Atom]) -> list[str]:
    lines = [" Mulliken charges:", " "]
    for index, atom in enumerate(atoms, start=1):
        charge_value = 0.0
        if atom.symbol.capitalize() == "O":
            charge_value = -0.55
        elif atom.symbol.capitalize() == "H":
            charge_value = 0.28
        lines.append(f"{index:6d} {atom.symbol.capitalize():>3s} {charge_value:12.6f}")
    lines.append(" Sum of Mulliken charges =   0.00000")
    lines.append("")
    return lines


def _maybe_truncate(text: str, config: EmulatorConfig) -> str:
    if config.fail != "truncated":
        return text
    lines = text.split("\n")
    keep = max(10, int(len(lines) * 0.65))
    return "\n".join(lines[:keep]) + "\n"


def render_progress_log(gjf_text: str, fraction: float = 0.5) -> str:
    """A partial log, as if Gaussian were still running."""
    full = render_gaussian_log(gjf_text, EmulatorConfig())
    lines = full.split("\n")
    keep = max(8, int(len(lines) * max(0.05, min(0.95, fraction))))
    return "\n".join(lines[:keep]) + "\n"
