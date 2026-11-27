"""Gaussian input construction and preflight checks.

The builder turns a plan (job kind, method, basis, solvation, resources) into
the exact ``.gjf`` text shown to the user.  The same function feeds the form
preview and the agent, so a snapshot hash always means the same input.
"""

from __future__ import annotations

import re
from typing import Iterable

from ..clusters.slurm import slurm_mem
from ..domain.models import (
    Atom,
    ClusterConfig,
    GaussianOptions,
    PlanRevision,
    PreflightIssue,
    Severity,
    Structure,
    TaskKind,
    distance,
    formula_from_atoms,
)
from . import geometry as geometry_module
from .gjf import ATOMIC_NUMBER, GaussianInput, parse_gjf

TASK_KINDS = list(TaskKind)
SOLVENT_MODELS = ("smd", "cpcm", "pcm", "none")
DISPERSIONS = ("none", "gd3", "gd3bj", "d3zero")
JOB_LABELS = {kind: kind.label_zh for kind in TaskKind}

# Gaussian's SCRF solvent keywords.  Short names avoid commas in the route.
SOLVENTS: dict[str, str] = {}
for canonical, aliases in {
    "Water": ["water", "h2o", "水"],
    "Methanol": ["methanol", "meoh", "甲醇"],
    "Ethanol": ["ethanol", "etoh", "乙醇"],
    "Acetonitrile": ["acetonitrile", "mecn", "acn", "乙腈"],
    "Dichloromethane": ["dichloromethane", "dcm", "二氯甲烷"],
    "Chloroform": ["chloroform", "chcl3", "氯仿"],
    "Toluene": ["toluene", "phme", "甲苯"],
    "Benzene": ["benzene", "苯"],
    "Pyridine": ["pyridine", "py", "吡啶"],
    "THF": ["tetrahydrofuran", "thf", "四氢呋喃"],
    "DMSO": ["dimethyl sulfoxide", "dimethylsulfoxide", "dmso", "二甲基亚砜"],
    "DMF": ["n,n-dimethylformamide", "dimethylformamide", "dmf", "n,n-二甲基甲酰胺", "二甲基甲酰胺"],
    "EthylAcetate": ["ethyl acetate", "etoac", "乙酸乙酯"],
    "Acetone": ["acetone", "丙酮"],
    "DiethylEther": ["diethyl ether", "ether", "et2o", "乙醚"],
    "Hexane": ["hexane", "n-hexane", "正己烷"],
    "Cyclohexane": ["cyclohexane", "环己烷"],
    "AceticAcid": ["acetic acid", "acoh", "乙酸"],
    "TrifluoroaceticAcid": ["trifluoroacetic acid", "tfa", "三氟乙酸"],
    "Hexafluoroisopropanol": ["hexafluoroisopropanol", "hfip", "六氟异丙醇"],
    "Chlorobenzene": ["chlorobenzene", "氯苯"],
    "Nitromethane": ["nitromethane", "硝基甲烷"],
    "Sulfolane": ["sulfolane", "环丁砜"],
}.items():
    for alias in aliases:
        SOLVENTS[alias] = canonical

_MEM_RE = re.compile(r"^\d+(?:\.\d+)?(?:MB|GB|TB|MW|GW)$")
_SLURM_MEM_RE = re.compile(r"^\d+(?:\.\d+)?(?:[KMGT]B?)?$")
_TIME_RE = re.compile(r"^\d{1,3}:\d{2}(?::\d{2})?$")


class InputBuildError(ValueError):
    pass


def normalise_solvent(value: str | None) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    canonical = SOLVENTS.get(text.lower().replace("  ", " "))
    if canonical is None:
        raise InputBuildError(
            f"不支持的溶剂 {text!r}。请使用常见 SCRF 溶剂名（water、methanol、acetonitrile、"
            "dichloromethane、toluene、THF、DMSO、DMF 等），或在 extra_route 中显式写 SCRF。"
        )
    return canonical


def normalise_dispersion(value: str | None) -> str:
    text = (value or "none").strip().lower()
    if text in ("", "none", "off", "false"):
        return "none"
    if text in ("gd3", "d3", "d3zero"):
        return "gd3"
    if text in ("gd3bj", "d3bj"):
        return "gd3bj"
    raise InputBuildError('dispersion 必须是 none、gd3、gd3bj 或 d3zero')


