"""Markdown and CSV report generation with evidence locations."""

from __future__ import annotations

import csv
import datetime as dt
from pathlib import Path

from .domain.models import (
    ComparisonResult,
    GaussianReport,
    PlanRevision,
    Project,
    RunRecord,
    ScienceState,
    Structure,
)

KJ_PER_KCAL = 4.184


def render_markdown(
    *,
    project: Project,
    plan: PlanRevision | None,
    structure: Structure | None,
    runs: list[RunRecord],
    reports: dict[str, GaussianReport],
    comparison: ComparisonResult | None = None,
    checks: dict[str, list[dict]] | None = None,
) -> str:
    checks = checks or {}
    lines: list[str] = []
    lines.append(f"# {project.name} · Gaussian 16 计算报告")
    lines.append("")
    lines.append(f"生成时间：{dt.datetime.now().strftime('%Y-%m-%d %H:%M')}")
    lines.append("")
    if plan and structure:
        options = plan.options
        lines.extend(
            [
                "## 计算方案",
                "",
                "| 项目 | 值 |",
                "| --- | --- |",
                f"| 方案 | {plan.name}（第 {plan.revision} 版） |",
                f"| 任务 | {options.task_kind.label_zh} |",
                f"| 方法/基组 | {options.method}/{options.basis} |",
                f"| 电荷/多重度 | {options.charge} / {options.multiplicity} |",
                f"| 溶剂 | {options.solvent or '气相'}（{options.solvent_model}） |",
                f"| 色散校正 | {options.dispersion} |",
                f"| 核数 / 内存 | {plan.resources.nproc} / {options.mem} |",
                f"| 分区 / 时限 | {plan.resources.partition} / {plan.resources.walltime} |",
                f"| 结构 | {structure.name}（{structure.formula}，{len(structure.atoms)} 原子） |",
                f"| 结构 SHA256 | `{structure.sha256 or '未记录'}` |",
                f"| 快照 SHA256 | `{plan.snapshot_hash}` |",
                "",
            ]
        )
        if plan.notes:
            lines.extend([f"**研究问题与假设。** {plan.notes}", ""])

    if comparison and comparison.entries:
        lines.extend(["## 结果比较", ""])
        lines.append("| 任务 | 电子能量 E (Eh) | 自由能 G (Eh) | ΔG (kcal/mol) | ΔG (kJ/mol) | 虚频 | 优化收敛 | 正常终止 |")
        lines.append("| --- | ---: | ---: | ---: | ---: | ---: | :---: | :---: |")
        for entry in comparison.entries:
            delta_kcal = entry.relative_gibbs_kcal
            delta_kj = delta_kcal * KJ_PER_KCAL if delta_kcal is not None else None
            lines.append(
                "| {label} | {e} | {g} | {dg} | {dkj} | {imag} | {conv} | {term} |".format(
                    label=entry.label,
                    e=_num(entry.electronic_energy_hartree, 8),
                    g=_num(entry.gibbs_hartree, 8),
                    dg=_num(delta_kcal, 2),
                    dkj=_num(delta_kj, 2),
                    imag=entry.imaginary_count,
                    conv="是" if entry.converged else "否",
                    term="是" if entry.normal_termination else "否",
                )
            )
        lines.append("")
        if comparison.delta_g_kcal is not None:
            lines.extend(
                [
                    f"**ΔG = G(B) − G(A) = {comparison.delta_g_kcal:.2f} kcal/mol "
                    f"（{comparison.delta_g_kcal * KJ_PER_KCAL:.2f} kJ/mol）。**",
                    "",
                ]
            )
        lines.append(f"可比较性：{'通过' if comparison.comparable else '需要复核'}")
        lines.append("")
        if comparison.issues:
            lines.append("阻断或需要复核的问题：")
            for issue in comparison.issues:
                lines.append(f"- {issue}")
            lines.append("")
        for note in comparison.notes:
            lines.append(f"- {note}")
        lines.append("")

    lines.extend(["## 各运行结果", ""])
    for run in runs:
        report = reports.get(run.id)
        job = report.job if report else None
        lines.append(f"### {run.display_name}")
        lines.append("")
        lines.append(f"- 运行 ID：`{run.id}`")
        lines.append(f"- 集群 / 账号：{run.cluster_id} / {run.username}")
        lines.append(f"- 调度作业号：{run.job_id or '未取得'}")
        lines.append(f"- 运行状态：{run.state.label_zh}，科学检查：{run.science_state.label_zh}")
        if job:
            lines.append(f"- Gaussian 版本：{report.program} {report.version}")
            if job.energy_hartree is not None:
                line = job.scf_energies[-1].line if job.scf_energies else 0
                lines.append(
                    f"- 电子能量：{job.energy_hartree:.8f} Eh（日志第 {line} 行）"
                )
            if job.thermochemistry.free_energy_hartree is not None:
                lines.append(
                    f"- 自由能 G：{job.thermochemistry.free_energy_hartree:.8f} Eh"
                    f"（日志第 {job.thermochemistry.lines.get('sum_g', 0)} 行，"
                    f"{job.thermochemistry.temperature_k or '?'} K）"
                )
            if job.imaginary_frequencies:
                lines.append(f"- 虚频：{job.imaginary_frequencies}")
            elif job.frequencies:
                lines.append(f"- 最低频率：{min(job.frequencies, key=lambda f: f.value_cm1).value_cm1:.1f} cm⁻¹")
            if job.geometry:
                lines.append(f"- 最终结构：{len(job.geometry)} 原子（日志第 {job.geometry_line} 行）")
            lines.append(f"- 终止状态：{report.terminated}")
        for check in checks.get(run.id, []):
            state = check.get("state", "")
            label = ScienceState(state).label_zh if state in ScienceState._value2member_map_ else state
            lines.append(f"- 检查 {check.get('name')}：{label} {check.get('detail', '')}")
        lines.append("")

    lines.extend(["## 数据来源", ""])
    for run in runs:
        report = reports.get(run.id)
        if not report:
            continue
        lines.append(
            f"- `{report.path or run.local_dir}`；SHA256 `{report.sha256 or '未记录'}`；"
            f"解析器版本 {report.parser_version}；{report.line_count} 行"
        )
    lines.append("")
    if plan and plan.literature:
        lines.extend(["## 文献依据", ""])
        for item in plan.literature:
            title = item.get("title", "未命名来源")
            url = item.get("url", "")
            note = item.get("note", "")
            lines.append(f"- {title}{f'（{url}）' if url else ''}{f'：{note}' if note else ''}")
        lines.append("")
    lines.extend(
        [
            "## 解释边界",
            "",
            "- 能量比较仅在方法、基组、溶剂、电荷、多重度和温度完全一致时成立。",
            "- 自由能来自谐振近似与刚性转子模型；低频模式会带来额外误差。",
            "- 报告中的数值均指向日志行号；修改输入或更换日志后应重新生成。",
            "",
        ]
    )
    return "\n".join(lines)


