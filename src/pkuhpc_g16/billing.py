"""机时费估算与余额台账。

收费标准取自北京大学高性能计算平台《收费标准》
（https://hpc.pku.edu.cn/guide_6.html，2025-07-02 起执行）：

* CPU 机时 = MAX(作业核心数, ⌈作业内存 / 每核心平均内存⌉) × 运行时长；
  每核心平均内存 = 分区单节点内存 / 分区单节点核心数。
* 计价单位是「核心·小时」，QOS 不同单价不同（low < normal < high，数值大优先级高）。
* 平台按秒计量，所以这里用 ``seconds / 3600`` 计算小时数，再四舍五入到 0.01 元。

GPU 分区的单价也列在表里，但本工作台只提交 Gaussian（CPU）任务，GPU 规则仅用于
在界面上说明节点类型，不参与扣费。
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from .domain.models import utcnow
from .settings import AppSettings

QOS_LEVELS = ("low", "normal", "high")
QOS_LABELS = {
    "low": "low（优先级最低，单价最低）",
    "normal": "normal（默认）",
    "high": "high（优先级最高，单价最高）",
}

NODE_TYPES = ("standard", "fat")
NODE_TYPE_LABELS = {
    "standard": "普通节点",
    "fat": "胖节点（大内存）",
}


@dataclass(frozen=True)
class RateRule:
    """One row of the published price list."""

    cluster_id: str
    partition: str
    node_type: str
    cores_per_node: int
    mem_gb: float
    gpus_per_node: int
    unit: str  # core_hour | gpu_hour
    prices: dict[str, float] = field(default_factory=dict)


# 未名二号、未名一号、未名生科一号的公开价目（未名教学二号没有公开标准）。
RATE_RULES: tuple[RateRule, ...] = (
    # 未名二号：C064M0256G 普通节点、C064M1024G 胖节点
    RateRule("pku-wm2", "C064M0256G", "standard", 64, 256, 0, "core_hour", {"low": 0.035, "normal": 0.05, "high": 0.07}),
    RateRule("pku-wm2", "C064M1024G", "fat", 64, 1024, 0, "core_hour", {"low": 0.05, "normal": 0.07, "high": 0.10}),
    RateRule("pku-wm2", "GPU80G", "gpu", 64, 512, 4, "gpu_hour", {"low": 4.00, "normal": 6.00, "high": 8.00}),
    RateRule("pku-wm2", "GPU40G", "gpu", 64, 512, 4, "gpu_hour", {"low": 3.00, "normal": 5.00, "high": 7.00}),
    RateRule("pku-wm2", "GPU3090", "gpu", 64, 512, 4, "gpu_hour", {"low": 2.00, "normal": 3.00, "high": 4.00}),
    # 未名一号：三种普通内存档 + 两种胖节点
    RateRule("pku-wm1", "C032M0128G", "standard", 32, 128, 0, "core_hour", {"low": 0.03, "normal": 0.05, "high": 0.06}),
    RateRule("pku-wm1", "C032M0256G", "standard", 32, 256, 0, "core_hour", {"low": 0.04, "normal": 0.06, "high": 0.08}),
    RateRule("pku-wm1", "C032M0512G", "standard", 32, 512, 0, "core_hour", {"low": 0.05, "normal": 0.06, "high": 0.10}),
    RateRule("pku-wm1", "C072M0512G", "fat", 72, 512, 0, "core_hour", {"low": 0.08, "normal": 0.10, "high": 0.14}),
    RateRule("pku-wm1", "C144M4096G", "fat", 144, 4096, 0, "core_hour", {"low": 0.10, "normal": 0.12, "high": 0.16}),
    RateRule("pku-wm1", "GPU", "gpu", 12, 256, 2, "gpu_hour", {"low": 1.60, "normal": 2.40, "high": 3.20}),
    RateRule("pku-wm1", "GPU36", "gpu", 36, 384, 4, "gpu_hour", {"low": 2.00, "normal": 3.00, "high": 4.00}),
    # 未名生科一号：普通节点 32 核 128G（另有 cryoem 专用 QOS，不参与默认计价）
    RateRule("pku-wmsk1", "C032M0128G", "standard", 32, 128, 0, "core_hour", {"low": 0.03, "normal": 0.05, "high": 0.06}),
    RateRule("pku-wmsk1", "GPU", "gpu", 28, 256, 4, "gpu_hour", {"low": 2.00, "normal": 3.00, "high": 4.00}),
)


def rules_for_cluster(cluster_id: str) -> list[RateRule]:
    return [rule for rule in RATE_RULES if rule.cluster_id == cluster_id]


def cpu_rules(cluster_id: str) -> list[RateRule]:
    """CPU node classes a Gaussian job can be submitted to."""
    return [rule for rule in rules_for_cluster(cluster_id) if rule.unit == "core_hour"]


def partition_for(cluster_id: str, node_type: str) -> str:
    """Partition name for a node class ('' when the cluster has no such class)."""
    if node_type not in NODE_TYPES:
        return ""
    for rule in cpu_rules(cluster_id):
        if rule.node_type == node_type:
            return rule.partition
    return ""


def node_type_of(cluster_id: str, partition: str) -> str:
    for rule in rules_for_cluster(cluster_id):
        if rule.partition == partition:
            return rule.node_type
    return ""


def rate_for(cluster_id: str, partition: str = "", qos: str = "") -> tuple[RateRule | None, bool]:
    """Return ``(rule, exact)`` for the partition actually used.

    An unknown partition falls back to the cluster's first CPU class, so the
    estimate stays in the right ballpark; ``exact`` is False so the caller can
    warn that the price is an approximation.
    """
    rules = rules_for_cluster(cluster_id)
    if not rules:
        return None, False
    text = (partition or "").strip()
    rule = next((item for item in rules if item.partition == text), None)
    if rule is not None:
        return rule, True
    cpu = cpu_rules(cluster_id)
    return (cpu[0] if cpu else rules[0]), False


def price_of(rule: RateRule, qos: str) -> tuple[float, str, bool]:
    """Return ``(price, qos_used, exact)`` for one rule."""
    wanted = (qos or "").strip().lower()
    if wanted in rule.prices:
        return rule.prices[wanted], wanted, True
    fallback = "normal" if "normal" in rule.prices else next(iter(rule.prices))
    return rule.prices[fallback], fallback, wanted in ("", fallback)


_MEM_UNITS_MB = {"K": 1 / 1024, "M": 1, "G": 1024, "T": 1024 * 1024}


def gaussian_mem_gb(text: str) -> float:
    """Parse a Slurm/Gaussian memory string (``16GB``, ``12800M``, ``4MW``) to GB."""
    value = (text or "").strip().upper().replace(" ", "")
    if not value:
        return 0.0
    number = ""
    for char in value:
        if char.isdigit() or char == ".":
            number += char
        else:
            break
    try:
        amount = float(number)
    except ValueError:
        return 0.0
    suffix = value[len(number):]
    if suffix.startswith("MW"):
        return amount * 8 / 1024
    if suffix.startswith("GW"):
        return amount * 8
    suffix = suffix.rstrip("B")
    return amount * _MEM_UNITS_MB.get(suffix or "M", 1) / 1024


def parse_elapsed_seconds(text: str) -> int:
    """Parse Slurm elapsed strings: ``59``, ``1:23``, ``1:02:03``, ``2-01:02:03``."""
    value = (text or "").strip()
    if not value:
        return 0
    days = 0
    if "-" in value:
        head, _, value = value.partition("-")
        try:
            days = int(head)
        except ValueError:
            return 0
    try:
        numbers = [int(part) for part in value.split(":")]
    except ValueError:
        return 0
    if len(numbers) == 1:
        seconds = numbers[0]
    elif len(numbers) == 2:
        seconds = numbers[0] * 60 + numbers[1]
    elif len(numbers) == 3:
        seconds = numbers[0] * 3600 + numbers[1] * 60 + numbers[2]
    else:
        return 0
    return max(0, days * 86400 + seconds)


@dataclass
class CostEstimate:
    """One run's estimated machine-time fee."""

    cost: float = 0.0
    seconds: int = 0
    hours: float = 0.0
    billing_cores: int = 0
    cores_requested: int = 0
    unit: str = ""
    unit_price: float = 0.0
    qos: str = ""
    partition: str = ""
    node_type: str = ""
    rule_label: str = ""
    approximate: bool = False
    note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "cost": self.cost,
            "seconds": self.seconds,
            "hours": round(self.hours, 4),
            "billing_cores": self.billing_cores,
            "cores_requested": self.cores_requested,
            "unit": self.unit,
            "unit_price": self.unit_price,
            "qos": self.qos,
            "partition": self.partition,
            "node_type": self.node_type,
            "rule_label": self.rule_label,
            "approximate": self.approximate,
            "note": self.note,
        }


