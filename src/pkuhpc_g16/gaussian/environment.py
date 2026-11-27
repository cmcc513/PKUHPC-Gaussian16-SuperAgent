"""Gaussian environment discovery, one-click installation and verification.

The installation follows the standard Linux layout described in
"Gaussian 的安装方法及运行时的相关问题" (sobereva.com/439): unpack the archive,
run the BSD install script for the chosen root, then load ``g16.profile`` so
that ``g16`` and ``formchk`` are on PATH.  A per-user environment file is
written instead of modifying ``~/.bashrc``; job scripts source it explicitly.
"""

from __future__ import annotations

import asyncio
import hashlib
import posixpath
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..clusters.slurm import MemOptionDisabled, SlurmAdapter, render_job_script
from ..domain.errors import AppError
from ..domain.models import (
    ClusterConfig,
    GaussianEnvironment,
    GaussianOptions,
    ResourceRequest,
    RunState,
    TaskKind,
)
from ..remote import files
from ..remote.transport import Transport, quote
from ..gaussian.gjf import parse_gjf
from ..gaussian.input_builder import build_input
from ..gaussian.parser import parse_gaussian_log

WATER_GJF = """%nprocshared=2
%mem=2GB
%chk=water-verify.chk

#p b3lyp/6-31g(d) sp

water single point verification

0 1
O        0.000000       0.000000       0.117300
H        0.000000       0.757200      -0.469200
H        0.000000      -0.757200      -0.469200
"""

_VERSION_RE = re.compile(r"Gaussian (16|09), Revision\s+([A-Za-z][A-Za-z0-9.]*)")
_MODULE_RE = re.compile(r"^(gaussian(?:/[\w.\-]+)?)", re.IGNORECASE)
_USER_CANDIDATES = (
    "~/g16",
    "~/soft/g16",
    "~/software/g16",
    "~/apps/g16",
    "~/gaussian/g16",
    "~/pkuhpc/g16",
    "~/opt/g16",
    "~/g16/16.C.01",
    "~/soft/gaussian/g16",
    "~/software/gaussian/g16",
)
_SYSTEM_CANDIDATES = (
    "/opt/gaussian/g16",
    "/opt/g16/g16",
    "/usr/local/gaussian/g16",
    "/usr/local/g16/g16",
    "/share/apps/gaussian/g16",
    "/public/software/gaussian/g16",
)


class GaussianInstallError(AppError):
    def __init__(self, message: str, detail: str = "", next_step: str = ""):
        super().__init__(
            category="gaussian_install",
            message=message,
            object="Gaussian 16",
            next_step=next_step or "确认安装介质完整、目标目录可写，然后重试。",
            detail=detail,
        )


@dataclass
class ProbeResult:
    candidates: list[GaussianEnvironment] = field(default_factory=list)
    chosen: GaussianEnvironment | None = None
    modules: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.chosen is not None and self.chosen.available


@dataclass
class VerificationResult:
    ok: bool
    job_id: str = ""
    version: str = ""
    energy_hartree: float | None = None
    log_text: str = ""
    message: str = ""
    scheduler_state: RunState = RunState.UNKNOWN
    normal_termination: bool = False


def _root_from_g16_path(g16_path: str) -> str:
    # $g16root/g16/g16 -> $g16root
    return posixpath.dirname(posixpath.dirname(g16_path))


async def _read_version(transport: Transport, g16_path: str) -> str:
    try:
        sftp = await transport.sftp()
        data = await sftp.read_bytes(g16_path, 0, 4 * 1024 * 1024)
        match = _VERSION_RE.search(data.decode("latin-1", errors="ignore"))
        if match:
            return f"{match.group(1)}.{match.group(2)}"
    except Exception:  # noqa: BLE001 - a stripped binary may not expose the string
        pass
    version_file = posixpath.join(posixpath.dirname(g16_path), "bsd", "g16.version")
    try:
        sftp = await transport.sftp()
        text = (await sftp.read_bytes(version_file)).decode("utf-8", errors="replace")
        match = re.search(r"([A-Z]\.\d+)", text)
        if match:
            return f"16.{match.group(1)}"
    except Exception:  # noqa: BLE001
        pass
    return ""


