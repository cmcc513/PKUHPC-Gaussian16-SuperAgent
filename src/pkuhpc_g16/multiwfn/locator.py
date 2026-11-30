"""Locate and probe a local Multiwfn installation.

Multiwfn is a third-party binary that the user installs themselves, so the only
thing this module can rely on is the documented contract:

* the executable is ``Multiwfn.exe`` and needs ``libiomp5md.dll`` next to it;
* it prints a banner containing ``Version YYYY.MM.DD`` before touching any file;
* its exit code is *not* trustworthy (errors often return 0), therefore the
  probe judges success by the banner, not by the return code.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..domain.errors import AppError
from ..settings import MultiwfnConfig

UNAVAILABLE_TEXT = "未找到 Multiwfn，请从官网下载并设置路径"
SETUP_HINT = (
    "打开 连接与设置 → 外部程序，填入 Multiwfn.exe 的完整路径并勾选“启用 Multiwfn”；"
    "官网 http://sobereva.com/multiwfn"
)
OFFICIAL_SITE = "http://sobereva.com/multiwfn"
CITATION_TEXT = (
    "使用 Multiwfn 得到的结果在发表时必须于正文引用：\n"
    "1) Tian Lu, Feiwu Chen, J. Comput. Chem. 33, 580 (2012) DOI: 10.1002/jcc.22885\n"
    "2) Tian Lu, J. Chem. Phys. 161, 082503 (2024) DOI: 10.1063/5.0216272"
)
DLL_NAME = "libiomp5md.dll"
PROBE_TIMEOUT_S = 10.0

_VERSION_RE = re.compile(r"Version\s+(\d{4}\.\d{2}\.\d{2})")
_PROBE_XYZ = """3
probe
O 0.000000 0.000000 0.000000
H 0.757000 0.586000 0.000000
H -0.757000 0.586000 0.000000
"""


class MultiwfnUnavailable(AppError):
    """Raised whenever an entry point needs Multiwfn but cannot use it."""

    def __init__(self, info: "MultiwfnInfo | None" = None, detail: str = ""):
        reason = detail or (info.error if info is not None else "")
        super().__init__(
            category="multiwfn_unavailable",
            message=UNAVAILABLE_TEXT,
            object=(info.exe_path if info is not None else ""),
            next_step=SETUP_HINT,
            detail=reason,
        )
        self.info = info

    def user_text(self) -> str:
        # Deliberately identical for the monitor button, results sub-page and agent tools.
        return f"{UNAVAILABLE_TEXT}\n下一步：{SETUP_HINT}"


@dataclass
class MultiwfnInfo:
    enabled: bool = False
    exe_path: str = ""
    version: str = ""
    dll_ok: bool = False
    error: str = ""
    detail: str = ""
    nthreads: int = 4
    probe_seconds: float = 0.0

    @property
    def usable(self) -> bool:
        return self.error == "ok"

    @property
    def user_text(self) -> str:
        if self.usable:
            return f"Multiwfn {self.version} 可用（{self.exe_path}）"
        return UNAVAILABLE_TEXT

    def to_dict(self) -> dict:
        return {
            "enabled": self.enabled,
            "exe_path": self.exe_path,
            "version": self.version,
            "dll_ok": self.dll_ok,
            "error": self.error,
            "detail": self.detail,
            "nthreads": self.nthreads,
        }


@dataclass
class ProbeCache:
    """Cache entry persisted in ``MultiwfnConfig.probe_cache``."""

    key: str = ""
    version: str = ""
    detail: str = ""
    error: str = "ok"
    checked_at: str = field(default="")


def settings_ini_text(config: MultiwfnConfig, *, template: str = "") -> str:
    """Copy the template and force the keys batch mode depends on.

    ``gaupath``/``formchkpath``/``cubegenpath`` are cleared so Multiwfn never
    invokes a locally installed Gaussian behind our back.
    """
    forced = {
        "isilent": "1",
        "nthreads": str(max(1, int(config.nthreads))),
        "iaddprefix": "0",
        "iwfntmptype": "2",
        "gaupath": "none",
        "formchkpath": "none",
        "cubegenpath": "none",
    }
    lines: list[str] = []
    seen: set[str] = set()
    for raw in (template or "").splitlines():
        stripped = raw.strip()
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*=(.*)$", stripped)
        if not match:
            lines.append(raw)
            continue
        key = match.group(1).lower()
        if key in forced:
            lines.append(f"{key}= {forced[key]}")
            seen.add(key)
        else:
            lines.append(raw)
    for key, value in forced.items():
        if key not in seen:
            lines.append(f"{key}= {value}")
    return "\n".join(lines) + "\n"


def template_settings_text(exe_path: str) -> str:
    """Read the installation's own ``settings.ini`` (read-only template)."""
    if not exe_path:
        return ""
    candidate = Path(exe_path).parent / "settings.ini"
    try:
        return candidate.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _dll_present(folder: Path) -> bool:
    try:
        for entry in folder.iterdir():
            if entry.name.lower() == DLL_NAME:
                return True
    except OSError:
        return False
    return False


