"""顶栏集群切换、计算偏好双端同步与机时费页面。"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from pkuhpc_g16 import billing
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.remote.auth import AuthBroker, ScriptedAuthHandler
from pkuhpc_g16.remote.connections import ConnectionManager
from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster
from pkuhpc_g16.sample import build_sample_project
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.auth_dialog import QtAuthHandler
from pkuhpc_g16.ui.main_window import MainWindow


@pytest.fixture
def window(monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.Ok)
    with tempfile.TemporaryDirectory(prefix="pkuhpc-cluster-") as tmp:
        store = build_sample_project(Path(tmp) / "sample")
        store.close()
        settings = AppSettings()
        settings.virtual_mode = True
        settings.last_cluster_id = "pku-wm2"
        settings.remembered_username = "demo"
        settings.last_project = str(Path(tmp) / "sample")
        settings.save = lambda *a, **k: None  # type: ignore[assignment]
        bridge = AsyncBridge()
        broker = AuthBroker(ScriptedAuthHandler(["pku-demo", "123456"] * 20))
        handler = QtAuthHandler(bridge, bridge.loop)
        broker.set_handler(handler)
        manager = ConnectionManager(
            settings,
            broker,
            virtual_factory=VirtualTransportFactory(reset_virtual_cluster(), broker),
        )
        win = MainWindow(settings, MemoryCredentialStore(), bridge, handler, manager)
        try:
            yield win
        finally:
            win.close()
            bridge.stop()


def test_topbar_shows_and_switches_the_active_cluster(window):
    win = window
    assert win.cluster_combo.currentData() == "pku-wm2"
    assert "未名二号" in win.cluster_combo.currentText()
    assert win.monitor_tab.cluster_id == "pku-wm2"

    # Switching disconnects and then re-logs in; stub the login so the test stays offline.
    relogins: list[str] = []
    win._login_current = lambda: relogins.append(win.settings.last_cluster_id)
    index = win.cluster_combo.findData("pku-wm1")
    win.cluster_combo.setCurrentIndex(index)

    assert win.settings.last_cluster_id == "pku-wm1"
    assert win.monitor_tab.cluster_id == "pku-wm1"
    assert win.settings_tab.cluster_combo.currentData() == "pku-wm1"
    assert relogins == ["pku-wm1"]


def test_preference_is_shared_between_agent_panel_and_settings(window):
    win = window
    editor = win.settings_tab.preference_widget
    editor.max_nproc_spin.setValue(12)
    editor.node_combo.setCurrentIndex(editor.node_combo.findData("fat"))
    editor.qos_combo.setCurrentIndex(editor.qos_combo.findData("high"))

    preference = win.settings.compute_preference
    assert (preference.max_nproc, preference.node_type, preference.qos) == (12, "fat", "high")
    # The Agent panel picked the same values up through the shared AppSettings.
    assert "12" in win.chat_tab.preference_button.toolTip()
    assert win.settings_tab.preference_widget.node_combo.currentData() == "fat"
    # The design form now defaults to the fat-node partition of the active cluster.
    if not win.design_tab.current_plan_id:
        assert win.design_tab.partition_input.text() == billing.partition_for(
            win.settings.last_cluster_id, "fat"
        )


def test_billing_page_sets_and_clears_the_limit(window):
    win = window
    page = win.settings_tab
    page.billing_limit_spin.setValue(120.0)
    page.billing_alert_spin.setValue(20.0)
    page._save_billing_limit()
    account = billing.get_account(win.settings, win.settings.last_cluster_id, "demo")
    assert account["limit"] == 120.0 and account["alert_below"] == 20.0
    assert "120.00" in page.billing_summary.text()

    page._cancel_billing_limit()
    assert billing.get_account(win.settings, win.settings.last_cluster_id, "demo")["limit"] == 0.0
    assert "未设置限额" in page.billing_summary.text()


def test_low_balance_alert_on_startup(monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    shown: list[str] = []
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    monkeypatch.setattr(
        QMessageBox, "warning", lambda _parent, title, text, *a, **k: shown.append(title)
    )
    with tempfile.TemporaryDirectory(prefix="pkuhpc-balance-") as tmp:
        store = build_sample_project(Path(tmp) / "sample")
        store.close()
        settings = AppSettings()
        settings.virtual_mode = True
        settings.last_project = str(Path(tmp) / "sample")
        settings.save = lambda *a, **k: None  # type: ignore[assignment]
        billing.set_limit(settings, "pku-wm2", "demo", 10.0, alert_below=5.0)
        billing.record_run_cost(
            settings,
            run_id="run_low",
            cluster_id="pku-wm2",
            username="demo",
            name="expensive",
            project="sample",
            estimate=billing.estimate_cost(
                "pku-wm2", partition="C064M0256G", qos="normal", nproc=8, mem="16GB", seconds=72000
            ),
        )
        bridge = AsyncBridge()
        broker = AuthBroker(ScriptedAuthHandler(["pku-demo", "123456"] * 20))
        handler = QtAuthHandler(bridge, bridge.loop)
        broker.set_handler(handler)
        manager = ConnectionManager(
            settings,
            broker,
            virtual_factory=VirtualTransportFactory(reset_virtual_cluster(), broker),
        )
        win = MainWindow(settings, MemoryCredentialStore(), bridge, handler, manager)
        try:
            assert "机时费余额提醒" in shown
        finally:
            win.close()
            bridge.stop()
