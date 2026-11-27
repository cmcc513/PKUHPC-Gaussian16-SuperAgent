"""Slurm adapter: script rendering, submission, status and reconciliation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from ..domain.errors import AppError
from ..domain.models import (
    ClusterConfig,
    GaussianEnvironment,
    GaussianOptions,
    ResourceRequest,
    RunState,
)
from ..remote.transport import ExecResult, Transport, quote

_STATE_MAP = {
    "PENDING": RunState.PENDING,
    "CONFIGURING": RunState.PENDING,
    "REQUEUED": RunState.PENDING,
    "RESIZING": RunState.PENDING,
    "RUNNING": RunState.RUNNING,
    "COMPLETING": RunState.RUNNING,
    "STAGE_OUT": RunState.RUNNING,
    "SUSPENDED": RunState.RUNNING,
    "COMPLETED": RunState.COMPLETED,
    "FAILED": RunState.FAILED,
    "CANCELLED": RunState.CANCELLED,
    "TIMEOUT": RunState.TIMEOUT,
    "NODE_FAIL": RunState.FAILED,
    "OUT_OF_MEMORY": RunState.FAILED,
    "PREEMPTED": RunState.CANCELLED,
    "BOOT_FAIL": RunState.FAILED,
    "DEADLINE": RunState.TIMEOUT,
}


@dataclass
class JobStatus:
    state: RunState
    raw: str = ""
    reason: str = ""
    exit_code: str = ""
    elapsed: str = ""
    job_name: str = ""
    job_id: str = ""
    found: bool = False


@dataclass
class SchedulerJob:
    job_id: str
    state: RunState
    raw: str = ""
    job_name: str = ""
    reason: str = ""


class SubmissionUnverified(AppError):
    def __init__(self, job_name: str, detail: str):
        super().__init__(
            category="submission",
            message="提交结果待核实：没有从调度器取得明确的作业号",
            object=job_name,
            next_step="在任务监控中“核实提交”，或确认队列中没有该作业后再新建运行。",
            detail=detail,
        )


class MemOptionDisabled(AppError):
    """The cluster's ``sbatch`` refuses ``--mem`` (memory follows the core count).

    未名一号等集群报 ``sbatch: error: --mem is disabled!``；工作流会关掉该集群的
    ``supports_mem`` 并自动重试一次，所以这条错误只在重试仍失败时才到达用户。
    """

    def __init__(self, job_name: str, cluster: ClusterConfig, detail: str):
        super().__init__(
            category="submission",
            message=f"{cluster.name}（{cluster.id}）不接受 --mem：该集群的内存随申请核心数分配",
            object=job_name,
            next_step=(
                "已自动关闭该集群的“作业脚本申请 --mem”并重试；若仍失败，"
                "请在“连接与设置 → 超算连接”核对分区名与核数。"
            ),
            detail=detail,
        )
        self.cluster_id = cluster.id
        self.cluster_name = cluster.name


# ``sbatch: error: --mem is disabled!`` —— 平台封装层对 --mem 的硬拒绝。
_MEM_DISABLED_RE = re.compile(r"--mem(?:-per-cpu)?\s+is\s+disabled", re.IGNORECASE)


def normalise_state(raw: str) -> RunState:
    text = (raw or "").strip().upper().split(" ")[0]
    return _STATE_MAP.get(text, RunState.UNKNOWN)


def parse_job_id(stdout: str) -> str:
    match = re.search(r"(?:Submitted batch job\s+)?(\d+)", stdout)
    return match.group(1) if match else ""


def slurm_mem(value: str, *, headroom: float = 1.25) -> str:
    """Convert a resource request to Slurm's --mem syntax with headroom."""
    text = (value or "").strip().upper()
    match = re.match(r"^(\d+(?:\.\d+)?)(MB|GB|TB|MW|GW|G|M|T)$", text)
    if not match:
        return text or "4G"
    amount = float(match.group(1))
    unit = match.group(2)
    mb = amount * {
        "MB": 1,
        "GB": 1024,
        "TB": 1024 * 1024,
        "MW": 8,
        "GW": 8192,
        "G": 1024,
        "M": 1,
        "T": 1024 * 1024,
    }[unit]
    mb *= headroom
    if mb >= 1024 and abs(mb / 1024 - round(mb / 1024)) < 0.01:
        return f"{mb / 1024:.0f}G"
    return f"{mb:.0f}M"


