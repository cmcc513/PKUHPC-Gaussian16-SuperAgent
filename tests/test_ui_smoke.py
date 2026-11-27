"""The six-tab shell builds against a real project without network access."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog, QMessageBox

from pkuhpc_g16.credentials import MemoryCredentialStore, ssh_password_name
from pkuhpc_g16.remote.auth import AuthBroker
from pkuhpc_g16.remote.connections import ConnectionManager
from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster
from pkuhpc_g16.sample import build_sample_project
from pkuhpc_g16.settings import AppSettings
from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.auth_dialog import QtAuthHandler
from pkuhpc_g16.ui.main_window import MainWindow


def test_main_window_builds_all_tabs(monkeypatch):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    monkeypatch.setattr(QDialog, "exec", lambda self: 0)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **k: QMessageBox.Yes)
    with tempfile.TemporaryDirectory(prefix="pkuhpc-ui-") as tmp:
        store = build_sample_project(Path(tmp) / "sample")
        store.close()
        settings = AppSettings()
        settings.last_project = str(Path(tmp) / "sample")
        settings.last_cluster_id = "pku-wm2"
        settings.save = lambda *a, **k: None
        bridge = AsyncBridge()
        broker = AuthBroker()
        handler = QtAuthHandler(bridge, bridge.loop)
        broker.set_handler(handler)
        manager = ConnectionManager(
            settings,
            broker,
            virtual_factory=VirtualTransportFactory(reset_virtual_cluster(), broker),
        )
        credentials = MemoryCredentialStore()
        window = MainWindow(settings, credentials, bridge, handler, manager)
        try:
            assert window.tabs.count() == 6
            titles = [window.tabs.tabText(i) for i in range(6)]
            assert titles == [
                "项目与 Agent 对话",
                "设计计算",
                "任务监控",
                "文件与终端",
                "结果与报告",
                "连接与设置",
            ]
            assert window.chat_tab.current_conversation is not None
            assert window.design_tab.partition_input.text() == "C064M0256G"
            assert window.chat_tab.model_combo.count() >= 2
            assert window.chat_tab.thinking_combo.count() >= 6
            assert window.chat_tab.context_bar.maximum() == 1000
            assert window.chat_tab.context_label.text()
            assert not hasattr(window, "data_badge")
            assert window.design_tab.batch_list.count() == 0
            assert window.design_tab.submit_batch_button.text() == "提交批次"
            assert window.design_tab.generate_button.text() == "生成方案"
            assert window.design_tab.preflight_button.text() == "预检"
            assert window.design_tab.add_batch_button.text() == "加入到批次"

            # Agent-side batch mutations reach the design tab without a manual refresh.
            from pkuhpc_g16.domain.models import GaussianOptions, ResourceRequest, TaskKind

            sample_structure = window.service.store.list_structures()[0]
            agent_plan = window.service.create_plan(
                name="agent batch",
                structure_id=sample_structure.id,
                options=GaussianOptions(task_kind=TaskKind.SINGLE_POINT, nproc=2, mem="2GB"),
                resources=ResourceRequest(
                    nproc=2, mem="4G", walltime="00:30:00", partition="cpu"
                ),
                cluster_id="pku-wm2",
                username="demo",
            )
            window.service.add_to_batch(agent_plan.id)
            app.processEvents()
            assert window.design_tab.batch_list.count() == 1
            assert window.design_tab.submit_batch_button.isEnabled()
            window.service.remove_from_batch(agent_plan.id)
            app.processEvents()
            assert window.design_tab.batch_list.count() == 0

            # 集群内存申请开关：未名一号默认不写 --mem，可在设置页切回来
            settings_tab = window.settings_tab
            settings_tab.cluster_combo.setCurrentIndex(settings_tab.cluster_combo.findData("pku-wm1"))
            assert settings_tab.mem_check.isChecked() is False
            settings_tab.mem_check.setChecked(True)
            assert settings.cluster("pku-wm1").supports_mem is True
            settings_tab.mem_check.setChecked(False)
            assert settings.cluster("pku-wm1").supports_mem is False

            # The agent runs tools on the asyncio thread; the signal must marshal back.
            import threading
            import time

            finished = threading.Event()

            def agent_side() -> None:
                try:
                    window.service.add_to_batch(agent_plan.id)
                finally:
                    finished.set()

            worker = threading.Thread(target=agent_side)
            worker.start()
            deadline = time.time() + 10
            while not finished.is_set() and time.time() < deadline:
                app.processEvents()
                time.sleep(0.01)
            worker.join(5)
            for _ in range(10):
                app.processEvents()
                time.sleep(0.01)
            assert window.design_tab.batch_list.count() == 1
            window.service.remove_from_batch(agent_plan.id)
            app.processEvents()
            assert window.files_tab.remote_up_button.text() == "↑ 上一级"
            window.chat_tab._show_context_dialog()

            from PySide6.QtWidgets import QTextBrowser

            from pkuhpc_g16.agent import skills as skills_module

            skill_pages = [
                browser
                for browser in window.settings_tab.tabs.findChildren(QTextBrowser)
                if "内置技能" in browser.toHtml()
            ]
            assert skill_pages, "settings page should list built-in skills"
            assert f"共 {len(skills_module.SKILLS)} 个" in skill_pages[0].toPlainText()

            handler._entered_passwords[("pku-wm2", "demo")] = "secret"
            window._offer_remember_password("pku-wm2", "demo")
            assert credentials.get_secret(ssh_password_name("pku-wm2", "demo")) == "secret"

            assert window.results_tab.output_structure_button.text() == "查看输出分子结构"
            assert window.results_tab._output_structure is not None

            assert window.settings_tab.max_rounds_spin.value() == 100
            window.settings_tab.max_rounds_spin.setValue(150)
            window.settings_tab._save_agent_settings()
            assert window.settings.agent_max_tool_rounds == 150
            assert "150" in window.settings_tab.agent_status.text()

            pending = []

            def fake_submit(coro, on_done=None, on_error=None):
                pending.append(coro)
                return "test"

            monkeypatch.setattr(window.chat_tab.bridge, "submit", fake_submit)
            conversation = window.chat_tab.current_conversation
            window.chat_tab.input.setPlainText("立即显示这条用户消息")
            window.chat_tab._send()
            messages = window.service.store.list_messages(conversation.id)
            assert messages[-1].role == "user"
            assert messages[-1].content == "立即显示这条用户消息"
            assert window.chat_tab.turn_question.text() == "立即显示这条用户消息"
            assert window.chat_tab.turn_bar.isVisible() or not window.isVisible()
            assert "轮提问" in window.chat_tab.turn_counter.text()
            assert window.chat_tab.turn_combo.count() >= 1
            for coro in pending:
                coro.close()
        finally:
            window.close()
            bridge.stop()
