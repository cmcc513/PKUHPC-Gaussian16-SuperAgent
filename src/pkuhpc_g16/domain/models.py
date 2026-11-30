"""Domain models shared by the UI, the agent tools and the storage layer."""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import hashlib
import json
import math
import uuid
from dataclasses import dataclass, field
from typing import Any, Iterable


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def utcnow() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def short_id(value: str) -> str:
    return value.split("_")[-1][:8]


def stable_hash(*parts: Any) -> str:
    digest = hashlib.sha256()
    for part in parts:
        if isinstance(part, (dict, list, tuple)):
            text = json.dumps(part, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        else:
            text = str(part)
        digest.update(text.encode("utf-8"))
        digest.update(b"\x1f")
    return digest.hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def json_loads(text: str | None, default: Any = None) -> Any:
    if not text:
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# enumerations
# ---------------------------------------------------------------------------

class NodeRole(str, enum.Enum):
    LOGIN = "login"
    DATA = "data"
    COMPUTE = "compute"
    UNKNOWN = "unknown"


class RunState(str, enum.Enum):
    DRAFT = "draft"
    PREPARED = "prepared"
    SUBMITTING = "submitting"
    SUBMIT_UNVERIFIED = "submit_unverified"
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    UNKNOWN = "unknown"

    @property
    def terminal(self) -> bool:
        return self in {
            RunState.COMPLETED,
            RunState.FAILED,
            RunState.CANCELLED,
            RunState.TIMEOUT,
        }

    @property
    def active(self) -> bool:
        return self in {
            RunState.SUBMITTING,
            RunState.SUBMIT_UNVERIFIED,
            RunState.PENDING,
            RunState.RUNNING,
        }

    @property
    def label_zh(self) -> str:
        return {
            RunState.DRAFT: "草稿",
            RunState.PREPARED: "待提交",
            RunState.SUBMITTING: "提交中",
            RunState.SUBMIT_UNVERIFIED: "提交结果待核实",
            RunState.PENDING: "排队中",
            RunState.RUNNING: "运行中",
            RunState.COMPLETED: "已完成",
            RunState.FAILED: "失败",
            RunState.CANCELLED: "已取消",
            RunState.TIMEOUT: "超时",
            RunState.UNKNOWN: "状态未知",
        }[self]


class ScienceState(str, enum.Enum):
    PENDING = "pending"
    PASSED = "passed"
    WARNING = "warning"
    FAILED = "failed"
    INCOMPLETE = "incomplete"
    NOT_APPLICABLE = "not_applicable"

    @property
    def label_zh(self) -> str:
        return {
            ScienceState.PENDING: "待检查",
            ScienceState.PASSED: "通过",
            ScienceState.WARNING: "待复核",
            ScienceState.FAILED: "未通过",
            ScienceState.INCOMPLETE: "数据不完整",
            ScienceState.NOT_APPLICABLE: "不适用",
        }[self]


class GaussianStage(str, enum.Enum):
    UNKNOWN = "unknown"
    STARTING = "starting"
    OPT = "opt"
    FREQ = "freq"
    SCF = "scf"
    TD = "td"
    NORMAL_TERMINATION = "normal_termination"
    ERROR_TERMINATION = "error_termination"

    @property
    def label_zh(self) -> str:
        return {
            GaussianStage.UNKNOWN: "未知阶段",
            GaussianStage.STARTING: "初始化",
            GaussianStage.OPT: "几何优化",
            GaussianStage.FREQ: "频率计算",
            GaussianStage.SCF: "SCF",
            GaussianStage.TD: "激发态",
            GaussianStage.NORMAL_TERMINATION: "正常结束",
            GaussianStage.ERROR_TERMINATION: "异常结束",
        }[self]


class Severity(str, enum.Enum):
    INFO = "info"
    WARNING = "warning"
    ERROR = "error"


class TaskKind(str, enum.Enum):
    SINGLE_POINT = "single_point"
    OPT = "opt"
    OPT_FREQ = "opt_freq"
    FREQ = "freq"
    TS = "ts"
    IRC = "irc"
    SCAN = "scan"
    TD = "td"
    NMR = "nmr"
    CUSTOM = "custom"

    @property
    def label_zh(self) -> str:
        return {
            TaskKind.SINGLE_POINT: "单点能",
            TaskKind.OPT: "几何优化",
            TaskKind.OPT_FREQ: "优化 + 频率",
            TaskKind.FREQ: "频率",
            TaskKind.TS: "过渡态",
            TaskKind.IRC: "IRC",
            TaskKind.SCAN: "扫描",
            TaskKind.TD: "TD-DFT",
            TaskKind.NMR: "NMR",
            TaskKind.CUSTOM: "自定义",
        }[self]


# ---------------------------------------------------------------------------
# structures and geometry
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Atom:
    symbol: str
    x: float
    y: float
    z: float

    def as_xyz(self, decimals: int = 6) -> str:
        return f"{self.symbol:<2s} {self.x:>{decimals + 8}.{decimals}f} {self.y:>{decimals + 8}.{decimals}f} {self.z:>{decimals + 8}.{decimals}f}"


@dataclass
class Structure:
    id: str
    project_id: str
    name: str
    source_format: str
    source_text: str
    atoms: list[Atom]
    charge: int = 0
    multiplicity: int = 1
    sha256: str = ""
    created_at: str = field(default_factory=utcnow)

    @property
    def formula(self) -> str:
        return formula_from_atoms([a.symbol for a in self.atoms])

    def xyz_block(self) -> str:
        return "\n".join(atom.as_xyz() for atom in self.atoms)

    def to_xyz(self, title: str | None = None) -> str:
        head = f"{len(self.atoms)}\n{title or self.name}\n"
        return head + self.xyz_block() + "\n"


def formula_from_atoms(symbols: Iterable[str]) -> str:
    counts: dict[str, int] = {}
    for symbol in symbols:
        counts[symbol] = counts.get(symbol, 0) + 1
    ordered: list[str] = []
    if "C" in counts:
        ordered.append("C")
        if "H" in counts:
            ordered.append("H")
        ordered.extend(sorted(k for k in counts if k not in ("C", "H")))
    else:
        ordered.extend(sorted(counts))
    out = []
    for symbol in ordered:
        n = counts[symbol]
        out.append(symbol if n == 1 else f"{symbol}{n}")
    return "".join(out)


def distance(a: Atom, b: Atom) -> float:
    return math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))