async def _module_candidates(transport: Transport) -> tuple[list[str], list[str]]:
    modules: list[str] = []
    notes: list[str] = []
    result = await transport.run("bash -lc 'module avail 2>&1 || true'", timeout=60)
    for line in result.combined.split("\n"):
        for token in re.split(r"[\s()]+", line):
            if "gaussian" in token.lower() and "/" in token:
                cleaned = token.strip().rstrip(")")
                match = _MODULE_RE.match(cleaned)
                if match and match.group(1) not in modules:
                    modules.append(match.group(1))
    if not modules:
        notes.append("module avail 中没有发现 gaussian 模块")
    return modules, notes


async def _probe_module(transport: Transport, cluster: ClusterConfig, module: str) -> GaussianEnvironment:
    script = (
        f"module load {module} 2>/dev/null; "
        "echo PKU_G16ROOT=$g16root; "
        "echo PKU_EXE=$GAUSS_EXEDIR; "
        "command -v g16 || true"
    )
    result = await transport.run(f"bash -lc {quote(script)}", timeout=90)
    root = _field(result.stdout, "PKU_G16ROOT=")
    exe = _field(result.stdout, "PKU_EXE=")
    g16 = _command_path(result.stdout, "g16")
    version = await _read_version(transport, g16) if g16 else ""
    version = version or module.split("/", 1)[1]
    return GaussianEnvironment(
        source="module",
        version=version,
        root=root or exe,
        g16=g16 or (posixpath.join(exe, "g16") if exe else ""),
        module=module,
        profile=posixpath.join(root, "g16", "bsd", "g16.profile") if root else "",
        scratch="$HOME/pkuhpc/scratch",
        notes="通过 module 加载",
    )


def _field(text: str, prefix: str) -> str:
    for line in text.split("\n"):
        line = line.strip()
        if line.startswith(prefix):
            return line[len(prefix) :].strip()
    return ""


def _command_path(text: str, name: str) -> str:
    for line in text.split("\n"):
        candidate = line.strip()
        if candidate.startswith("/") and candidate.rstrip("/").endswith("/" + name):
            return candidate
    return ""


async def _probe_login_shell(transport: Transport) -> GaussianEnvironment | None:
    result = await transport.run(
        "bash -lc 'echo PKU_G16ROOT=$g16root; echo PKU_EXE=$GAUSS_EXEDIR; command -v g16 || true'",
        timeout=60,
    )
    root = _field(result.stdout, "PKU_G16ROOT=")
    g16 = _command_path(result.stdout, "g16")
    if not g16 and not root:
        return None
    version = await _read_version(transport, g16) if g16 else ""
    return GaussianEnvironment(
        source="group",
        version=version,
        root=root or (_root_from_g16_path(g16) if g16 else ""),
        g16=g16,
        profile=posixpath.join(root, "g16", "bsd", "g16.profile") if root else "",
        scratch="$HOME/pkuhpc/scratch",
        notes="登录 shell 中已配置 g16（可能来自课题组 .bashrc 或系统配置）",
    )


async def _probe_directory(transport: Transport, candidate: str, home: str) -> GaussianEnvironment | None:
    sftp = await transport.sftp()
    for offset, sub in (("", "bsd/g16.profile"), ("g16", "bsd/g16.profile")):
        base = posixpath.join(candidate, offset) if offset else candidate
        profile = posixpath.join(base, sub)
        if await sftp.exists(profile):
            g16 = posixpath.join(base, "g16")
            version = await _read_version(transport, g16)
            root = posixpath.dirname(base)
            return GaussianEnvironment(
                source="user" if candidate.startswith(home) else "group",
                version=version,
                root=root,
                g16=g16,
                profile=profile,
                scratch="$HOME/pkuhpc/scratch",
                notes=f"在 {base} 发现 Gaussian 目录",
            )
    return None


