"""Closing a project must not let stale callbacks crash or spam the console.

Regression for ``sqlite3.ProgrammingError: Cannot operate on a closed database``:
the monitor tab's 15 s timer and queued refresh callbacks used to touch the old
store after a project switch.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.domain.errors import StoreClosedError
from pkuhpc_g16.remote.auth import AuthBroker
from pkuhpc_g16.remote.connections import ConnectionManager
from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster
from pkuhpc_g16.sample import build_sample_project
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.storage.project_store import ProjectStore
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.auth_dialog import QtAuthHandler
from pkuhpc_g16.ui.main_window import MainWindow
from pkuhpc_g16.ui.monitor_tab import MonitorTab
from pkuhpc_g16.workflows.service import WorkflowService


def test_closed_store_raises_store_closed_error(tmp_path):
    store = ProjectStore.create(tmp_path / "closed", "closed")
    store.list_runs()
    store.close()
    assert store.closed
    with pytest.raises(StoreClosedError):
        store.list_runs()
    # Closing twice stays a no-op instead of raising sqlite3 errors.
    store.close()


def test_monitor_tab_ignores_closed_store(tmp_path):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    store = ProjectStore.create(tmp_path / "monitor", "monitor")
    settings = AppSettings()
    settings.save = lambda *a, **k: None  # type: ignore[assignment]
    service = WorkflowService(store, settings, None)
    bridge = AsyncBridge()
    tab = MonitorTab(bridge, settings, service)
    try:
        assert tab.timer.isActive()
        tab.shutdown()
        assert not tab.timer.isActive()
        store.close()

        # The exact call chain from the traceback must become a silent no-op.
        tab.refresh_table()
        tab._refreshed([])
        assert tab.summary.text() == "共 0 个任务"
    finally:
        tab.deleteLater()
        bridge.stop()
        store.close()


def test_bridge_swallows_store_closed_error():
    app = QApplication.instance() or QApplication([])
    assert app is not None
    bridge = AsyncBridge()

    def stale_callback(_result):
        raise StoreClosedError("gone")

    bridge._callbacks["call_x"] = (stale_callback, None)
    try:
        bridge._dispatch("call_x", None, None)  # must not raise or print a traceback
    finally:
        bridge.stop()


def test_chat_turn_is_cancelled_on_shutdown(hpc):
    from pkuhpc_g16.agent.engine import AgentEngine
    from pkuhpc_g16.ui.chat_tab import ChatTab

    app = QApplication.instance() or QApplication([])
    assert app is not None
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    tab = ChatTab(bridge, hpc.settings, hpc.service, engine)
    queued = []
    try:
        tab.bridge.submit = lambda coro, on_done=None, on_error=None: (
            queued.append(coro),
            "call_live",
        )[1]
        tab.select_conversation(hpc.store.create_conversation("进行中").id)
        tab.input.setPlainText("开始一个会很长的回复")
        tab._send()
        assert tab._send_call_id == "call_live"
        assert not tab._shut

        tab.shutdown()
        assert tab._shut
        assert tab._send_call_id == ""
        assert not tab._draft_timer.isActive()

        # Late callbacks from the cancelled turn must not touch the closing project.
        hpc.store.close()
        tab._on_reply(object())
        tab._on_engine_event("assistant", {"message": None})
        tab._on_error(RuntimeError("late"))
    finally:
        for coro in queued:
            coro.close()
        tab.deleteLater()
        bridge.stop()


def test_failed_project_open_keeps_current_project(monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    with tempfile.TemporaryDirectory(prefix="pkuhpc-badopen-") as tmp:
        first = build_sample_project(Path(tmp) / "first")
        first.close()
        settings = AppSettings()
        settings.last_project = str(Path(tmp) / "first")
        settings.save = lambda *a, **k: None  # type: ignore[assignment]
        bridge = AsyncBridge()
        broker = AuthBroker()
        handler = QtAuthHandler(bridge, bridge.loop)
        broker.set_handler(handler)
        manager = ConnectionManager(
            settings,
            broker,
            virtual_factory=VirtualTransportFactory(reset_virtual_cluster(), broker),
        )
        window = MainWindow(settings, MemoryCredentialStore(), bridge, handler, manager)
        try:
            store = window.store
            monitor = window.monitor_tab
            empty = Path(tmp) / "not-a-project"
            empty.mkdir()
            with pytest.raises(FileNotFoundError):
                window._load_project(empty)
            # The current project must survive a failed open.
            assert window.store is store
            assert not store.closed
            assert window.monitor_tab is monitor
            assert monitor.timer.isActive()
            assert window.service.store.list_runs()  # the sample project keeps its runs
        finally:
            window.close()
            bridge.stop()


def test_switching_project_stops_old_tabs(monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    with tempfile.TemporaryDirectory(prefix="pkuhpc-switch-") as tmp:
        first = build_sample_project(Path(tmp) / "first")
        first.close()
        second = build_sample_project(Path(tmp) / "second")
        second.close()
        settings = AppSettings()
        settings.last_project = str(Path(tmp) / "first")
        settings.save = lambda *a, **k: None  # type: ignore[assignment]
        bridge = AsyncBridge()
        broker = AuthBroker()
        handler = QtAuthHandler(bridge, bridge.loop)
        broker.set_handler(handler)
        manager = ConnectionManager(
            settings,
            broker,
            virtual_factory=VirtualTransportFactory(reset_virtual_cluster(), broker),
        )
        window = MainWindow(
            settings, MemoryCredentialStore(), bridge, handler, manager
        )
        try:
            old_monitor = window.monitor_tab
            old_store = window.store
            old_service = window.service
            assert old_monitor.timer.isActive()

            window._load_project(Path(tmp) / "second")

            assert not old_monitor.timer.isActive()
            assert old_store.closed
            assert window.store is not old_store
            assert window.monitor_tab is not old_monitor

            # A refresh that was in flight when the project closed must not raise.
            old_monitor._refreshed([])
            old_monitor.refresh_table()

            # And the stale service really is closed, which is what used to explode.
            with pytest.raises(StoreClosedError):
                old_service.store.list_runs()
        finally:
            window.close()
            bridge.stop()
