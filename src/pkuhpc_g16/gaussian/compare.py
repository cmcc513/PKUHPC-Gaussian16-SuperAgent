"""Scientific acceptance checks and conformer comparison."""

from __future__ import annotations

from dataclasses import dataclass

from ..domain.models import (
    ComparisonEntry,
    ComparisonResult,
    GaussianReport,
    ScienceState,
    TaskKind,
    rmsd,
)

HARTREE_TO_KCAL = 627.5094740631
HARTREE_TO_KJ = 2625.4996394799


@dataclass
class CheckOutcome:
    name: str
    state: ScienceState
    detail: str = ""

    def to_dict(self) -> dict:
        return {"name": self.name, "state": self.state.value, "detail": self.detail}


def overall_state(checks: list[CheckOutcome]) -> ScienceState:
    if any(c.state is ScienceState.FAILED for c in checks):
        return ScienceState.FAILED
    if any(c.state is ScienceState.INCOMPLETE for c in checks):
        return ScienceState.INCOMPLETE
    if any(c.state is ScienceState.WARNING for c in checks):
        return ScienceState.WARNING
    if any(c.state is ScienceState.PASSED for c in checks):
        return ScienceState.PASSED
    return ScienceState.PENDING


def evaluate(
    report: GaussianReport,
    *,
    task_kind: TaskKind,
    charge: int | None = None,
    multiplicity: int | None = None,
) -> list[CheckOutcome]:
    checks: list[CheckOutcome] = []
    job = report.job
    if job is None:
        return [CheckOutcome("日志完整性", ScienceState.FAILED, "日志中没有作业段")]

    checks.append(
        CheckOutcome(
            "正常终止",
            ScienceState.PASSED if job.normal_termination else ScienceState.FAILED,
            f"Gaussian {report.version} 于 {job.termination_time} 正常结束"
            if job.normal_termination
            else (job.error_message or "日志没有 Normal termination"),
        )
    )
    if job.scf_converged is False:
        checks.append(CheckOutcome("SCF 收敛", ScienceState.FAILED, "SCF 未收敛"))
    elif job.scf_energies:
        checks.append(CheckOutcome("SCF 收敛", ScienceState.PASSED, f"{len(job.scf_energies)} 个 SCF 能量"))

    if charge is not None and job.charge is not None and job.charge != charge:
        checks.append(
            CheckOutcome("电荷", ScienceState.FAILED, f"日志电荷 {job.charge} != 方案 {charge}")
        )
    if multiplicity is not None and job.multiplicity is not None and job.multiplicity != multiplicity:
        checks.append(
            CheckOutcome(
                "多重度", ScienceState.FAILED, f"日志多重度 {job.multiplicity} != 方案 {multiplicity}"
            )
        )

    if task_kind in (TaskKind.OPT, TaskKind.OPT_FREQ, TaskKind.TS):
        optimized = any(j.optimization_completed for j in report.jobs)
        if optimized:
            steps = next((j.optimization_steps for j in report.jobs if j.optimization_steps), None)
            checks.append(CheckOutcome("优化收敛", ScienceState.PASSED, f"完成 {steps or '?'} 步"))
        else:
            failure = next((j.optimization_failure for j in report.jobs if j.optimization_failure), "")
            checks.append(
                CheckOutcome(
                    "优化收敛",
                    ScienceState.FAILED,
                    failure or "日志没有 Optimization completed",
                )
            )

    if task_kind in (TaskKind.FREQ, TaskKind.OPT_FREQ, TaskKind.TS):
        mode_count = max(0, 3 * len(job.geometry) - 6) if job.geometry else 0
        if not job.frequencies:
            checks.append(CheckOutcome("频率", ScienceState.INCOMPLETE, "没有读到频率表"))
        else:
            imaginary = job.imaginary_frequencies
            expected_imaginary = 1 if task_kind is TaskKind.TS else 0
            if len(imaginary) == expected_imaginary:
                checks.append(
                    CheckOutcome(
                        "虚频",
                        ScienceState.PASSED,
                        f"{len(imaginary)} 个虚频"
                        + (f"（{imaginary[0]:.1f} cm$^{{-1}}$）" if imaginary else ""),
                    )
                )
            else:
                checks.append(
                    CheckOutcome(
                        "虚频",
                        ScienceState.WARNING if task_kind is not TaskKind.TS else ScienceState.FAILED,
                        f"{len(imaginary)} 个虚频" + (f"：{[round(f, 1) for f in imaginary[:5]]}" if imaginary else ""),
                    )
                )
            if mode_count and len(job.frequencies) < mode_count:
                checks.append(
                    CheckOutcome(
                        "频率数量", ScienceState.INCOMPLETE, f"{len(job.frequencies)}/{mode_count} 个模式"
                    )
                )
            if job.low_frequencies and min(abs(v) for v in job.low_frequencies) < 20:
                checks.append(
                    CheckOutcome(
                        "低频模式",
                        ScienceState.WARNING,
                        f"最低振动 {min(job.low_frequencies):.1f} cm⁻¹，可能是软模式，需复核",
                    )
                )
        if job.thermochemistry and job.thermochemistry.sum_electronic_thermal_gibbs_hartree is not None:
            checks.append(CheckOutcome("热化学", ScienceState.PASSED, "包含自由能 G"))
        else:
            checks.append(CheckOutcome("热化学", ScienceState.INCOMPLETE, "没有 Sum of electronic and thermal Free Energies"))

    return checks