def _parse_version(text: str) -> str:
    match = _VERSION_RE.search(text or "")
    return match.group(1) if match else ""


def _run_probe(exe: Path, config: MultiwfnConfig, timeout: float) -> tuple[str, str]:
    """Return ``(version, combined_output)`` from a banner-only run."""
    workdir = Path(tempfile.mkdtemp(prefix="mwfn-probe-"))
    (workdir / "settings.ini").write_text(
        settings_ini_text(config, template=template_settings_text(str(exe))), encoding="utf-8"
    )
    (workdir / "probe.xyz").write_text(_PROBE_XYZ, encoding="utf-8")
    log = workdir / "probe.log"
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        with log.open("wb") as handle:
            process = subprocess.Popen(
                [str(exe), "probe.xyz", "-set", "settings.ini", "-silent"],
                cwd=str(workdir),
                stdin=subprocess.PIPE,
                stdout=handle,
                stderr=subprocess.STDOUT,
                creationflags=creationflags,
            )
            try:
                process.communicate(b"q\nq\nq\n", timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                try:
                    process.communicate(timeout=5)
                except Exception:  # noqa: BLE001 - best effort
                    pass
        text = log.read_bytes().decode("utf-8", errors="replace") if log.exists() else ""
    except OSError as exc:
        return "", f"无法启动 Multiwfn：{exc}"
    finally:
        if not config.keep_workdir:
            for child in sorted(workdir.rglob("*"), reverse=True):
                try:
                    child.unlink() if child.is_file() else child.rmdir()
                except OSError:
                    pass
            try:
                workdir.rmdir()
            except OSError:
                pass
    return _parse_version(text), text


def probe(
    config: MultiwfnConfig,
    *,
    timeout: float = PROBE_TIMEOUT_S,
    use_cache: bool = True,
) -> MultiwfnInfo:
    """Decide whether ``config`` points at a usable Multiwfn build."""
    info = MultiwfnInfo(enabled=config.enabled, exe_path=config.exe_path, nthreads=config.nthreads)
    if not config.enabled:
        info.error = "not_enabled"
        info.detail = "未启用 Multiwfn"
        return info
    if not str(config.exe_path).strip():
        info.error = "empty_path"
        info.detail = "尚未设置 Multiwfn.exe 路径"
        return info
    exe = Path(config.exe_path)
    if not exe.is_file():
        info.error = "exe_missing"
        info.detail = f"找不到 {exe}"
        return info
    info.dll_ok = _dll_present(exe.parent)
    if not info.dll_ok:
        info.error = "dll_missing"
        info.detail = f"{exe.parent} 下缺少 {DLL_NAME}（Multiwfn 发行包自带，请完整解压）"
        return info
    try:
        stat = exe.stat()
        key = f"{exe}|{stat.st_mtime_ns}|{stat.st_size}"
    except OSError:
        key = str(exe)
    cached = config.probe_cache if isinstance(config.probe_cache, dict) else {}
    if use_cache and cached.get("key") == key and cached.get("error") == "ok":
        info.version = str(cached.get("version") or "")
        if info.version:
            info.error = "ok"
            return info
    started = time.monotonic()
    version, text = _run_probe(exe, config, timeout)
    info.probe_seconds = time.monotonic() - started
    if version:
        info.error = "ok"
        info.version = version
        config.probe_cache = {"key": key, "version": version, "error": "ok", "detail": ""}
        return info
    tail = "\n".join(text.strip().splitlines()[-8:])
    info.error = "probe_failed"
    info.detail = tail or f"{exe.name} 没有输出版本横幅（可能不是 Multiwfn）"
    config.probe_cache = {"key": key, "version": "", "error": "probe_failed", "detail": info.detail}
    return info


def require(config: MultiwfnConfig) -> MultiwfnInfo:
    """Return info or raise the shared :class:`MultiwfnUnavailable` error."""
    info = probe(config)
    if not info.usable:
        raise MultiwfnUnavailable(info)
    return info