def angle(a: Atom, b: Atom, c: Atom) -> float:
    """Angle a-b-c in degrees."""
    v1 = (a.x - b.x, a.y - b.y, a.z - b.z)
    v2 = (c.x - b.x, c.y - b.y, c.z - b.z)
    n1 = math.sqrt(sum(v * v for v in v1))
    n2 = math.sqrt(sum(v * v for v in v2))
    if n1 == 0 or n2 == 0:
        return float("nan")
    cos = sum(x * y for x, y in zip(v1, v2)) / (n1 * n2)
    return math.degrees(math.acos(max(-1.0, min(1.0, cos))))


def dihedral(a: Atom, b: Atom, c: Atom, d: Atom) -> float:
    """Torsion a-b-c-d in degrees, in the (-180, 180] range."""
    b1 = (b.x - a.x, b.y - a.y, b.z - a.z)
    b2 = (c.x - b.x, c.y - b.y, c.z - b.z)
    b3 = (d.x - c.x, d.y - c.y, d.z - c.z)
    n1 = _cross(b1, b2)
    n2 = _cross(b2, b3)
    m = _cross(n1, _normalise(b2))
    x = _dot(n1, n2)
    y = _dot(m, n2)
    return math.degrees(math.atan2(y, x))


def _cross(u: tuple[float, float, float], v: tuple[float, float, float]) -> tuple[float, float, float]:
    return (
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    )