def _dedupe(candidates: list[GaussianEnvironment]) -> list[GaussianEnvironment]:
    seen: set[str] = set()
    result = []
    for env in candidates:
        key = env.g16 or (env.module + env.root)
        if key in seen:
            continue
        seen.add(key)
        result.append(env)
    return result


async def probe(
    transport: Transport,
    cluster: ClusterConfig,
    *,
    extra_candidates: list[str] | None = None,
    prefer_module: bool | None = None,
) -> ProbeResult:
    """Report available modules, group installs and user installs."""
    result = ProbeResult()
    modules, notes = await _module_candidates(transport)
    if cluster.gaussian_module and cluster.gaussian_module not in modules:
        modules.append(cluster.gaussian_module)
    result.modules = modules
    result.notes.extend(notes)
    for module in modules:
        try:
            result.candidates.append(await _probe_module(transport, cluster, module))
        except Exception as exc:  # noqa: BLE001
            result.notes.append(f"模块 {module} 探测失败：{exc}")

    shell_env = await _probe_login_shell(transport)
    if shell_env:
        result.candidates.append(shell_env)

    candidates = list(extra_candidates or [])
    if cluster.gaussian_module and cluster.gaussian_module not in modules:
        candidates.append(cluster.gaussian_module)
    directories = list(_USER_CANDIDATES) + list(_SYSTEM_CANDIDATES)
    home = (await transport.run("echo $HOME")).stdout.strip() or f"/home/{transport.username}"
    for pattern in candidates + directories:
        if pattern.startswith("gaussian/") or "/" not in pattern and not pattern.startswith("~"):
            continue
        expanded = pattern
        if expanded.startswith("~"):
            expanded = home + expanded[1:]
        try:
            env = await _probe_directory(transport, expanded, home)
        except Exception:  # noqa: BLE001
            env = None
        if env:
            result.candidates.append(env)

    result.candidates = _dedupe(result.candidates)
    if prefer_module is None:
        chosen = next((c for c in result.candidates if c.source == "module" and c.version.startswith("16")), None)
    else:
        chosen = next((c for c in result.candidates if (c.source == "module") == prefer_module), None)
    if chosen is None:
        chosen = next((c for c in result.candidates if c.version.startswith("16")), None)
    if chosen is None and result.candidates:
        chosen = result.candidates[0]
    result.chosen = chosen
    if chosen is None:
        result.notes.append("未发现可用的 Gaussian 16 安装")
    return result


def _env_file_path(version: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "-", version or "16.C.01")
    return f"~/pkuhpc/g16-{safe}.env"


def render_env_file(root: str, profile: str, version: str, scratch: str = "$HOME/pkuhpc/scratch") -> str:
    return (
        f"# Gaussian {version} environment (generated by PKUHPC-Gaussian16-SuperAgent)\n"
        f"export g16root={root}\n"
        f'. "{profile}"\n'
        f'export GAUSS_SCRDIR="{scratch}"\n'
        f'mkdir -p "$GAUSS_SCRDIR"\n'
    )