def validate_mem(value: str) -> str:
    text = (value or "").strip().upper()
    if not _MEM_RE.match(text):
        raise InputBuildError("内存必须写成 16GB、8GB、2000MB 或 4MW 这样的形式")
    return text


def effective_slurm_mem_mb(value: str) -> int:
    """Slurm memory actually requested on the script, headroom included.

    ``render_job_script`` writes ``--mem`` with a 25% margin, so comparing a raw
    form value against ``%mem`` reports a false "不足 20%" for every plan.
    """
    text = (value or "").strip().upper()
    if not _SLURM_MEM_RE.match(text):
        return 0
    return _mem_to_mb(slurm_mem(text))


def validate_method(value: str) -> str:
    method = (value or "").strip()
    if not method:
        raise InputBuildError("方法不能为空")
    if re.search(r"\s", method):
        raise InputBuildError("方法中不能有空格；额外关键字请写入 extra_route")
    if "/" in method:
        raise InputBuildError("方法中不能包含“/”；基组是独立字段")
    return method


def validate_basis(value: str) -> str:
    basis = (value or "").strip()
    if not basis:
        raise InputBuildError("基组不能为空")
    if re.search(r"\s", basis):
        raise InputBuildError("基组中不能有空格")
    return basis


def _job_keywords(options: GaussianOptions) -> list[str]:
    kind = options.task_kind
    if kind is TaskKind.SINGLE_POINT:
        return ["sp"]
    if kind is TaskKind.OPT:
        return [f"opt=(maxcycles={options.opt_maxcycles})"]
    if kind is TaskKind.OPT_FREQ:
        return [f"opt=(maxcycles={options.opt_maxcycles})", "freq"]
    if kind is TaskKind.FREQ:
        return ["freq"]
    if kind is TaskKind.TS:
        return [f"opt=(ts,calcfc,noeigentest,maxcycles={options.opt_maxcycles})", "freq"]
    if kind is TaskKind.IRC:
        return ["irc=(calcfc,maxpoints=20,stepsize=10)"]
    if kind is TaskKind.SCAN:
        return ["opt=modredundant"]
    if kind is TaskKind.TD:
        return [f"td=(nstates={options.td_nstates},root={options.td_root})"]
    if kind is TaskKind.NMR:
        return ["nmr=giao"]
    if kind is TaskKind.CUSTOM:
        return []
    raise InputBuildError(f"未知任务类型 {kind}")


def build_route(options: GaussianOptions) -> tuple[str, list[str]]:
    """Return (route, warnings)."""
    if not isinstance(options.task_kind, TaskKind):
        options = GaussianOptions.from_dict(options.to_dict())
    method = validate_method(options.method)
    basis = validate_basis(options.basis)
    if options.task_kind is TaskKind.CUSTOM:
        custom = (options.custom_route or options.extra_route).strip()
        if not custom:
            raise InputBuildError("自定义任务需要填写完整的 route（例如 #p b3lyp/6-31g(d) opt）")
        if "\n" in custom or "\r" in custom:
            raise InputBuildError("自定义 route 必须是单行")
        if custom.lower().startswith("#p "):
            return "#p " + custom[3:].strip(), []
        if custom.startswith("#"):
            return "#p " + custom[1:].strip(), []
        return "#p " + custom, []

    extra = (options.extra_route or "").strip()
    if extra and ("\n" in extra or "\r" in extra):
        raise InputBuildError("extra_route 必须是单行")
    if "#" in extra:
        raise InputBuildError("extra_route 中不能包含 #，route 段会自动生成")

    model = (options.solvent_model or "smd").lower()
    if model not in SOLVENT_MODELS:
        raise InputBuildError("溶剂模型必须是 smd、cpcm、pcm 或 none")
    solvent = normalise_solvent(options.solvent) if model != "none" else None
    dispersion = normalise_dispersion(options.dispersion)

    parts = ["#p", f"{method}/{basis}", *_job_keywords(options)]
    if solvent:
        parts.append(f"scrf=({model},solvent={solvent})")
    if dispersion != "none":
        parts.append(f"em={dispersion}")
    if options.ultrafine:
        parts.append("int=ultrafine")
    if extra:
        parts.append(extra)
    warnings = []
    if options.task_kind is TaskKind.TS:
        warnings.append("过渡态优化需要化学上合理的初猜结构；力场构象通常不能直接作为 TS 初猜。")
    if options.task_kind is TaskKind.SCAN and not options.extra_modredundant.strip():
        raise InputBuildError('扫描任务需要在 extra_modredundant 中给出扫描坐标，例如 "B 1 2 S 20 0.05"')
    return " ".join(parts), warnings