def require_comparable(entries: list[ComparisonEntry]) -> list[str]:
    issues: list[str] = []
    if len(entries) < 2:
        return ["至少需要两个运行才能比较"]
    reference = entries[0]
    for entry in entries:
        if not entry.normal_termination:
            issues.append(f"{entry.label}：没有正常终止")
        if not entry.converged:
            issues.append(f"{entry.label}：几何优化未收敛")
        if entry.formula and reference.formula and entry.formula != reference.formula:
            issues.append(f"{entry.label}：分子式 {entry.formula} 与 {reference.formula} 不同")
        if entry.method and reference.method and entry.method.lower() != reference.method.lower():
            issues.append(f"{entry.label}：方法 {entry.method} 与 {reference.method} 不同")
        if entry.basis and reference.basis and entry.basis.lower() != reference.basis.lower():
            issues.append(f"{entry.label}：基组 {entry.basis} 与 {reference.basis} 不同")
        if entry.solvent != reference.solvent:
            issues.append(f"{entry.label}：溶剂条件与基准不同（{entry.solvent or '气相'}）")
        if entry.charge != reference.charge or entry.multiplicity != reference.multiplicity:
            issues.append(f"{entry.label}：电荷/多重度与基准不同")
        if (
            entry.temperature_k is not None
            and reference.temperature_k is not None
            and abs(entry.temperature_k - reference.temperature_k) > 0.1
        ):
            issues.append(f"{entry.label}：温度与基准不同")
        if entry.imaginary_count:
            issues.append(f"{entry.label}：有 {entry.imaginary_count} 个虚频，不是稳定极小点")
        if entry.gibbs_hartree is None:
            issues.append(f"{entry.label}：日志缺少自由能 G（频率/热化学段不完整）")
    return issues