def _dot(u: tuple[float, float, float], v: tuple[float, float, float]) -> float:
    return sum(a * b for a, b in zip(u, v))


def _normalise(v: tuple[float, float, float]) -> tuple[float, float, float]:
    n = math.sqrt(_dot(v, v)) or 1.0
    return (v[0] / n, v[1] / n, v[2] / n)


def rmsd(atoms_a: list[Atom], atoms_b: list[Atom], heavy_only: bool = True) -> float:
    """Best-fit RMSD in Angstrom using the Kabsch algorithm."""
    pairs = [
        (a, b)
        for a, b in zip(atoms_a, atoms_b)
        if a.symbol == b.symbol and (not heavy_only or a.symbol != "H")
    ]
    if len(pairs) < 3:
        return float("nan")
    import numpy as np

    p = np.array([[a.x, a.y, a.z] for a, _ in pairs])
    q = np.array([[b.x, b.y, b.z] for _, b in pairs])
    p -= p.mean(axis=0)
    q -= q.mean(axis=0)
    covariance = p.T @ q
    v, _s, w_t = np.linalg.svd(covariance)
    d = float(np.sign(np.linalg.det(v @ w_t)))
    correction = np.diag([1.0, 1.0, d])
    rotation = v @ correction @ w_t
    p_rot = p @ rotation
    diff = p_rot - q
    return float(np.sqrt((diff * diff).sum() / len(pairs)))


# ---------------------------------------------------------------------------
# calculation plans
# ---------------------------------------------------------------------------

@dataclass
class GaussianOptions:
    """Everything that ends up in the Gaussian input besides the geometry."""

    task_kind: TaskKind = TaskKind.OPT_FREQ
    method: str = "B3LYP"
    basis: str = "6-31G(d)"
    charge: int = 0
    multiplicity: int = 1
    solvent: str | None = None
    solvent_model: str = "smd"
    dispersion: str = "none"
    extra_route: str = ""
    extra_modredundant: str = ""
    title: str = ""
    nproc: int = 8
    mem: str = "16GB"
    chk_name: str = ""
    write_chk: bool = True
    ultrafine: bool = True
    td_nstates: int = 10
    td_root: int = 1
    opt_maxcycles: int = 100
    custom_route: str = ""
    custom_input: str = ""

    def __post_init__(self) -> None:
        if not isinstance(self.task_kind, TaskKind):
            self.task_kind = TaskKind(self.task_kind)

    def to_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data["task_kind"] = self.task_kind.value
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "GaussianOptions":
        payload = dict(data or {})
        kind = payload.pop("task_kind", TaskKind.OPT_FREQ)
        payload["task_kind"] = TaskKind(kind) if not isinstance(kind, TaskKind) else kind
        allowed = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in payload.items() if k in allowed})


@dataclass
class ResourceRequest:
    nproc: int = 8
    mem: str = "16GB"
    walltime: str = "04:00:00"
    partition: str = "cpu"
    qos: str = ""
    account: str = ""
    nodes: int = 1

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ResourceRequest":
        allowed = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in (data or {}).items() if k in allowed})


@dataclass
class PlanRevision:
    id: str
    project_id: str
    name: str
    revision: int
    structure_id: str
    options: GaussianOptions
    resources: ResourceRequest
    cluster_id: str = "pku-wm1"
    username: str = ""
    remote_base: str = "~/pkuhpc"
    literature: list[dict[str, Any]] = field(default_factory=list)
    notes: str = ""
    parent_revision: int = 0
    snapshot_hash: str = ""
    created_at: str = field(default_factory=utcnow)

    def snapshot_payload(self) -> dict[str, Any]:
        return {
            "structure_id": self.structure_id,
            "options": self.options.to_dict(),
            "resources": self.resources.to_dict(),
            "cluster_id": self.cluster_id,
            "username": self.username,
            "remote_base": self.remote_base,
            "name": self.name,
            "revision": self.revision,
        }

    def compute_snapshot_hash(self, structure_sha: str) -> str:
        return stable_hash(self.snapshot_payload(), structure_sha)