def render_job_script(
    *,
    job_name: str,
    cluster: ClusterConfig,
    resources: ResourceRequest,
    options: GaussianOptions,
    environment: GaussianEnvironment | None,
    input_name: str,
    output_name: str,
    scratch_dir: str = "",
    extra_lines: list[str] | None = None,
) -> str:
    lines = [
        "#!/bin/bash",
        f"#SBATCH -J {job_name}",
        f"#SBATCH -p {resources.partition or cluster.default_partition}",
        "#SBATCH -N 1",
        f"#SBATCH {cluster.ntasks_flag} {resources.nproc}",
    ]
    if cluster.supports_mem:
        lines.append(f"#SBATCH --mem={slurm_mem(resources.mem)}")
    lines.extend(
        [
            f"#SBATCH --time={resources.walltime or cluster.default_walltime}",
            "#SBATCH -o slurm-%j.out",
            "#SBATCH -e slurm-%j.err",
        ]
    )
    if resources.qos:
        lines.append(f"#SBATCH --qos={resources.qos}")
    if resources.account:
        lines.append(f"#SBATCH -A {resources.account}")
    lines.extend(f"#SBATCH {extra}" for extra in cluster.extra_sbatch)
    lines.extend(
        [
            "",
            "set -o pipefail",
        ]
    )
    activation = environment.activation_command() if environment else ""
    if activation:
        lines.append(activation)
    lines.extend(
        [
            'cd "$SLURM_SUBMIT_DIR"',
            f'export GAUSS_SCRDIR="$PWD/{scratch_dir or "scratch"}"',
            'mkdir -p "$GAUSS_SCRDIR"',
            'rm -f "$GAUSS_SCRDIR"/* 2>/dev/null || true',
            f"g16 < {input_name} > {output_name}",
            "gaussian_exit=$?",
            'rm -f "$GAUSS_SCRDIR"/* 2>/dev/null || true',
            "exit $gaussian_exit",
        ]
    )
    if extra_lines:
        lines.extend(extra_lines)
    return "\n".join(lines) + "\n"