def estimate_cost(
    cluster_id: str,
    *,
    partition: str = "",
    qos: str = "",
    nproc: int = 1,
    mem: str = "",
    seconds: int = 0,
) -> CostEstimate:
    """Estimate one run's fee with the platform's published formula."""
    estimate = CostEstimate(
        seconds=max(0, int(seconds)),
        cores_requested=max(0, int(nproc)),
        partition=partition,
        qos=qos,
    )
    if estimate.seconds:
        estimate.hours = estimate.seconds / 3600
    rule, partition_exact = rate_for(cluster_id, partition, qos)
    if rule is None:
        estimate.note = "该集群没有公开的机时费标准，未计价"
        estimate.approximate = True
        return estimate
    price, qos_used, qos_exact = price_of(rule, qos)
    estimate.qos = qos_used
    estimate.partition = rule.partition
    estimate.node_type = rule.node_type
    estimate.unit = rule.unit
    estimate.unit_price = price
    estimate.rule_label = (
        f"{rule.partition}（{NODE_TYPE_LABELS.get(rule.node_type, rule.node_type)}）／"
        f"QOS {qos_used}／{price:.3f} 元每核心·小时"
    )
    if rule.unit == "gpu_hour":
        estimate.note = "GPU 分区按卡时计费，本工作台只提交 CPU 任务，未计价"
        estimate.approximate = True
        return estimate
    per_core_mem = (rule.mem_gb / rule.cores_per_node) if rule.cores_per_node else 0.0
    mem_gb = gaussian_mem_gb(mem)
    mem_cores = math.ceil(mem_gb / per_core_mem) if per_core_mem and mem_gb else 0
    estimate.billing_cores = max(estimate.cores_requested, mem_cores, 0)
    estimate.cost = round(estimate.billing_cores * estimate.hours * price, 2)
    notes: list[str] = []
    if not partition_exact:
        notes.append(f"分区 {partition or '未填'} 不在公开价目表中，按 {rule.partition} 估算")
    if not qos_exact:
        notes.append(f"QOS {qos or '未填'} 不在价目表中，按 {qos_used} 估算")
    if mem_cores > estimate.cores_requested:
        notes.append(f"内存 {mem_gb:.0f} GB 需要 {mem_cores} 核的内存配比，按 {mem_cores} 核计费")
    estimate.note = "；".join(notes)
    estimate.approximate = bool(notes)
    return estimate


