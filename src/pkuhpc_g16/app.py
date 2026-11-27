"""Application bootstrap."""

from __future__ import annotations

import asyncio
import sys

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFont, QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME_ZH
from .credentials import create_credential_store
from .paths import app_data_dir, icon_file
from .remote.auth import AuthBroker
from .remote.connections import ConnectionManager
from .remote.virtual import VirtualTransportFactory, virtual_cluster
from .settings import AppSettings
from .ui.async_bridge import AsyncBridge
from .ui.auth_dialog import QtAuthHandler
from .ui.main_window import MainWindow


class HostKeyPrompt(QObject):
    request = Signal(str, str)

    def __init__(self, bridge, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self._future: asyncio.Future | None = None

    async def __call__(self, host: str, fingerprint: str) -> bool:
        self._future = self.bridge.loop.create_future()
        self.request.emit(host, fingerprint)
        return await self._future

    def resolve(self, accepted: bool) -> None:
        if self._future and not self._future.done():
            self.bridge.loop.call_soon_threadsafe(self._future.set_result, accepted)


def _claim_taskbar_identity() -> None:
    """Windows groups taskbar buttons by AppUserModelID; without this the frozen EXE
    shows the generic Python icon once a window is pinned."""
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "PKUHPC.Gaussian16.SuperAgent"
        )
    except Exception:  # noqa: BLE001 - cosmetic only
        pass


def main() -> int:
    _claim_taskbar_identity()
    app = QApplication(sys.argv)
    app.setApplicationName("PKUHPC-Gaussian16-SuperAgent")
    app.setApplicationDisplayName(APP_NAME_ZH)
    icon = icon_file()
    if icon is not None:
        app.setWindowIcon(QIcon(str(icon)))
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyle("Fusion")

    settings = AppSettings.load()
    credentials = create_credential_store(app_data_dir())
    bridge = AsyncBridge()
    broker = AuthBroker()
    auth_handler = QtAuthHandler(bridge, bridge.loop)
    broker.set_handler(auth_handler)
    cluster = virtual_cluster("virtual")
    virtual_factory = VirtualTransportFactory(cluster, broker)
    host_key_prompt = HostKeyPrompt(bridge)
    manager = ConnectionManager(
        settings,
        broker,
        host_key_prompt=host_key_prompt,
        virtual_factory=virtual_factory,
    )

    window = MainWindow(settings, credentials, bridge, auth_handler, manager)

    def show_host_key(host: str, fingerprint: str) -> None:
        answer = QMessageBox.question(
            window,
            "核对主机指纹",
            f"首次连接 {host}。\n\n服务器指纹：\n{fingerprint}\n\n"
            "请与超算中心公布的值核对。只有确认一致才应信任该主机。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.No,
        )
        host_key_prompt.resolve(answer == QMessageBox.Yes)

    host_key_prompt.request.connect(show_host_key)
    window.show()
    code = app.exec()
    bridge.stop()
    return code


if __name__ == "__main__":
    raise SystemExit(main())