def write_markdown(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return path


def write_csv(path: Path, comparison: ComparisonResult) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(
            [
                "label",
                "run_id",
                "method",
                "basis",
                "charge",
                "multiplicity",
                "solvent",
                "temperature_K",
                "E_hartree",
                "G_hartree",
                "relative_G_kcal_per_mol",
                "relative_G_kJ_per_mol",
                "imaginary_modes",
                "optimization_converged",
                "normal_termination",
                "log_path",
            ]
        )
        for entry in comparison.entries:
            writer.writerow(
                [
                    entry.label,
                    entry.run_id,
                    entry.method,
                    entry.basis,
                    entry.charge,
                    entry.multiplicity,
                    entry.solvent or "gas",
                    entry.temperature_k or "",
                    "" if entry.electronic_energy_hartree is None else f"{entry.electronic_energy_hartree:.10f}",
                    "" if entry.gibbs_hartree is None else f"{entry.gibbs_hartree:.10f}",
                    ""
                    if entry.relative_gibbs_kcal is None
                    else f"{entry.relative_gibbs_kcal:.4f}",
                    ""
                    if entry.relative_gibbs_kcal is None
                    else f"{entry.relative_gibbs_kcal * KJ_PER_KCAL:.4f}",
                    entry.imaginary_count,
                    "yes" if entry.converged else "no",
                    "yes" if entry.normal_termination else "no",
                    entry.log_path,
                ]
            )
    return path


def _num(value: float | None, digits: int) -> str:
    return "" if value is None else f"{value:.{digits}f}"
