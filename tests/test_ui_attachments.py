"""Chat attachment UI: pick files, show chips, send with the message."""

from __future__ import annotations

import base64
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QFileDialog

from pkuhpc_g16.agent.engine import AgentEngine
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.chat_tab import ChatTab

PNG_1PX = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _tab(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    return app, bridge, ChatTab(bridge, hpc.settings, hpc.service, engine)


def test_pick_preview_and_remove_attachments(hpc, tmp_path, monkeypatch):
    app, bridge, tab = _tab(hpc)
    notes = tmp_path / "notes.md"
    notes.write_text("B3LYP/6-31G(d)\nSMD(THF)\n", encoding="utf-8")
    image = tmp_path / "spectrum.png"
    image.write_bytes(PNG_1PX)
    monkeypatch.setattr(
        QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(notes), str(image)], "")
    )
    try:
        tab.select_conversation(hpc.store.create_conversation("附件").id)
        _flush(app)
        assert tab.attachment_box.isHidden()

        tab._pick_attachments()
        _flush(app)
        assert not tab.attachment_box.isHidden()
        assert tab.attachment_list.count() == 2
        assert "2 个附件" in tab.attachment_hint.text()
        assert not tab.attachment_list.isHidden()

        # The current default model here is a text-only preset, so the hint warns.
        tab.attachment_list.setCurrentRow(0)
        tab._remove_selected_attachment()
        _flush(app)
        assert tab.attachment_list.count() == 1
        assert len(hpc.store.list_attachments(tab.current_conversation.id)) == 1

        tab._remove_selected_attachment()
        _flush(app)
        assert tab.attachment_box.isHidden()
        assert hpc.store.list_attachments(tab.current_conversation.id) == []
    finally:
        tab.deleteLater()
        bridge.stop()


def test_send_with_only_attachments_persists_and_links(hpc, tmp_path, monkeypatch):
    app, bridge, tab = _tab(hpc)
    notes = tmp_path / "calc.md"
    notes.write_text("按这篇文章的方法：B3LYP/def2-TZVP\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(notes)], ""))
    queued = []
    monkeypatch.setattr(
        tab.bridge, "submit", lambda coro, on_done=None, on_error=None: (queued.append(coro), "id")[1]
    )
    try:
        tab.select_conversation(hpc.store.create_conversation("发送附件").id)
        _flush(app)
        tab._pick_attachments()
        _flush(app)
        assert tab.attachment_list.count() == 1

        tab.input.setPlainText("")
        tab._send()
        _flush(app)

        messages = hpc.store.list_messages(tab.current_conversation.id)
        assert messages[-1].role == "user"
        assert messages[-1].content == "（见附件）"
        assert len(messages[-1].attachments) == 1
        assert messages[-1].attachments[0]["name"] == "calc.md"

        # Pending state is cleared and the attachment is now shown with the pinned question.
        assert tab._pending_attachments == []
        assert tab.attachment_box.isHidden()
        assert "calc.md" in tab.turn_attachments.text()
        assert not tab.turn_attachments.isHidden()
    finally:
        for coro in queued:
            coro.close()
        tab.deleteLater()
        bridge.stop()


def test_switching_conversation_drops_unsent_attachments(hpc, tmp_path, monkeypatch):
    app, bridge, tab = _tab(hpc)
    notes = tmp_path / "draft.md"
    notes.write_text("draft\n", encoding="utf-8")
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(notes)], ""))
    try:
        first = hpc.store.create_conversation("第一个").id
        tab.select_conversation(first)
        _flush(app)
        tab._pick_attachments()
        _flush(app)
        assert len(hpc.store.list_attachments(first)) == 1

        second = hpc.store.create_conversation("第二个").id
        tab.select_conversation(second)
        _flush(app)
        assert tab.attachment_box.isHidden()
        assert hpc.store.list_attachments(first) == []
        assert hpc.store.list_attachments(second) == []
    finally:
        tab.deleteLater()
        bridge.stop()
