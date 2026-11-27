"""One-click Gaussian installation and availability verification."""

from __future__ import annotations

import hashlib

import pytest

from pkuhpc_g16.gaussian.environment import GaussianInstallError, probe
from pkuhpc_g16.settings import default_clusters

from conftest import make_virtual_g16_tarball


async def test_probe_reports_nothing_before_install(hpc):
    login = await hpc.manager.get_login("pku-wm1", "student")
    result = await probe(login, default_clusters()[0])
    assert not result.available
    assert result.candidates == []


async def test_install_from_upload_and_verify(hpc, tmp_path):
    archive = make_virtual_g16_tarball(tmp_path / "g16.tbz")
    environment, env_path = await hpc.service.install_gaussian(
        "pku-wm1",
        "student",
        archive=archive,
        install_root="~/g16/16.C.01",
    )
    assert environment.source == "installed"
    assert environment.profile.endswith("g16/bsd/g16.profile")
    login = await hpc.manager.get_login("pku-wm1", "student")
    sftp = await login.sftp()
    assert await sftp.exists(env_path.replace("~", "/home/student", 1))
    result = await probe(login, default_clusters()[0])
    assert result.available
    assert result.chosen.source == "user"

    verification = await hpc.service.verify_gaussian("pku-wm1", "student")
    assert verification.ok, verification.message
    assert verification.job_id
    assert verification.energy_hartree == pytest.approx(-76.0, abs=1e-6)
    assert verification.normal_termination


async def test_install_rejects_checksum_mismatch(hpc, tmp_path):
    archive = make_virtual_g16_tarball(tmp_path / "g16.tbz")
    with pytest.raises(GaussianInstallError):
        await hpc.service.install_gaussian(
            "pku-wm1",
            "student",
            archive=archive,
            expected_sha256="0" * 64,
        )


async def test_install_from_remote_archive_with_spaces(hpc, tmp_path):
    archive = make_virtual_g16_tarball(tmp_path / "g16.tbz")
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    login = await hpc.manager.get_login("pku-wm1", "student")
    sftp = await login.sftp()
    await sftp.mkdir("/home/student/uploads", exist_ok=True)
    await sftp.write_bytes("/home/student/uploads/g16.tbz", archive.read_bytes())
    environment, _ = await hpc.service.install_gaussian(
        "pku-wm1",
        "student",
        remote_archive="/home/student/uploads/g16.tbz",
        install_root="~/g16/my install",
        expected_sha256=digest,
    )
    assert environment.root.endswith("my install")
    verification = await hpc.service.verify_gaussian("pku-wm1", "student")
    assert verification.ok, verification.message


async def test_module_environment(hpc):
    hpc.cluster.enable_module("C.02")
    login = await hpc.manager.get_login("pku-wm1", "student")
    result = await probe(login, default_clusters()[0])
    assert result.available
    assert result.chosen.source == "module"
    assert result.chosen.module.startswith("gaussian/16")
    verification = await hpc.service.verify_gaussian("pku-wm1", "student", result.chosen)
    assert verification.ok, verification.message


async def test_verification_adapts_when_cluster_refuses_mem(hpc, tmp_path):
    archive = make_virtual_g16_tarball(tmp_path / "g16.tbz")
    await hpc.service.install_gaussian("pku-wmsk1", "demo", archive=archive, install_root="~/g16/16.C.01")
    assert hpc.settings.cluster("pku-wmsk1").supports_mem is True
    hpc.cluster.refuse_mem = True
    verification = await hpc.service.verify_gaussian("pku-wmsk1", "demo")
    assert verification.ok, verification.message
    assert verification.job_id
    assert hpc.settings.cluster("pku-wmsk1").supports_mem is False