@dataclass
class PreflightIssue:
    severity: Severity
    code: str
    message: str
    field: str = ""
    line: int | None = None

    @property
    def blocking(self) -> bool:
        return self.severity is Severity.ERROR


@dataclass
class PlanPreview:
    plan_id: str
    snapshot_hash: str
    input_text: str
    script_text: str
    issues: list[PreflightIssue]
    structure_sha: str
    warnings: list[str] = field(default_factory=list)

    @property
    def blocking_issues(self) -> list[PreflightIssue]:
        return [i for i in self.issues if i.blocking]

    @property
    def ok(self) -> bool:
        return not self.blocking_issues


# ---------------------------------------------------------------------------
# runs and records
# ---------------------------------------------------------------------------

@dataclass
class TaskRecord:
    id: str
    project_id: str
    plan_id: str
    name: str
    kind: str = "calculation"
    depends_on: str | None = None
    created_at: str = field(default_factory=utcnow)


@dataclass
class RunRecord:
    id: str
    project_id: str
    task_id: str
    plan_id: str
    attempt: int
    snapshot_hash: str
    cluster_id: str
    username: str
    job_name: str
    remote_dir: str
    local_dir: str
    state: RunState = RunState.PREPARED
    job_id: str = ""
    scheduler_raw: str = ""
    gaussian_stage: GaussianStage = GaussianStage.UNKNOWN
    science_state: ScienceState = ScienceState.PENDING
    exit_code: str = ""
    queue_reason: str = ""
    last_error: str = ""
    created_at: str = field(default_factory=utcnow)
    updated_at: str = field(default_factory=utcnow)
    last_seen_at: str = ""
    name: str = ""
    task_type: str = ""
    # Machine-time billing facts captured at submission / completion.
    elapsed: str = ""
    nproc: int = 0
    mem: str = ""
    partition: str = ""
    qos: str = ""
    cost: float = 0.0

    @property
    def display_name(self) -> str:
        return self.name or self.job_name

    @property
    def label(self) -> str:
        stage = self.gaussian_stage.label_zh
        return f"{self.display_name} · {self.state.label_zh} · {stage}"


@dataclass
class SubmissionIntent:
    id: str
    project_id: str
    task_id: str
    plan_id: str
    snapshot_hash: str
    state: str = "ready"
    run_id: str = ""
    created_at: str = field(default_factory=utcnow)


@dataclass
class FileRecord:
    id: str
    project_id: str
    run_id: str
    role: str
    local_relpath: str = ""
    remote_relpath: str = ""
    size: int = 0
    sha256: str = ""
    updated_at: str = field(default_factory=utcnow)


@dataclass
class TransferRecord:
    id: str
    project_id: str
    run_id: str
    direction: str
    local_relpath: str
    remote_relpath: str
    offset: int = 0
    total: int = 0
    status: str = "pending"
    error: str = ""
    updated_at: str = field(default_factory=utcnow)


@dataclass
class Observation:
    id: str
    project_id: str
    run_id: str
    quantity: str
    value: float | None
    unit: str
    raw_value: str = ""
    raw_unit: str = ""
    section: str = ""
    line: int = 0
    parser_version: str = "1"
    created_at: str = field(default_factory=utcnow)


@dataclass
class MultiwfnCall:
    """One local Multiwfn invocation, kept for reproducibility and history."""

    id: str
    project_id: str
    run_id: str = ""
    recipe_id: str = ""
    recipe_version: int = 1
    multiwfn_version: str = ""
    workdir: str = ""
    params_json: str = "{}"
    input_relpath: str = ""
    input_sha256: str = ""
    status: str = "running"
    stdout_relpath: str = ""
    result_json: str = "{}"
    error: str = ""
    started_at: str = field(default_factory=utcnow)
    finished_at: str = ""


@dataclass
class Project:
    id: str
    name: str
    root_dir: str
    description: str = ""
    remote_workspace: str = ""
    created_at: str = field(default_factory=utcnow)
    updated_at: str = field(default_factory=utcnow)