async def install(
    transport: Transport,
    *,
    archive: Path | None = None,
    remote_archive: str | None = None,
    install_root: str = "~/g16/16.C.01",
    version: str = "16.C.01",
    expected_sha256: str = "",
    progress=None,
    run_bsd_install: bool = True,
) -> tuple[GaussianEnvironment, str]:
    """Unpack a g16.tbz (already local or on the cluster) and write its env file."""
    sftp = await transport.sftp()
    root = install_root
    if root.startswith("~/"):
        home = (await transport.run("echo $HOME")).stdout.strip() or f"/home/{transport.username}"
        root = home + root[1:]
    root = root.rstrip("/")

    if archive is not None:
        if not archive.exists():
            raise GaussianInstallError("找不到安装介质", str(archive))
        local_sha = files.sha256_file(archive)
        if expected_sha256 and expected_sha256.lower() != local_sha:
            raise GaussianInstallError(
                "安装介质的 SHA256 与配置不一致",
                f"期望 {expected_sha256}，实际 {local_sha}",
                "请重新获取安装包，不要继续安装。",
            )
        remote_target = remote_archive or f"{root}/g16.tbz"
        await files.ensure_dir(sftp, posixpath.dirname(remote_target))
        await files.upload_file(transport, archive, remote_target, progress=progress)
        remote_sha = await files.remote_sha256(transport, remote_target)
        if remote_sha.lower() != local_sha.lower():
            raise GaussianInstallError("上传后安装包校验失败", f"{remote_sha} != {local_sha}")
    elif remote_archive:
        remote_target = await files.expand_remote_home(transport, remote_archive)
        info = await sftp.stat(remote_target)
        if info is None:
            raise GaussianInstallError("集群上找不到安装包", remote_archive)
        if expected_sha256:
            remote_sha = await files.remote_sha256(transport, remote_target)
            if remote_sha.lower() != expected_sha256.lower():
                raise GaussianInstallError("集群上安装包的 SHA256 与配置不一致", remote_sha)
    else:
        raise GaussianInstallError("没有提供安装介质", "请选择本机 g16.tbz 或集群上已有的路径")

    await sftp.mkdir(root, exist_ok=True)
    await files.ensure_dir(sftp, posixpath.join(root, "g16"))
    extract = await transport.run(
        f"tar -xf {quote(remote_target)} -C {quote(root)}", timeout=1800
    )
    if not extract.ok:
        raise GaussianInstallError("解压安装包失败", extract.combined[:800])

    g16_dir = posixpath.join(root, "g16")
    profile = posixpath.join(g16_dir, "bsd", "g16.profile")
    if not await sftp.exists(profile):
        # some archives already contain the g16 directory at the top level
        for candidate in (root, posixpath.join(root, "g16", "g16")):
            if await sftp.exists(posixpath.join(candidate, "bsd", "g16.profile")):
                g16_dir = candidate
                profile = posixpath.join(candidate, "bsd", "g16.profile")
                break
    if not await sftp.exists(profile):
        raise GaussianInstallError(
            "解压后找不到 g16/bsd/g16.profile",
            f"请确认压缩包是 Gaussian 16 的 tar.bz2 安装包，目录为 {root}",
        )

    if run_bsd_install and await sftp.exists(posixpath.join(g16_dir, "bsd", "install")):
        await transport.run(
            f"cd {quote(g16_dir)} && chmod +x bsd/install 2>/dev/null; "
            f"printf '%s\\n' {quote(root)} | ./bsd/install",
            timeout=600,
        )

    env_root = posixpath.dirname(g16_dir)
    env_text = render_env_file(env_root, profile, version)
    env_path = _env_file_path(version)
    await _write_home_file(transport, env_path, env_text)
    scratch = "$HOME/pkuhpc/scratch"

    environment = GaussianEnvironment(
        source="installed",
        version=version,
        root=env_root,
        profile=profile,
        g16=posixpath.join(g16_dir, "g16"),
        scratch=scratch,
        notes=f"用户目录安装：{root}",
    )
    return environment, env_path


async def _write_home_file(transport: Transport, home_relative: str, text: str) -> str:
    sftp = await transport.sftp()
    home = (await transport.run("echo $HOME")).stdout.strip()
    if not home:
        raise GaussianInstallError("无法确定远端 HOME 目录")
    path = home_relative.replace("~", home, 1)
    await files.ensure_dir(sftp, posixpath.dirname(path))
    await sftp.write_bytes(path, text.encode("utf-8"))
    return path


