"""UI wiring for wavefunction analysis: settings page, sub-page, monitor button."""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from PySide6.QtWidgets import QApplication, QMessageBox

from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.multiwfn import locator
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.monitor_tab import MonitorTab
from pkuhpc_g16.ui.results_tab import ResultsTab
from pkuhpc_g16.ui.settings_tab import SettingsTab


@pytest.fixture
def app():
    instance = QApplication.instance() or QApplication([])
    assert instance is not None
    return instance


class StubManager:
    def endpoint_state(self, cluster_id, role):
        return "未连接"

    def close_all(self):
        return None


def build_settings_tab(app, hpc) -> SettingsTab:
    bridge = AsyncBridge()
    tab = SettingsTab(bridge, hpc.settings, MemoryCredentialStore(), hpc.manager, hpc.service)
    return tab


def test_external_programs_page_persists_the_switch(app, hpc):
    settings = hpc.settings
    saved: list[dict] = []
    original_save = settings.save
    settings.save = lambda *a, **k: saved.append(settings.to_dict())  # type: ignore[assignment]
    bridge = AsyncBridge()
    tab = SettingsTab(bridge, settings, MemoryCredentialStore(), hpc.manager, hpc.service)
    titles = [tab.tabs.tabText(index) for index in range(tab.tabs.count())]
    assert "外部程序" in titles
    tab.multiwfn_check.setChecked(True)
    assert settings.multiwfn.enabled is True
    assert saved
    assert settings.to_dict()["multiwfn"]["enabled"] is True
    settings.save = original_save  # type: ignore[assignment]
    settings.multiwfn.enabled = False


def test_external_programs_page_flags_invalid_path_in_red(app, hpc):
    settings = hpc.settings
    bridge = AsyncBridge()
    tab = SettingsTab(bridge, settings, MemoryCredentialStore(), hpc.manager, hpc.service)
    tab.multiwfn_check.setChecked(True)
    tab.multiwfn_path.setText(str(Path(tempfile.gettempdir()) / "definitely-missing.exe"))
    tab._save_multiwfn()
    assert locator.UNAVAILABLE_TEXT in tab.multiwfn_status.text()
    assert "f85149" in tab.multiwfn_status.styleSheet()
    settings.multiwfn.enabled = False


def test_results_tab_mounts_the_wavefunction_sub_page(app, hpc):
    bridge = AsyncBridge()
    tab = ResultsTab(bridge, hpc.settings, hpc.service)
    titles = [tab.tabs.tabText(index) for index in range(tab.tabs.count())]
    assert titles[-1] == "波函数分析"
    assert titles[:5] == ["概要", "振动", "热化学", "比较", "报告预览"]
    # Gate text is the shared constant, not a lookalike.
    assert locator.UNAVAILABLE_TEXT in tab.wavefunction.status.text()
    # The button stays clickable so the click can explain what to fix.
    assert tab.wavefunction.run_button.isEnabled() is True


def test_wavefunction_panel_picks_up_the_selected_run(app, hpc):
    bridge = AsyncBridge()
    tab = ResultsTab(bridge, hpc.settings, hpc.service)
    from types import SimpleNamespace

    run = SimpleNamespace(id="run-1", state=SimpleNamespace(terminal=True), display_name="water")
    tab.wavefunction.set_run(run)
    assert "未下载 fchk" in tab.wavefunction.fchk_label.text()


def test_monitor_download_button_follows_the_selection(app, hpc, monkeypatch):
    bridge = AsyncBridge()
    tab = MonitorTab(bridge, hpc.settings, hpc.service, hpc.manager)
    tab.set_cluster("pku-wm1")
    assert tab.fchk_button.isEnabled() is False
    from pkuhpc_g16.domain.models import RunRecord, RunState

    run = RunRecord(
        id="run-1",
        project_id="p1",
        name="water",
        job_name="water",
        plan_id="plan-1",
        task_id="task-1",
        attempt=1,
        snapshot_hash="abc",
        cluster_id="pku-wm1",
        username="demo",
        remote_dir="~/x",
        local_dir="runs/run-1",
        state=RunState.COMPLETED,
        job_id="1001",
    )
    tab._runs = [run]
    tab._refresh_fchk_button([run])
    assert tab.fchk_button.isEnabled() is True
    run.state = RunState.RUNNING
    tab._refresh_fchk_button([run])
    assert tab.fchk_button.isEnabled() is False


def test_wavefunction_panel_refuses_to_run_without_input(app, hpc, monkeypatch):
    bridge = AsyncBridge()
    tab = ResultsTab(bridge, hpc.settings, hpc.service)
    shown: list[str] = []
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text, *a, **k: shown.append(text)
    )
    tab.wavefunction._start()
    assert shown and locator.UNAVAILABLE_TEXT in shown[0]
