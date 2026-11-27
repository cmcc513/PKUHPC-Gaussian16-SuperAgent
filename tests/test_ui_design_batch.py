"""Design tab: generate from the form, preflight, explicit batch add, submit."""

from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QMessageBox

from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind
from pkuhpc_g16.gaussian.gjf import parse_structure
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.design_tab import DesignTab

ROOT = Path(__file__).resolve().parents[1]


def _add_water(service):
    text = (ROOT / "examples" / "water.xyz").read_text(encoding="utf-8")
    structure = parse_structure(text, "water")
    return service.add_structure(
        structure.name,
        structure.source_format,
        structure.source_text,
        structure.atoms,
        structure.charge,
        structure.multiplicity,
    )


async def test_design_generate_preflight_add_and_remove(hpc, monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    added = _add_water(hpc.service)
    bridge = AsyncBridge()
    tab = DesignTab(bridge, hpc.settings, hpc.service)
    try:
        tab.structure_combo.setCurrentIndex(tab.structure_combo.findData(added.id))
        tab.plan_name.setText("ui batch")

        # 生成方案 only touches the form; the queue stays empty until asked.
        assert tab._generate()
        plan_id = tab.current_plan_id
        assert plan_id
        assert hpc.service.batch_plan_ids() == []
        assert tab.batch_list.count() == 0
        assert tab.input_preview.toPlainText()
        assert tab.add_batch_button.isEnabled()
        assert not tab.submit_batch_button.isEnabled()

        # 预检 re-checks the same revision instead of creating a new one.
        plans_before = len(hpc.service.store.list_plans())
        assert tab._preflight()
        assert len(hpc.service.store.list_plans()) == plans_before
        assert tab.current_plan_id == plan_id

        # 加入到批次 is explicit; 提交批次 lives in the left column.
        assert tab._add_current_to_batch()
        assert hpc.service.batch_plan_ids() == [plan_id]
        assert tab.batch_list.count() == 1
        assert tab.submit_batch_button.isEnabled()
        assert not tab.add_batch_button.isEnabled()

        tab.batch_list.setCurrentRow(0)
        tab._show_batch_plan(tab.batch_list.item(0))
        assert tab.current_plan_id == plan_id

        monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
        tab._remove_selected_batch()
        assert tab.batch_list.count() == 0
        assert hpc.service.batch_plan_ids() == []
        assert not tab.submit_batch_button.isEnabled()
    finally:
        tab.deleteLater()
        bridge.stop()


async def test_design_revision_replaces_batch_entry(hpc):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    added = _add_water(hpc.service)
    bridge = AsyncBridge()
    tab = DesignTab(bridge, hpc.settings, hpc.service)
    try:
        tab.structure_combo.setCurrentIndex(tab.structure_combo.findData(added.id))
        tab.plan_name.setText("revision")
        assert tab._generate()
        first = tab.current_plan_id
        assert tab._add_current_to_batch()
        assert hpc.service.batch_plan_ids() == [first]

        tab.method_input.setText("M06-2X")
        assert tab._generate()
        assert tab.current_plan_id != first
        assert hpc.service.batch_plan_ids() == [tab.current_plan_id]
        assert tab.batch_list.count() == 1
    finally:
        tab.deleteLater()
        bridge.stop()


async def test_batch_changes_emit_service_event(hpc):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    added = _add_water(hpc.service)
    bridge = AsyncBridge()
    tab = DesignTab(bridge, hpc.settings, hpc.service)
    events = []
    hpc.service.subscribe(lambda event, payload: events.append(event))
    try:
        plan = hpc.service.create_plan(
            name="agent added",
            structure_id=added.id,
            options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
            resources=ResourceRequest(nproc=2, mem="4G", walltime="00:30:00", partition="cpu"),
            cluster_id="pku-wm1",
            username="demo",
        )
        hpc.service.add_to_batch(plan.id)
        assert "batch.changed" in events
        tab.refresh_batch()
        assert tab.batch_list.count() == 1
        assert tab.submit_batch_button.isEnabled()
        assert not tab.add_batch_button.isEnabled() or tab.current_plan_id != plan.id

        hpc.service.remove_from_batch(plan.id)
        tab.refresh_batch()
        assert tab.batch_list.count() == 0
    finally:
        tab.deleteLater()
        bridge.stop()
