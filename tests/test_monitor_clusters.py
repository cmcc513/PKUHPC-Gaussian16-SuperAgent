"""任务监控：每个集群一张表，切换集群切表，未登录时为空。"""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, RunRecord, RunState, TaskKind, new_id
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.monitor_tab import MonitorTab


def _add_run(hpc, plan, cluster_id: str, name: str) -> RunRecord:
    task = hpc.service.store.add_task(plan.id, plan.name)
    run = RunRecord(
        id=new_id("run"),
        project_id=hpc.store.project.id,
        task_id=task.id,
        plan_id=plan.id,
        attempt=1,
        snapshot_hash="snapshot",
        cluster_id=cluster_id,
        username="demo",
        job_name=f"job-{name}",
        remote_dir=f"/home/demo/pkuhpc/{name}",
        local_dir=f"runs/{name}",
        state=RunState.COMPLETED,
        job_id="1001",
        name=name,
        task_type="单点",
        elapsed="00:10:00",
        nproc=4,
        mem="4G",
        partition="C064M0256G",
        qos="normal",
        cost=0.33,
    )
    return hpc.store.add_run(run)


async def test_monitor_shows_one_table_per_cluster(hpc, water_xyz):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    from pkuhpc_g16.gaussian.gjf import parse_structure

    parsed = parse_structure(water_xyz, "water")
    structure = hpc.service.add_structure(
        parsed.name,
        parsed.source_format,
        parsed.source_text,
        parsed.atoms,
        parsed.charge,
        parsed.multiplicity,
    )
    plan = hpc.service.create_plan(
        name="monitor plan",
        structure_id=structure.id,
        options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=4, mem="4GB"),
        resources=ResourceRequest(nproc=4, mem="4G", walltime="00:30:00", partition="C064M0256G"),
        cluster_id="pku-wm2",
        username="demo",
    )
    _add_run(hpc, plan, "pku-wm2", "wm2-run")
    _add_run(hpc, plan, "pku-wm1", "wm1-run")

    await hpc.manager.get_login("pku-wm2", "demo")
    await hpc.manager.get_login("pku-wm1", "demo")
    bridge = AsyncBridge()
    tab = MonitorTab(bridge, hpc.settings, hpc.service, hpc.manager)
    try:
        tab.set_cluster("pku-wm2")
        assert tab.table.rowCount() == 1
        assert tab.table.item(0, 0).text() == "wm2-run"
        assert tab.table.item(0, 9).text() == "0.33"
        wm2_page = tab.table

        tab.set_cluster("pku-wm1")
        assert tab.table is not wm2_page
        assert tab.table.rowCount() == 1
        assert tab.table.item(0, 0).text() == "wm1-run"

        # Switching back keeps the other table intact.
        tab.set_cluster("pku-wm2")
        assert tab.table is wm2_page
        assert tab.table.rowCount() == 1
    finally:
        tab.shutdown()
        tab.deleteLater()
        bridge.stop()


async def test_monitor_is_empty_when_the_cluster_is_not_logged_in(hpc, water_xyz):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    bridge = AsyncBridge()
    tab = MonitorTab(bridge, hpc.settings, hpc.service, hpc.manager)
    try:
        tab.set_cluster("pku-wmsk1")  # never logged in
        assert tab.table.rowCount() == 0
        assert "未登录" in tab.summary.text()
    finally:
        tab.shutdown()
        tab.deleteLater()
        bridge.stop()
