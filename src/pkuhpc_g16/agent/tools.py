"""Typed actions shared by the GUI and the agent.

Every action the assistant can take is registered here with a JSON schema and
a handler.  Actions that need a secret or a human decision return a
``handoff`` instead of performing the step.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, replace
from typing import Any, Awaitable, Callable

from ..credentials import CredentialStore, api_key_name
from .. import billing
from ..clusters.slurm import SlurmAdapter
from ..domain.errors import AppError
from ..domain.models import (
    GaussianOptions,
    PlanRevision,
    ResourceRequest,
    RunState,
    TaskKind,
    ToolResult,
)
from ..gaussian import chem
from ..gaussian import geometry as geometry_module
from ..gaussian.gjf import parse_gjf, parse_structure
from ..providers import CrossrefRecord, SearchService, crossref_lookup
from ..providers.base import ToolSpec
from ..multiwfn import locator as multiwfn_locator
from ..multiwfn.service import SCHEME_RECIPES, MultiwfnService
from ..settings import AppSettings
from ..workflows.service import WorkflowService
from . import attachments as attachments_module
from . import plotting as plotting_module
from . import skills as skills_module

# ``wait_for_runs`` polls at most once every 10 minutes (the agreed ceiling for cluster
# queries) and never blocks a turn for more than 12 hours.
WAIT_DEFAULT_POLL_SECONDS = 120.0
WAIT_MIN_POLL_SECONDS = 15.0
WAIT_MAX_POLL_SECONDS = 600.0
WAIT_DEFAULT_TIMEOUT_MINUTES = 120.0
WAIT_MAX_TIMEOUT_MINUTES = 720.0
WAIT_MAX_CONSECUTIVE_ERRORS = 3


@dataclass
class AgentContext:
    service: WorkflowService
    settings: AppSettings
    credentials: CredentialStore
    conversation_id: str = ""
    username: str = ""
    autonomy: str = "manual"
    panel_snapshot: Callable[[], dict[str, Any]] | None = None
    ui_action: Callable[[str, dict[str, Any]], None] | None = None

    @property
    def auto_mode(self) -> bool:
        return self.autonomy == "auto"

    @property
    def project_id(self) -> str:
        return self.service.store.project.id

    @property
    def remote_root(self) -> str:
        base = self.settings.default_remote_base.rstrip("/")
        return f"{base}/{self.project_id}"

    def multiwfn(self) -> MultiwfnService:
        """The same service instance shape the UI uses, built per call."""
        return MultiwfnService(self.settings, self.service)

    def search_service(self) -> SearchService | None:
        config = self.settings.search_config()
        if config is None:
            return None
        key = self.credentials.get_secret(api_key_name(config.id)) or ""
        if not key and config.provider == "deepseek":
            for model in self.settings.model_configs:
                if model.provider == "deepseek":
                    key = self.credentials.get_secret(api_key_name(model.id)) or ""
                    if key:
                        break
        if not key and config.provider != "crossref":
            return None
        return SearchService(
            config.provider,
            key,
            config.max_results,
            config.timeout_s,
            config.base_url,
        )


class ToolRegistry:
    def __init__(self, context: AgentContext):
        self.context = context
        self._handlers: dict[str, Callable[[dict[str, Any]], Awaitable[ToolResult]]] = {}
        self._specs: dict[str, ToolSpec] = {}
        self._register_all()

    def specs(self) -> list[ToolSpec]:
        return list(self._specs.values())

    async def execute(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        handler = self._handlers.get(name)
        if handler is None:
            return ToolResult(ok=False, content=f"未知工具：{name}", error="unknown_tool")
        try:
            return await handler(arguments or {})
        except AppError as exc:
            return ToolResult(ok=False, content=exc.user_text(), error=exc.category, data=exc.to_dict())
        except Exception as exc:  # noqa: BLE001 - the model gets a readable error
            return ToolResult(ok=False, content=f"工具执行失败：{exc}", error=type(exc).__name__)

    # -- registration -----------------------------------------------------
    def _add(self, name: str, description: str, parameters: dict[str, Any], handler) -> None:
        self._specs[name] = ToolSpec(name=name, description=description, parameters=parameters)
        self._handlers[name] = handler

    def _register_all(self) -> None:
        self._add(
            "project_state",
            "查看当前项目的结构、方案、运行和集群环境摘要。任何规划前先调用。",
            {"type": "object", "properties": {}},
            self._project_state,
        )
        self._add(
            "list_skills",
            "列出系统内置技能：id、名称、适用任务、触发词和验收要点。不确定该用哪个技能时调用。",
            {"type": "object", "properties": {}},
            self._list_skills,
        )
        self._add(
            "read_skill",
            "读取某个内置技能的完整正文（触发条件、前置信息、标准流程、输入模板、验收清单、故障诊断、报告口径）。先用 list_skills 或系统提示词确认 skill_id；一次最多读 2 个。",
            {
                "type": "object",
                "properties": {
                    "skill_id": {"type": "string"},
                    "section": {
                        "type": "string",
                        "description": "只读取某个二级标题，例如“标准流程”“验收清单”；留空读取全文",
                        "default": "",
                    },
                },
                "required": ["skill_id"],
            },
            self._read_skill,
        )
        self._add(
            "get_panel_state",
            "读取工作台当前界面状态：活动选项卡、设计表单、选中结构/方案/运行、文件路径和上下文用量。需要与用户当前面板联动时先调用。",
            {"type": "object", "properties": {}},
            self._panel_state,
        )
        self._add(
            "focus_panel",
            "把工作台切到指定选项卡并选中对象，例如打开某个方案的设计页、任务监控中的运行或结果页的运行。",
            {
                "type": "object",
                "properties": {
                    "tab": {
                        "type": "string",
                        "enum": ["chat", "design", "monitor", "files", "results", "settings"],
                    },
                    "object_type": {
                        "type": "string",
                        "enum": ["", "structure", "plan", "run", "file"],
                        "default": "",
                    },
                    "object_id": {"type": "string", "default": ""},
                },
                "required": ["tab"],
            },
            self._focus_panel,
        )
        self._add(
            "add_structure",
            "把 XYZ 文本加入项目，返回结构 ID。若已有结构，不要重复添加。",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "结构名称，例如 butane-anti"},
                    "xyz_text": {"type": "string", "description": "XYZ 文件全文"},
                    "charge": {"type": "integer", "default": 0},
                    "multiplicity": {"type": "integer", "default": 1},
                },
                "required": ["name", "xyz_text"],
            },
            self._add_structure,
        )
        self._add(
            "structure_from_smiles",
            "用 SMILES 生成三维结构并加入项目（需要本机安装 RDKit），返回结构 ID。已有 XYZ 时用 add_structure。",
            {
                "type": "object",
                "properties": {
                    "smiles": {"type": "string"},
                    "name": {"type": "string", "description": "结构名称，留空则用 SMILES"},
                },
                "required": ["smiles"],
            },
            self._structure_from_smiles,
        )
        self._add(
            "create_plan",
            "创建计算方案（草稿）。返回 plan_id 和 snapshot_hash，随后必须调用 preview_plan。"
            "核数、分区、QOS 未指定时按“计算偏好”补齐（偏好上限见 compute_preferences）；"
            "用户明确要求超过偏好时传 ignore_preference=true。",
            {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "structure_id": {"type": "string"},
                    "task_kind": {
                        "type": "string",
                        "enum": [kind.value for kind in TaskKind],
                    },
                    "method": {"type": "string", "default": "B3LYP"},
                    "basis": {"type": "string", "default": "6-31G(d)"},
                    "charge": {"type": "integer"},
                    "multiplicity": {"type": "integer"},
                    "solvent": {"type": "string"},
                    "solvent_model": {"type": "string", "enum": ["smd", "cpcm", "pcm", "none"]},
                    "dispersion": {"type": "string", "enum": ["none", "gd3", "gd3bj"]},
                    "nproc": {"type": "integer", "default": 8},
                    "mem": {"type": "string", "default": "16GB"},
                    "partition": {"type": "string", "description": "留空则按计算偏好的节点类型选分区"},
                    "qos": {"type": "string", "enum": ["", "low", "normal", "high"]},
                    "walltime": {"type": "string", "default": "04:00:00"},
                    "title": {"type": "string"},
                    "extra_route": {"type": "string"},
                    "notes": {"type": "string"},
                    "ignore_preference": {"type": "boolean", "default": False},
                },
                "required": ["name", "structure_id", "task_kind"],
            },
            self._create_plan,
        )
        self._add(
            "update_plan",
            "修改已有方案的表单字段（方法、基组、电荷、多重度、溶剂、色散、核数、内存、分区、QOS、时限、标题、额外 route、备注），生成新修订并返回新 plan_id。随后用 preview_plan 查看输入与阻断问题。",
            {
                "type": "object",
                "properties": {
                    "plan_id": {"type": "string"},
                    "name": {"type": "string"},
                    "task_kind": {"type": "string", "enum": [kind.value for kind in TaskKind]},
                    "method": {"type": "string"},
                    "basis": {"type": "string"},
                    "charge": {"type": "integer"},
                    "multiplicity": {"type": "integer"},
                    "solvent": {"type": "string"},
                    "solvent_model": {"type": "string", "enum": ["smd", "cpcm", "pcm", "none"]},
                    "dispersion": {"type": "string", "enum": ["none", "gd3", "gd3bj"]},
                    "nproc": {"type": "integer"},
                    "mem": {"type": "string"},
                    "partition": {"type": "string"},
                    "qos": {"type": "string", "enum": ["", "low", "normal", "high"]},
                    "walltime": {"type": "string"},
                    "title": {"type": "string"},
                    "extra_route": {"type": "string"},
                    "notes": {"type": "string"},
                    "ignore_preference": {"type": "boolean", "default": False},
                },
                "required": ["plan_id"],
            },
            self._update_plan,
        )
        self._add(
            "preview_plan",
            "生成并展示方案输入文件、作业脚本与预检问题。",
            {"type": "object", "properties": {"plan_id": {"type": "string"}}, "required": ["plan_id"]},
            self._preview_plan,
        )
        self._add(
            "get_plan_input",
            "读取方案完整 Gaussian 输入文件（原始输入或程序生成）。需要核对扫描、限制性优化、赝势、混合基组时使用。",
            {"type": "object", "properties": {"plan_id": {"type": "string"}}, "required": ["plan_id"]},
            self._get_plan_input,
        )
        self._add(
            "set_plan_input",
            "用完整 Gaussian 输入文本创建方案新修订。会保留用户原文，可直接写扫描、ModRedundant、gen/genecp、混合基组、Link1 等高级设置。"
            "原文必须显式包含 %nprocshared=<核数> 与 %mem=<内存>（与 Slurm 申请一致），否则预检会阻断。返回新的 plan_id。",
            {
                "type": "object",
                "properties": {
                    "plan_id": {"type": "string"},
                    "input_text": {"type": "string"},
                    "name": {"type": "string"},
                    "nproc": {"type": "integer"},
                    "mem": {"type": "string"},
                    "partition": {"type": "string"},
                    "qos": {"type": "string", "enum": ["", "low", "normal", "high"]},
                    "walltime": {"type": "string"},
                    "notes": {"type": "string"},
                },
                "required": ["plan_id", "input_text"],
            },
            self._set_plan_input,
        )
        self._add(
            "read_run_file",
            "分页读取运行目录中的原始文件，默认读取 gaussian.log。可读 log/stdout/stderr/input/script，用于查看程序解析器未覆盖的原始输出。",            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "role": {
                        "type": "string",
                        "enum": ["log", "stdout", "stderr", "input", "script"],
                        "default": "log",
                    },
                    "start_line": {"type": "integer", "default": 1},
                    "max_lines": {"type": "integer", "default": 200},
                },
                "required": ["run_id"],
            },
            self._read_run_file,
        )
        self._add(
            "list_attachments",
            "列出当前会话中用户上传的附件（文本、图片、PDF）：id、名称、类型、大小、页数、可提取字符数。"
            "回答涉及用户提供的文件时先调用。",
            {"type": "object", "properties": {}},
            self._list_attachments,
        )
        self._add(
            "read_attachment",
            "分页读取用户附件的正文（文本文件或 PDF 提取出的文字）。图片没有可读文本，"
            "支持视觉的模型会随消息直接收到图片；否则只能给出元信息并请用户补充文字。",
            {
                "type": "object",
                "properties": {
                    "attachment_id": {
                        "type": "string",
                        "description": "附件 id，或附件文件名（支持唯一片段）",
                    },
                    "start_line": {"type": "integer", "default": 1},
                    "max_lines": {"type": "integer", "default": 200},
                },
                "required": ["attachment_id"],
            },
            self._read_attachment,
        )
        self._add(
            "list_batch",
            "列出设计页当前批次中的方案 ID、名称、版本和预检状态。",
            {"type": "object", "properties": {}},
            self._list_batch,
        )
        self._add(
            "add_to_batch",
            "把已通过预检的方案加入设计页批次。预检有阻断问题时会拒绝。",
            {"type": "object", "properties": {"plan_id": {"type": "string"}}, "required": ["plan_id"]},
            self._add_to_batch,
        )
        self._add(
            "remove_from_batch",
            "从设计页批次移除方案；只移除批次项，不删除方案。",
            {"type": "object", "properties": {"plan_id": {"type": "string"}}, "required": ["plan_id"]},
            self._remove_from_batch,
        )
        self._add(
            "clear_batch",
            "清空设计页批次（只移除批次项，不删除方案）。提交批次仍然只能由用户点击按钮完成。",
            {"type": "object", "properties": {}},
            self._clear_batch,
        )
        self._add(
            "submit_batch",
            "请求用户批准并提交当前批次。返回批量交接事件，由用户一次确认后提交。",
            {
                "type": "object",
                "properties": {
                    "plan_ids": {"type": "array", "items": {"type": "string"}},
                },
            },
            self._request_batch_submission,
        )
        self._add(
            "request_submission",
            "请求用户批准并提交方案。会返回需要人工批准的交接事件；不得自行批准。",
            {
                "type": "object",
                "properties": {"plan_id": {"type": "string"}},
                "required": ["plan_id"],
            },
            self._request_submission,
        )
        self._add(
            "submit_plan",
            "提交已获批准的方案快照。若没有批准记录，返回交接事件。",
            {
                "type": "object",
                "properties": {"plan_id": {"type": "string"}, "snapshot_hash": {"type": "string"}},
                "required": ["plan_id", "snapshot_hash"],
            },
            self._submit_plan,
        )
        self._add(
            "list_runs",
            "列出项目中的运行：任务名称、任务类型（由输入文件识别）、作业号与状态。",
            {"type": "object", "properties": {}},
            self._list_runs,
        )
        self._add(
            "rename_run",
            "给任务（运行）起一个用户可见的简短名称；任务名称由用户和 Agent 共同维护，不影响作业号或文件。",
            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "name": {"type": "string", "description": "简短名称，最多 80 字"},
                },
                "required": ["run_id", "name"],
            },
            self._rename_run,
        )
        self._add(
            "refresh_run",
            "向调度器查询一个运行的最新状态。",
            {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
            self._refresh_run,
        )
        self._add(
            "wait_for_runs",
            "循环等待计算（仅全自动权限）：按给定间隔反复查询运行状态，直到全部进入终态或超时后返回。"
            "手动权限下会直接拒绝，改为等用户提示再查看。",
            {
                "type": "object",
                "properties": {
                    "run_ids": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "要等待的运行 id；省略时等待项目中所有活动运行",
                    },
                    "poll_seconds": {
                        "type": "number",
                        "description": "两次查询的间隔秒数，15–600，默认 120",
                    },
                    "timeout_minutes": {
                        "type": "number",
                        "description": "整次等待的时长上限（分钟），默认 120，最大 720；超时后返回当前状态",
                    },
                },
            },
            self._wait_for_runs,
        )
        self._add(
            "sync_run",
            "下载运行的日志与调度输出到本地项目。",
            {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
            self._sync_run,
        )
        self._add(
            "parse_run",
            "解析已下载的 Gaussian 日志，返回能量、自由能与科学检查。",
            {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
            self._parse_run,
        )
        self._add(
            "compare_runs",
            "比较同一项目中的多个运行（默认全部），返回 ΔG 和可比较性问题。",
            {
                "type": "object",
                "properties": {
                    "run_ids": {"type": "array", "items": {"type": "string"}},
                    "reference_index": {"type": "integer", "default": 0},
                },
            },
            self._compare_runs,
        )
        self._add(
            "read_log_summary",
            "读取运行日志的关键数据与证据行号。",
            {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]},
            self._read_log_summary,
        )
        self._add(
            "measure_geometry",
            "测量结构的内坐标：指定键长/键角/二面角（1 起算的原子编号，与 ModRedundant 一致），"
            "并给出最近的非键接触。摆过渡态初猜前后都用它核对几何。",
            {
                "type": "object",
                "properties": {
                    "structure_id": {"type": "string", "description": "项目里的结构 id"},
                    "plan_id": {"type": "string", "description": "方案 id：优先用方案的原始输入坐标"},
                    "run_id": {"type": "string", "description": "运行 id：默认取日志里的最终几何"},
                    "xyz_text": {"type": "string", "description": "直接给 XYZ/GJF 文本"},
                    "frame": {
                        "type": "string",
                        "enum": ["final", "input"],
                        "description": "run_id 时取最终几何（final，默认）还是原始输入几何（input）",
                    },
                    "bonds": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                    "angles": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                    "dihedrals": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                    "max_contacts": {"type": "integer", "default": 5},
                },
            },
            self._measure_geometry,
        )
        self._add(
            "edit_geometry",
            "按内坐标直接改几何（相当于 GaussView 里拉键长/转二面角）：支持 bond/angle/dihedral 设定目标值，"
            "也可 translate/rotate 片段。默认会自动带着末端的整个片段一起动（按键长自动识别，如整个甲基），"
            "carry 可再补充要一起移动的原子。返回新的结构 id。",
            {
                "type": "object",
                "properties": {
                    "structure_id": {"type": "string", "description": "项目里的结构 id"},
                    "plan_id": {"type": "string", "description": "方案 id：优先用方案的原始输入坐标"},
                    "run_id": {"type": "string", "description": "运行 id：默认取日志里的最终几何"},
                    "xyz_text": {"type": "string", "description": "直接给 XYZ/GJF 文本"},
                    "frame": {
                        "type": "string",
                        "enum": ["final", "input"],
                        "description": "run_id 时取最终几何（final，默认）还是原始输入几何（input）",
                    },
                    "name": {"type": "string", "description": "新结构名称，默认在原名称后加 -edited"},
                    "edits": {
                        "type": "array",
                        "description": "按顺序执行的编辑",
                        "items": {
                            "type": "object",
                            "properties": {
                                "kind": {
                                    "type": "string",
                                    "enum": ["bond", "angle", "dihedral", "translate", "rotate"],
                                },
                                "atoms": {"type": "array", "items": {"type": "integer"}},
                                "value": {"type": "number", "description": "目标键长(Å)/键角(°)/二面角(°)"},
                                "carry": {"type": "array", "items": {"type": "integer"}},
                                "vector": {"type": "array", "items": {"type": "number"}},
                                "angle": {"type": "number", "description": "rotate 的角度(°)"},
                                "auto_fragment": {
                                    "type": "boolean",
                                    "default": True,
                                    "description": "默认 true：连同末端整个片段一起动；设 false 只动末端的那个原子",
                                },
                            },
                            "required": ["kind", "atoms"],
                        },
                    },
                },
                "required": ["edits"],
            },
            self._edit_geometry,
        )
        self._add(
            "interpolate_path",
            "在反应物与产物之间按分数线性插值，生成早/中/晚若干初猜结构（默认 0.4/0.5/0.6）。"
            "产物会先做刚体对齐；插值塌缩（180° 旋转）会明确警告。",
            {
                "type": "object",
                "properties": {
                    "reactant_structure_id": {"type": "string"},
                    "product_structure_id": {"type": "string"},
                    "reactant_xyz": {"type": "string", "description": "也可以直接给反应物 XYZ/GJF 文本"},
                    "product_xyz": {"type": "string", "description": "也可以直接给产物 XYZ/GJF 文本"},
                    "fractions": {
                        "type": "array",
                        "items": {"type": "number"},
                        "description": "插值分数，默认 [0.4, 0.5, 0.6]；0=反应物，1=产物",
                    },
                    "mapping": {
                        "type": "array",
                        "items": {"type": "array", "items": {"type": "integer"}},
                        "description": "原子映射 [[反应物编号, 产物编号], …]；省略时要求原子数顺序一致",
                    },
                    "name": {"type": "string", "description": "新结构名前缀，默认 path"},
                },
                "required": [],
            },
            self._interpolate_path,
        )
        self._add(
            "render_structure",
            "把结构渲染成 PNG 图片（球棍模型，可高亮关键键、标注原子号），保存到项目 plots/ 并显示在对话里，"
            "用于提交前给人看“像不像过渡态”。",
            {
                "type": "object",
                "properties": {
                    "structure_id": {"type": "string", "description": "项目里的结构 id"},
                    "plan_id": {"type": "string", "description": "方案 id：优先用方案的原始输入坐标"},
                    "run_id": {"type": "string", "description": "运行 id：默认取日志里的最终几何"},
                    "xyz_text": {"type": "string", "description": "直接给 XYZ/GJF 文本"},
                    "frame": {
                        "type": "string",
                        "enum": ["final", "input"],
                        "description": "run_id 时取最终几何（final，默认）还是原始输入几何（input）",
                    },
                    "title": {"type": "string"},
                    "highlights": {"type": "array", "items": {"type": "array", "items": {"type": "integer"}}},
                    "labels": {"type": "array", "items": {"type": "integer"}},
                    "file_name": {"type": "string"},
                },
            },
            self._render_structure,
        )
        self._add(
            "audit_constraints",
            "核对约束是否真的生效：读运行日志里 ModRedundant 回显，逐行比对请求的动作/原子/F，"
            "再用最终几何检查是否满足目标值。用在约束优化之后、把结果当过渡态初猜之前。",
            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "已同步的运行；默认读它的 input.gjf 与 gaussian.log"},
                    "input_text": {"type": "string"},
                    "log_text": {"type": "string"},
                    "bond_tolerance": {"type": "number", "default": 0.05},
                    "angle_tolerance": {"type": "number", "default": 2.0},
                },
            },
            self._audit_constraints,
        )
        self._add(
            "plot_chart",
            "把计算结果画成图片直接显示在对话里（折线/散点/柱状/条形）。"
            "数据必须来自日志或工具结果；会保存到项目 plots/ 目录并返回图片路径。",
            {
                "type": "object",
                "properties": {
                    "kind": {
                        "type": "string",
                        "enum": ["line", "scatter", "bar", "hbar"],
                        "description": "line 折线（如 UV-vis、扫描曲线）、scatter 散点（相关性）、bar/hbar 柱状/条形（比较）",
                    },
                    "title": {"type": "string"},
                    "xlabel": {"type": "string"},
                    "ylabel": {"type": "string"},
                    "series": {
                        "type": "array",
                        "description": "line/scatter 的数据：每组 {label, x, y, color?, linestyle?, marker?}",
                        "items": {
                            "type": "object",
                            "properties": {
                                "label": {"type": "string"},
                                "x": {"type": "array", "items": {"type": "number"}},
                                "y": {"type": "array", "items": {"type": "number"}},
                                "color": {"type": "string"},
                                "linestyle": {"type": "string"},
                                "marker": {"type": "string"},
                                "linewidth": {"type": "number"},
                            },
                            "required": ["y"],
                        },
                    },
                    "categories": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "bar/hbar 的类别名",
                    },
                    "values": {
                        "type": "array",
                        "items": {"type": "number"},
                        "description": "bar/hbar 的数值（与 categories 等长）",
                    },
                    "colors": {"type": "array", "items": {"type": "string"}},
                    "annotations": {
                        "type": "array",
                        "description": "图内标注：[{x, y, text, dx?, dy?}]（dx/dy 为像素偏移）",
                        "items": {"type": "object"},
                    },
                    "xlim": {"type": "array", "items": {"type": "number"}},
                    "ylim": {"type": "array", "items": {"type": "number"}},
                    "legend": {"type": "boolean", "default": True},
                    "grid": {"type": "boolean", "default": True},
                    "show_values": {"type": "boolean", "default": True},
                    "figsize": {
                        "type": "array",
                        "items": {"type": "number"},
                        "description": "图片尺寸（英寸），默认 [7.2, 4.6]",
                    },
                    "dpi": {"type": "integer", "default": 160},
                    "file_name": {"type": "string", "description": "文件名（不含扩展名），默认按类型自动命名"},
                },
                "required": ["kind"],
            },
            self._plot_chart,
        )
        self._add(
            "run_python",
            "在项目目录内运行一小段 Python 绘图脚本（matplotlib 已设 Agg），用于多面板图、"
            "自定义排版或从日志计算派生量。脚本结束返回新的图片路径；图片会显示在对话里。"
            "不能访问网络、不能调用系统命令或删除文件。",
            {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "完整 Python 代码；用 matplotlib 保存图片"},
                    "timeout_seconds": {
                        "type": "integer",
                        "description": "最长运行秒数，默认 60，最大 300",
                    },
                    "file_name": {"type": "string", "description": "脚本文件名，便于之后查找"},
                },
                "required": ["code"],
            },
            self._run_python,
        )
        self._add(
            "search_literature",
            "用当前配置的联网搜索 API（DeepSeek 官方 / Tavily / Brave）检索网页或文献，并用 Crossref 核验题录。",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "default": 5},
                },
                "required": ["query"],
            },
            self._search_literature,
        )
        self._add(
            "remote_list",
            "列出项目远端目录中的文件（只读，范围限于当前项目）。",
            {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"]},
            self._remote_list,
        )
        self._add(
            "remote_read_text",
            "读取项目远端目录中的文本文件（只读，范围限于当前项目）。",
            {
                "type": "object",
                "properties": {"path": {"type": "string"}, "max_bytes": {"type": "integer", "default": 20000}},
                "required": ["path"],
            },
            self._remote_read,
        )
        self._add(
            "cancel_run",
            "请求取消一个运行。未确认时返回交接事件，说明影响范围。",
            {
                "type": "object",
                "properties": {"run_id": {"type": "string"}, "confirmed": {"type": "boolean", "default": False}},
                "required": ["run_id"],
            },
            self._cancel_run,
        )
        self._add(
            "gaussian_status",
            "报告当前集群的 Gaussian 环境探测结果和安装入口。",
            {"type": "object", "properties": {}},
            self._gaussian_status,
        )
        self._add(
            "cluster_settings",
            "读取或修改集群的作业脚本设置。用 supports_mem 控制脚本是否写 #SBATCH --mem："
            "集群报“sbatch: error: --mem is disabled!”时把它设为 false（内存随申请核心数分配），"
            "extra_sbatch 可追加额外的 #SBATCH 行（例如 --qos、--reservation）。不改就是查询。",
            {
                "type": "object",
                "properties": {
                    "cluster_id": {"type": "string", "description": "留空表示当前集群"},
                    "supports_mem": {
                        "type": "boolean",
                        "description": "true 写 --mem；false 不写（集群按核心数分配内存）",
                    },
                    "extra_sbatch": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "额外的 #SBATCH 参数行，例如 [\"--qos=normal\"]",
                    },
                },
            },
            self._cluster_settings,
        )
        self._add(
            "list_partitions",
            "查询集群的真实 Slurm 分区（分区名、可用状态、时限、节点数）。分区名报 invalid partition 或"
            "不确定该填什么时先查这里，再用 update_plan 改方案的分区。",
            {
                "type": "object",
                "properties": {"cluster_id": {"type": "string", "description": "留空表示当前集群"}},
            },
            self._list_partitions,
        )
        self._add(
            "compute_preferences",
            "读取或修改计算偏好（单任务最大 CPU 核心数、节点类型普通/胖节点、QOS 等级）。"
            "these 偏好是 Agent 建方案时的默认值与核数上限，也显示在 Agent 面板与设置页；"
            "不传参数就是查询。修改后需告诉用户新的偏好。",
            {
                "type": "object",
                "properties": {
                    "max_nproc": {
                        "type": "integer",
                        "description": "单任务最大核数；0 表示不设上限",
                    },
                    "node_type": {
                        "type": "string",
                        "enum": ["standard", "fat", ""],
                        "description": "standard=普通节点，fat=胖节点，空字符串=不设偏好",
                    },
                    "qos": {
                        "type": "string",
                        "enum": ["low", "normal", "high", ""],
                        "description": "任务的 QOS 等级，空字符串=不设偏好",
                    },
                },
            },
            self._compute_preferences,
        )
        self._add(
            "billing_status",
            "查询机时费：已用金额、限额余额、低余额阈值与最近任务的计费明细（按运行时长、节点类型、核数与 QOS 估算）。"
            "可用 set_limit / alert_below 设置限额与提醒线，用 clear_limit=true 取消限额，reset=true 清零已用金额。",
            {
                "type": "object",
                "properties": {
                    "cluster_id": {"type": "string", "description": "留空表示当前集群"},
                    "username": {"type": "string", "description": "留空表示当前上机账号"},
                    "set_limit": {"type": "number", "description": "设置限额（元）；0 等同取消"},
                    "alert_below": {"type": "number", "description": "余额低于该值时提醒（元）"},
                    "clear_limit": {"type": "boolean", "default": False},
                    "reset": {"type": "boolean", "default": False},
                },
            },
            self._billing_status,
        )
        self._add(
            "multiwfn_status",
            "查询本机 Multiwfn 是否已启用与可用（版本、DLL、线程数、官网）。调用任何 multiwfn_* 工具前先看这里。",
            {"type": "object", "properties": {}},
            self._multiwfn_status,
        )
        self._add(
            "prepare_fchk",
            "对已结束的 Gaussian 运行执行 formchk 并把 input.fchk 下载到本地（本机波函数分析的前置步骤）。"
            "不弹确认框；下载多少就下多少。返回 fchk 路径、大小与 SHA256。发起前请用一句话告诉用户“将下载约 xx MB 的 fchk 到本地”。",
            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string", "description": "已结束的运行 ID（状态必须是完成/失败/取消）"},
                    "force": {"type": "boolean", "default": False, "description": "已存在时强制重新生成并下载"},
                },
                "required": ["run_id"],
            },
            self._prepare_fchk,
        )
        self._add(
            "multiwfn_orbitals",
            "在本机用 Multiwfn 生成分子轨道 cube 并以 3D 等值面/切片展示。给出 run_id 或本地 fchk_path 之一；"
            "orbitals 支持 HOMO,LUMO、HOMO-1、LUMO+2 或 21-22 这类写法。",
            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "fchk_path": {"type": "string", "description": "本地 .fchk/.fch/.molden/.wfn/.wfx（只引用不复制）"},
                    "orbitals": {"type": "string", "description": "默认 HOMO,LUMO"},
                    "quality": {"type": "string", "enum": ["low", "medium", "high"]},
                },
            },
            self._multiwfn_orbitals,
        )
        self._add(
            "multiwfn_qtaim",
            "在本机用 Multiwfn 做 QTAIM 拓扑分析：临界点表、键临界点的 ρ/∇²ρ/ε、键路径图。给出 run_id 或 fchk_path。",
            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "fchk_path": {"type": "string"},
                },
            },
            self._multiwfn_qtaim,
        )
        self._add(
            "multiwfn_charges",
            "在本机用 Multiwfn 计算原子电荷（scheme=mulliken 或 hirshfeld），返回逐原子电荷与总和校验。",
            {
                "type": "object",
                "properties": {
                    "run_id": {"type": "string"},
                    "fchk_path": {"type": "string"},
                    "scheme": {"type": "string", "enum": sorted(SCHEME_RECIPES), "default": "mulliken"},
                },
            },
            self._multiwfn_charges,
        )
        self._add(
            "multiwfn_read_output",
            "分页读取某次 Multiwfn 分析的原始输出（call_id 来自其它 multiwfn_* 工具的返回）。",
            {
                "type": "object",
                "properties": {
                    "call_id": {"type": "string"},
                    "start_line": {"type": "integer", "default": 1},
                    "max_lines": {"type": "integer", "default": 120},
                },
                "required": ["call_id"],
            },
            self._multiwfn_read_output,
        )

    # -- handlers ---------------------------------------------------------
    async def _multiwfn_status(self, args: dict[str, Any]) -> ToolResult:
        service = self.context.multiwfn()
        info = await asyncio.to_thread(service.status)
        payload = info.to_dict()
        payload.update(
            {
                "official_site": multiwfn_locator.OFFICIAL_SITE,
                "citation": multiwfn_locator.CITATION_TEXT,
                "recipes": sorted(service.recipes()),
                "charge_schemes": sorted(SCHEME_RECIPES),
            }
        )
        if info.usable:
            content = (
                f"Multiwfn {info.version} 可用（{info.exe_path}，{info.nthreads} 线程）。"
                f"可用分析：{'、'.join(sorted(service.recipes()))}。"
                f"若结果用于发表，正文必须引用：{multiwfn_locator.CITATION_TEXT.splitlines()[1]} 与 "
                f"{multiwfn_locator.CITATION_TEXT.splitlines()[2]}"
            )
        else:
            content = f"{multiwfn_locator.UNAVAILABLE_TEXT}\n下一步：{multiwfn_locator.SETUP_HINT}"
        return ToolResult(ok=info.usable, content=content, data=payload)

    async def _prepare_fchk(self, args: dict[str, Any]) -> ToolResult:
        run_id = str(args.get("run_id") or "").strip()
        if not run_id:
            return ToolResult(
                ok=False,
                content="需要 run_id：先 list_runs 找到已结束的运行。",
                data={"requires_run_id": True},
            )
        run = self.context.service.store.get_run(run_id)
        if run is None:
            return ToolResult(ok=False, content=f"找不到运行 {run_id}", error="unknown_run")
        stages: list[str] = []

        def progress(stage: str, done: int, total: int) -> None:
            if total:
                stages.append(f"{stage} {done / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MB")
            else:
                stages.append(stage)

        record = await self.context.service.prepare_fchk(
            run, force=bool(args.get("force", False)), on_progress=progress
        )
        path = self.context.service.store.abspath(record.local_relpath)
        size_mb = record.size / (1024 * 1024)
        return ToolResult(
            ok=True,
            content=(
                f"已准备好 fchk：{record.local_relpath}（{size_mb:.2f} MB）。"
                "可以直接用 multiwfn_orbitals / multiwfn_qtaim / multiwfn_charges 分析它。"
            ),
            data={
                "run_id": run.id,
                "fchk_path": str(path),
                "size": record.size,
                "sha256": record.sha256,
                "progress": stages[-3:],
            },
        )

    async def _multiwfn_run(
        self, args: dict[str, Any], recipe_id: str, extra: dict[str, Any] | None = None
    ) -> ToolResult:
        run_id = str(args.get("run_id") or "").strip()
        fchk_path = str(args.get("fchk_path") or "").strip()
        if not run_id and not fchk_path:
            return ToolResult(
                ok=False,
                content="需要 run_id 或 fchk_path 之一：run_id 用已下载的 fchk，fchk_path 直接引用本地文件。",
                data={"requires_input": True},
            )
        service = self.context.multiwfn()
        params = {key: value for key, value in (extra or {}).items() if value not in (None, "")}
        try:
            result = await service.analyze(
                recipe_id, run_id=run_id, fchk_path=fchk_path, params=params
            )
        except multiwfn_locator.MultiwfnUnavailable as exc:
            return ToolResult(
                ok=False,
                content=exc.user_text(),
                error=exc.category,
                data={"requires_setup": True},
            )
        data = dict(result.data)
        data.update({"call_id": result.call.id, "images": result.images, "notes": result.notes})
        if result.call.status != "ok":
            return ToolResult(ok=False, content=result.content, error="multiwfn_failed", data=data)
        if result.images and self.context.ui_action:
            self.context.ui_action("image_ready", {"images": result.images})
        return ToolResult(ok=True, content=result.content, data=data)

    async def _multiwfn_orbitals(self, args: dict[str, Any]) -> ToolResult:
        return await self._multiwfn_run(
            args,
            "orbitals.cube",
            {
                "orbitals": args.get("orbitals"),
                "quality": args.get("quality"),
            },
        )

    async def _multiwfn_qtaim(self, args: dict[str, Any]) -> ToolResult:
        return await self._multiwfn_run(args, "qtaim.topology")

    async def _multiwfn_charges(self, args: dict[str, Any]) -> ToolResult:
        service = self.context.multiwfn()
        try:
            recipe = service.recipe_for_scheme(str(args.get("scheme") or "mulliken"))
        except AppError as exc:
            return ToolResult(ok=False, content=exc.user_text(), error=exc.category, data=exc.to_dict())
        return await self._multiwfn_run(args, recipe.id)

    async def _multiwfn_read_output(self, args: dict[str, Any]) -> ToolResult:
        call_id = str(args.get("call_id") or "").strip()
        if not call_id:
            return ToolResult(ok=False, content="需要 call_id（来自其它 multiwfn_* 工具返回）。")
        service = self.context.multiwfn()
        try:
            payload = await asyncio.to_thread(
                service.read_output,
                call_id,
                int(args.get("start_line") or 1),
                int(args.get("max_lines") or 120),
            )
        except AppError as exc:
            return ToolResult(ok=False, content=exc.user_text(), error=exc.category, data=exc.to_dict())
        return ToolResult(
            ok=True,
            content=f"第 {payload['start_line']} 行起（共 {payload['total_lines']} 行）：\n"
            + "\n".join(payload["lines"]),
            data=payload,
        )

    async def _project_state(self, args: dict[str, Any]) -> ToolResult:
        store = self.context.service.store
        structures = [
            {"id": s.id, "name": s.name, "formula": s.formula, "atoms": len(s.atoms), "charge": s.charge, "multiplicity": s.multiplicity}
            for s in store.list_structures()
        ]
        plans = [
            {
                "id": p.id,
                "name": p.name,
                "revision": p.revision,
                "task": p.options.task_kind.value,
                "method": f"{p.options.method}/{p.options.basis}",
                "structure_id": p.structure_id,
                "snapshot_hash": p.snapshot_hash,
            }
            for p in store.list_plans()
        ]
        runs = [
            {
                "id": r.id,
                "job_name": r.job_name,
                "job_id": r.job_id,
                "state": r.state.value,
                "science": r.science_state.value,
                "stage": r.gaussian_stage.value,
            }
            for r in store.list_runs()
        ]
        env = self.context.service.cached_environment(self.context.settings.last_cluster_id, self.context.username)
        cluster = self.context.settings.cluster(self.context.settings.last_cluster_id)
        data = {
            "project": {"id": store.project.id, "name": store.project.name},
            "structures": structures,
            "plans": plans,
            "runs": runs,
            "cluster": self.context.settings.last_cluster_id,
            "scheduler": {
                "id": cluster.id,
                "name": cluster.name,
                "supports_mem": cluster.supports_mem,
                "default_partition": cluster.default_partition,
                "max_nproc": cluster.max_nproc,
                "extra_sbatch": list(cluster.extra_sbatch),
            },
            "gaussian_environment": env.to_dict() if env else None,
        }
        mem_note = "脚本写 --mem" if cluster.supports_mem else "不写 --mem（内存随核心数分配）"
        text = (
            f"项目 {store.project.name}：{len(structures)} 个结构、{len(plans)} 个方案、{len(runs)} 个运行。"
            f" 集群 {cluster.name}（{cluster.id}，{mem_note}）。"
            + (f" Gaussian 环境：{env.source} {env.version}。" if env else " 尚未探测 Gaussian 环境。")
        )
        return ToolResult(ok=True, content=text, data=data)

    async def _panel_state(self, args: dict[str, Any]) -> ToolResult:
        state = self.context.panel_snapshot() if self.context.panel_snapshot else {}
        if not state:
            return ToolResult(ok=False, content="界面状态尚不可用。", data={})
        tab = state.get("active_tab", "未知")
        selected = state.get("selected") or {}
        text = f"当前选项卡：{tab}；选中对象：{json.dumps(selected, ensure_ascii=False)}。"
        return ToolResult(ok=True, content=text, data=state)

    async def _focus_panel(self, args: dict[str, Any]) -> ToolResult:
        payload = {
            "tab": args.get("tab", ""),
            "object_type": args.get("object_type", ""),
            "object_id": args.get("object_id", ""),
        }
        if self.context.ui_action:
            self.context.ui_action("focus_panel", payload)
        return ToolResult(
            ok=True,
            content=f"已请求切换到 {payload['tab']} 选项卡"
            + (f"并选中 {payload['object_type']} {payload['object_id']}" if payload["object_id"] else "")
            + "。",
            data=payload,
        )

    async def _add_structure(self, args: dict[str, Any]) -> ToolResult:
        structure = parse_structure(args["xyz_text"], args.get("name") or "structure")
        added = self.context.service.add_structure(
            args.get("name") or structure.name,
            structure.source_format,
            structure.source_text,
            structure.atoms,
            int(args.get("charge", structure.charge)),
            int(args.get("multiplicity", structure.multiplicity)),
        )
        return ToolResult(
            ok=True,
            content=f"已加入结构 {added.name}（{added.formula}，{len(added.atoms)} 原子），ID {added.id}。",
            data={"structure_id": added.id, "formula": added.formula},
        )

    async def _create_plan(self, args: dict[str, Any]) -> ToolResult:
        store = self.context.service.store
        kind = TaskKind(args["task_kind"])
        structure = store.get_structure(args["structure_id"])
        cluster = self.context.settings.cluster(self.context.settings.last_cluster_id)
        preferences = billing.apply_preference(
            self.context.settings,
            cluster.id,
            nproc=int(args.get("nproc", 8)),
            partition=str(args.get("partition", "") or ""),
            qos=str(args.get("qos", "") or ""),
            respect=not bool(args.get("ignore_preference")),
        )
        nproc = preferences["nproc"]
        partition = preferences["partition"] or cluster.default_partition
        options = GaussianOptions(
            task_kind=kind,
            method=args.get("method", "B3LYP"),
            basis=args.get("basis", "6-31G(d)"),
            charge=int(args.get("charge", structure.charge)),
            multiplicity=int(args.get("multiplicity", structure.multiplicity)),
            solvent=args.get("solvent") or None,
            solvent_model=args.get("solvent_model", "smd"),
            dispersion=args.get("dispersion", "none"),
            title=args.get("title") or args.get("name", ""),
            nproc=nproc,
            mem=args.get("mem", "16GB"),
            extra_route=args.get("extra_route", ""),
        )
        resources = ResourceRequest(
            nproc=nproc,
            mem=args.get("mem", "16GB"),
            walltime=args.get("walltime", "04:00:00"),
            partition=partition,
            qos=preferences["qos"],
        )
        plan = self.context.service.create_plan(
            name=args["name"],
            structure_id=args["structure_id"],
            options=options,
            resources=resources,
            username=self.context.username,
            notes=args.get("notes", ""),
        )
        pref_suffix = (
            "\n计算偏好：" + "；".join(preferences["notes"]) + "。" if preferences["notes"] else ""
        )
        return ToolResult(
            ok=True,
            content=(
                f"已创建方案 {plan.name} 第 {plan.revision} 版"
                f"（{plan.options.task_kind.label_zh}，{plan.options.method}/{plan.options.basis}），"
                f"{plan.resources.nproc} 核、{plan.resources.mem}、分区 {plan.resources.partition}"
                f"{'、QOS ' + plan.resources.qos if plan.resources.qos else ''}，"
                f"plan_id={plan.id}，snapshot_hash={plan.snapshot_hash}。"
                f"下一步调用 preview_plan(plan_id={plan.id})。{pref_suffix}"
            ),
            data={
                "plan_id": plan.id,
                "snapshot_hash": plan.snapshot_hash,
                "nproc": plan.resources.nproc,
                "partition": plan.resources.partition,
                "qos": plan.resources.qos,
                "preference_notes": preferences["notes"],
            },
        )

    async def _structure_from_smiles(self, args: dict[str, Any]) -> ToolResult:
        smiles = str(args.get("smiles", "")).strip()
        if not smiles:
            return ToolResult(ok=False, content="缺少 SMILES。", data={})
        name = str(args.get("name") or smiles).strip()
        try:
            embedded = await asyncio.to_thread(chem.embed_smiles, smiles, name)
        except Exception as exc:  # noqa: BLE001 - ChemError or a missing RDKit
            return ToolResult(ok=False, content=f"无法从 SMILES 生成结构：{exc}", data={"smiles": smiles})
        structure = self.context.service.add_structure(
            embedded.name,
            "xyz",
            embedded.xyz_text,
            embedded.atoms,
            embedded.charge,
            embedded.multiplicity,
        )
        return ToolResult(
            ok=True,
            content=(
                f"已从 SMILES 生成结构 {structure.name}（{structure.formula}），"
                f"结构 ID={structure.id}，电荷 {structure.charge}，多重度 {structure.multiplicity}。"
            ),
            data={
                "structure_id": structure.id,
                "name": structure.name,
                "charge": structure.charge,
                "multiplicity": structure.multiplicity,
            },
        )

    async def _update_plan(self, args: dict[str, Any]) -> ToolResult:
        service = self.context.service
        parent = service.store.get_plan(args["plan_id"])
        options = replace(parent.options)
        resources = replace(parent.resources)
        fields = (
            "method",
            "basis",
            "charge",
            "multiplicity",
            "solvent",
            "solvent_model",
            "dispersion",
            "title",
            "extra_route",
        )
        for name in fields:
            if name in args and args[name] is not None:
                setattr(options, name, args[name])
        if "task_kind" in args and args["task_kind"]:
            options.task_kind = TaskKind(args["task_kind"])
        if "solvent" in args:
            options.solvent = str(args["solvent"]).strip() or None
        preferences = billing.apply_preference(
            self.context.settings,
            parent.cluster_id,
            nproc=int(args["nproc"]) if args.get("nproc") else resources.nproc,
            partition=str(args.get("partition", "") or ""),
            qos=str(args.get("qos", "") or ""),
            respect=not bool(args.get("ignore_preference")),
        )
        if "nproc" in args and args["nproc"]:
            options.nproc = preferences["nproc"]
            resources.nproc = preferences["nproc"]
        if "mem" in args and args["mem"]:
            options.mem = str(args["mem"])
            resources.mem = str(args["mem"])
        for name in ("partition", "walltime"):
            if name in args and args[name]:
                setattr(resources, name, str(args[name]))
        if "qos" in args:
            resources.qos = preferences["qos"]
        if "partition" in args and args["partition"]:
            resources.partition = str(args["partition"])
        elif not resources.partition:
            resources.partition = preferences["partition"]
        plan = service.revise_plan(
            parent.id,
            name=str(args.get("name") or parent.name).strip(),
            structure_id=parent.structure_id,
            options=options,
            resources=resources,
            cluster_id=parent.cluster_id,
            username=parent.username,
            notes=parent.notes if args.get("notes") is None else str(args["notes"]),
        )
        preview = service.preview(plan.id)
        if parent.id in service.batch_plan_ids():
            service.remove_from_batch(parent.id)
            if preview.ok:
                service.add_to_batch(plan.id)
        if self.context.ui_action:
            self.context.ui_action("batch_changed", {"plan_ids": service.batch_plan_ids()})
        blockers = [issue.message for issue in preview.issues if issue.severity.value == "error"]
        content = (
            f"已生成方案新修订 {plan.name} 第 {plan.revision} 版"
            f"（{plan.options.task_kind.label_zh}，{plan.options.method}/{plan.options.basis}），"
            f"plan_id={plan.id}，snapshot_hash={preview.snapshot_hash}。"
            f"{'预检通过。' if preview.ok else '仍有阻断问题：' + '；'.join(blockers[:5])}"
        )
        return ToolResult(
            ok=preview.ok,
            content=content,
            data={
                "old_plan_id": parent.id,
                "plan_id": plan.id,
                "snapshot_hash": preview.snapshot_hash,
                "issues": [issue.message for issue in preview.issues],
                "in_batch": plan.id in service.batch_plan_ids(),
            },
        )

    async def _preview_plan(self, args: dict[str, Any]) -> ToolResult:
        plan = self.context.service.store.get_plan(args["plan_id"])
        preview = self.context.service.preview(plan.id)
        issues = [
            {"severity": issue.severity.value, "code": issue.code, "field": issue.field, "message": issue.message}
            for issue in preview.issues
        ]
        warnings = [i for i in preview.issues if i.severity.value == "warning"]
        errors = [i for i in preview.issues if i.severity.value == "error"]
        text = (
            f"方案 {plan.name} 第 {plan.revision} 版预检：{len(errors)} 个阻断问题，{len(warnings)} 个警告，"
            f"plan_id={plan.id}，snapshot_hash={preview.snapshot_hash}。"
        )
        if errors:
            text += " 阻断：" + "；".join(i.message for i in errors)
        return ToolResult(
            ok=preview.ok,
            content=text,
            data={
                "plan_id": plan.id,
                "snapshot_hash": preview.snapshot_hash,
                "input_text": preview.input_text,
                "script_text": preview.script_text,
                "issues": issues,
                "blocking": preview.ok is False,
            },
        )

    async def _list_attachments(self, args: dict[str, Any]) -> ToolResult:
        items = self.context.service.store.list_attachments(self.context.conversation_id)
        if not items:
            return ToolResult(
                ok=True,
                content="当前会话没有附件。用户可以上传文本、图片或 PDF，在对话输入框旁点击“附件…”。",
                data={"attachments": []},
            )
        lines = []
        for attachment in items:
            kind_label = {"text": "文本", "image": "图片", "pdf": "PDF"}.get(
                attachment.kind, attachment.kind
            )
            detail = f"{attachment.pages} 页，" if attachment.pages else ""
            detail += f"{attachment.size / 1024:.0f} KB"
            if attachment.char_count:
                detail += f"，已提取 {attachment.char_count:,} 字符"
            elif attachment.kind == "image":
                detail += "，无文字"
            if attachment.note:
                detail += f"，{attachment.note}"
            lines.append(f"- {attachment.name}（{kind_label}；{detail}）· id={attachment.id}")
        return ToolResult(
            ok=True,
            content=f"当前会话共 {len(items)} 个附件：\n" + "\n".join(lines),
            data={"attachments": [attachments_module.as_dict(item) for item in items]},
        )

    async def _read_attachment(self, args: dict[str, Any]) -> ToolResult:
        reference = str(args.get("attachment_id", "")).strip()
        store = self.context.service.store
        attachment = store.find_attachment(self.context.conversation_id, reference)
        if attachment is None:
            return ToolResult(
                ok=False,
                content=f"找不到附件 {reference}；先用 list_attachments 查看可用 id 与文件名。",
                data={"attachment_id": reference},
            )
        if attachment.kind == "image":
            vision = bool(
                getattr(
                    self.context.settings.model_config(
                        store.get_conversation(self.context.conversation_id).model_config_id
                    ),
                    "vision_enabled",
                    False,
                )
            )
            message = (
                f"图片附件 {attachment.name}（{attachment.mime}，{attachment.size / 1024:.0f} KB）。"
                + (
                    "当前模型支持视觉，图片内容已随对话提供，直接依据图像回答。"
                    if vision
                    else "当前模型不能直接看图：不要猜测图像内容，请用户用文字补充关键数值，或改用支持视觉的模型。"
                )
            )
            return ToolResult(
                ok=True, content=message, data={**attachments_module.as_dict(attachment), "vision": vision}
            )
        body, last_line, total = attachments_module.page_text(
            store,
            attachment,
            start_line=int(args.get("start_line", 1) or 1),
            max_lines=int(args.get("max_lines", 200) or 200),
        )
        if not body.strip():
            return ToolResult(
                ok=False,
                content=f"附件 {attachment.name} 没有可读正文：{attachment.note or '提取为空'}",
                data=attachments_module.as_dict(attachment),
            )
        header = f"附件 {attachment.name}（第 1–{last_line} / {total} 行）"
        footer = f"\n\n[共 {total} 行；继续读取 start_line={last_line + 1}]" if last_line < total else ""
        return ToolResult(
            ok=True,
            content=f"{header}\n\n{body}{footer}",
            data={
                **attachments_module.as_dict(attachment),
                "start_line": 1,
                "end_line": last_line,
                "total_lines": total,
            },
        )

    async def _list_skills(self, args: dict[str, Any]) -> ToolResult:
        rows = [
            {
                "id": item.id,
                "name": item.name,
                "category": item.category or "内置",
                "task": item.task_label,
                "description": item.description,
                "triggers": item.triggers,
                "acceptance": item.acceptance,
                "loadable": bool(item.path),
            }
            for item in skills_module.SKILLS
        ]
        lines = [
            f"- {row['name']}（{row['id']}｜{row['task']}）：{row['description']}"
            + (f" 触发：{'、'.join(row['triggers'][:3])}" if row["triggers"] else "")
            for row in rows
        ]
        return ToolResult(
            ok=True,
            content=f"共 {len(rows)} 个内置技能。用 read_skill(skill_id) 读取正文。\n" + "\n".join(lines),
            data={"skills": rows},
        )

    async def _read_skill(self, args: dict[str, Any]) -> ToolResult:
        skill_id = str(args.get("skill_id", "")).strip()
        section = str(args.get("section", "")).strip()
        entry = skills_module.skill(skill_id)
        if entry is None:
            known = "、".join(item.id for item in skills_module.SKILLS)
            return ToolResult(
                ok=False,
                content=f"没有技能 {skill_id}。可用：{known}",
                data={"skill_id": skill_id, "available": [item.id for item in skills_module.SKILLS]},
            )
        if not entry.path:
            body = (
                f"# {entry.name}\n\n{entry.description}\n\n"
                f"默认任务：{entry.default_task}\n\n"
                f"需要输入：{'；'.join(entry.required)}\n\n"
                f"步骤：{'；'.join(entry.steps)}\n\n"
                f"验收：{'；'.join(entry.acceptance)}"
            )
            return ToolResult(
                ok=True,
                content=body,
                data={"skill_id": entry.id, "name": entry.name, "sections": [], "remaining": []},
            )
        try:
            text, remaining = skills_module.read_skill_text(skill_id, section)
        except KeyError:
            return ToolResult(
                ok=False,
                content=(
                    f"技能 {skill_id} 没有章节“{section}”。请改用下列章节名之一："
                    f"{'、'.join(skills_module.skill_sections(skill_id))}"
                ),
                data={"skill_id": skill_id, "sections": skills_module.skill_sections(skill_id)},
            )
        header = f"技能 {entry.name}（{entry.id}｜{entry.task_label}）"
        if section:
            header += f" · {section}"
        return ToolResult(
            ok=True,
            content=f"{header}\n\n{text}",
            data={
                "skill_id": entry.id,
                "name": entry.name,
                "category": entry.category,
                "required": entry.required,
                "acceptance": entry.acceptance,
                "tools": entry.tools,
                "sources": entry.sources,
                "section": section,
                "sections": skills_module.skill_sections(skill_id),
                "remaining_sections": remaining,
                "truncated": bool(remaining),
            },
        )

    async def _get_plan_input(self, args: dict[str, Any]) -> ToolResult:
        plan = self.context.service.store.get_plan(args["plan_id"])
        preview = self.context.service.preview(plan.id)
        errors = [issue.message for issue in preview.issues if issue.severity.value == "error"]
        content = (
            f"方案 {plan.name} 第 {plan.revision} 版，输入模式："
            f"{'原始输入' if plan.options.custom_input else '程序生成'}；"
            f"plan_id={plan.id}，snapshot_hash={preview.snapshot_hash}。\n\n"
            f"{preview.input_text or '（输入为空）'}"
        )
        return ToolResult(
            ok=preview.ok,
            content=content,
            data={
                "plan_id": plan.id,
                "snapshot_hash": preview.snapshot_hash,
                "custom_input": bool(plan.options.custom_input),
                "input_text": preview.input_text,
                "script_text": preview.script_text,
                "blocking": errors,
            },
        )

    async def _set_plan_input(self, args: dict[str, Any]) -> ToolResult:
        old_plan_id = args["plan_id"]
        text = str(args.get("input_text", ""))
        if len(text) > 500_000:
            return ToolResult(ok=False, content="输入文件超过 500000 字符，已拒绝。", data={})
        try:
            plan = self.context.service.set_custom_input(
                old_plan_id,
                text,
                name=str(args.get("name", "")),
                nproc=args.get("nproc"),
                mem=str(args.get("mem", "")),
                partition=str(args.get("partition", "")),
                qos=str(args.get("qos", "")),
                walltime=str(args.get("walltime", "")),
                notes=args.get("notes"),
            )
        except Exception as exc:  # noqa: BLE001 - returned to the model
            return ToolResult(ok=False, content=f"无法写入原始输入：{exc}", data={"plan_id": old_plan_id})
        preview = self.context.service.preview(plan.id)
        old_in_batch = old_plan_id in self.context.service.batch_plan_ids()
        if old_in_batch:
            self.context.service.remove_from_batch(old_plan_id)
        if preview.ok:
            self.context.service.add_to_batch(plan.id)
        if self.context.ui_action:
            self.context.ui_action(
                "focus_panel",
                {"tab": "design", "object_type": "plan", "object_id": plan.id},
            )
        errors = [issue.message for issue in preview.issues if issue.severity.value == "error"]
        warnings = [issue.message for issue in preview.issues if issue.severity.value == "warning"]
        content = (
            f"已创建方案新修订 {plan.name} 第 {plan.revision} 版。新 plan_id={plan.id}，"
            f"snapshot_hash={preview.snapshot_hash}。"
            f"{'预检通过并已加入批次。' if preview.ok and old_in_batch else '预检通过。' if preview.ok else '预检仍有阻断问题。'}"
        )
        if errors:
            content += "\n阻断：" + "；".join(errors)
        if warnings:
            content += "\n警告：" + "；".join(warnings[:5])
        return ToolResult(
            ok=preview.ok,
            content=content,
            data={
                "old_plan_id": old_plan_id,
                "plan_id": plan.id,
                "snapshot_hash": preview.snapshot_hash,
                "input_text": preview.input_text,
                "script_text": preview.script_text,
                "issues": [issue.message for issue in preview.issues],
                "in_batch": plan.id in self.context.service.batch_plan_ids(),
            },
        )

    async def _read_run_file(self, args: dict[str, Any]) -> ToolResult:
        run = self.context.service.store.get_run(args["run_id"])
        role = str(args.get("role", "log"))
        if role == "log":
            path = self.context.service.local_log(run)
        elif role == "input":
            path = self.context.service.store.abspath(f"{run.local_dir}/input.gjf")
        elif role == "script":
            path = self.context.service.store.abspath(f"{run.local_dir}/run.sbatch")
        elif role in {"stdout", "stderr"}:
            if not run.job_id:
                return ToolResult(ok=False, content="该运行还没有作业号，无法定位 Slurm 输出。", data={})
            suffix = "out" if role == "stdout" else "err"
            path = self.context.service.store.abspath(f"{run.local_dir}/slurm-{run.job_id}.{suffix}")
        else:
            return ToolResult(ok=False, content=f"不支持的文件类型：{role}", data={})
        if path is None or not path.exists():
            return ToolResult(
                ok=False,
                content=(
                    f"本地没有 {role} 文件。先调用 sync_run(run_id={run.id}) 从超算下载，"
                    "再读取原始输出。"
                ),
                data={"run_id": run.id, "role": role},
            )
        start = max(1, int(args.get("start_line", 1)))
        max_lines = max(1, min(500, int(args.get("max_lines", 200))))
        lines: list[str] = []
        end = start - 1
        has_more = False
        chars = 0
        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for number, raw in enumerate(handle, 1):
                if number < start:
                    continue
                if len(lines) >= max_lines or chars >= 40_000:
                    has_more = True
                    break
                line = f"{number}: {raw.rstrip()}"
                lines.append(line)
                chars += len(line) + 1
                end = number
        content = "\n".join(lines) or "（没有可显示的行）"
        next_line = end + 1 if has_more else None
        content += (
            f"\n\n[lines {start}-{end}" + (f"; 继续读取 start_line={next_line}" if next_line else "") + "]"
        )
        return ToolResult(
            ok=True,
            content=content,
            data={
                "run_id": run.id,
                "role": role,
                "path": str(path),
                "start_line": start,
                "end_line": end,
                "next_line": next_line,
                "has_more": has_more,
            },
        )

    async def _list_batch(self, args: dict[str, Any]) -> ToolResult:
        rows = []
        for plan_id in self.context.service.batch_plan_ids():
            try:
                plan = self.context.service.store.get_plan(plan_id)
                preview = self.context.service.preview(plan_id)
            except Exception as exc:  # noqa: BLE001 - stale batch entry
                rows.append({"plan_id": plan_id, "error": str(exc)})
                continue
            rows.append(
                {
                    "plan_id": plan_id,
                    "name": plan.name,
                    "revision": plan.revision,
                    "method": plan.options.method,
                    "basis": plan.options.basis,
                    "snapshot_hash": preview.snapshot_hash,
                    "ready": preview.ok,
                }
            )
        text = (
            "\n".join(
                f"- {row.get('name', row['plan_id'])}（{row['plan_id']}，"
                f"{'可提交' if row.get('ready') else '有阻断'}）"
                for row in rows
            )
            if rows
            else "批次为空。"
        )
        return ToolResult(ok=True, content=text, data={"plans": rows})

    async def _add_to_batch(self, args: dict[str, Any]) -> ToolResult:
        plan_id = args["plan_id"]
        try:
            preview = self.context.service.add_to_batch(plan_id)
        except Exception as exc:  # noqa: BLE001 - returned to the model and user
            return ToolResult(ok=False, content=f"无法加入批次：{exc}", data={"plan_id": plan_id})
        plan = self.context.service.store.get_plan(plan_id)
        if self.context.ui_action:
            self.context.ui_action("batch_changed", {"plan_ids": self.context.service.batch_plan_ids()})
        return ToolResult(
            ok=True,
            content=(
                f"已把 {plan.name} 第 {plan.revision} 版加入批次；"
                f"snapshot_hash={preview.snapshot_hash}。"
            ),
            data={
                "plan_id": plan_id,
                "snapshot_hash": preview.snapshot_hash,
                "plan_ids": self.context.service.batch_plan_ids(),
            },
        )

    async def _remove_from_batch(self, args: dict[str, Any]) -> ToolResult:
        plan_id = args["plan_id"]
        removed = self.context.service.remove_from_batch(plan_id)
        if self.context.ui_action:
            self.context.ui_action("batch_changed", {"plan_ids": self.context.service.batch_plan_ids()})
        return ToolResult(
            ok=removed,
            content="已从批次移除。" if removed else "该方案不在批次中。",
            data={"plan_id": plan_id, "plan_ids": self.context.service.batch_plan_ids()},
        )

    async def _clear_batch(self, args: dict[str, Any]) -> ToolResult:
        cleared = self.context.service.batch_plan_ids()
        self.context.service.clear_batch()
        if self.context.ui_action:
            self.context.ui_action("batch_changed", {"plan_ids": []})
        return ToolResult(
            ok=True,
            content=f"已清空批次（移除 {len(cleared)} 个批次项，方案本身保留）。",
            data={"removed": cleared, "plan_ids": []},
        )

    async def _request_batch_submission(self, args: dict[str, Any]) -> ToolResult:
        batch = self.context.service.batch_plan_ids()
        requested = args.get("plan_ids") or batch
        ids = [plan_id for plan_id in requested if plan_id in batch]
        if not ids:
            return ToolResult(ok=False, content="批次为空或指定方案不在批次中。", data={"plan_ids": batch})
        summaries: list[str] = []
        issues: list[str] = []
        for plan_id in ids:
            plan = self.context.service.store.get_plan(plan_id)
            preview = self.context.service.preview(plan_id)
            summaries.append(_plan_summary_text(plan))
            if not preview.ok:
                issues.extend(
                    f"{plan.name}：{issue.message}"
                    for issue in preview.issues
                    if issue.severity.value == "error"
                )
        if issues:
            return ToolResult(
                ok=False,
                content="批次中仍有阻断问题，未生成提交交接：" + "；".join(issues[:6]),
                data={"plan_ids": ids, "issues": issues},
            )
        summary = f"共 {len(ids)} 个计算实验：\n" + "\n".join(f"- {text}" for text in summaries)
        if self.context.auto_mode:
            results = await self.context.service.submit_batch(ids)
            ok = [item for item in results if item.get("run") and item["run"].job_id]
            failed = [item for item in results if item not in ok]
            lines = [
                f"全自动模式：批次提交完成，{len(ok)} 个成功，{len(failed)} 个未成功。"
            ]
            lines += [
                f"- {item['run'].display_name}：作业号 {item['run'].job_id}"
                for item in ok
            ]
            lines += [
                f"- {item.get('name') or item['plan_id']}：{_batch_failure_reason(item)}"
                for item in failed
            ]
            if self.context.ui_action:
                self.context.ui_action("batch_changed", {"plan_ids": self.context.service.batch_plan_ids()})
            return ToolResult(
                ok=bool(ok) and not failed,
                content="\n".join(lines),
                data={
                    "plan_ids": ids,
                    "auto_submitted": True,
                    "runs": [
                        {"run_id": item["run"].id, "job_id": item["run"].job_id, "name": item["run"].display_name}
                        for item in ok
                    ],
                    "failed": [item.get("name") or item.get("plan_id") for item in failed],
                    "failed_details": [_batch_failure_reason(item) for item in failed],
                },
            )
        return ToolResult(
            ok=False,
            content="批次提交需要用户本人确认。已准备好批量交接事件。",
            handoff={
                "type": "batch_approval",
                "plan_ids": ids,
                "summary": summary,
                "issues": [],
            },
            data={"plan_ids": ids},
        )

    async def _submit_for_user(self, plan, snapshot: str) -> ToolResult:
        """Approve and submit on the user's behalf (all-auto mode only)."""
        service = self.context.service
        service.approve(plan.id, snapshot, approved_by="auto")
        run = await service.submit(plan.id, snapshot, approved_by="auto")
        if self.context.ui_action:
            self.context.ui_action("focus_panel", {"tab": "monitor", "object_type": "run", "object_id": run.id})
        return ToolResult(
            ok=run.job_id != "",
            content=(
                f"全自动模式：已提交运行 {run.display_name}，作业号 {run.job_id}，状态 {run.state.label_zh}。"
                "下一步调用 wait_for_runs 进入循环等待，直到作业结束再继续后续工作。"
                if run.job_id
                else f"全自动模式提交结果待核实：{run.last_error}"
            ),
            data={
                "plan_id": plan.id,
                "snapshot_hash": snapshot,
                "run_id": run.id,
                "job_id": run.job_id,
                "state": run.state.value,
                "auto_submitted": True,
            },
        )

    async def _request_submission(self, args: dict[str, Any]) -> ToolResult:
        plan = self.context.service.store.get_plan(args["plan_id"])
        preview = self.context.service.preview(plan.id)
        summary = _plan_summary_text(plan)
        if self.context.auto_mode:
            if not preview.ok:
                errors = [i.message for i in preview.issues if i.severity.value == "error"]
                return ToolResult(
                    ok=False,
                    content="预检未通过，全自动模式也不会提交：" + "；".join(errors[:5]),
                    data={"plan_id": plan.id, "issues": errors},
                )
            return await self._submit_for_user(plan, preview.snapshot_hash)
        return ToolResult(
            ok=False,
            content=(
                "提交需要用户本人在方案卡上批准。已准备好交接事件："
                f"{summary} 快照 {preview.snapshot_hash[:12]}。"
            ),
            handoff={
                "type": "approval",
                "plan_id": plan.id,
                "snapshot_hash": preview.snapshot_hash,
                "summary": summary,
                "input_text": preview.input_text,
                "script_text": preview.script_text,
                "issues": [i.message for i in preview.issues],
            },
            data={"plan_id": plan.id, "snapshot_hash": preview.snapshot_hash},
        )

    async def _submit_plan(self, args: dict[str, Any]) -> ToolResult:
        plan_id = args["plan_id"]
        snapshot = args["snapshot_hash"]
        if self.context.auto_mode:
            plan = self.context.service.store.get_plan(plan_id)
            preview = self.context.service.preview(plan_id)
            if not preview.ok:
                errors = [i.message for i in preview.issues if i.severity.value == "error"]
                return ToolResult(
                    ok=False,
                    content="预检未通过，全自动模式也不会提交：" + "；".join(errors[:5]),
                    data={"plan_id": plan_id, "issues": errors},
                )
            return await self._submit_for_user(plan, preview.snapshot_hash)
        if not self.context.service.store.has_approval(plan_id, snapshot):
            preview = self.context.service.preview(plan_id)
            return ToolResult(
                ok=False,
                content="该快照尚未获得批准，不能提交。",
                handoff={
                    "type": "approval",
                    "plan_id": plan_id,
                    "snapshot_hash": preview.snapshot_hash,
                    "summary": _plan_summary_text(self.context.service.store.get_plan(plan_id)),
                    "input_text": preview.input_text,
                    "script_text": preview.script_text,
                    "issues": [i.message for i in preview.issues],
                },
            )
        run = await self.context.service.submit(plan_id, snapshot, approved_by="user")
        return ToolResult(
            ok=run.job_id != "",
            content=(
                f"已提交运行 {run.display_name}，作业号 {run.job_id}，状态 {run.state.label_zh}。"
                if run.job_id
                else f"运行 {run.display_name} 的提交结果待核实：{run.last_error}"
            ),
            data={"run_id": run.id, "job_id": run.job_id, "state": run.state.value},
        )

    async def _list_runs(self, args: dict[str, Any]) -> ToolResult:
        runs = self.context.service.store.list_runs()
        rows = [
            {
                "id": r.id,
                "name": r.display_name,
                "task_type": self.context.service.task_type(r),
                "job_name": r.job_name,
                "job_id": r.job_id,
                "state": r.state.value,
                "science": r.science_state.value,
                "stage": r.gaussian_stage.value,
                "cluster_id": r.cluster_id,
                "cost": r.cost,
            }
            for r in runs
        ]
        clusters = {row["cluster_id"] for row in rows}
        show_cluster = len(clusters) > 1
        text = (
            "；".join(
                f"{r['name']}［{r['task_type'] or '未知类型'}］（{r['job_id'] or '无作业号'}，"
                f"{RunState(r['state']).label_zh}"
                + (f"，{r['cluster_id']}" if show_cluster else "")
                + "）"
                for r in rows
            )
            or "还没有运行。"
        )
        return ToolResult(ok=True, content=text, data={"runs": rows, "clusters": sorted(clusters)})

    async def _rename_run(self, args: dict[str, Any]) -> ToolResult:
        run_id = str(args.get("run_id", "")).strip()
        name = str(args.get("name", "")).strip()
        if not run_id or not name:
            return ToolResult(ok=False, content="需要 run_id 和 name。", data={})
        try:
            run = self.context.service.rename_run(run_id, name)
        except (KeyError, ValueError) as exc:
            return ToolResult(ok=False, content=f"重命名失败：{exc}", data={"run_id": run_id})
        if self.context.ui_action:
            self.context.ui_action("focus_panel", {"tab": "monitor", "object_type": "run", "object_id": run.id})
        return ToolResult(
            ok=True,
            content=f"已把任务重命名为 {run.display_name}（运行 {run.id}）。",
            data={"run_id": run.id, "name": run.display_name, "task_type": self.context.service.task_type(run)},
        )

    async def _refresh_run(self, args: dict[str, Any]) -> ToolResult:
        run = self.context.service.store.get_run(args["run_id"])
        run = await self.context.service.refresh(run)
        return ToolResult(
            ok=True,
            content=f"{run.display_name}：{run.state.label_zh}，Gaussian 阶段 {run.gaussian_stage.label_zh}，排队原因 {run.queue_reason or '无'}。",
            data={"run_id": run.id, "state": run.state.value, "stage": run.gaussian_stage.value},
        )

    async def _wait_for_runs(self, args: dict[str, Any]) -> ToolResult:
        """Block the turn while polling runs; the agent resumes when the jobs end."""
        if not self.context.auto_mode:
            return ToolResult(
                ok=False,
                content=(
                    "当前是手动运行权限：不会轮询作业状态。请把作业号告诉用户，"
                    "等用户说“继续/看看结果”后再用 list_runs 或 refresh_run 查询。"
                ),
                data={"skipped": "manual_autonomy"},
            )
        store = self.context.service.store
        requested = [str(item).strip() for item in (args.get("run_ids") or []) if str(item).strip()]
        if requested:
            try:
                current = {run_id: store.get_run(run_id) for run_id in requested}
            except KeyError as exc:
                return ToolResult(ok=False, content=f"找不到运行：{exc}", data={"run_ids": requested})
        else:
            current = {run.id: run for run in store.list_runs() if run.state.active}
        if not current:
            return ToolResult(
                ok=False,
                content="没有需要等待的运行：请先提交计算，或显式给出 run_ids。",
                data={"run_ids": []},
            )
        poll = _clamp_float(args.get("poll_seconds"), WAIT_DEFAULT_POLL_SECONDS, WAIT_MIN_POLL_SECONDS, WAIT_MAX_POLL_SECONDS)
        timeout_minutes = _clamp_float(
            args.get("timeout_minutes"), WAIT_DEFAULT_TIMEOUT_MINUTES, 0.02, WAIT_MAX_TIMEOUT_MINUTES
        )
        start = time.monotonic()
        deadline = start + timeout_minutes * 60
        checks = 0
        errors: list[str] = []
        consecutive_errors = 0
        while True:
            pending = [run for run in current.values() if not run.state.terminal]
            if not pending:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            checks += 1
            for run in pending:
                try:
                    current[run.id] = await self.context.service.refresh(run)
                    consecutive_errors = 0
                except Exception as exc:  # noqa: BLE001 - keep waiting other jobs
                    errors.append(f"{run.display_name}：{exc}")
                    consecutive_errors += 1
            self._emit_wait_progress(current, checks, time.monotonic() - start, timeout_minutes)
            if consecutive_errors >= WAIT_MAX_CONSECUTIVE_ERRORS:
                break
            remaining = deadline - time.monotonic()
            if remaining <= 0 or all(run.state.terminal for run in current.values()):
                break
            await asyncio.sleep(min(poll, remaining))

        elapsed = time.monotonic() - start
        runs = list(current.values())
        still_running = [run for run in runs if not run.state.terminal]
        lines = "\n".join(
            f"- {run.display_name}：{run.state.label_zh}"
            + (f"，作业号 {run.job_id}" if run.job_id else "，无作业号")
            + (f"，阶段 {run.gaussian_stage.label_zh}" if run.gaussian_stage.label_zh else "")
            for run in runs
        )
        data = {
            "checks": checks,
            "elapsed_seconds": round(elapsed, 1),
            "timed_out": bool(still_running),
            "runs": [
                {
                    "run_id": run.id,
                    "name": run.display_name,
                    "job_id": run.job_id,
                    "state": run.state.value,
                    "stage": run.gaussian_stage.value,
                    "terminal": run.state.terminal,
                }
                for run in runs
            ],
            "errors": errors[-3:],
        }
        if consecutive_errors >= WAIT_MAX_CONSECUTIVE_ERRORS:
            return ToolResult(
                ok=False,
                content="等待中断：连续查询失败。最后一条错误：" + (errors[-1] if errors else "未知错误"),
                data=data,
            )
        if still_running:
            return ToolResult(
                ok=True,
                content=(
                    f"等待超时（{timeout_minutes:g} 分钟，共查询 {checks} 次），仍有 {len(still_running)} 个运行未结束：\n"
                    f"{lines}\n可以再次调用 wait_for_runs 继续等待，或先向用户报告当前状态。"
                ),
                data=data,
            )
        return ToolResult(
            ok=True,
            content=(
                f"已退出等待：{len(runs)} 个运行全部结束（查询 {checks} 次，用时 {elapsed / 60:.1f} 分钟）。\n"
                f"{lines}\n下一步用 sync_run → parse_run 取回结果并继续后续步骤。"
            ),
            data=data,
        )

    def _emit_wait_progress(self, runs: dict, checks: int, elapsed: float, timeout_minutes: float) -> None:
        if not self.context.ui_action:
            return
        states = "、".join(f"{run.display_name} {run.state.label_zh}" for run in runs.values())
        self.context.ui_action(
            "wait_progress",
            {
                "checks": checks,
                "elapsed_minutes": round(elapsed / 60, 1),
                "timeout_minutes": timeout_minutes,
                "states": states,
            },
        )

    async def _sync_run(self, args: dict[str, Any]) -> ToolResult:
        run = self.context.service.store.get_run(args["run_id"])
        records = await self.context.service.sync(run)
        return ToolResult(
            ok=True,
            content=f"已下载 {len(records)} 个文件到 {run.local_dir}。",
            data={"run_id": run.id, "files": [r.local_relpath for r in records]},
        )

    async def _parse_run(self, args: dict[str, Any]) -> ToolResult:
        run = self.context.service.store.get_run(args["run_id"])
        report = self.context.service.parse(run)
        checks = self.context.service.store.list_checks(run.id)
        job = report.job
        energy = job.energy_hartree if job else None
        gibbs = job.thermochemistry.free_energy_hartree if job and job.thermochemistry else None
        text = (
            f"{run.display_name}：{report.terminated}，E = {energy:.8f} Eh"
            if energy is not None
            else f"{run.display_name}：{report.terminated}，未读到能量"
        )
        if gibbs is not None:
            text += f"，G = {gibbs:.8f} Eh（第 {job.thermochemistry.lines.get('sum_g', 0)} 行）"
        text += f"，科学检查 {run.science_state.label_zh}。"
        return ToolResult(
            ok=True,
            content=text,
            data={
                "run_id": run.id,
                "terminated": report.terminated,
                "energy_hartree": energy,
                "gibbs_hartree": gibbs,
                "checks": checks,
                "log_path": str(self.context.service.local_log(run) or ""),
            },
        )

    async def _compare_runs(self, args: dict[str, Any]) -> ToolResult:
        run_ids = list(args.get("run_ids") or [])
        if not run_ids:
            run_ids = [r.id for r in self.context.service.store.list_runs()]
        if not run_ids:
            return ToolResult(ok=False, content="没有可以比较的运行。")
        result = self.context.service.compare(run_ids, int(args.get("reference_index", 0)))
        lines = [
            f"{entry.label}：G = {entry.gibbs_hartree:.8f} Eh，ΔG = {entry.relative_gibbs_kcal:.2f} kcal/mol"
            if entry.gibbs_hartree is not None and entry.relative_gibbs_kcal is not None
            else f"{entry.label}：数据不完整"
            for entry in result.entries
        ]
        text = "；".join(lines)
        if result.delta_g_kcal is not None:
            text += f"。ΔG = {result.delta_g_kcal:.2f} kcal/mol。"
        text += "可比较。" if result.comparable else "需要复核：" + "；".join(result.issues)
        return ToolResult(
            ok=result.comparable,
            content=text,
            data={
                "comparable": result.comparable,
                "delta_g_kcal": result.delta_g_kcal,
                "issues": result.issues,
                "entries": [
                    {
                        "label": entry.label,
                        "gibbs_hartree": entry.gibbs_hartree,
                        "relative_gibbs_kcal": entry.relative_gibbs_kcal,
                        "converged": entry.converged,
                        "imaginary": entry.imaginary_count,
                    }
                    for entry in result.entries
                ],
            },
        )

    async def _read_log_summary(self, args: dict[str, Any]) -> ToolResult:
        run = self.context.service.store.get_run(args["run_id"])
        report = self.context.service.report(run)
        if report is None:
            return ToolResult(ok=False, content="本地还没有日志，请先同步。")
        job = report.job
        if job is None:
            return ToolResult(ok=False, content="日志中没有作业段。")
        data = {
            "program": report.program,
            "version": report.version,
            "terminated": report.terminated,
            "route": job.route,
            "charge": job.charge,
            "multiplicity": job.multiplicity,
            "energy_hartree": job.energy_hartree,
            "gibbs_hartree": job.thermochemistry.free_energy_hartree,
            "imaginary_frequencies": job.imaginary_frequencies,
            "energy_line": job.scf_energies[-1].line if job.scf_energies else 0,
            "gibbs_line": job.thermochemistry.lines.get("sum_g", 0),
            "geometry_line": job.geometry_line,
        }
        return ToolResult(ok=True, content=json.dumps(data, ensure_ascii=False), data=data)

    # -- geometry ---------------------------------------------------------
    def _source_atoms(self, args: dict[str, Any]) -> tuple[list, str, int, int]:
        """Resolve a source (structure / plan / run / raw text) into atoms + metadata."""
        store = self.context.service.store
        structure_id = str(args.get("structure_id") or "").strip()
        plan_id = str(args.get("plan_id") or "").strip()
        run_id = str(args.get("run_id") or "").strip()
        xyz_text = str(args.get("xyz_text") or "").strip()
        if plan_id:
            plan = store.get_plan(plan_id)
            raw = (plan.options.custom_input or "").strip()
            if raw:
                parsed = parse_structure(raw, plan.name)
                return list(parsed.atoms), f"方案 {plan.name} 的原始输入", plan.options.charge, plan.options.multiplicity
            structure = store.get_structure(plan.structure_id)
            return list(structure.atoms), f"方案 {plan.name} 的结构 {structure.name}", structure.charge, structure.multiplicity
        if structure_id:
            structure = store.get_structure(structure_id)
            return list(structure.atoms), f"结构 {structure.name}", structure.charge, structure.multiplicity
        if run_id:
            run = store.get_run(run_id)
            path = self.context.service.local_log(run)
            frame = str(args.get("frame", "final") or "final")
            if path is not None and frame != "input":
                text = path.read_text(encoding="utf-8", errors="replace")
                atoms = geometry_module.last_orientation_atoms(text)
                if atoms:
                    return atoms, f"运行 {run.display_name} 的最终几何", 0, 1
            input_path = store.abspath(f"{run.local_dir}/input.gjf")
            if input_path.exists():
                parsed = parse_structure(input_path.read_text(encoding="utf-8", errors="replace"), run.display_name)
                return list(parsed.atoms), f"运行 {run.display_name} 的原始输入", parsed.charge, parsed.multiplicity
            raise KeyError(f"运行 {run.display_name} 还没有本地 input.gjf 或日志，请先 sync_run")
        if xyz_text:
            parsed = parse_structure(xyz_text, "input")
            return list(parsed.atoms), "提供的结构文本", parsed.charge, parsed.multiplicity
        raise KeyError("需要给出来源：structure_id / plan_id / run_id 之一，或直接给 xyz_text。")

    async def _measure_geometry(self, args: dict[str, Any]) -> ToolResult:
        try:
            atoms, source, _charge, _mult = self._source_atoms(args)
        except KeyError as exc:
            return ToolResult(ok=False, content=str(exc).strip("'\""), data={})
        except geometry_module.GeometryError as exc:
            return ToolResult(ok=False, content=str(exc), data={})
        try:
            rows = geometry_module.measure(
                atoms,
                bonds=args.get("bonds") or [],
                angles=args.get("angles") or [],
                dihedrals=args.get("dihedrals") or [],
            )
        except geometry_module.GeometryError as exc:
            return ToolResult(ok=False, content=str(exc), data={})
        contacts = geometry_module.closest_contacts(atoms, int(args.get("max_contacts") or 5))
        lines = [f"{source}：{len(atoms)} 个原子。"]
        if rows:
            lines.append("| 内坐标 | 元素 | 当前值 |")
            lines.append("| --- | --- | --- |")
            for row in rows:
                lines.append(
                    f"| {row['kind']} {'-'.join(str(i) for i in row['atoms'])} | "
                    f"{'-'.join(row['elements'])} | {row['value']}{row['unit']} |"
                )
        else:
            lines.append("没有指定要测量的内坐标（bonds/angles/dihedrals 都为空）。")
        if contacts:
            lines.append("最近的非键接触：" + "；".join(
                f"{item['bonds'][0]}-{item['bonds'][1]}({'-'.join(item['elements'])}) {item['distance']} Å"
                for item in contacts
            ))
        return ToolResult(
            ok=True,
            content="\n".join(lines),
            data={"source": source, "atom_count": len(atoms), "measurements": rows, "contacts": contacts},
        )

    async def _edit_geometry(self, args: dict[str, Any]) -> ToolResult:
        try:
            atoms, source, charge, multiplicity = self._source_atoms(args)
        except KeyError as exc:
            return ToolResult(ok=False, content=str(exc).strip("'\""), data={})
        except geometry_module.GeometryError as exc:
            return ToolResult(ok=False, content=str(exc), data={})
        edits = args.get("edits") or []
        if not isinstance(edits, list) or not edits:
            return ToolResult(ok=False, content="edits 不能为空。", data={})
        report: list[dict[str, Any]] = []
        current = list(atoms)
        for position, edit in enumerate(edits, start=1):
            if not isinstance(edit, dict):
                return ToolResult(ok=False, content=f"第 {position} 个编辑不是对象。", data={})
            kind = str(edit.get("kind", "")).lower()
            indices = [int(value) for value in (edit.get("atoms") or [])]
            carry = [int(value) for value in (edit.get("carry") or [])]
            auto_fragment = bool(edit.get("auto_fragment", True))
            try:
                if kind == "bond":
                    if len(indices) != 2:
                        raise geometry_module.GeometryError("bond 需要 [i, j] 两个原子")
                    current, before, after = geometry_module.set_bond(
                        current, indices[0], indices[1], float(edit["value"]), carry,
                        auto_fragment=auto_fragment,
                    )
                    unit, target = "Å", float(edit["value"])
                elif kind == "angle":
                    if len(indices) != 3:
                        raise geometry_module.GeometryError("angle 需要 [i, j, k] 三个原子")
                    current, before, after = geometry_module.set_angle(
                        current, indices[0], indices[1], indices[2], float(edit["value"]), carry,
                        auto_fragment=auto_fragment,
                    )
                    unit, target = "°", float(edit["value"])
                elif kind == "dihedral":
                    if len(indices) != 4:
                        raise geometry_module.GeometryError("dihedral 需要 [i, j, k, l] 四个原子")
                    current, before, after = geometry_module.set_dihedral(
                        current, indices[0], indices[1], indices[2], indices[3],
                        float(edit["value"]), carry, auto_fragment=auto_fragment,
                    )
                    unit, target = "°", float(edit["value"])
                elif kind == "translate":
                    vector = [float(value) for value in (edit.get("vector") or [])]
                    if len(vector) != 3:
                        raise geometry_module.GeometryError("translate 需要 vector=[dx, dy, dz]")
                    current = geometry_module.translate(current, [*indices, *carry], vector)
                    before = after = None
                    unit, target = "Å", None
                elif kind == "rotate":
                    if len(indices) < 2:
                        raise geometry_module.GeometryError("rotate 需要 atoms=[轴原子1, 轴原子2, …被旋转原子]")
                    axis_a = (current[indices[0] - 1].x, current[indices[0] - 1].y, current[indices[0] - 1].z)
                    axis_b = (current[indices[1] - 1].x, current[indices[1] - 1].y, current[indices[1] - 1].z)
                    current = geometry_module.rotate(
                        current, [*indices[2:], *carry], axis_a, axis_b, float(edit.get("angle", 0.0))
                    )
                    before = after = None
                    unit, target = "°", None
                else:
                    raise geometry_module.GeometryError(
                        f"不支持的编辑类型 {kind}；可用 bond/angle/dihedral/translate/rotate"
                    )
            except geometry_module.GeometryError as exc:
                return ToolResult(ok=False, content=f"第 {position} 个编辑失败：{exc}", data={"edits": report})
            except (KeyError, TypeError, ValueError) as exc:
                return ToolResult(ok=False, content=f"第 {position} 个编辑参数有误：{exc}", data={"edits": report})
            report.append(
                {
                    "kind": kind,
                    "atoms": indices,
                    "before": round(before, 4) if before is not None else None,
                    "after": round(after, 4) if after is not None else None,
                    "target": target,
                    "unit": unit,
                }
            )
        name = str(args.get("name") or "").strip() or f"{source.replace('的', '')}-edited"
        xyz = f"{len(current)}\n{name}\n" + "\n".join(atom.as_xyz(6) for atom in current) + "\n"
        structure = self.context.service.add_structure(
            name,
            "xyz",
            xyz,
            current,
            int(charge),
            int(multiplicity),
        )
        table = "\n".join(
            f"- {item['kind']} {'-'.join(str(i) for i in item['atoms'])}："
            + (
                f"{item['before']} → {item['after']} {item['unit']}（目标 {item['target']}）"
                if item["target"] is not None
                else "已应用"
            )
            for item in report
        )
        if self.context.ui_action:
            self.context.ui_action(
                "focus_panel", {"tab": "design", "object_type": "structure", "object_id": structure.id}
            )
        return ToolResult(
            ok=True,
            content=(
                f"已生成新结构 {structure.name}（{structure.formula}，{len(current)} 个原子），"
                f"structure_id={structure.id}。\n{table}\n"
                "下一步：create_plan 用这个 structure_id 建方案，或 render_structure 出图确认形状。"
            ),
            data={
                "structure_id": structure.id,
                "name": structure.name,
                "atom_count": len(current),
                "edits": report,
            },
        )

    async def _interpolate_path(self, args: dict[str, Any]) -> ToolResult:
        try:
            reactant_atoms, _src, charge, multiplicity = self._source_atoms(
                {"structure_id": args.get("reactant_structure_id"), "xyz_text": args.get("reactant_xyz")}
            )
            product_atoms, _src2, _c, _m = self._source_atoms(
                {"structure_id": args.get("product_structure_id"), "xyz_text": args.get("product_xyz")}
            )
        except KeyError as exc:
            return ToolResult(ok=False, content=str(exc).strip("'\""), data={})
        except geometry_module.GeometryError as exc:
            return ToolResult(ok=False, content=str(exc), data={})
        raw_fractions = args.get("fractions") or [0.4, 0.5, 0.6]
        fractions: list[float] = []
        for value in raw_fractions:
            try:
                fractions.append(max(0.0, min(1.0, float(value))))
            except (TypeError, ValueError):
                return ToolResult(ok=False, content=f"fractions 里有非数字：{value!r}", data={})
        mapping = args.get("mapping") or None
        prefix = str(args.get("name") or "path").strip()
        created: list[dict[str, Any]] = []
        problems: list[str] = []
        for fraction in fractions:
            try:
                atoms, info = geometry_module.interpolate(
                    reactant_atoms, product_atoms, fraction, mapping
                )
            except geometry_module.GeometryError as exc:
                return ToolResult(ok=False, content=str(exc), data={"created": created})
            name = f"{prefix} f={fraction:g}"
            xyz = f"{len(atoms)}\n{name}\n" + "\n".join(atom.as_xyz(6) for atom in atoms) + "\n"
            structure = self.context.service.add_structure(
                name, "xyz", xyz, atoms, int(charge), int(multiplicity)
            )
            created.append(
                {
                    "fraction": round(fraction, 3),
                    "structure_id": structure.id,
                    "name": structure.name,
                    "max_displacement": info["max_displacement"],
                    "min_pair_distance": info["min_pair_distance"],
                    "degenerate": info["degenerate"],
                }
            )
            if info["degenerate"]:
                problems.append(
                    f"f={fraction:g} 时最近原子间距只有 {info['min_pair_distance']} Å，插值路径塌缩"
                    "（多见于接近 180° 的旋转）；请改用更小的分数或在 90° 附近分两步插值。"
                )
        lines = [f"已生成 {len(created)} 个插值结构（反应物 {len(reactant_atoms)} 个原子）："]
        for item in created:
            flag = "（塌缩，勿用）" if item["degenerate"] else ""
            lines.append(
                f"- f={item['fraction']:g}：structure_id={item['structure_id']}，"
                f"最大位移 {item['max_displacement']} Å{flag}"
            )
        if problems:
            lines.append("警告：" + "；".join(problems))
        lines.append("下一步：对每个候选 create_plan（opt 或 opt=ts）先做短程限制性优化/TS 搜索，或 render_structure 看图。")
        return ToolResult(
            ok=not problems,
            content="\n".join(lines),
            data={"created": created, "warnings": problems},
        )

    async def _render_structure(self, args: dict[str, Any]) -> ToolResult:
        try:
            atoms, source, _charge, _mult = self._source_atoms(args)
        except KeyError as exc:
            return ToolResult(ok=False, content=str(exc).strip("'\""), data={})
        except geometry_module.GeometryError as exc:
            return ToolResult(ok=False, content=str(exc), data={})
        folder = plotting_module.plots_dir(self.context.service.store.root)
        file_name = str(args.get("file_name") or "structure").strip()
        target = plotting_module.unique_path(folder, file_name)
        try:
            geometry_module.render_png(
                atoms,
                target,
                title=str(args.get("title") or source),
                highlights=args.get("highlights") or [],
                labels=args.get("labels") or [],
            )
        except geometry_module.GeometryError as exc:
            return ToolResult(ok=False, content=str(exc), data={})
        except Exception as exc:  # noqa: BLE001 - rendering errors must be readable
            return ToolResult(ok=False, content=f"渲染失败：{type(exc).__name__}: {exc}", data={})
        relative = self._relative_images([str(target)])
        if self.context.ui_action:
            self.context.ui_action("image_ready", {"images": relative})
        return ToolResult(
            ok=True,
            content=(
                f"已渲染结构图 {relative[0]}（{len(atoms)} 个原子，来源：{source}）。"
                "图片已显示在对话里，可以直接问用户“这个几何像不像过渡态”。"
            ),
            data={"images": [str(target)], "relative_images": relative, "source": source},
        )

    async def _audit_constraints(self, args: dict[str, Any]) -> ToolResult:
        store = self.context.service.store
        input_text = str(args.get("input_text") or "")
        log_text = str(args.get("log_text") or "")
        source = "提供的文本"
        run_id = str(args.get("run_id") or "").strip()
        if run_id:
            run = store.get_run(run_id)
            input_path = store.abspath(f"{run.local_dir}/input.gjf")
            log_path = self.context.service.local_log(run)
            if log_path is None:
                return ToolResult(
                    ok=False,
                    content=f"运行 {run.display_name} 还没有本地日志；先 sync_run 再核对约束。",
                    data={"run_id": run.id},
                )
            input_text = input_path.read_text(encoding="utf-8", errors="replace") if input_path.exists() else ""
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            source = f"运行 {run.display_name}"
        if not log_text:
            return ToolResult(
                ok=False,
                content="需要日志内容：给 run_id（已同步的运行），或直接给 log_text。",
                data={},
            )
        parsed_input = parse_gjf(input_text) if input_text.strip() else None
        requested = geometry_module.parse_modredundant(parsed_input.modredundant) if parsed_input else []
        echoed = geometry_module.parse_echoed_section(log_text)
        if not requested and not echoed:
            return ToolResult(
                ok=True,
                content=f"{source}：输入里没有 ModRedundant 约束，日志里也没有约束回显——这是普通优化/单点。",
                data={"requested": 0, "echoed": 0, "rows": []},
            )
        final_atoms = geometry_module.last_orientation_atoms(log_text)
        rows = geometry_module.compare_constraints(
            requested,
            echoed,
            final_atoms,
            bond_tolerance=float(args.get("bond_tolerance") or 0.05),
            angle_tolerance=float(args.get("angle_tolerance") or 2.0),
        )
        failed = [row for row in rows if not row["ok"]]
        lines = [
            f"{source}：请求 {len(requested)} 条约束，日志回显 {len(echoed)} 条"
            f"{'，已用最终几何核对' if final_atoms else '，没有读到最终几何'}。"
        ]
        for row in rows:
            mark = "✅" if row["ok"] else "❌"
            lines.append(f"{mark} {row['requested'] or row['label']}" + (
                f"（回显 {row['echoed']}）" if row["echoed"] and row["echoed"] != row["requested"] else ""
            ))
            if row["final_value"] is not None and row["target"] is not None:
                lines.append(f"    最终几何 {row['final_value']} / 目标 {row['target']}")
            for issue in row["issues"]:
                lines.append(f"    - {issue}")
        if failed:
            lines.append(
                "结论：约束没有被正确执行，**不要**把这个几何当成可信的过渡态初猜；"
                "先按提示修正约束或重新摆几何，再提交短程限制性优化。"
            )
        else:
            lines.append("结论：约束全部按请求生效并满足目标值，可以作为下一步的起点。")
        return ToolResult(
            ok=not failed,
            content="\n".join(lines),
            data={
                "source": source,
                "requested": len(requested),
                "echoed": len(echoed),
                "rows": rows,
                "final_atoms": len(final_atoms),
                "ok": not failed,
            },
        )

    # -- figures ----------------------------------------------------------
    def _relative_images(self, paths: list[str]) -> list[str]:
        relative: list[str] = []
        store = self.context.service.store
        for path in paths:
            try:
                relative.append(store.relpath(path))
            except ValueError:
                relative.append(path)
        return relative

    async def _plot_chart(self, args: dict[str, Any]) -> ToolResult:
        spec = args.get("spec") if isinstance(args.get("spec"), dict) else {
            key: value for key, value in args.items() if key != "file_name"
        }
        file_name = str(args.get("file_name", "") or spec.pop("file_name", "") or "")
        folder = plotting_module.plots_dir(self.context.service.store.root)
        try:
            figure = await asyncio.to_thread(
                plotting_module.render_chart, spec, folder, file_name=file_name
            )
        except plotting_module.PlotError as exc:
            return ToolResult(ok=False, content=f"绘图失败：{exc}", data={"kind": spec.get("kind")})
        except Exception as exc:  # noqa: BLE001 - matplotlib errors must be readable
            return ToolResult(ok=False, content=f"绘图失败：{type(exc).__name__}: {exc}")
        relative = self._relative_images([figure["path"]])
        if self.context.ui_action:
            self.context.ui_action("image_ready", {"images": relative})
        return ToolResult(
            ok=True,
            content=(
                f"已生成图片 {relative[0]}（{figure['kind']}，{figure['points']} 个数据点，"
                f"{figure['size_bytes'] / 1024:.0f} KB）。图片已显示在对话里，"
                "请在回答里说明这张图展示了什么、数据来自哪条日志或工具结果。"
            ),
            data={
                "images": [figure["path"]],
                "relative_images": relative,
                "kind": figure["kind"],
                "points": figure["points"],
            },
        )

    async def _run_python(self, args: dict[str, Any]) -> ToolResult:
        if not getattr(self.context.settings, "allow_agent_python", True):
            return ToolResult(
                ok=False,
                content=(
                    "“连接与设置 → Agent”里关闭了“允许 Agent 运行 Python 绘图脚本”，"
                    "请改用 plot_chart 声明式绘图，或让用户打开该选项。"
                ),
                data={"disabled": True},
            )
        code = str(args.get("code", ""))
        try:
            timeout = int(args.get("timeout_seconds") or plotting_module.DEFAULT_SCRIPT_SECONDS)
        except (TypeError, ValueError):
            timeout = plotting_module.DEFAULT_SCRIPT_SECONDS
        try:
            result = await asyncio.to_thread(
                plotting_module.run_script,
                code,
                self.context.service.store.root,
                timeout_seconds=timeout,
                file_name=str(args.get("file_name", "") or ""),
            )
        except plotting_module.PlotError as exc:
            return ToolResult(ok=False, content=f"脚本未运行：{exc}", data={"rejected": True})
        images = self._relative_images(result["images"])
        vectors = self._relative_images(result["vectors"])
        lines = []
        if result["timed_out"]:
            lines.append(result["stderr"] or "脚本超时。")
        else:
            lines.append(f"脚本{'' if result['ok'] else '未'}正常结束（退出码 {result.get('returncode')}，"
                         f"用时 {result['seconds']} 秒）。")
        if result["stdout"].strip():
            lines.append("标准输出：\n" + result["stdout"].strip()[-2000:])
        if result["stderr"].strip():
            lines.append("错误输出：\n" + result["stderr"].strip()[-2000:])
        if images:
            lines.append("新图片：" + "、".join(images) + "（已显示在对话里）")
        if vectors:
            lines.append("矢量文件：" + "、".join(vectors))
        if not images and not vectors:
            lines.append("这次运行没有生成图片文件；若要出图请在脚本里 savefig。")
        if self.context.ui_action and images:
            self.context.ui_action("image_ready", {"images": images})
        return ToolResult(
            ok=bool(result["ok"] and not result["timed_out"]),
            content="\n".join(lines),
            data={
                "images": result["images"],
                "relative_images": images,
                "vectors": vectors,
                "timed_out": result["timed_out"],
                "returncode": result.get("returncode"),
                "seconds": result["seconds"],
            },
        )

    async def _search_literature(self, args: dict[str, Any]) -> ToolResult:
        service = self.context.search_service()
        if service is None:
            return ToolResult(ok=False, content="尚未配置搜索 API，请在“连接与设置 → 搜索 API”中添加。")
        results = await service.search(args["query"], int(args.get("max_results", 5)))
        records: list[CrossrefRecord] = []
        if results:
            try:
                records = await crossref_lookup(results[0].title or args["query"], 2)
            except Exception:  # noqa: BLE001 - Crossref is best effort
                records = []
        text = "\n".join(f"- {r.title}（{r.url}）" for r in results) or "没有找到结果。"
        return ToolResult(
            ok=bool(results),
            content=text,
            data={
                "results": [r.to_dict() for r in results],
                "crossref": [r.to_dict() for r in records],
            },
        )

    def _allowed_remote(self, path: str) -> bool:
        allowed = self.context.remote_root.rstrip("/")
        return path.rstrip("/") == allowed or path.startswith(allowed + "/")

    async def _remote_list(self, args: dict[str, Any]) -> ToolResult:
        path = args["path"]
        if not self._allowed_remote(path):
            return ToolResult(ok=False, content="访问范围仅限当前项目远端目录。")
        login = await self.context.service.connections.get_login(
            self.context.settings.last_cluster_id, self.context.username, "读取远端目录"
        )
        sftp = await login.sftp()
        entries = await sftp.listdir(path)
        text = "\n".join(f"{'d' if e.is_dir else '-'} {e.size:>10} {e.name}" for e in entries)
        return ToolResult(ok=True, content=text or "目录为空", data={"entries": [e.__dict__ for e in entries]})

    async def _remote_read(self, args: dict[str, Any]) -> ToolResult:
        path = args["path"]
        if not self._allowed_remote(path):
            return ToolResult(ok=False, content="访问范围仅限当前项目远端目录。")
        login = await self.context.service.connections.get_login(
            self.context.settings.last_cluster_id, self.context.username, "读取远端文件"
        )
        sftp = await login.sftp()
        data = await sftp.read_bytes(path, 0, int(args.get("max_bytes", 20000)))
        return ToolResult(ok=True, content=data.decode("utf-8", errors="replace"), data={"path": path})

    async def _cancel_run(self, args: dict[str, Any]) -> ToolResult:
        run = self.context.service.store.get_run(args["run_id"])
        if not args.get("confirmed") and not self.context.auto_mode:
            return ToolResult(
                ok=False,
                content=f"取消 {run.display_name}（作业号 {run.job_id}）会终止正在运行的计算；请确认。",
                handoff={
                    "type": "cancel",
                    "run_id": run.id,
                    "job_id": run.job_id,
                    "summary": f"{run.display_name} · {run.state.label_zh}",
                },
            )
        ok = await self.context.service.cancel(run)
        return ToolResult(ok=ok, content="已请求取消并确认终态。" if ok else "取消请求已发出，但尚未确认终态。")

    async def _cluster_settings(self, args: dict[str, Any]) -> ToolResult:
        cluster_id = str(args.get("cluster_id", "") or self.context.settings.last_cluster_id)
        try:
            cluster = self.context.settings.cluster(cluster_id)
        except KeyError as exc:
            return ToolResult(ok=False, content=str(exc), error="unknown_cluster")
        changed: list[str] = []
        if "supports_mem" in args and args["supports_mem"] is not None:
            wanted = bool(args["supports_mem"])
            if wanted != cluster.supports_mem:
                cluster.supports_mem = wanted
                changed.append("supports_mem")
        extra = args.get("extra_sbatch")
        if isinstance(extra, list):
            cleaned = [str(line).strip() for line in extra if str(line).strip()]
            if cleaned != list(cluster.extra_sbatch):
                cluster.extra_sbatch = cleaned
                changed.append("extra_sbatch")
        if changed:
            self.context.settings.save()
            self.context.service.store.log_event(
                "agent", "cluster.update", "cluster", cluster.id, "ok", {"fields": changed}
            )
            if self.context.ui_action:
                self.context.ui_action("cluster_changed", {"cluster_id": cluster.id})
        mem_mode = "脚本写 --mem" if cluster.supports_mem else "不写 --mem（内存随核心数分配）"
        text = (
            f"集群 {cluster.name}（{cluster.id}）：内存申请 {mem_mode}；默认分区 "
            f"{cluster.default_partition}；核数上限 {cluster.max_nproc}；时限 {cluster.default_walltime}"
            + (f"；额外 SBATCH {cluster.extra_sbatch}" if cluster.extra_sbatch else "")
            + ("。已保存修改：" + "、".join(changed) if changed else "。未修改。")
        )
        return ToolResult(
            ok=True,
            content=text,
            data={
                "cluster_id": cluster.id,
                "supports_mem": cluster.supports_mem,
                "default_partition": cluster.default_partition,
                "max_nproc": cluster.max_nproc,
                "extra_sbatch": list(cluster.extra_sbatch),
                "changed": changed,
            },
        )

    async def _billing_status(self, args: dict[str, Any]) -> ToolResult:
        cluster_id = str(args.get("cluster_id", "") or self.context.settings.last_cluster_id)
        username = str(args.get("username", "") or self.context.username or self.context.settings.remembered_username)
        changed = False
        if args.get("clear_limit"):
            billing.cancel_limit(self.context.settings, cluster_id, username)
            changed = True
        if args.get("set_limit") is not None:
            limit = float(args["set_limit"] or 0)
            alert = args.get("alert_below")
            if limit <= 0:
                billing.cancel_limit(self.context.settings, cluster_id, username)
            else:
                billing.set_limit(
                    self.context.settings,
                    cluster_id,
                    username,
                    limit,
                    alert_below=float(alert) if alert is not None else None,
                )
            changed = True
        elif args.get("alert_below") is not None:
            account = billing.get_account(self.context.settings, cluster_id, username)
            if account["limit"] > 0:
                billing.set_limit(
                    self.context.settings,
                    cluster_id,
                    username,
                    account["limit"],
                    alert_below=float(args["alert_below"]),
                )
                changed = True
        if args.get("reset"):
            billing.reset_spent(self.context.settings, cluster_id, username)
            changed = True
        if changed and self.context.ui_action:
            self.context.ui_action("billing_changed", {"cluster_id": cluster_id})
        report = billing.account_report(self.context.settings, cluster_id, username)
        lines = [f"{cluster_id} / {username or '未登录账号'} 的机时费："]
        if report["has_limit"]:
            lines.append(
                f"限额 {report['limit']:.2f} 元，已用 {report['spent']:.2f} 元，"
                f"余额 {report['remaining']:.2f} 元"
                + (f"（低于 {report['alert_below']:.2f} 元时提醒）" if report["alert_below"] else "")
            )
        else:
            lines.append(f"未设置限额；已累计 {report['spent']:.2f} 元（按公开价目估算）")
        if report["entries"]:
            lines.append("最近任务：")
            lines.extend(
                f"- {entry.get('name') or entry.get('run_id')}：{entry.get('cost', 0):.2f} 元"
                f"（{entry.get('billing_cores', 0)} 核 / {entry.get('partition') or '—'} / "
                f"QOS {entry.get('qos') or '—'} / {int(entry.get('seconds', 0))} 秒）"
                for entry in report["entries"][:8]
            )
        else:
            lines.append("还没有已计费的任务。")
        return ToolResult(
            ok=True,
            content="\n".join(lines),
            data={"changed": changed, "report": report},
        )

    async def _compute_preferences(self, args: dict[str, Any]) -> ToolResult:
        settings = self.context.settings
        preference = settings.compute_preference
        changed = False
        if "max_nproc" in args and args["max_nproc"] is not None:
            try:
                value = max(0, int(args["max_nproc"]))
            except (TypeError, ValueError):
                return ToolResult(ok=False, content="max_nproc 必须是整数（0 表示不限）。", data={})
            if value != preference.max_nproc:
                preference.max_nproc = value
                changed = True
        if "node_type" in args and args["node_type"] is not None:
            value = str(args["node_type"]).strip().lower()
            if value not in ("", "standard", "fat"):
                return ToolResult(ok=False, content="node_type 只能是 standard、fat 或空。", data={})
            if value != preference.node_type:
                preference.node_type = value
                changed = True
        if "qos" in args and args["qos"] is not None:
            value = str(args["qos"]).strip().lower()
            if value not in ("", "low", "normal", "high"):
                return ToolResult(ok=False, content="qos 只能是 low、normal、high 或空。", data={})
            if value != preference.qos:
                preference.qos = value
                changed = True
        if changed:
            settings.save()
            self.context.service.store.log_event(
                "agent", "preference.update", "settings", "compute", "ok", preference.to_dict()
            )
            if self.context.ui_action:
                self.context.ui_action("preference_changed", preference.to_dict())
        cluster_id = settings.last_cluster_id
        partition = (
            billing.partition_for(cluster_id, preference.node_type) if preference.node_type else ""
        )
        text = (
            f"计算偏好：{billing.preference_summary(settings)}。"
            + (f"当前集群 {cluster_id} 的对应分区：{partition or '（无对应分区）'}。" if preference.node_type else "")
            + ("已保存。" if changed else "未修改。")
        )
        return ToolResult(
            ok=True,
            content=text,
            data={
                "preference": preference.to_dict(),
                "changed": changed,
                "partition": partition,
                "summary": billing.preference_summary(settings),
            },
        )

    async def _list_partitions(self, args: dict[str, Any]) -> ToolResult:
        cluster_id = str(args.get("cluster_id", "") or self.context.settings.last_cluster_id)
        username = self.context.username or self.context.settings.remembered_username
        if not username:
            return ToolResult(ok=False, content="没有配置上机账号：先在“连接与设置”里填写并登录。", error="no_user")
        try:
            cluster = self.context.settings.cluster(cluster_id)
            login = await self.context.service.connections.get_login(cluster_id, username, "查询分区")
        except AppError as exc:
            return ToolResult(ok=False, content=exc.user_text(), error=exc.category)
        rows = await SlurmAdapter(cluster).partitions(login)
        if not rows:
            return ToolResult(
                ok=False,
                content=f"没有从 {cluster.name} 读到分区列表（sinfo 无输出或不可用）。",
                data={"cluster_id": cluster_id, "partitions": []},
            )
        lines = [f"{cluster.name} 的分区（当前方案用的是 {cluster.default_partition}）："]
        lines += [
            f"- {row['partition']}：{row['available']}，时限 {row['timelimit'] or '未知'}，节点 {row['nodes'] or '未知'}"
            for row in rows
        ]
        return ToolResult(
            ok=True,
            content="\n".join(lines),
            data={"cluster_id": cluster_id, "default_partition": cluster.default_partition, "partitions": rows},
        )

    async def _gaussian_status(self, args: dict[str, Any]) -> ToolResult:
        cluster_id = self.context.settings.last_cluster_id
        env = self.context.service.cached_environment(cluster_id, self.context.username)
        if env is None:
            return ToolResult(
                ok=False,
                content="尚未探测 Gaussian 环境。请在“连接与设置 → Gaussian 环境”中点击探测，或选择安装介质进行一键安装。",
            )
        return ToolResult(
            ok=env.available,
            content=f"Gaussian {env.version}（{env.source}），${'g16root'} = {env.root}，版本档案 {env.profile or env.module}。",
            data=env.to_dict(),
        )


def _clamp_float(value: Any, default: float, low: float, high: float) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError):
        number = default
    return max(low, min(high, number))


def _batch_failure_reason(item: dict[str, Any]) -> str:
    """Explain a batch entry that did not produce a job id."""
    if item.get("error"):
        return f"失败：{item['error']}"
    run = item.get("run")
    if run is None:
        return "失败：未知原因"
    lines = [line.strip() for line in (run.last_error or "").splitlines() if line.strip()]
    message = lines[0] if lines else "调度器没有返回作业号"
    detail = next((line.split("：", 1)[1] for line in lines if "技术细节：" in line), "")
    if detail:
        message = f"{message}（{detail}）"
    return f"未取到作业号：{message}"


def _plan_summary_text(plan: PlanRevision) -> str:
    options = plan.options
    return (
        f"{plan.name} 第 {plan.revision} 版：{options.task_kind.label_zh}，"
        f"{options.method}/{options.basis}，电荷 {options.charge}，多重度 {options.multiplicity}，"
        f"溶剂 {options.solvent or '气相'}，{plan.resources.nproc} 核，{options.mem}，{plan.resources.walltime}"
    )
