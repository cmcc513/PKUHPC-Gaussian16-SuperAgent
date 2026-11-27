"""Slurm rendering, state mapping and job-name reconciliation formatting."""

from __future__ import annotations

import pytest

from pkuhpc_g16.clusters.slurm import (
    MemOptionDisabled,
    SubmissionUnverified,
    SlurmAdapter,
    normalise_state,
    parse_job_id,
    render_job_script,
    slurm_mem,
)
from pkuhpc_g16.domain.models import (
    ClusterConfig,
    ClusterNode,
    GaussianEnvironment,
    GaussianOptions,
    NodeRole,
    ResourceRequest,
    RunState,
)
from pkuhpc_g16.remote.transport import ExecResult
from pkuhpc_g16.settings import default_clusters


def test_state_normalisation():
    assert normalise_state("PENDING") is RunState.PENDING
    assert normalise_state("RUNNING") is RunState.RUNNING
    assert normalise_state("COMPLETED") is RunState.COMPLETED
    assert normalise_state("CANCELLED by 1234") is RunState.CANCELLED
    assert normalise_state("TIMEOUT") is RunState.TIMEOUT
    assert normalise_state("NODE_FAIL") is RunState.FAILED
    assert normalise_state("WEIRD") is RunState.UNKNOWN


def test_job_id_parsing():
    assert parse_job_id("Submitted batch job 12345\n") == "12345"
    assert parse_job_id("12345\n") == "12345"
    assert parse_job_id("sbatch: error: invalid partition") == ""


def test_memory_headroom():
    assert slurm_mem("16GB") == "20G"
    assert slurm_mem("2000MB") == "2500M"
    assert slurm_mem("8G") == "10G"


def test_job_script_sources_environment_and_propagates_exit():
    cluster = ClusterConfig(
        id="demo-mem", name="演示集群", login=ClusterNode(host="demo", role=NodeRole.LOGIN), supports_mem=True
    )
    environment = GaussianEnvironment(
        source="installed",
        version="16.C.01",
        root="/home/demo/g16/16.C.01",
        profile="/home/demo/g16/16.C.01/g16/bsd/g16.profile",
        g16="/home/demo/g16/16.C.01/g16/g16",
    )
    script = render_job_script(
        job_name="pkuhpc-test",
        cluster=cluster,
        resources=ResourceRequest(nproc=8, mem="20G", walltime="02:00:00", partition="cpu"),
        options=GaussianOptions(nproc=8, mem="16GB"),
        environment=environment,
        input_name="input.gjf",
        output_name="gaussian.log",
        scratch_dir="scratch",
    )
    assert "#SBATCH -J pkuhpc-test" in script
    assert "#SBATCH -n 8" in script
    assert "#SBATCH --mem=25G" in script
    assert 'source "/home/demo/g16/16.C.01/g16/bsd/g16.profile"' in script
    assert "g16 < input.gjf > gaussian.log" in script
    assert "exit $gaussian_exit" in script
    assert "set -o pipefail" in script
    assert "set -u" not in script
    assert "\r" not in script


def test_cluster_without_mem_directive_omits_mem():
    cluster = default_clusters()[0]
    assert cluster.id == "pku-wm1" and cluster.supports_mem is False
    script = render_job_script(
        job_name="no-mem",
        cluster=cluster,
        resources=ResourceRequest(nproc=4, mem="8G"),
        options=GaussianOptions(nproc=4, mem="8GB"),
        environment=None,
        input_name="input.gjf",
        output_name="gaussian.log",
    )
    assert "#SBATCH --mem" not in script
    assert "#SBATCH -n 4" in script


def test_module_activation_is_preferred():
    cluster = default_clusters()[1]
    environment = GaussianEnvironment(source="module", module="gaussian/16.C.01")
    script = render_job_script(
        job_name="job",
        cluster=cluster,
        resources=ResourceRequest(nproc=4, mem="8G"),
        options=GaussianOptions(),
        environment=environment,
        input_name="input.gjf",
        output_name="gaussian.log",
    )
    assert "module load gaussian/16.C.01" in script


class _StubTransport:
    """Minimal transport returning a canned ``sbatch`` result."""

    def __init__(self, stdout: str, stderr: str, code: int):
        self._result = ExecResult(command="sbatch", stdout=stdout, stderr=stderr, exit_status=code)

    async def run(self, command: str, timeout: float | None = None, login_shell: bool = True):
        return self._result


async def test_mem_disabled_submission_raises_actionable_error():
    cluster = ClusterConfig(
        id="pku-wm1",
        name="未名一号",
        login=ClusterNode(host="wm1-login.pku.edu.cn", role=NodeRole.LOGIN),
        supports_mem=True,
    )
    adapter = SlurmAdapter(cluster)
    transport = _StubTransport(
        "",
        "sbatch: error: --mem is disabled!\nsbatch: error: Batch job submission failed: Unspecified error\n",
        1,
    )
    with pytest.raises(MemOptionDisabled) as exc:
        await adapter.submit(transport, "/home/demo/run", "run.sbatch", "demo-job")
    assert exc.value.cluster_id == "pku-wm1"
    assert "--mem" in exc.value.user_text()


async def test_other_sbatch_failures_stay_unverified():
    cluster = ClusterConfig(id="demo", name="演示", login=ClusterNode(host="demo", role=NodeRole.LOGIN))
    adapter = SlurmAdapter(cluster)
    transport = _StubTransport("", "sbatch: error: invalid partition\n", 1)
    with pytest.raises(SubmissionUnverified):
        await adapter.submit(transport, "/home/demo/run", "run.sbatch", "demo-job")