# ---------------------------------------------------------------------------
# 余额台账（设备级设置，按「集群:账号」记录）
# ---------------------------------------------------------------------------


def account_key(cluster_id: str, username: str = "") -> str:
    return f"{cluster_id}:{(username or '').strip()}"


def get_account(settings: AppSettings, cluster_id: str, username: str = "") -> dict[str, Any]:
    key = account_key(cluster_id, username)
    stored = settings.billing_accounts.get(key) or {}
    return {
        "key": key,
        "cluster_id": cluster_id,
        "username": (username or "").strip(),
        "limit": round(float(stored.get("limit", 0.0) or 0.0), 2),
        "spent": round(float(stored.get("spent", 0.0) or 0.0), 2),
        "alert_below": round(float(stored.get("alert_below", 0.0) or 0.0), 2),
        "updated_at": str(stored.get("updated_at", "")),
    }


def _persist(settings: AppSettings, account: dict[str, Any]) -> dict[str, Any]:
    settings.billing_accounts[account["key"]] = {
        "cluster_id": account["cluster_id"],
        "username": account["username"],
        "limit": round(float(account.get("limit", 0.0) or 0.0), 2),
        "spent": round(float(account.get("spent", 0.0) or 0.0), 2),
        "alert_below": round(float(account.get("alert_below", 0.0) or 0.0), 2),
        "updated_at": account.get("updated_at", ""),
    }
    settings.save()
    return get_account(settings, account["cluster_id"], account["username"])