def build_input(
    options: GaussianOptions,
    atoms: Iterable[Atom],
    *,
    chk_name: str = "",
    title: str = "",
) -> tuple[GaussianInput, str]:
    """Return the parsed input object and the exact file text."""
    atom_list = list(atoms)
    if not atom_list:
        raise InputBuildError("结构中没有原子")
    route, warnings = build_route(options)
    if not isinstance(options.charge, int):
        raise InputBuildError("总电荷必须是整数")
    if not isinstance(options.multiplicity, int) or options.multiplicity < 1:
        raise InputBuildError("多重度必须是正整数")
    nproc = int(options.nproc)
    if not 1 <= nproc <= 256:
        raise InputBuildError("核数必须在 1 到 256 之间")
    mem = validate_mem(options.mem)
    clean_title = _ascii_title(title or options.title or "Gaussian 16 job")

    chk = (chk_name or options.chk_name or "").strip()
    link0: dict[str, str] = {}
    lines: list[str] = []
    if options.write_chk:
        if not chk:
            chk = "gaussian-job.chk"
        if re.search(r"[\s]", chk):
            raise InputBuildError("chk 文件名不能包含空格")
        if not chk.lower().endswith(".chk"):
            chk += ".chk"
        link0["chk"] = chk
        lines.append(f"%chk={chk}")
    lines.append(f"%nprocshared={nproc}")
    lines.append(f"%mem={mem}")
    lines.append("")
    lines.append(route)
    lines.append("")
    lines.append(clean_title)
    lines.append("")
    lines.append(f"{options.charge} {options.multiplicity}")
    for atom in atom_list:
        lines.append(atom.as_xyz(6))
    lines.append("")
    mod_lines: list[str] = []
    for raw in (options.extra_modredundant or "").split("\n"):
        line = raw.strip()
        if not line:
            continue
        if line.startswith("#"):
            raise InputBuildError("extra_modredundant 中不能包含 route 注释")
        mod_lines.append(line)
    if mod_lines:
        lines.extend(mod_lines)
        lines.append("")

    text = "\n".join(lines) + "\n"
    gjf = parse_built(text)
    gjf.issues.extend(warnings)
    return gjf, text


def parse_built(text: str) -> GaussianInput:
    from .gjf import parse_gjf

    return parse_gjf(text)


def _ascii_title(value: str) -> str:
    cleaned = "".join(ch if 32 <= ord(ch) < 127 else " " for ch in value)
    cleaned = " ".join(cleaned.split())
    return (cleaned or "Gaussian 16 job")[:120]


def electronic_structure_issues(charge: int, multiplicity: int, atoms: list[Atom]) -> list[PreflightIssue]:
    """Charge/multiplicity consistency against the actual electron count."""
    issues: list[PreflightIssue] = []
    try:
        z_total = sum(ATOMIC_NUMBER[a.symbol.capitalize()] for a in atoms)
    except KeyError as exc:
        return [PreflightIssue(Severity.ERROR, "unknown_element", f"无法识别元素 {exc}", "结构")]
    electrons = z_total - charge
    if electrons <= 0:
        issues.append(
            PreflightIssue(Severity.ERROR, "electron_count", "电荷过大，电子数不为正", "电荷")
        )
        return issues
    if multiplicity < 1:
        issues.append(PreflightIssue(Severity.ERROR, "multiplicity", "多重度必须 ≥ 1", "多重度"))
    elif (electrons % 2 == 0) != (multiplicity % 2 == 1):
        issues.append(
            PreflightIssue(
                Severity.ERROR,
                "spin_parity",
                f"{electrons} 个电子（{'偶数' if electrons % 2 == 0 else '奇数'}）不可能有多重度 {multiplicity}",
                "多重度",
            )
        )
    if multiplicity > 5:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "high_multiplicity",
                f"多重度 {multiplicity} 较高，请确认过渡金属或激发态设置",
                "多重度",
            )
        )
    return issues


def normalise_custom_input(text: str) -> str:
    """Keep the user's original layout, but guarantee Gaussian's final blank line."""
    normalized = (text or "").replace("\r\n", "\n").replace("\r", "\n").strip("\n")
    if not normalized.strip():
        return ""
    return normalized + "\n\n"


