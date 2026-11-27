"""Turn-based chat view: pinned question, scrolling output, history toggle."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel

from pkuhpc_g16.agent.engine import AgentEngine
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.chat_tab import ChatTab


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _labels(tab: ChatTab, app: QApplication) -> list[str]:
    _flush(app)
    return [label.text() for label in tab.message_host.findChildren(QLabel)]


def test_chat_shows_one_turn_at_a_time(hpc):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    tab = ChatTab(bridge, hpc.settings, hpc.service, engine)
    try:
        conversation = hpc.store.create_conversation("turn view")
        hpc.store.append_message(conversation.id, "user", "第一个问题：环辛四烯是否平面？")
        hpc.store.append_message(conversation.id, "assistant", "第一轮回答：先做 opt+freq。")
        hpc.store.append_message(conversation.id, "user", "第二个问题：帮我扫描二面角。")
        hpc.store.append_message(conversation.id, "assistant", "第二轮回答：用 opt=modredundant。")
        tab.select_conversation(conversation.id)

        assert tab.turn_combo.count() == 2
        assert tab.turn_question.text() == "第二个问题：帮我扫描二面角。"
        assert "第二轮回答" in " ".join(_labels(tab, app))
        assert "第一轮回答" not in " ".join(_labels(tab, app))
        assert "第一个问题" not in " ".join(_labels(tab, app))

        tab._jump_to_turn(0)
        assert tab.turn_question.text() == "第一个问题：环辛四烯是否平面？"
        assert "第一轮回答" in " ".join(_labels(tab, app))
        assert "第二轮回答" not in " ".join(_labels(tab, app))

        tab.turn_latest.click()
        assert tab.turn_question.text() == "第二个问题：帮我扫描二面角。"

        tab.history_check.setChecked(True)
        joined = " ".join(_labels(tab, app))
        assert "第一个问题" in joined and "第二个问题" in joined
        assert tab.turn_bar.isHidden()

        tab.history_check.setChecked(False)
        assert not tab.turn_bar.isHidden()
    finally:
        tab.deleteLater()
        bridge.stop()


def test_clearing_conversation_hides_turn_bar(hpc):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    tab = ChatTab(bridge, hpc.settings, hpc.service, engine)
    try:
        conversation = hpc.store.create_conversation("empty")
        tab.select_conversation(conversation.id)
        assert tab.turn_bar.isHidden()
        assert tab.turn_combo.count() == 0
    finally:
        tab.deleteLater()
        bridge.stop()
