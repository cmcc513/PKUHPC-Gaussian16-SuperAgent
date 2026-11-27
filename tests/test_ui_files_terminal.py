"""Files pane navigation and terminal input regressions."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.files_tab import FilesTab


class FakePty:
    def __init__(self) -> None:
        self.written: list[str] = []

    async def write(self, data: str) -> None:
        self.written.append(data)


async def test_files_parent_controls_and_terminal_input(hpc):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    bridge = AsyncBridge()
    tab = FilesTab(bridge, hpc.settings, hpc.manager, hpc.service)
    try:
        assert tab.local_up_button.text() == "↑ 上一级"
        assert tab.remote_up_button.text() == "↑ 上一级"
        tab._remote_listed(("/home/demo/empty", []))
        assert tab.remote_list.count() == 1
        assert tab.remote_list.item(0).text() == ".."

        tab._append_terminal("virtual output")
        assert tab.terminal.toPlainText().endswith("virtual output")

        pty = FakePty()
        tab.pty = pty
        tab.term_input.setText("pwd")

        pending = []

        def submit(coro, on_done=None, on_error=None):
            pending.append(coro)
            return "test"

        bridge.submit = submit
        tab._send_terminal()
        assert len(pending) == 1
        await pending[0]
        assert pty.written == ["pwd\n"]
    finally:
        tab.pty = None
        tab.deleteLater()
        bridge.stop()