def _custom_input_issues(
    text: str, plan: PlanRevision, cluster: ClusterConfig | None
) -> tuple[list[PreflightIssue], GaussianInput]:
    parsed = parse_gjf(text)
    issues: list[PreflightIssue] = []
    if not parsed.route.strip():
        issues.append(PreflightIssue(Severity.ERROR, "custom_route", "原始输入缺少以 # 开头的 route 行", "输入文件"))
    if not re.search(r"(?m)^\s*-?\d+\s+\d+\s*$", parsed.raw or text):
        issues.append(PreflightIssue(Severity.ERROR, "custom_charge", "原始输入缺少“电荷 多重度”行", "输入文件"))
    for note in parsed.issues:
        severity = Severity.WARNING
        issues.append(PreflightIssue(severity, "custom_parse", note, "输入文件"))
    nproc = parsed.link0.get("nprocshared", "").strip()
    if not nproc:
        issues.append(
            PreflightIssue(
                Severity.ERROR,
                "custom_nproc_missing",
                "原始输入缺少 %nprocshared：Gaussian 会退回环境默认线程数（常是整机核数），"
                "与 Slurm 分配不符会造成严重超订。请显式写 %nprocshared=<核数>。",
                "核数",
            )
        )
    elif nproc.isdigit() and int(nproc) != int(plan.resources.nproc):
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "custom_nproc",
                f"原始输入 %nprocshared={nproc} 与调度申请 {plan.resources.nproc} 核不同；"
                "请确认 Slurm 分配足够 CPU，否则 Gaussian 会失败。",
                "核数",
            )
        )
    mem = parsed.link0.get("mem", "").strip()
    if not mem:
        issues.append(
            PreflightIssue(
                Severity.ERROR,
                "custom_mem_missing",
                "原始输入缺少 %mem：请显式写 %mem=<内存>（例如 %mem=16GB），"
                "否则 Gaussian 按默认值分配内存，可能被调度器 OOM 杀死。",
                "内存",
            )
        )
    if parsed.modredundant:
        issues.extend(modredundant_issues(parsed.modredundant, parsed.atoms, field="输入文件"))
    if mem and _MEM_RE.match(mem.upper()) and (cluster is None or cluster.supports_mem):
        gaussian_mb = _mem_to_mb(mem)
        slurm_mb = effective_slurm_mem_mb(plan.resources.mem)
        if slurm_mb and slurm_mb < gaussian_mb:
            issues.append(
                PreflightIssue(
                    Severity.ERROR,
                    "custom_mem",
                    f"原始输入 %mem={mem} 超过调度申请内存 {plan.resources.mem}",
                    "内存",
                )
            )
    return issues, parsed


MAX_TS_CONSTRAINTS = 4
LINEAR_ANGLE_LIMIT = 10.0


def modredundant_issues(
    modredundant: Iterable[str], atoms: Iterable[Atom], *, field: str = "输入文件"
) -> list[PreflightIssue]:
    """Catches the two ModRedundant traps that fail silently on the cluster.

    * ``B 4 13 1.35 F`` — a frozen coordinate with a value next to it is not frozen at
      that value (Gaussian drops the assignment); bake the number into the geometry
      first and keep the line value-free.
    * freezing an angle that is nearly 180° makes the redundant internal coordinates
      singular, which shows up as an ``l103`` crash mid-optimisation.
    """
    issues: list[PreflightIssue] = []
    try:
        constraints = geometry_module.parse_modredundant(modredundant)
    except geometry_module.GeometryError as exc:
        return [PreflightIssue(Severity.ERROR, "modred_syntax", str(exc), field)]
    atom_list = list(atoms)
    for constraint in constraints:
        if constraint.frozen and constraint.value is not None:
            issues.append(
                PreflightIssue(
                    Severity.ERROR,
                    "modred_frozen_value",
                    f"“{constraint.as_line()}”：带数值的 F 不会按该数值冻结（Gaussian 会丢弃这个赋值）。"
                    "请先把目标值直接建进坐标，再写成不带数值的 "
                    f"“{constraint.action} {' '.join(str(i) for i in constraint.atoms)} F”。",
                    field,
                )
            )
    if atom_list:
        for constraint in constraints:
            if constraint.action != "A" or not constraint.frozen:
                continue
            value = geometry_module.value_of(atom_list, constraint)
            if value is None:
                continue
            if value > 180.0 - LINEAR_ANGLE_LIMIT or value < LINEAR_ANGLE_LIMIT:
                issues.append(
                    PreflightIssue(
                        Severity.ERROR,
                        "modred_linear_angle",
                        f"“{constraint.as_line()}”当前角度 {value:.1f}°，接近直线。冻结近线性键角会让"
                        "内坐标矩阵病态，优化中途可能 l103 崩溃；如确实需要约束直线性，请改用 "
                        f"“L {' '.join(str(i) for i in constraint.atoms)} F”，或改为冻结相关的键长/二面角。",
                        field,
                    )
                )
    frozen = [constraint for constraint in constraints if constraint.frozen]
    if len(frozen) > MAX_TS_CONSTRAINTS:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "modred_many",
                f"共冻结 {len(frozen)} 个内坐标（建议 ≤{MAX_TS_CONSTRAINTS}）。约束越多，"
                "越容易出现冗余/病态组合，也越容易限制住真正的反应坐标。",
                field,
            )
        )
    return issues