class SlurmAdapter:
    def __init__(self, cluster: ClusterConfig):
        self.cluster = cluster

    # -- submission -------------------------------------------------------
    async def submit(self, transport: Transport, remote_dir: str, script_name: str, job_name: str) -> str:
        command = f"cd {quote(remote_dir)} && sbatch --parsable {quote(script_name)}"
        result = await transport.run(command, timeout=120)
        job_id = parse_job_id(result.stdout)
        if result.ok and job_id:
            return job_id
        if "unrecognized" in result.combined.lower() or "invalid option" in result.combined.lower():
            result = await transport.run(f"cd {quote(remote_dir)} && sbatch {quote(script_name)}", timeout=120)
            job_id = parse_job_id(result.stdout)
            if result.ok and job_id:
                return job_id
        if _MEM_DISABLED_RE.search(result.combined):
            raise MemOptionDisabled(job_name, self.cluster, result.combined[:500])
        raise SubmissionUnverified(job_name, result.combined[:500])

    async def query(self, transport: Transport, job_id: str) -> JobStatus:
        squeue = await transport.run(f"squeue -j {quote(job_id)} -h -o '%T|%r|%j|%M'", timeout=60)
        if squeue.ok and squeue.stdout.strip():
            line = squeue.stdout.strip().split("\n")[0]
            parts = line.split("|")
            raw = parts[0]
            return JobStatus(
                state=normalise_state(raw),
                raw=raw,
                reason=parts[1] if len(parts) > 1 else "",
                job_name=parts[2] if len(parts) > 2 else "",
                elapsed=parts[3] if len(parts) > 3 else "",
                job_id=job_id,
                found=True,
            )
        sacct = await transport.run(
            f"sacct -j {quote(job_id)} -n -P --format=JobID,State,ExitCode,Elapsed,JobName",
            timeout=90,
        )
        if sacct.ok and sacct.stdout.strip():
            for line in sacct.stdout.strip().split("\n"):
                fields = line.split("|")
                if len(fields) < 2:
                    continue
                if fields[0].strip() != job_id:
                    continue
                raw = fields[1].strip()
                return JobStatus(
                    state=normalise_state(raw),
                    raw=raw,
                    exit_code=fields[2] if len(fields) > 2 else "",
                    elapsed=fields[3] if len(fields) > 3 else "",
                    job_name=fields[4] if len(fields) > 4 else "",
                    job_id=job_id,
                    found=True,
                )
        scontrol = await transport.run(f"scontrol show job {quote(job_id)}", timeout=60)
        if scontrol.ok and "JobId=" in scontrol.stdout:
            match = re.search(r"JobState=(\S+)", scontrol.stdout)
            reason = re.search(r"Reason=([^ ]*)", scontrol.stdout)
            if match:
                return JobStatus(
                    state=normalise_state(match.group(1)),
                    raw=match.group(1),
                    reason=reason.group(1) if reason else "",
                    job_id=job_id,
                    found=True,
                )
        return JobStatus(state=RunState.UNKNOWN, raw="", job_id=job_id, found=False)

    async def cancel(self, transport: Transport, job_id: str) -> ExecResult:
        return await transport.run(f"scancel {quote(job_id)}", timeout=60)

    # -- reconciliation ---------------------------------------------------
    async def find_jobs_by_name(self, transport: Transport, job_name: str, username: str) -> list[SchedulerJob]:
        jobs: list[SchedulerJob] = []
        squeue = await transport.run(f"squeue -u {quote(username)} -h -o '%i|%T|%j|%r'", timeout=60)
        if squeue.ok:
            for line in squeue.stdout.strip().split("\n"):
                parts = line.split("|")
                if len(parts) >= 3 and parts[2].strip() == job_name:
                    jobs.append(
                        SchedulerJob(
                            job_id=parts[0].strip(),
                            state=normalise_state(parts[1]),
                            raw=parts[1].strip(),
                            job_name=parts[2].strip(),
                            reason=parts[3] if len(parts) > 3 else "",
                        )
                    )
        if jobs:
            return jobs
        sacct = await transport.run(
            f"sacct -u {quote(username)} -n -P --format=JobID,State,JobName,ExitCode,Elapsed",
            timeout=120,
        )
        if sacct.ok:
            for line in sacct.stdout.strip().split("\n"):
                parts = line.split("|")
                if (
                    len(parts) >= 3
                    and parts[2].strip() == job_name
                    and not parts[0].endswith((".batch", ".extern"))
                ):
                    jobs.append(
                        SchedulerJob(
                            job_id=parts[0].strip(),
                            state=normalise_state(parts[1]),
                            raw=parts[1].strip(),
                            job_name=parts[2].strip(),
                        )
                    )
        return jobs

    async def partitions(self, transport: Transport) -> list[dict[str, str]]:
        result = await transport.run("sinfo -h -o '%P|%a|%l|%D'", timeout=60)
        partitions: list[dict[str, str]] = []
        if not result.ok:
            return partitions
        for line in result.stdout.strip().split("\n"):
            parts = [p.strip() for p in line.split("|")]
            if len(parts) >= 2:
                partitions.append(
                    {
                        "partition": parts[0].rstrip("*"),
                        "available": parts[1],
                        "timelimit": parts[2] if len(parts) > 2 else "",
                        "nodes": parts[3] if len(parts) > 3 else "",
                    }
                )
        return partitions
