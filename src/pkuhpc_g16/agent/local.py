"""Deterministic offline assistant used when no model API is configured.

It is intentionally rule-based: it turns a Chinese/English request into a plan
and an approval handoff, and it can report status, sync and compare.  Numeric
results always come from the parser, never from the rules.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..domain.models import GaussianOptions, ResourceRequest, ScienceState, TaskKind
from ..gaussian import chem
from ..gaussian.gjf import parse_structure
from ..paths import resource_root
from .tools import AgentContext, _plan_summary_text

METHOD_RE = re.compile(
    r"\b([A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*)\s*/\s*([A-Za-z0-9]+(?:\([A-Za-z0-9,]+\))?(?:[-+][A-Za-z0-9()]+)?)"
)
CHARGE_RE = re.compile(r"(?:电荷|charge)\s*[=:]?\s*(-?\d+)", re.IGNORECASE)
MULT_RE = re.compile(r"(?:多重度|multiplicity)\s*[=:]?\s*(\d+)", re.IGNORECASE)
NPROC_RE = re.compile(r"(\d+)\s*(?:核|cores?|cpus?|进程)", re.IGNORECASE)
MEM_RE = re.compile(r"(\d+)\s*GB", re.IGNORECASE)
TIME_RE = re.compile(r"(\d+)\s*(?:小时|hours?|h)\b", re.IGNORECASE)

SOLVENT_WORDS = {
    "水": "water",
    "water": "water",
    "甲醇": "methanol",
    "methanol": "methanol",
    "乙醇": "ethanol",
    "ethanol": "ethanol",
    "乙腈": "acetonitrile",
    "acetonitrile": "acetonitrile",
    "二氯甲烷": "dichloromethane",
    "dichloromethane": "dichloromethane",
    "甲苯": "toluene",
    "toluene": "toluene",
    "四氢呋喃": "thf",
    "thf": "thf",
    "dmso": "dmso",
    "dmf": "dmf",
}


@dataclass
class LocalReply:
    text: str
    handoff: dict | None = None
    data: dict = field(default_factory=dict)


class LocalAssistant:
    def __init__(self, context: AgentContext):
        self.context = context
        self.service = context.service
        self.store = context.service.store

    async def respond(self, text: str) -> LocalReply:
        lowered = text.lower().strip()
        if any(word in lowered for word in ("批准", "同意", "提交", "approve", "submit")):
            return await self._approve(lowered)
        if any(word in lowered for word in ("状态", "进度", "查询", "队列", "status", "progress")):
            return await self._status()
        if any(word in lowered for word in ("同步", "下载", "结果", "解析", "sync", "result")):
            return await self._sync_and_parse()
        compare_words = ("比较", "δg", "dg", "自由能差", "相对稳定", "compare")
        submitted = [r for r in self.store.list_runs() if r.job_id]
        if any(word in lowered for word in compare_words) and len(submitted) >= 2:
            return await self._compare()
        if any(word in lowered for word in ("安装", "install", "环境", "gaussian 在哪")):
            return self._install_help()
        if any(word in lowered for word in ("帮助", "能做什么", "help", "怎么用")):
            return self._help()
        return await self._create_plan(text)

    # -- intents ----------------------------------------------------------
    async def _approve(self, text: str) -> LocalReply:
        plans = self.store.list_plans()
        if not plans:
            return LocalReply("当前还没有方案。请先描述体系和方法，我会生成一个待批准方案。")
        plan = plans[0]
        preview = self.service.preview(plan.id)
        if not preview.ok:
            lines = "\n".join(f"- {issue.field or issue.code}：{issue.message}" for issue in preview.blocking_issues)
            return LocalReply(f"方案 {plan.name} 还有阻断问题，不能提交：\n{lines}")
        self.service.approve(plan.id, preview.snapshot_hash, "user")
        try:
            run = await self.service.submit(plan.id, preview.snapshot_hash, approved_by="user")
        except Exception as exc:  # noqa: BLE001
            return LocalReply(f"提交失败：{exc}")
        if run.job_id:
            return LocalReply(
                f"已提交 {run.display_name}，作业号 {run.job_id}，当前状态 {run.state.label_zh}。"
                "可以用“查询进度”查看，或运行结束后说“同步结果”。",
                data={"run_id": run.id, "job_id": run.job_id},
            )
        return LocalReply(
            f"提交结果待核实：{run.last_error}。请到“任务监控”中核实，确认队列里没有该作业后再新建运行。",
            data={"run_id": run.id},
        )

    async def _status(self) -> LocalReply:
        runs = self.store.list_runs()
        if not runs:
            return LocalReply("当前项目还没有运行记录。")
        lines = []
        for run in runs[:8]:
            if run.state.active and run.job_id:
                run = await self.service.refresh(run)
            lines.append(
                f"- {run.display_name}：作业 {run.job_id or '—'}，{run.state.label_zh}，"
                f"Gaussian 阶段 {run.gaussian_stage.label_zh}，检查 {run.science_state.label_zh}"
            )
        return LocalReply("当前运行：\n" + "\n".join(lines))

    async def _sync_and_parse(self) -> LocalReply:
        runs = self.store.list_runs()
        if not runs:
            return LocalReply("还没有运行可以同步。")
        lines = []
        for run in runs[:6]:
            if run.state.active:
                run = await self.service.refresh(run)
            if not run.job_id:
                continue
            try:
                report = self.service.report(run)
                if report is None or run.science_state is ScienceState.PENDING:
                    await self.service.sync(run)
                    report = self.service.parse(run)
                job = report.job
                energy = f"{job.energy_hartree:.8f} Eh" if job and job.energy_hartree is not None else "无能量"
                gibbs = (
                    f"，G = {job.thermochemistry.free_energy_hartree:.8f} Eh"
                    if job and job.thermochemistry and job.thermochemistry.free_energy_hartree is not None
                    else ""
                )
                lines.append(f"- {run.display_name}：{report.terminated}，{energy}{gibbs}，检查 {run.science_state.label_zh}")
            except Exception as exc:  # noqa: BLE001
                lines.append(f"- {run.display_name}：{exc}")
        return LocalReply("同步结果：\n" + "\n".join(lines))

    async def _compare(self) -> LocalReply:
        runs = [r for r in self.store.list_runs() if r.job_id]
        if len(runs) < 2:
            return LocalReply("至少需要两个运行才能比较。请先分别提交两个构象。")
        for run in runs:
            if self.service.report(run) is None:
                try:
                    await self.service.sync(run)
                    self.service.parse(run)
                except Exception:  # noqa: BLE001
                    pass
        result = self.service.compare([r.id for r in runs[:2]])
        lines = []
        for entry in result.entries:
            if entry.gibbs_hartree is None:
                lines.append(f"- {entry.label}：缺少自由能")
            else:
                lines.append(
                    f"- {entry.label}：G = {entry.gibbs_hartree:.8f} Eh，"
                    f"ΔG = {entry.relative_gibbs_kcal:.2f} kcal/mol"
                    if entry.relative_gibbs_kcal is not None
                    else f"- {entry.label}：G = {entry.gibbs_hartree:.8f} Eh"
                )
        if result.delta_g_kcal is not None:
            lines.append(f"\nΔG = {result.delta_g_kcal:.2f} kcal/mol。")
        if result.comparable:
            lines.append("两组条件一致，可作为同一方法下的相对自由能比较。")
        else:
            lines.append("还不能作为结论：" + "；".join(result.issues))
        return LocalReply("\n".join(lines), data={"delta_g_kcal": result.delta_g_kcal})

    def _install_help(self) -> LocalReply:
        cluster_id = self.context.settings.last_cluster_id
        env = self.service.cached_environment(cluster_id, self.context.username)
        if env and env.available:
            return LocalReply(
                f"当前集群已探测到 Gaussian {env.version}（来源：{env.source}）。"
                "可在“连接与设置 → Gaussian 环境”中重新探测或提交水分子验证作业。"
            )
        return LocalReply(
            "还没有可用的 Gaussian 16 环境。请在“连接与设置 → Gaussian 环境”中：\n"
            "1. 选择本机的 g16.tbz（或填写集群上已有的路径）；\n"
            "2. 指定安装目录（例如 ~/g16/16.C.01）；\n"
            "3. 点击“一键安装”，软件会校验 SHA256、解压、运行 bsd/install 并写入环境文件；\n"
            "4. 点击“验证 Gaussian”，提交水分子单点能作业，读到 SCF 能量即通过。"
        )

    def _help(self) -> LocalReply:
        return LocalReply(
            "我可以帮你：\n"
            "- 描述体系和计算方法，生成待批准的 Gaussian 方案；\n"
            "- 查询作业状态、同步日志并读取能量/自由能；\n"
            "- 比较两个构象的 ΔG，并指出条件不一致或虚频问题；\n"
            "- 说明 Gaussian 安装与验证步骤。\n"
            "未配置大模型时使用本地规则助手；配置模型后可进行更自由的对话与工具编排。"
        )

    # -- planning ---------------------------------------------------------
    async def _create_plan(self, text: str) -> LocalReply:
        structure = await self._resolve_structure(text)
        if structure is None:
            return LocalReply(
                "我还需要结构。可以用“结构”页导入 XYZ/SDF/GJF，或直接告诉我常见分子名（水、丁烷、苯、甲醇等）或 SMILES。"
            )
        method, basis = self._method_basis(text)
        kind = self._task_kind(text)
        solvent = self._solvent(text)
        charge = int(CHARGE_RE.search(text).group(1)) if CHARGE_RE.search(text) else structure.charge
        multiplicity = (
            int(MULT_RE.search(text).group(1)) if MULT_RE.search(text) else structure.multiplicity
        )
        nproc_match = NPROC_RE.search(text)
        nproc = int(nproc_match.group(1)) if nproc_match else 8
        mem_match = MEM_RE.search(text)
        mem = f"{mem_match.group(1)}GB" if mem_match else "16GB"
        time_match = TIME_RE.search(text)
        walltime = f"{int(time_match.group(1)):02d}:00:00" if time_match else "04:00:00"
        name = f"{structure.name} · {kind.label_zh}"
        options = GaussianOptions(
            task_kind=kind,
            method=method,
            basis=basis,
            charge=charge,
            multiplicity=multiplicity,
            solvent=solvent,
            title=name,
            nproc=nproc,
            mem=mem,
        )
        resources = ResourceRequest(nproc=nproc, mem=mem, walltime=walltime, partition="cpu")
        plan = self.service.create_plan(
            name=name,
            structure_id=structure.id,
            options=options,
            resources=resources,
            username=self.context.username,
            notes=text.strip()[:500],
        )
        preview = self.service.preview(plan.id)
        summary = _plan_summary_text(plan)
        if not preview.ok:
            issues = "\n".join(f"- {i.field or i.code}：{i.message}" for i in preview.blocking_issues)
            return LocalReply(f"已生成方案 {plan.name}，但预检有阻断问题：\n{issues}")
        warnings = [i.message for i in preview.issues if i.severity.value == "warning"]
        text_out = (
            f"已生成方案：{summary}。\n"
            f"预检通过（{len(warnings)} 个提示）。输入预览见方案卡；确认无误后点击“批准并提交”。"
        )
        if warnings:
            text_out += "\n提示：" + "；".join(warnings[:3])
        return LocalReply(
            text_out,
            handoff={
                "type": "approval",
                "plan_id": plan.id,
                "snapshot_hash": preview.snapshot_hash,
                "summary": summary,
                "input_text": preview.input_text,
                "script_text": preview.script_text,
                "issues": [i.message for i in preview.issues],
            },
            data={"plan_id": plan.id},
        )

    async def _resolve_structure(self, text: str):
        lowered = text.lower()
        existing = self.store.list_structures()
        if existing:
            for structure in existing:
                if structure.name.lower() in lowered:
                    return structure
        # explicit conformer words select the bundled butane templates
        if any(k in lowered for k in ("邻位", "gauche", "顺式")):
            if any("butane" in s.name.lower() for s in existing):
                return self._add_template("butane-gauche.xyz", "butane gauche")
        if any(k in lowered for k in ("反式", "anti")):
            if any("butane" in s.name.lower() for s in existing):
                return self._add_template("butane-anti.xyz", "butane anti")
        if "丁烷" in text or "butane" in lowered:
            conformer = "gauche" if any(k in lowered for k in ("gauche", "邻位", "60", "顺")) else "anti"
            return self._add_template(f"butane-{conformer}.xyz", f"butane {conformer}")
        if "水" in text or "water" in lowered:
            return self._add_template("water.xyz", "water")
        smiles_match = re.search(r"\bSMILES\s*[:：]\s*([^\s，,。]+)", text, re.IGNORECASE)
        if smiles_match:
            return self._add_smiles(smiles_match.group(1), smiles_match.group(1))
        if chem.looks_like_smiles(text.strip().split("\n")[0]) and len(text.strip()) < 120:
            return self._add_smiles(text.strip().split("\n")[0], "SMILES")
        name = self._guess_name(text)
        if name:
            try:
                embedded = chem.structure_from_name(name)
            except chem.ChemError:
                return None
            return self.service.add_structure(
                embedded.name,
                "xyz",
                embedded.xyz_text,
                embedded.atoms,
                embedded.charge,
                embedded.multiplicity,
            )
        return None

    def _add_template(self, filename: str, name: str):
        path = resource_root() / "templates" / filename
        if not path.exists():
            return None
        text = path.read_text(encoding="utf-8")
        structure = parse_structure(text, name)
        return self.service.add_structure(
            name,
            structure.source_format,
            structure.source_text,
            structure.atoms,
            structure.charge,
            structure.multiplicity,
        )

    def _add_smiles(self, smiles: str, name: str):
        try:
            embedded = chem.embed_smiles(smiles, name)
        except chem.ChemError:
            return None
        return self.service.add_structure(
            embedded.name,
            "xyz",
            embedded.xyz_text,
            embedded.atoms,
            embedded.charge,
            embedded.multiplicity,
        )

    @staticmethod
    def _guess_name(text: str) -> str | None:
        for alias in chem.ALIASES:
            if alias and alias in text.lower():
                return alias
        return None

    @staticmethod
    def _method_basis(text: str) -> tuple[str, str]:
        match = METHOD_RE.search(text)
        if match:
            return match.group(1), match.group(2)
        lowered = text.lower()
        method = "B3LYP"
        if "m06-2x" in lowered or "m062x" in lowered:
            method = "M06-2X"
        elif "wb97x-d" in lowered or "wb97xd" in lowered:
            method = "wB97X-D"
        elif "pbe0" in lowered:
            method = "PBE0"
        return method, "6-31G(d)"

    @staticmethod
    def _task_kind(text: str) -> TaskKind:
        lowered = text.lower()
        if "单点" in text or re.search(r"\bsp\b", lowered):
            return TaskKind.SINGLE_POINT
        if "过渡态" in text or re.search(r"\bts\b", lowered):
            return TaskKind.TS
        if "频率" in text and "优化" not in text and "opt" not in lowered:
            return TaskKind.FREQ
        if "优化" in text and "频率" not in text and "freq" not in lowered:
            return TaskKind.OPT
        return TaskKind.OPT_FREQ

    @staticmethod
    def _solvent(text: str) -> str | None:
        lowered = text.lower()
        if "溶剂" not in text and "smd" not in lowered and "pcm" not in lowered:
            return None
        for word, solvent in SOLVENT_WORDS.items():
            if word in lowered:
                return solvent
        return None