def preflight(
    plan: PlanRevision,
    structure: Structure,
    cluster: ClusterConfig | None = None,
    *,
    gaussian_source: str = "",
) -> list[PreflightIssue]:
    """All checks the form and the agent run before a submission."""
    options = plan.options
    resources = plan.resources
    issues: list[PreflightIssue] = []
    raw_input = normalise_custom_input(options.custom_input)
    parsed = None
    if raw_input:
        custom_issues, parsed = _custom_input_issues(raw_input, plan, cluster)
        issues.extend(custom_issues)
    check_atoms = parsed.atoms if parsed and parsed.atoms else structure.atoms
    recorded_charge = parsed.charge if parsed and parsed.atoms else structure.charge

    if not check_atoms:
        if raw_input:
            issues.append(
                PreflightIssue(
                    Severity.WARNING,
                    "custom_geometry",
                    "未从原始输入中解析出笛卡尔坐标；Z-Matrix 等格式仍可提交，但结构预览和 RMSD 可能不可用。",
                    "结构",
                )
            )
        else:
            issues.append(PreflightIssue(Severity.ERROR, "empty_structure", "结构中没有任何原子", "结构"))
            return issues

    for atom in check_atoms:
        if atom.symbol.capitalize() not in ATOMIC_NUMBER:
            issues.append(
                PreflightIssue(Severity.ERROR, "unknown_element", f"未知元素 {atom.symbol}", "结构")
            )
            break

    if len(check_atoms) > 300:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "large_system",
                f"{len(check_atoms)} 个原子的频率计算可能超出时限，请确认资源",
                "结构",
            )
        )
    clash = _first_clash(check_atoms)
    if clash:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "atom_clash",
                f"原子 {clash[0]} 和 {clash[1]} 距离只有 {clash[2]:.2f} Å，请检查结构",
                "结构",
            )
        )

    if options.charge != recorded_charge:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "charge_mismatch",
                f"方案电荷 {options.charge} 与输入/结构记录 {recorded_charge} 不同",
                "电荷",
            )
        )
    issues.extend(electronic_structure_issues(options.charge, options.multiplicity, check_atoms))

    if not raw_input:
        try:
            _, warnings = build_route(options)
            for warning in warnings:
                issues.append(PreflightIssue(Severity.WARNING, "method_note", warning, "计算方法"))
        except InputBuildError as exc:
            issues.append(PreflightIssue(Severity.ERROR, "route", str(exc), "计算方法"))

    if not raw_input and (options.extra_modredundant or "").strip():
        issues.extend(
            modredundant_issues(
                (options.extra_modredundant or "").splitlines(), check_atoms, field="附加约束"
            )
        )
    if options.task_kind is TaskKind.FREQ:
        issues.append(
            PreflightIssue(
                Severity.INFO,
                "freq_on_input",
                "频率任务直接在输入结构上进行；只有已在同一方法下优化过的结构才适合求自由能。",
                "计算方法",
            )
        )
    if options.task_kind in (TaskKind.OPT, TaskKind.OPT_FREQ) and not options.ultrafine:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "integration_grid",
                "未使用 int=ultrafine；网格较粗时频率和能量可能有偏差。",
                "计算方法",
            )
        )

    if int(resources.nproc) < 1:
        issues.append(PreflightIssue(Severity.ERROR, "nproc", "核数必须 ≥ 1", "核数"))
    if int(options.nproc) > int(resources.nproc):
        issues.append(
            PreflightIssue(
                Severity.ERROR,
                "nproc_budget",
                f"Gaussian %nprocshared={options.nproc} 超过调度申请的 {resources.nproc} 个任务，作业会失败",
                "核数",
            )
        )
    if cluster and resources.nproc > cluster.max_nproc:
        issues.append(
            PreflightIssue(
                Severity.ERROR,
                "nproc_limit",
                f"核数 {resources.nproc} 超过当前集群配置上限 {cluster.max_nproc}",
                "核数",
            )
        )
    if cluster is None or cluster.supports_mem:
        if not _SLURM_MEM_RE.match((resources.mem or "").strip().upper()):
            issues.append(PreflightIssue(Severity.ERROR, "mem", "调度内存格式应为 16G、16GB 或 16000M", "内存"))
    if not _TIME_RE.match(resources.walltime or ""):
        issues.append(PreflightIssue(Severity.ERROR, "walltime", "时限应写成 HH:MM:SS", "时限"))
    if not (resources.partition or "").strip():
        issues.append(PreflightIssue(Severity.WARNING, "partition", "未选择分区，将使用集群默认分区", "分区"))
    if options.mem and _MEM_RE.match(options.mem.upper()):
        gaussian_mb = _mem_to_mb(options.mem)
        slurm_mb = effective_slurm_mem_mb(resources.mem)
        if cluster is not None and not cluster.supports_mem:
            issues.append(
                PreflightIssue(
                    Severity.INFO,
                    "mem_disabled",
                    f"该集群禁用 --mem；内存由分区决定，Gaussian %mem={options.mem}",
                    "内存",
                )
            )
        elif slurm_mb and slurm_mb < gaussian_mb:
            issues.append(
                PreflightIssue(
                    Severity.ERROR,
                    "mem_budget",
                    f"Gaussian %mem={options.mem} 超过调度申请内存 {resources.mem}，作业会被杀死",
                    "内存",
                )
            )
        elif slurm_mb and slurm_mb < gaussian_mb * 1.2:
            issues.append(
                PreflightIssue(
                    Severity.WARNING,
                    "mem_headroom",
                    "调度内存与 Gaussian %mem 之间余量不足 20%，建议调高申请内存",
                    "内存",
                )
            )
    if not gaussian_source:
        issues.append(
            PreflightIssue(
                Severity.WARNING,
                "gaussian_env",
                "尚未探测 Gaussian 环境；提交前请在“连接与设置 → Gaussian 环境”中探测或安装。",
                "Gaussian 环境",
            )
        )
    if plan.cluster_id.startswith("pku-wmjx2"):
        issues.append(
            PreflightIssue(
                Severity.INFO,
                "cluster_unverified",
                "未名教学二号的调度系统需要真实样例验证，当前配置仅作预留。",
                "集群",
            )
        )
    return issues