def compare(entries: list[ComparisonEntry], reference_index: int = 0) -> ComparisonResult:
    result = ComparisonResult(entries=entries, reference_index=reference_index)
    if not entries:
        result.issues.append("没有可比较的运行")
        return result
    reference_index = max(0, min(reference_index, len(entries) - 1))
    reference = entries[reference_index]
    result.issues.extend(require_comparable(entries))
    result.notes.append("ΔG 基于各日志中的 Sum of electronic and thermal Free Energies，单位换算为 kcal/mol。")
    result.notes.append("标准态：Gaussian 默认 298.15 K、1 atm；所有运行必须使用相同条件。")

    for index, entry in enumerate(entries):
        if entry is reference:
            continue
        value = conformer_rmsd(entry, reference)
        entry.rmsd_angstrom = None if value != value else value
        if entry.rmsd_angstrom is not None and entry.rmsd_angstrom < 0.35 and entry.converged:
            result.issues.append(
                f"{entry.label}：与 {reference.label} 的重原子 RMSD 为 {entry.rmsd_angstrom:.2f} Å，"
                "两者可能是同一构象，不能当作两个不同构象比较"
            )
            entry.issues.append("与基准可能是同一构象")
    result.comparable = not result.issues

    for index, entry in enumerate(entries):
        if entry.gibbs_hartree is None or reference.gibbs_hartree is None:
            entry.relative_gibbs_kcal = None
            continue
        delta = entry.gibbs_hartree - reference.gibbs_hartree
        entry.relative_gibbs_kcal = delta * HARTREE_TO_KCAL
        if index == reference_index:
            result.delta_g_kcal = 0.0
            result.delta_g_kj = 0.0
        elif len(entries) == 2:
            result.delta_g_kcal = delta * HARTREE_TO_KCAL
            result.delta_g_kj = delta * HARTREE_TO_KJ
        if entry.electronic_energy_hartree is not None and reference.electronic_energy_hartree is not None:
            result.delta_e_kcal = (
                entry.electronic_energy_hartree - reference.electronic_energy_hartree
            ) * HARTREE_TO_KCAL
    return result


def entry_from_report(
    report: GaussianReport,
    *,
    run_id: str,
    label: str,
    route: str = "",
    log_path: str = "",
) -> ComparisonEntry:
    job = report.job
    if job is None:
        return ComparisonEntry(run_id=run_id, label=label, log_path=log_path)
    method, basis = parse_method_basis(job.route or route)
    solvent = parse_solvent(job.route or route)
    entry = ComparisonEntry(
        run_id=run_id,
        label=label,
        method=method,
        basis=basis,
        charge=job.charge or 0,
        multiplicity=job.multiplicity or 1,
        solvent=solvent,
        temperature_k=job.thermochemistry.temperature_k,
        electronic_energy_hartree=job.energy_hartree,
        gibbs_hartree=job.thermochemistry.free_energy_hartree
        if job.thermochemistry and job.thermochemistry.free_energy_hartree is not None
        else None,
        imaginary_count=len(job.imaginary_frequencies),
        converged=any(j.optimization_completed for j in report.jobs) or not _is_opt(job.route),
        normal_termination=job.normal_termination,
        formula=job.formula,
        log_path=log_path,
        log_line=job.thermochemistry.lines.get("sum_g", 0),
        geometry=list(job.geometry),
    )
    if not job.normal_termination:
        entry.issues.append(job.error_message or "未正常终止")
    if job.imaginary_frequencies:
        entry.issues.append(f"{len(job.imaginary_frequencies)} 个虚频")
    return entry


def _is_opt(route: str) -> bool:
    return bool(route and ("opt" in route.lower() or "irc" in route.lower()))


def parse_method_basis(route: str) -> tuple[str, str]:
    import re

    match = re.search(r"#?p?\s*([A-Za-z0-9()\-+*]+)/([A-Za-z0-9()\-,+*]+)", route or "", re.IGNORECASE)
    if not match:
        return "", ""
    return match.group(1), match.group(2)


def parse_solvent(route: str) -> str:
    import re

    match = re.search(r"scrf=\([^)]*solvent=([^,)]+)", route or "", re.IGNORECASE)
    return match.group(1) if match else ""


def conformer_rmsd(entry_a: ComparisonEntry, entry_b: ComparisonEntry) -> float:
    if not entry_a.geometry or not entry_b.geometry:
        return float("nan")
    return rmsd(entry_a.geometry, entry_b.geometry)
