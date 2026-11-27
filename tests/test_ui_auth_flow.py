"""End-to-end M1 authentication through the Qt dialog and virtual cluster."""

from __future__ import annotations

import os
import time


os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pkuhpc_g16.remote.auth import AuthBroker
from pkuhpc_g16.remote.connections import ConnectionManager
from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.auth_dialog import AuthDialog, QtAuthHandler


def _wait(app, predicate, timeout=10.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return False


def test_password_then_otp_through_dialog(qt_app=None):
    app = QApplication.instance() or QApplication([])
    cluster = reset_virtual_cluster()
    cluster.users["demo"].otp = "012345"
    settings = AppSettings()
    settings.virtual_mode = True
    settings.save = lambda *a, **k: None
    bridge = AsyncBridge()
    handler = QtAuthHandler(bridge, bridge.loop)
    broker = AuthBroker(handler)
    broker.set_handler(handler)
    manager = ConnectionManager(settings, broker, virtual_factory=VirtualTransportFactory(cluster, broker))
    state = {"dialog": None, "transport": None, "error": None}

    def on_challenge(challenge):
        if state["dialog"] is None:
            state["dialog"] = AuthDialog(handler, challenge)
            state["dialog"].show()
        else:
            state["dialog"].update_challenge(challenge)

    handler.signals.challenge.connect(on_challenge)
    bridge.submit(
        manager.get_login("virtual", "demo"),
        on_done=lambda transport: state.__setitem__("transport", transport),
        on_error=lambda exc: state.__setitem__("error", exc),
    )

    def drive() -> bool:
        dialog = state["dialog"]
        if dialog is None:
            return False
        if dialog.challenge.kind == "password" and not dialog.field.text():
            dialog.field.setText("pku-demo")
            assert dialog.submit_button.isEnabled()
            dialog.submit_button.click()
        elif dialog.challenge.kind == "otp" and not dialog.field.text():
            dialog.field.setText("012345")
            assert dialog.submit_button.isEnabled()
            dialog.submit_button.click()
        return state["transport"] is not None or state["error"] is not None

    assert _wait(app, drive), "认证没有在超时内完成"
    assert state["error"] is None, state["error"]
    assert state["transport"] is not None
    assert state["transport"].username == "demo"
    if state["dialog"] is not None:
        state["dialog"].close()
    import asyncio

    asyncio.run_coroutine_threadsafe(manager.close_all(), bridge.loop).result(timeout=5)
    bridge.stop()