def _mem_to_mb(value: str) -> int:
    text = value.strip().upper()
    match = re.match(r"^(\d+(?:\.\d+)?)(MB|GB|TB|MW|GW|M|G|T|K)?B?$", text)
    if not match:
        return 0
    amount = float(match.group(1))
    unit = match.group(2) or "M"
    return int(
        amount
        * {
            "K": 1 / 1024,
            "M": 1,
            "MB": 1,
            "G": 1024,
            "GB": 1024,
            "T": 1024 * 1024,
            "TB": 1024 * 1024,
            "MW": 8,
            "GW": 8192,
        }[unit]
    )


def _first_clash(atoms: list[Atom]) -> tuple[int, int, float] | None:
    for i in range(len(atoms)):
        for j in range(i + 1, len(atoms)):
            d = distance(atoms[i], atoms[j])
            if d < 0.5:
                return i + 1, j + 1, d
    return None


def plan_summary(plan: PlanRevision, structure: Structure) -> dict:
    options = plan.options
    return {
        "name": plan.name,
        "revision": plan.revision,
        "task": options.task_kind.label_zh,
        "method": f"{options.method}/{options.basis}",
        "charge": options.charge,
        "multiplicity": options.multiplicity,
        "solvent": options.solvent or "气相",
        "formula": formula_from_atoms([a.symbol for a in structure.atoms]),
        "atoms": len(structure.atoms),
        "nproc": plan.resources.nproc,
        "mem": options.mem,
        "partition": plan.resources.partition,
        "walltime": plan.resources.walltime,
    }
