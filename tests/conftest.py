"""Shared fixtures: a virtual cluster, a project store and a workflow service."""

from __future__ import annotations

import io
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pkuhpc_g16.remote.auth import AuthBroker, ScriptedAuthHandler
from pkuhpc_g16.remote.connections import ConnectionManager
from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.storage.project_store import ProjectStore
from pkuhpc_g16.workflows.service import WorkflowService


def read_fixture(name: str) -> str:
    return (ROOT / "tests" / "fixtures" / name).read_text(encoding="utf-8")


def make_virtual_g16_tarball(path: Path, version: str = "C.01") -> Path:
    """A g16.tbz-shaped archive used to exercise the installer offline."""
    with tarfile.open(path, "w:bz2") as tar:

        def add(name: str, data: bytes, mode: int = 0o755) -> None:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = mode
            tar.addfile(info, io.BytesIO(data))

        add("g16/g16", f"#!/bin/bash\n# Gaussian 16, Revision {version}\nexit 0\n".encode())
        add(
            "g16/bsd/g16.profile",
            b"GAUSS_EXEDIR=$g16root/g16\n"
            b"export GAUSS_EXEDIR\n"
            b"PATH=$GAUSS_EXEDIR:$PATH\n"
            b"export PATH\n",
        )
        add("g16/bsd/install", b"#!/bin/bash\necho \"Gaussian 16 installed: $1\"\n")
        add("g16/bsd/g16.login", b"")
    return path


def butane_xyz(name: str = "anti") -> str:
    return (ROOT / "examples" / f"butane-{name}.xyz").read_text(encoding="utf-8")


@pytest.fixture
def water_xyz() -> str:
    return (ROOT / "examples" / "water.xyz").read_text(encoding="utf-8")


@pytest.fixture
async def hpc(tmp_path: Path, monkeypatch):
    cluster = reset_virtual_cluster()
    cluster.pending_ticks = 1
    cluster.running_ticks = 1
    settings = AppSettings()
    settings.virtual_mode = True
    settings.last_cluster_id = "pku-wm1"
    settings.remembered_username = "demo"
    settings.save = lambda *args, **kwargs: None  # type: ignore[assignment]
    store = ProjectStore.create(tmp_path / "project", "丁烷构象比较")
    handler = ScriptedAuthHandler(["pku-demo", "123456"] * 20)
    broker = AuthBroker(handler)
    manager = ConnectionManager(
        settings,
        broker,
        virtual_factory=VirtualTransportFactory(cluster, broker),
    )
    service = WorkflowService(store, settings, manager)
    yield SimpleNamespace(
        cluster=cluster,
        settings=settings,
        store=store,
        broker=broker,
        handler=handler,
        manager=manager,
        service=service,
        tmp_path=tmp_path,
    )
    await manager.close_all()
    store.close()


async def complete_run(service: WorkflowService, run, attempts: int = 8):
    for _ in range(attempts):
        run = await service.refresh(run)
        if run.state.terminal:
            return run
    raise AssertionError(f"作业没有在 {attempts} 次刷新内结束：{run.state} {run.last_error}")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: slower end-to-end checks")