async def verify_installation(
    transport: Transport,
    cluster: ClusterConfig,
    environment: GaussianEnvironment,
    *,
    username: str,
    workdir: str = "~/pkuhpc/verify",
    use_scheduler: bool = True,
    timeout_s: float = 900.0,
    poll_interval: float = 5.0,
    progress=None,
) -> VerificationResult:
    """Submit a water single-point job and parse its energy."""
    sftp = await transport.sftp()
    home = (await transport.run("echo $HOME")).stdout.strip()
    workdir = workdir.replace("~", home, 1)
    stamp = time.strftime("%Y%m%d-%H%M%S") + "-" + hashlib.sha1(str(time.time_ns()).encode()).hexdigest()[:6]
    directory = posixpath.join(workdir, stamp)
    await files.ensure_dir(sftp, directory)

    options = GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB", write_chk=True)
    gjf = parse_gjf(WATER_GJF)
    _, input_text = build_input(options, gjf.atoms, chk_name="water-verify")
    await sftp.write_bytes(posixpath.join(directory, "water.gjf"), input_text.encode())

    if use_scheduler:
        resources = ResourceRequest(nproc=2, mem="3G", walltime="00:15:00", partition=cluster.default_partition)
        script = render_job_script(
            job_name="pkuhpc-verify",
            cluster=cluster,
            resources=resources,
            options=options,
            environment=environment,
            input_name="water.gjf",
            output_name="water.log",
            scratch_dir="scratch",
        )
        await sftp.write_bytes(posixpath.join(directory, "verify.sbatch"), script.encode())
        adapter = SlurmAdapter(cluster)
        try:
            job_id = await adapter.submit(transport, directory, "verify.sbatch", "pkuhpc-verify")
        except MemOptionDisabled:
            # 集群禁用 --mem（内存随核数分配）：去掉该行重写脚本再试一次。
            if not cluster.supports_mem:
                return VerificationResult(ok=False, message="调度器拒绝了作业脚本（--mem 申请被禁用）")
            cluster.supports_mem = False
            script = render_job_script(
                job_name="pkuhpc-verify",
                cluster=cluster,
                resources=resources,
                options=options,
                environment=environment,
                input_name="water.gjf",
                output_name="water.log",
                scratch_dir="scratch",
            )
            await sftp.write_bytes(posixpath.join(directory, "verify.sbatch"), script.encode())
            try:
                job_id = await adapter.submit(transport, directory, "verify.sbatch", "pkuhpc-verify")
            except AppError as exc:
                return VerificationResult(ok=False, message=exc.message + "：" + exc.detail)
        except AppError as exc:
            return VerificationResult(ok=False, message=exc.message + "：" + exc.detail)
        deadline = time.time() + timeout_s
        state = RunState.UNKNOWN
        while time.time() < deadline:
            status = await adapter.query(transport, job_id)
            state = status.state
            if progress:
                progress(status)
            if status.state.terminal:
                break
            await asyncio.sleep(0.01 if _fast(transport) else poll_interval)
        else:
            return VerificationResult(ok=False, job_id=job_id, message="验证作业超时", scheduler_state=state)
    else:
        activation = environment.activation_command()
        command = (
            f"cd {quote(directory)} && bash -lc {quote(activation + '; g16 < water.gjf > water.log')}"
        )
        result = await transport.run(command, timeout=3600)
        job_id = ""
        state = RunState.COMPLETED if result.ok else RunState.FAILED

    log_path = posixpath.join(directory, "water.log")
    try:
        log_text = (await sftp.read_bytes(log_path)).decode("utf-8", errors="replace")
    except FileNotFoundError:
        return VerificationResult(
            ok=False, job_id=job_id, message="验证作业没有产生 water.log", scheduler_state=state
        )
    try:
        report = parse_gaussian_log(log_text)
    except ValueError as exc:
        return VerificationResult(
            ok=False, job_id=job_id, log_text=log_text[-2000:], message=str(exc), scheduler_state=state
        )
    energy = report.job.energy_hartree if report.job else None
    normal = bool(report.job and report.job.normal_termination)
    ok = normal and energy is not None and state is not RunState.FAILED
    version_label = report.version or environment.version
    if report.program == "Gaussian 16" and version_label and not version_label.startswith("16"):
        version_label = "16." + version_label
    message = (
        f"Gaussian {version_label} 验证通过，SCF 能量 {energy:.8f} Eh"
        if ok
        else "验证未通过：请检查 Gaussian 环境、许可和作业脚本"
    )
    return VerificationResult(
        ok=ok,
        job_id=job_id,
        version=version_label,
        energy_hartree=energy,
        log_text=log_text,
        message=message,
        scheduler_state=state,
        normal_termination=normal,
    )


def _fast(transport: Transport) -> bool:
    return getattr(transport, "cluster_id", "") == "virtual"