@dataclass
class Conversation:
    id: str
    project_id: str
    title: str
    draft: str = ""
    model_config_id: str = ""
    search_enabled: bool = False
    thinking_effort: str = "auto"
    autonomy: str = "manual"
    context_limit: int = 0
    summary: str = ""
    summary_upto_seq: int = 0
    created_at: str = field(default_factory=utcnow)
    last_activity_at: str = field(default_factory=utcnow)


@dataclass
class ChatMessage:
    id: str
    conversation_id: str
    seq: int
    role: str
    content: str
    status: str = "done"
    provider: str = ""
    model: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    reasoning_content: str = ""
    created_at: str = field(default_factory=utcnow)
    attachments: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class ChatAttachment:
    """A file the user attached to a chat message."""

    id: str
    conversation_id: str
    name: str
    kind: str  # text | image | pdf
    mime: str
    size: int
    relpath: str
    sha256: str = ""
    message_id: str = ""
    pages: int = 0
    char_count: int = 0
    note: str = ""
    created_at: str = field(default_factory=utcnow)

    @property
    def has_text(self) -> bool:
        return self.kind in {"text", "pdf"} and self.char_count > 0



@dataclass
class ApprovalRecord:
    id: str
    project_id: str
    plan_id: str
    snapshot_hash: str
    approved_by: str
    budget: dict[str, Any] = field(default_factory=dict)
    created_at: str = field(default_factory=utcnow)


# ---------------------------------------------------------------------------
# platform configuration
# ---------------------------------------------------------------------------

@dataclass
class ClusterNode:
    host: str
    role: NodeRole
    port: int = 22

    def to_dict(self) -> dict[str, Any]:
        return {"host": self.host, "role": self.role.value, "port": self.port}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ClusterNode":
        return cls(host=data["host"], role=NodeRole(data.get("role", "login")), port=int(data.get("port", 22)))


@dataclass
class ClusterConfig:
    id: str
    name: str
    login: ClusterNode
    data: ClusterNode | None = None
    scheduler: str = "slurm"
    default_partition: str = "cpu"
    default_qos: str = ""
    default_walltime: str = "04:00:00"
    max_nproc: int = 64
    gaussian_module: str = ""
    notes: str = ""
    verified: bool = False
    fingerprint: str = ""
    ntasks_flag: str = "-n"
    supports_mem: bool = True
    extra_sbatch: list[str] = field(default_factory=list)
    remote_base: str = "~/pkuhpc"

    def node(self, role: NodeRole) -> ClusterNode | None:
        if role is NodeRole.LOGIN:
            return self.login
        if role is NodeRole.DATA:
            return self.data
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "login": self.login.to_dict(),
            "data": self.data.to_dict() if self.data else None,
            "scheduler": self.scheduler,
            "default_partition": self.default_partition,
            "default_qos": self.default_qos,
            "default_walltime": self.default_walltime,
            "max_nproc": self.max_nproc,
            "gaussian_module": self.gaussian_module,
            "notes": self.notes,
            "verified": self.verified,
            "fingerprint": self.fingerprint,
            "ntasks_flag": self.ntasks_flag,
            "supports_mem": self.supports_mem,
            "extra_sbatch": self.extra_sbatch,
            "remote_base": self.remote_base,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ClusterConfig":
        data = dict(data)
        login = ClusterNode.from_dict(data.pop("login"))
        data_node = data.pop("data", None)
        allowed = {f.name for f in dataclasses.fields(cls)}
        payload = {k: v for k, v in data.items() if k in allowed}
        return cls(login=login, data=ClusterNode.from_dict(data_node) if data_node else None, **payload)


