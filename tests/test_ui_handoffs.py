"""Chat handoff cards resolve and disappear once the user acts on them."""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QPushButton

from pkuhpc_g16.agent.engine import AgentEngine
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.chat_tab import ChatTab
from pkuhpc_g16.ui.widgets import HandoffCard

CANCEL_TOOL = {
    "tool_call_id": "call_c",
    "name": "cancel_run",
    "arguments": {"run_id": "run_1"},
    "ok": False,
    "handoff": {
        "type": "cancel",
        "run_id": "run_1",
        "job_id": "17445208",
        "summary": "s1 扫描 · 运行中",
    },
    "data": {},
}


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _tab(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    return app, bridge, ChatTab(bridge, hpc.settings, hpc.service, engine)


def _cancel_conversation(hpc) -> str:
    conversation = hpc.store.create_conversation("取消作业")
    hpc.store.append_message(conversation.id, "user", "取消这个跑错的作业")
    hpc.store.append_message(
        conversation.id,
        "assistant",
        "",
        tool_calls=[{"id": "call_c", "name": "cancel_run", "arguments": {"run_id": "run_1"}}],
    )
    hpc.store.append_message(conversation.id, "tool", "取消会终止计算；请确认。", tool_calls=[CANCEL_TOOL])
    return conversation.id


def test_cancel_handoff_uses_cancel_labels_and_disappears(hpc, monkeypatch):
    app, bridge, tab = _tab(hpc)
    run = SimpleNamespace(id="run_1", display_name="s1 扫描", job_id="17445208")
    monkeypatch.setattr(tab.service.store, "get_run", lambda run_id: run)
    queued = []
    monkeypatch.setattr(
        tab.bridge, "submit", lambda coro, on_done=None, on_error=None: (queued.append(coro), "id")[1]
    )
    try:
        tab.select_conversation(_cancel_conversation(hpc))
        _flush(app)
        cards = tab.message_host.findChildren(HandoffCard)
        assert len(cards) == 1
        labels = [button.text() for button in cards[0].findChildren(QPushButton)]
        assert "确认取消" in labels and "保留作业" in labels

        approve = next(b for b in cards[0].findChildren(QPushButton) if b.text() == "确认取消")
        approve.click()
        _flush(app)

        assert tab.message_host.findChildren(HandoffCard) == []
        assert tab.service.store.handoff_resolution("call_c") == "approved"
        assert queued, "approving a cancel handoff must dispatch the cancellation"

        # Re-rendering (turn switch, history toggle) must not bring the card back.
        tab._render_messages()
        _flush(app)
        assert tab.message_host.findChildren(HandoffCard) == []
    finally:
        for coro in queued:
            coro.close()
        tab.deleteLater()
        bridge.stop()


def test_dismissed_handoff_is_not_rendered_again(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        conversation = hpc.store.create_conversation("保留方案")
        hpc.store.append_message(conversation.id, "user", "提交这个方案")
        hpc.store.append_message(
            conversation.id,
            "tool",
            "提交需要你确认。",
            tool_calls=[
                {
                    "tool_call_id": "call_p",
                    "name": "request_submission",
                    "arguments": {},
                    "ok": False,
                    "handoff": {
                        "type": "approval",
                        "plan_id": "plan_demo",
                        "snapshot_hash": "hash_demo",
                        "summary": "水分子单点",
                        "issues": [],
                    },
                    "data": {},
                }
            ],
        )
        tab.select_conversation(conversation.id)
        _flush(app)
        cards = tab.message_host.findChildren(HandoffCard)
        assert len(cards) == 1
        dismiss = next(b for b in cards[0].findChildren(QPushButton) if b.text() == "暂不提交")
        dismiss.click()
        _flush(app)
        assert tab.message_host.findChildren(HandoffCard) == []
        assert tab.service.store.handoff_resolution("call_p") == "dismissed"

        hpc.store.append_message(conversation.id, "assistant", "好的，方案保留在设计页。")
        tab._render_messages(force_scroll=True)
        _flush(app)
        assert tab.message_host.findChildren(HandoffCard) == []
    finally:
        tab.deleteLater()
        bridge.stop()
