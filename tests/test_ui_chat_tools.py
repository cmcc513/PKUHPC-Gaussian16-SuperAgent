"""Collapsed tool cards, the activity line and the 'finished' jump bubble."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication, QLabel

from pkuhpc_g16.agent.engine import AgentEngine
from pkuhpc_g16.credentials import MemoryCredentialStore
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.chat_tab import ChatTab
from pkuhpc_g16.ui.widgets import MessageCard, ToolCallCard


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _tab(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    engine = AgentEngine(hpc.service, hpc.settings, MemoryCredentialStore())
    return app, bridge, ChatTab(bridge, hpc.settings, hpc.service, engine)


def test_tool_output_is_collapsed_until_clicked(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        conversation = hpc.store.create_conversation("工具卡")
        hpc.store.append_message(conversation.id, "user", "读一下日志尾部")
        hpc.store.append_message(
            conversation.id,
            "assistant",
            "",
            tool_calls=[{"id": "c1", "name": "read_run_file", "arguments": {}}],
        )
        long_output = "\n".join(f"{i}: SCF Done E= -76.{i:08d}" for i in range(1, 120))
        hpc.store.append_message(
            conversation.id,
            "tool",
            long_output,
            tool_calls=[
                {"tool_call_id": "c1", "name": "read_run_file", "arguments": {}, "ok": True, "data": {}}
            ],
        )
        tab.select_conversation(conversation.id)
        _flush(app)

        cards = tab.message_host.findChildren(ToolCallCard)
        assert len(cards) == 1
        card = cards[0]
        assert "已调用工具" in card.button.text()
        assert "read_run_file" in card.button.text()
        assert card.body.isHidden()
        assert "SCF Done" in card.body.toPlainText()

        # The verbose body is not in any visible label; only the collapsed title is.
        labels = [label.text() for label in tab.message_host.findChildren(QLabel)]
        assert all("SCF Done" not in text for text in labels)
        assert not any("（空）" in text for text in labels)

        card.button.setChecked(True)
        _flush(app)
        assert not card.body.isHidden()
        card.button.setChecked(False)
        _flush(app)
        assert card.body.isHidden()
    finally:
        tab.deleteLater()
        bridge.stop()


def test_failed_tool_card_is_marked(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        conversation = hpc.store.create_conversation("工具失败")
        hpc.store.append_message(conversation.id, "user", "同步")
        hpc.store.append_message(
            conversation.id,
            "tool",
            "远端不存在",
            tool_calls=[
                {"tool_call_id": "c9", "name": "sync_run", "arguments": {}, "ok": False, "data": {}}
            ],
        )
        tab.select_conversation(conversation.id)
        _flush(app)
        card = tab.message_host.findChildren(ToolCallCard)[0]
        assert "工具失败" in card.button.text()
        assert "sync_run" in card.button.text()
    finally:
        tab.deleteLater()
        bridge.stop()


def test_activity_line_reports_running_and_finished_tools(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        conversation = hpc.store.create_conversation("活动行")
        tab.select_conversation(conversation.id)
        tab._on_engine_event("tool_start", {"id": "c1", "name": "read_run_file", "arguments": {}})
        _flush(app)
        assert not tab.tool_activity.isHidden()
        assert "正在调用工具" in tab.tool_activity.text()
        assert "read_run_file" in tab.tool_activity.text()

        tab._on_engine_event("tool_result", {"name": "read_run_file", "ok": True})
        _flush(app)
        assert "已调用工具" in tab.tool_activity.text()

        tab._on_reply(None)
        _flush(app)
        assert tab.tool_activity.isHidden()
    finally:
        tab.deleteLater()
        bridge.stop()


def test_finished_bubble_jumps_to_bottom(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        tab.resize(900, 520)
        tab.show()
        conversation = hpc.store.create_conversation("完成气泡")
        hpc.store.append_message(conversation.id, "user", "跑一批")
        for index in range(24):
            hpc.store.append_message(
                conversation.id,
                "assistant",
                f"第 {index} 段输出：\n\n" + "\n".join(f"- 行 {n} 的检查结果" for n in range(6)),
            )
        tab.select_conversation(conversation.id)
        _flush(app)
        bar = tab.scroll.verticalScrollBar()
        assert bar.maximum() > 0

        bar.setValue(0)
        _flush(app)
        assert tab.jump_button.isHidden()

        tab._on_engine_event("assistant", {"message": None})
        _flush(app)
        assert not tab.jump_button.isHidden()
        assert "有新输出" in tab.jump_button.text()

        tab._on_reply(None)
        _flush(app)
        assert not tab.jump_button.isHidden()
        assert "运行完成" in tab.jump_button.text()

        tab.jump_button.click()
        _flush(app)
        assert tab.jump_button.isHidden()
        assert bar.value() == bar.maximum()
    finally:
        tab.deleteLater()
        bridge.stop()


def test_rerender_never_unparents_a_visible_card(hpc, monkeypatch):
    """Regression: a visible card unparented by ``setParent(None)`` becomes a top-level
    window on Windows, which flashed a blank white frame (titled with the app name) on
    every re-render during tool calls."""
    app, bridge, tab = _tab(hpc)
    try:
        tab.resize(900, 520)
        tab.show()
        conversation = hpc.store.create_conversation("重绘")
        hpc.store.append_message(conversation.id, "user", "第一问")
        hpc.store.append_message(conversation.id, "assistant", "回答一")
        hpc.store.append_message(
            conversation.id,
            "tool",
            "工具输出",
            tool_calls=[{"tool_call_id": "c1", "name": "project_state", "arguments": {}, "ok": True, "data": {}}],
        )
        tab.select_conversation(conversation.id)
        _flush(app)

        promoted: list[tuple[str, bool]] = []
        for cls in (MessageCard, ToolCallCard):
            original = cls.setParent

            def spy(self, parent, _original=original, _cls=cls):
                result = _original(self, parent)
                if parent is None:
                    promoted.append((_cls.__name__, self.isVisible()))
                return result

            monkeypatch.setattr(cls, "setParent", spy)

        for _ in range(3):
            tab._render_messages()
            _flush(app)

        assert promoted, "重新渲染时应当移除旧卡片"
        assert not [name for name, visible in promoted if visible], promoted
        assert not [
            widget
            for widget in app.topLevelWidgets()
            if isinstance(widget, (MessageCard, ToolCallCard))
        ]
    finally:
        tab.deleteLater()
        bridge.stop()