@dataclass
class GaussianEnvironment:
    source: str  # module | group | user | installed | missing
    version: str = ""
    root: str = ""
    profile: str = ""
    module: str = ""
    g16: str = ""
    scratch: str = ""
    notes: str = ""

    @property
    def available(self) -> bool:
        return self.source != "missing" and bool(self.g16 or self.module)

    def activation_command(self) -> str:
        if self.source == "module" and self.module:
            return f"module load {self.module}"
        if self.profile and self.root:
            return f'export g16root="{self.root}"; source "{self.profile}"'
        if self.profile:
            return f'source "{self.profile}"'
        return ""

    def to_dict(self) -> dict[str, Any]:
        return dataclasses.asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "GaussianEnvironment | None":
        if not data:
            return None
        allowed = {f.name for f in dataclasses.fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in allowed})


@dataclass
class ModelConfig:
    id: str
    name: str
    provider: str
    model: str
    base_url: str = ""
    api_key_ref: str = ""
    timeout_s: float = 90.0
    max_output_tokens: int = 4096
    context_window: int = 0
    supports_thinking: bool = False
    supports_vision: bool | None = None
    enabled: bool = True
    last_test: str = ""
    last_test_result: str = ""

    def __post_init__(self) -> None:
        if self.context_window <= 0:
            self.context_window = {
                "deepseek": 1_000_000,
                "openai": 128_000,
                "anthropic": 200_000,
                "gemini": 1_000_000,
            }.get(self.provider, 32_000)
        if self.provider == "deepseek":
            self.supports_thinking = True

    @property
    def vision_enabled(self) -> bool:
        """Whether images can be sent inline.

        ``None`` means "use the provider default": OpenAI, Anthropic and Gemini accept
        images natively, DeepSeek's chat API is text-only.  A stored ``True``/``False``
        wins, which lets a third-party vision model be configured explicitly.
        """
        if self.supports_vision is not None:
            return bool(self.supports_vision)
        return self.provider in {"openai", "anthropic", "gemini"}
        if not self.supports_vision:
            # Vision defaults: the three general-purpose providers accept images natively;
            # DeepSeek's chat API is text-only, so users must opt in explicitly (e.g. a
            # third-party vision model served through an OpenAI-compatible endpoint).
            self.supports_vision = self.provider in {"openai", "anthropic", "gemini"}

    def public_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data.pop("api_key_ref", None)
        return data


@dataclass
class SearchConfig:
    id: str
    name: str
    provider: str
    api_key_ref: str = ""
    base_url: str = ""
    max_results: int = 5
    timeout_s: float = 30.0
    enabled: bool = True
    last_test: str = ""
    last_test_result: str = ""

    def public_dict(self) -> dict[str, Any]:
        data = dataclasses.asdict(self)
        data.pop("api_key_ref", None)
        return data


# ---------------------------------------------------------------------------
# parsed Gaussian data
# ---------------------------------------------------------------------------

@dataclass
class ScfEnergy:
    energy_hartree: float
    method: str = ""
    cycles: int = 0
    line: int = 0


@dataclass
class Frequency:
    value_cm1: float
    intensity: float | None = None
    reduced_mass: float | None = None
    force_constant: float | None = None
    symmetry: str = ""


@dataclass
class Thermochemistry:
    temperature_k: float | None = None
    pressure_atm: float | None = None
    molecular_mass_amu: float | None = None
    rotational_symmetry: int | None = None
    zpe_correction_hartree: float | None = None
    thermal_correction_energy_hartree: float | None = None
    thermal_correction_enthalpy_hartree: float | None = None
    thermal_correction_gibbs_hartree: float | None = None
    sum_electronic_zpe_hartree: float | None = None
    sum_electronic_thermal_energy_hartree: float | None = None
    sum_electronic_thermal_enthalpy_hartree: float | None = None
    sum_electronic_thermal_gibbs_hartree: float | None = None
    zpe_j_per_mol: float | None = None
    zpe_kcal_per_mol: float | None = None
    lines: dict[str, int] = field(default_factory=dict)

    @property
    def free_energy_hartree(self) -> float | None:
        return self.sum_electronic_thermal_gibbs_hartree


