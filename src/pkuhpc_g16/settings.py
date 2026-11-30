"""Global application settings (device-level, not project-level)."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .domain.models import (
    ClusterConfig,
    ClusterNode,
    ModelConfig,
    NodeRole,
    SearchConfig,
)
from .paths import settings_file


def default_clusters() -> list[ClusterConfig]:
    """Initial, editable platform entries.  Host keys must be verified locally."""
    specs = [
        ("pku-wm1", "未名一号", "wm1-login.pku.edu.cn", "wm1-data.pku.edu.cn",
         "科研 Slurm 集群，建议作为第一套联调目标。", "cpu"),
        ("pku-wmsk1", "未名生科一号", "wmsk1-login.pku.edu.cn", "wmsk1-data.pku.edu.cn",
         "复用适配器，需独立验证分区、计费资源和工作目录。", "cpu"),
        ("pku-wm2", "未名二号", "wm2-login.pku.edu.cn", "wm2-data.pku.edu.cn",
         "单节点多核使用 --ntasks 资源映射；默认分区为 64 核 256 GB。", "C064M0256G"),
        ("pku-wmjx2", "未名教学二号", "wmjx2-login.pku.edu.cn", None,
         "调度系统为自研，需按真实样例验证后启用。", "cpu"),
        ("virtual", "本地虚拟集群（离线演示）", "127.0.0.1", None,
         "无需网络；用于离线演示、验收和自动化测试。", "cpu"),
    ]
    clusters: list[ClusterConfig] = []
    for cid, name, login, data, notes, partition in specs:
        clusters.append(
            ClusterConfig(
                id=cid,
                name=name,
                login=ClusterNode(host=login, role=NodeRole.LOGIN),
                data=ClusterNode(host=data, role=NodeRole.DATA) if data else None,
                notes=notes,
                default_partition=partition,
                default_walltime="04:00:00",
                # 未名一号实测报 “sbatch: error: --mem is disabled!”，内存随申请核心数分配；
                # 其余 PKU 集群沿用同一调度策略，若某个集群允许 --mem 可在设置里勾选打开。
                supports_mem=cid not in ("pku-wm1", "pku-wm2"),
            )
        )
    return clusters


@dataclass
class MultiwfnConfig:
    """Local Multiwfn installation the workbench may call.

    Multiwfn is not redistributed: the user downloads it, points this config at
    ``Multiwfn.exe`` and everything else follows from the probe result.
    """

    enabled: bool = False
    exe_path: str = ""
    nthreads: int = 4
    quality: str = "medium"
    timeout_s: int = 900
    keep_workdir: bool = False
    probe_cache: dict[str, Any] = field(default_factory=dict)

    QUALITIES = ("low", "medium", "high")

    def to_dict(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled,
            "exe_path": self.exe_path,
            "nthreads": self.nthreads,
            "quality": self.quality,
            "timeout_s": self.timeout_s,
            "keep_workdir": self.keep_workdir,
            "probe_cache": self.probe_cache,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "MultiwfnConfig":
        data = data or {}
        try:
            nthreads = int(data.get("nthreads", 4) or 4)
        except (TypeError, ValueError):
            nthreads = 4
        try:
            timeout_s = int(data.get("timeout_s", 900) or 900)
        except (TypeError, ValueError):
            timeout_s = 900
        quality = str(data.get("quality") or "medium").strip().lower()
        if quality not in cls.QUALITIES:
            quality = "medium"
        cache = data.get("probe_cache")
        return cls(
            enabled=bool(data.get("enabled", False)),
            exe_path=str(data.get("exe_path") or ""),
            nthreads=min(128, max(1, nthreads)),
            quality=quality,
            timeout_s=min(7200, max(30, timeout_s)),
            keep_workdir=bool(data.get("keep_workdir", False)),
            probe_cache=dict(cache) if isinstance(cache, dict) else {},
        )


@dataclass
class ComputePreference:
    """Device-level compute preference the agent and the design form both honour.

    ``max_nproc=0`` / ``node_type=''`` / ``qos=''`` mean "not set", so behaviour stays
    exactly as before until the user chooses a preference.
    """

    max_nproc: int = 0
    node_type: str = ""
    qos: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"max_nproc": self.max_nproc, "node_type": self.node_type, "qos": self.qos}

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "ComputePreference":
        data = data or {}
        try:
            max_nproc = max(0, int(data.get("max_nproc") or 0))
        except (TypeError, ValueError):
            max_nproc = 0
        node_type = str(data.get("node_type") or "").strip().lower()
        if node_type not in ("", "standard", "fat"):
            node_type = ""
        qos = str(data.get("qos") or "").strip().lower()
        if qos not in ("", "low", "normal", "high"):
            qos = ""
        return cls(max_nproc=max_nproc, node_type=node_type, qos=qos)


@dataclass
class AppSettings:
    clusters: list[ClusterConfig] = field(default_factory=default_clusters)
    model_configs: list[ModelConfig] = field(default_factory=list)
    search_configs: list[SearchConfig] = field(default_factory=list)
    default_model_config_id: str = ""
    default_search_config_id: str = ""
    recent_projects: list[str] = field(default_factory=list)
    last_project: str = ""
    virtual_mode: bool = False
    trusted_fingerprints: dict[str, str] = field(default_factory=dict)
    remembered_username: str = ""
    last_cluster_id: str = "pku-wm2"
    default_remote_base: str = "~/pkuhpc"
    gaussian_env_cache: dict[str, dict[str, Any]] = field(default_factory=dict)
    approved_hosts: list[str] = field(default_factory=list)
    last_tab: int = 0
    telemetry: bool = False
    agent_max_tool_rounds: int = 100
    auto_compact_ratio: float = 0.5
    allow_agent_python: bool = True
    compute_preference: ComputePreference = field(default_factory=ComputePreference)
    multiwfn: MultiwfnConfig = field(default_factory=MultiwfnConfig)
    billing_accounts: dict[str, dict[str, Any]] = field(default_factory=dict)
    billing_entries: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        if not self.model_configs:
            self.model_configs = default_model_configs()
        if not self.search_configs:
            self.search_configs = default_search_configs()
        if not self.default_model_config_id and self.model_configs:
            self.default_model_config_id = self.model_configs[0].id
        if not self.default_search_config_id and self.search_configs:
            self.default_search_config_id = self.search_configs[0].id

    # -- persistence ------------------------------------------------------
    @classmethod
    def load(cls, path: Path | None = None) -> "AppSettings":
        target = path or settings_file()
        if not target.exists():
            return cls()
        try:
            data = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return cls()
        return cls.from_dict(data)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppSettings":
        settings = cls()
        clusters = data.get("clusters")
        if clusters:
            settings.clusters = []
            for item in clusters:
                try:
                    settings.clusters.append(ClusterConfig.from_dict(item))
                except (KeyError, ValueError):
                    continue
        settings.model_configs = [ModelConfig(**c) for c in data.get("model_configs", []) if isinstance(c, dict)]
        settings.search_configs = [SearchConfig(**c) for c in data.get("search_configs", []) if isinstance(c, dict)]
        if not settings.model_configs:
            settings.model_configs = default_model_configs()
        if not settings.search_configs:
            settings.search_configs = default_search_configs()
        if not any(config.provider == "deepseek" for config in settings.search_configs):
            settings.search_configs.append(
                SearchConfig(
                    id="search-deepseek",
                    name="DeepSeek 官方搜索",
                    provider="deepseek",
                    max_results=5,
                )
            )
        for name in (
            "default_model_config_id",
            "default_search_config_id",
            "last_project",
            "remembered_username",
            "last_cluster_id",
            "default_remote_base",
        ):
            if name in data:
                setattr(settings, name, data[name])
        settings.recent_projects = [p for p in data.get("recent_projects", []) if isinstance(p, str)]
        settings.virtual_mode = bool(data.get("virtual_mode", False))
        settings.trusted_fingerprints = dict(data.get("trusted_fingerprints", {}))
        settings.gaussian_env_cache = dict(data.get("gaussian_env_cache", {}))
        settings.approved_hosts = list(data.get("approved_hosts", []))
        settings.last_tab = int(data.get("last_tab", 0))
        settings.telemetry = bool(data.get("telemetry", False))
        settings.agent_max_tool_rounds = max(1, int(data.get("agent_max_tool_rounds", 100)))
        try:
            ratio = float(data.get("auto_compact_ratio", 0.5))
        except (TypeError, ValueError):
            ratio = 0.5
        settings.auto_compact_ratio = min(0.95, max(0.2, ratio))
        settings.allow_agent_python = bool(data.get("allow_agent_python", True))
        settings.compute_preference = ComputePreference.from_dict(data.get("compute_preference"))
        settings.multiwfn = MultiwfnConfig.from_dict(data.get("multiwfn"))
        settings.billing_accounts = {
            str(key): dict(value)
            for key, value in (data.get("billing_accounts") or {}).items()
            if isinstance(value, dict)
        }
        settings.billing_entries = [
            dict(entry) for entry in (data.get("billing_entries") or []) if isinstance(entry, dict)
        ]
        if not settings.default_model_config_id and settings.model_configs:
            settings.default_model_config_id = settings.model_configs[0].id
        if not settings.default_search_config_id and settings.search_configs:
            settings.default_search_config_id = settings.search_configs[0].id
        return settings

    def to_dict(self) -> dict[str, Any]:
        return {
            "clusters": [c.to_dict() for c in self.clusters],
            "model_configs": [c.__dict__ for c in self.model_configs],
            "search_configs": [c.__dict__ for c in self.search_configs],
            "default_model_config_id": self.default_model_config_id,
            "default_search_config_id": self.default_search_config_id,
            "recent_projects": self.recent_projects[-12:],
            "last_project": self.last_project,
            "virtual_mode": self.virtual_mode,
            "trusted_fingerprints": self.trusted_fingerprints,
            "remembered_username": self.remembered_username,
            "last_cluster_id": self.last_cluster_id,
            "default_remote_base": self.default_remote_base,
            "gaussian_env_cache": self.gaussian_env_cache,
            "approved_hosts": self.approved_hosts,
            "last_tab": self.last_tab,
            "telemetry": self.telemetry,
            "agent_max_tool_rounds": self.agent_max_tool_rounds,
            "auto_compact_ratio": self.auto_compact_ratio,
            "allow_agent_python": self.allow_agent_python,
            "compute_preference": self.compute_preference.to_dict(),
            "multiwfn": self.multiwfn.to_dict(),
            "billing_accounts": self.billing_accounts,
            "billing_entries": self.billing_entries,
        }

    def save(self, path: Path | None = None) -> None:
        target = path or settings_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, target)

    # -- lookups ----------------------------------------------------------
    def cluster(self, cluster_id: str) -> ClusterConfig:
        for cluster in self.clusters:
            if cluster.id == cluster_id:
                return cluster
        if cluster_id == "virtual":
            fallback = default_clusters()[-1]
            self.clusters.append(fallback)
            return fallback
        raise KeyError(f"未知集群：{cluster_id}")

    def cluster_by_host(self, host: str) -> ClusterConfig | None:
        for cluster in self.clusters:
            if cluster.login.host == host:
                return cluster
            if cluster.data and cluster.data.host == host:
                return cluster
        return None

    def model_config(self, config_id: str = "") -> ModelConfig | None:
        target = config_id or self.default_model_config_id
        for config in self.model_configs:
            if config.id == target and config.enabled:
                return config
        return None

    def search_config(self, config_id: str = "") -> SearchConfig | None:
        target = config_id or self.default_search_config_id
        for config in self.search_configs:
            if config.id == target and config.enabled:
                return config
        return None

    def remember_project(self, root: str) -> None:
        root = str(Path(root))
        self.recent_projects = [p for p in self.recent_projects if p != root]
        self.recent_projects.append(root)
        self.recent_projects = self.recent_projects[-12:]
        self.last_project = root

    def touch(self) -> None:
        self.save()


def default_model_configs() -> list[ModelConfig]:
    """Preset provider rows.  Keys are never stored here."""
    return [
        ModelConfig(id="model-openai", name="OpenAI", provider="openai", model="gpt-4o"),
        ModelConfig(id="model-anthropic", name="Anthropic", provider="anthropic", model="claude-sonnet-4-20250514"),
        ModelConfig(id="model-gemini", name="Google", provider="gemini", model="gemini-2.0-flash"),
        ModelConfig(
            id="model-deepseek",
            name="DeepSeek",
            provider="deepseek",
            model="deepseek-flash",
            context_window=1_000_000,
            supports_thinking=True,
        ),
    ]


def default_search_configs() -> list[SearchConfig]:
    return [
        SearchConfig(id="search-deepseek", name="DeepSeek 官方搜索", provider="deepseek", max_results=5),
        SearchConfig(id="search-tavily", name="Tavily", provider="tavily", max_results=5),
        SearchConfig(id="search-brave", name="Brave", provider="brave", max_results=5),
    ]