def set_limit(
    settings: AppSettings,
    cluster_id: str,
    username: str,
    limit: float,
    *,
    alert_below: float | None = None,
    clear_spent: bool = False,
) -> dict[str, Any]:
    """Set the quota for one account; ``limit <= 0`` cancels it."""
    account = get_account(settings, cluster_id, username)
    account["limit"] = max(0.0, float(limit))
    if alert_below is not None:
        account["alert_below"] = max(0.0, float(alert_below))
    if clear_spent:
        account["spent"] = 0.0
    account["updated_at"] = utcnow()
    return _persist(settings, account)


def cancel_limit(settings: AppSettings, cluster_id: str, username: str) -> dict[str, Any]:
    return set_limit(settings, cluster_id, username, 0.0)


def reset_spent(settings: AppSettings, cluster_id: str, username: str) -> dict[str, Any]:
    return set_limit(settings, cluster_id, username, get_account(settings, cluster_id, username)["limit"], clear_spent=True)


def remaining(account: dict[str, Any]) -> float | None:
    """Balance left, or None when no quota is set."""
    limit = float(account.get("limit", 0.0) or 0.0)
    if limit <= 0:
        return None
    return round(limit - float(account.get("spent", 0.0) or 0.0), 2)


def record_run_cost(
    settings: AppSettings,
    *,
    run_id: str,
    cluster_id: str,
    username: str,
    name: str,
    project: str,
    estimate: CostEstimate,
    when: str = "",
    state: str = "",
) -> bool:
    """Append a ledger entry once per run and deduct it from the quota.

    Returns False when the run was already recorded, so polling can call this on
    every refresh without double-charging.
    """
    if not run_id:
        return False
    if any(entry.get("run_id") == run_id for entry in settings.billing_entries):
        return False
    at = when or utcnow()
    entry = {
        "run_id": run_id,
        "cluster_id": cluster_id,
        "username": (username or "").strip(),
        "name": name,
        "project": project,
        "state": state,
        "cost": round(float(estimate.cost), 2),
        "seconds": int(estimate.seconds),
        "billing_cores": int(estimate.billing_cores),
        "partition": estimate.partition,
        "qos": estimate.qos,
        "node_type": estimate.node_type,
        "unit_price": estimate.unit_price,
        "note": estimate.note,
        "at": at,
    }
    settings.billing_entries.append(entry)
    # Keep the ledger bounded; the running total lives in the account.
    if len(settings.billing_entries) > 500:
        settings.billing_entries = settings.billing_entries[-500:]
    account = get_account(settings, cluster_id, username)
    if entry["cost"]:
        account["spent"] = round(float(account.get("spent", 0.0) or 0.0) + entry["cost"], 2)
        account["updated_at"] = at
        _persist(settings, account)
    else:
        settings.save()
    return True