@dataclass
class OrbitalSummary:
    occupied_count: int = 0
    virtual_count: int = 0
    homo_hartree: float | None = None
    lumo_hartree: float | None = None
    homo_ev: float | None = None
    lumo_ev: float | None = None
    gap_ev: float | None = None


@dataclass
class ExcitedState:
    index: int
    energy_ev: float
    wavelength_nm: float
    oscillator_strength: float | None = None
    symmetry: str = ""
    line: int = 0


@dataclass
class GaussianJob:
    index: int
    link_step: int = 1
    route: str = ""
    title: str = ""
    charge: int | None = None
    multiplicity: int | None = None
    n_atoms: int = 0
    formula: str = ""
    point_group: str = ""
    scf_energies: list[ScfEnergy] = field(default_factory=list)
    final_energy_hartree: float | None = None
    scf_converged: bool | None = None
    optimization_completed: bool = False
    optimization_steps: int | None = None
    optimization_max_steps: int | None = None
    optimization_failure: str = ""
    geometry: list[Atom] = field(default_factory=list)
    geometry_line: int = 0
    frequencies: list[Frequency] = field(default_factory=list)
    frequency_line: int = 0
    imaginary_frequencies: list[float] = field(default_factory=list)
    low_frequencies: list[float] = field(default_factory=list)
    thermochemistry: Thermochemistry = field(default_factory=Thermochemistry)
    dipole_debye: float | None = None
    mulliken_charges: list[tuple[int, str, float]] = field(default_factory=list)
    orbitals: OrbitalSummary | None = None
    excited_states: list[ExcitedState] = field(default_factory=list)
    normal_termination: bool = False
    termination_time: str = ""
    error_message: str = ""
    cpu_time: str = ""
    elapsed_time: str = ""
    warnings: list[str] = field(default_factory=list)
    _orbital_raw: dict[str, Any] = field(default_factory=dict, repr=False)

    @property
    def energy_hartree(self) -> float | None:
        if self.final_energy_hartree is not None:
            return self.final_energy_hartree
        if self.scf_energies:
            return self.scf_energies[-1].energy_hartree
        return None

    @property
    def free_energy_hartree(self) -> float | None:
        if self.thermochemistry and self.thermochemistry.free_energy_hartree is not None:
            return self.thermochemistry.free_energy_hartree
        if self.thermochemistry.sum_electronic_zpe_hartree is not None:
            return self.thermochemistry.sum_electronic_zpe_hartree
        return self.energy_hartree


@dataclass
class GaussianReport:
    path: str = ""
    sha256: str = ""
    program: str = ""
    version: str = ""
    jobs: list[GaussianJob] = field(default_factory=list)
    complete: bool = False
    terminated: str = ""
    warnings: list[str] = field(default_factory=list)
    line_count: int = 0
    parser_version: str = "1"

    @property
    def job(self) -> GaussianJob | None:
        return self.jobs[-1] if self.jobs else None


@dataclass
class ComparisonEntry:
    run_id: str
    label: str
    method: str = ""
    basis: str = ""
    charge: int = 0
    multiplicity: int = 1
    solvent: str = ""
    temperature_k: float | None = None
    electronic_energy_hartree: float | None = None
    gibbs_hartree: float | None = None
    relative_gibbs_kcal: float | None = None
    imaginary_count: int = 0
    converged: bool = False
    normal_termination: bool = False
    formula: str = ""
    log_path: str = ""
    log_line: int = 0
    issues: list[str] = field(default_factory=list)
    geometry: list[Atom] = field(default_factory=list)
    rmsd_angstrom: float | None = None


@dataclass
class ComparisonResult:
    entries: list[ComparisonEntry] = field(default_factory=list)
    reference_index: int = 0
    comparable: bool = False
    delta_g_kcal: float | None = None
    delta_g_kj: float | None = None
    delta_e_kcal: float | None = None
    issues: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


@dataclass
class ToolResult:
    ok: bool
    content: str
    data: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    handoff: dict[str, Any] | None = None