def entries_for(
    settings: AppSettings,
    cluster_id: str,
    username: str = "",
    *,
    limit: int = 50,
) -> list[dict[str, Any]]:
    rows = [
        entry
        for entry in settings.billing_entries
        if entry.get("cluster_id") == cluster_id
        and (not username or (entry.get("username") or "") == username.strip())
    ]
    return rows[-limit:][::-1]


def account_report(settings: AppSettings, cluster_id: str, username: str = "") -> dict[str, Any]:
    account = get_account(settings, cluster_id, username)
    left = remaining(account)
    return {
        **account,
        "remaining": left,
        "has_limit": left is not None,
        "entries": entries_for(settings, cluster_id, username, limit=20),
    }


def low_balance_alerts(settings: AppSettings) -> list[dict[str, Any]]:
    """Accounts whose balance dropped below the user's threshold (for app start)."""
    alerts: list[dict[str, Any]] = []
    for raw in settings.billing_accounts.values():
        limit = float(raw.get("limit", 0.0) or 0.0)
        if limit <= 0:
            continue
        spent = float(raw.get("spent", 0.0) or 0.0)
        left = round(limit - spent, 2)
        threshold = float(raw.get("alert_below", 0.0) or 0.0)
        if threshold > 0 and left >= threshold:
            continue
        if threshold <= 0 and left > 0:
            continue
        alerts.append(
            {
                "cluster_id": str(raw.get("cluster_id", "")),
                "username": str(raw.get("username", "")),
                "limit": round(limit, 2),
                "spent": round(spent, 2),
                "remaining": left,
                "alert_below": round(threshold, 2),
            }
        )
    return sorted(alerts, key=lambda item: item["remaining"])


def preference_summary(settings: AppSettings) -> str:
    """One-line description of the current compute preference (for prompts/UI)."""
    preference = settings.compute_preference
    parts = []
    parts.append(f"单任务最多 {preference.max_nproc} 核" if preference.max_nproc else "核数不设上限")
    if preference.node_type in NODE_TYPE_LABELS:
        parts.append(NODE_TYPE_LABELS[preference.node_type])
    else:
        parts.append("节点类型不设偏好")
    parts.append(f"QOS {preference.qos}" if preference.qos else "QOS 不设偏好")
    return "；".join(parts)


def apply_preference(
    settings: AppSettings,
    cluster_id: str,
    *,
    nproc: int,
    partition: str = "",
    qos: str = "",
    respect: bool = True,
) -> dict[str, Any]:
    """Fold the device preference into an explicit resource request.

    Explicit arguments still win for the partition/QOS (the preference only fills
    an empty field) and for the core count when ``respect`` is False — that is the
    escape hatch for a user who explicitly asks for more cores than the preference.
    ``notes`` explains every adjustment so the agent can tell the user why a number
    changed.
    """
    preference = settings.compute_preference
    notes: list[str] = []
    result_nproc = int(nproc or 0)
    if respect and preference.max_nproc and result_nproc > preference.max_nproc:
        notes.append(f"按计算偏好把核数从 {result_nproc} 降到 {preference.max_nproc}")
        result_nproc = preference.max_nproc
    result_partition = (partition or "").strip()
    if not result_partition and preference.node_type:
        wanted = partition_for(cluster_id, preference.node_type)
        if wanted:
            result_partition = wanted
            notes.append(f"按计算偏好使用{NODE_TYPE_LABELS[preference.node_type]}（分区 {wanted}）")
        else:
            notes.append(f"{cluster_id} 没有{NODE_TYPE_LABELS[preference.node_type]}分区，沿用集群默认分区")
    result_qos = (qos or "").strip().lower()
    if not result_qos and preference.qos:
        result_qos = preference.qos
        notes.append(f"按计算偏好设置 QOS {preference.qos}")
    return {
        "nproc": max(1, result_nproc),
        "partition": result_partition,
        "qos": result_qos,
        "notes": notes,
        "changed": bool(notes),
    }

