"""Main window with the six workbench tabs and the authentication flow."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import (
    QApplication,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QTabWidget,
    QWidget,
    QHBoxLayout,
)

from .. import APP_NAME_ZH, __version__
from ..agent.engine import AgentEngine
from ..credentials import CredentialStore, ssh_password_name
from ..domain.models import NodeRole, RunRecord
from ..paths import default_projects_dir
from ..remote.connections import ConnectionManager
from ..settings import AppSettings
from ..storage.project_store import ProjectStore
from ..workflows.service import WorkflowService
from .auth_dialog import AuthDialog, QtAuthHandler
from .chat_tab import ChatTab
from .design_tab import DesignTab
from .files_tab import FilesTab
from .monitor_tab import MonitorTab
from .results_tab import ResultsTab
from .settings_tab import SettingsTab
from .theme import apply_dark_theme
from .widgets import Badge


class ServiceEventBridge(QObject):
    """Marshals workflow-service events onto the Qt thread."""

    event = Signal(str, object)


class MainWindow(QMainWindow):
    def __init__(
        self,
        settings: AppSettings,
        credentials: CredentialStore,
        bridge,
        auth_handler: QtAuthHandler,
        manager: ConnectionManager,
    ):
        super().__init__()
        apply_dark_theme(QApplication.instance())
        self.settings = settings
        self.credentials = credentials
        self.bridge = bridge
        self.auth_handler = auth_handler
        self.auth_handler.password_lookup = lambda cluster_id, username: self.credentials.get_secret(
            ssh_password_name(cluster_id, username)
        )
        self.manager = manager
        self.store: ProjectStore | None = None
        self.service: WorkflowService | None = None
        self.engine: AgentEngine | None = None
        self.panel_state: dict = {"active_tab": "chat", "selected": {}}
        self._auth_dialog: AuthDialog | None = None
        self._auth_queue = []
        self._service_events = ServiceEventBridge(self)
        self._service_events.event.connect(self._on_service_event)
        self.setWindowTitle(APP_NAME_ZH)
        self.resize(1280, 820)
        self._build_menu()
        self._build_topbar()
        self.tabs = QTabWidget()
        self.setCentralWidget(self.tabs)
        self.statusBar().showMessage("就绪")
        self.auth_handler.signals.challenge.connect(self._on_auth_challenge)
        self.auth_handler.signals.notification.connect(self._on_auth_notification)
        self._status_timer = QTimer(self)
        self._status_timer.setInterval(5000)
        self._status_timer.timeout.connect(self._refresh_connection_status)
        self._status_timer.start()
        self._panel_timer = QTimer(self)
        self._panel_timer.setInterval(800)
        self._panel_timer.timeout.connect(self._refresh_panel_state)
        self._panel_timer.start()
        self._open_initial_project()
        self._check_low_balance()

    # -- cluster switching ------------------------------------------------
    def _cluster_selected(self, _index: int) -> None:
        cluster_id = str(self.cluster_combo.currentData() or "")
        if cluster_id and cluster_id != self.settings.last_cluster_id:
            self._switch_cluster(cluster_id)

    def _switch_cluster(self, cluster_id: str) -> None:
        """Disconnect the current cluster, switch the tables, then log the new one in."""
        previous = self.settings.last_cluster_id
        self.settings.last_cluster_id = cluster_id
        self.settings.save()
        if previous and previous != cluster_id:
            self.bridge.submit(self.manager.close(previous), on_done=lambda _r: None)
        if self.monitor_tab is not None:
            self.monitor_tab.set_cluster(cluster_id)
        if self.settings_tab is not None:
            self.settings_tab.refresh_connection_cluster(cluster_id)
        if self.design_tab is not None:
            self.design_tab.on_context_changed()
        self._refresh_connection_status()
        cluster = self.settings.cluster(cluster_id)
        self.statusBar().showMessage(f"已切换到{cluster.name}，正在重新登录…")
        self._login_current()

    def _check_low_balance(self) -> None:
        """Show the low-balance reminder once per app start."""
        from .. import billing

        try:
            alerts = billing.low_balance_alerts(self.settings)
        except Exception:  # noqa: BLE001 - the reminder is advisory only
            return
        if not alerts:
            return
        lines = []
        for alert in alerts:
            lines.append(
                f"· {alert['cluster_id']} / {alert['username'] or '未登录账号'}："
                f"限额 {alert['limit']:.2f} 元，已用 {alert['spent']:.2f} 元，"
                f"余额 {alert['remaining']:.2f} 元"
                + ("（已欠费）" if alert["remaining"] <= 0 else "")
            )
        QMessageBox.warning(
            self,
            "机时费余额提醒",
            "以下账号的机时费余额已低于设定的提醒值，请及时充值：\n\n"
            + "\n".join(lines)
            + "\n\n可在“连接与设置 → 机时费与余额”里调整限额、提醒线或充值后清零。",
        )

    def _on_preference_changed(self, payload: dict) -> None:
        """Keep the Agent panel and the settings page showing the same preference."""
        if self.chat_tab is not None:
            self.chat_tab.refresh_preference()
        if self.settings_tab is not None:
            self.settings_tab.refresh_preference()
        if self.design_tab is not None:
            self.design_tab.on_context_changed()
        self.statusBar().showMessage(f"计算偏好已更新：{payload.get('summary', '')}", 10000)

    # -- UI ---------------------------------------------------------------
    def _build_menu(self) -> None:
        file_menu = self.menuBar().addMenu("文件")
        new_action = QAction("新建项目…", self)
        new_action.triggered.connect(self._new_project)
        file_menu.addAction(new_action)
        open_action = QAction("打开项目…", self)
        open_action.triggered.connect(self._open_project)
        file_menu.addAction(open_action)
        sample_action = QAction("打开示例", self)
        sample_action.triggered.connect(self._open_sample)
        file_menu.addAction(sample_action)
        file_menu.addSeparator()
        quit_action = QAction("退出", self)
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)
        help_menu = self.menuBar().addMenu("帮助")
        about = QAction("关于", self)
        about.triggered.connect(self._about)
        help_menu.addAction(about)

    def _build_topbar(self) -> None:
        from PySide6.QtWidgets import QComboBox, QToolBar

        toolbar = QToolBar("连接")
        toolbar.setMovable(False)
        self.addToolBar(toolbar)
        bar = QWidget()
        layout = QHBoxLayout(bar)
        layout.setContentsMargins(10, 4, 10, 4)
        self.project_label = QLabel("未打开项目")
        self.project_label.setStyleSheet("font-weight:600;")
        layout.addWidget(self.project_label)
        layout.addStretch(1)
        layout.addWidget(QLabel("活动集群"))
        self.cluster_combo = QComboBox()
        for cluster in self.settings.clusters:
            self.cluster_combo.addItem(f"{cluster.name}（{cluster.id}）", cluster.id)
        index = self.cluster_combo.findData(self.settings.last_cluster_id)
        if index >= 0:
            self.cluster_combo.blockSignals(True)
            self.cluster_combo.setCurrentIndex(index)
            self.cluster_combo.blockSignals(False)
        self.cluster_combo.setToolTip("切换集群会断开当前集群的连接，并重新登录新集群")
        self.cluster_combo.currentIndexChanged.connect(self._cluster_selected)
        layout.addWidget(self.cluster_combo)
        self.login_badge = Badge("登录节点：未连接")
        layout.addWidget(self.login_badge)
        login_button = QPushButton("登录超算")
        login_button.clicked.connect(self._login_current)
        layout.addWidget(login_button)
        toolbar.addWidget(bar)

    def _build_tabs(self) -> None:
        self._dispose_tabs()
        # Rebuilding pages changes currentIndex; block the handler so it never sees
        # a half-built window (tabs exist but attributes are still None).
        self.tabs.blockSignals(True)
        self.tabs.clear()
        self.chat_tab = ChatTab(self.bridge, self.settings, self.service, self.engine, self.manager)
        self.design_tab = DesignTab(self.bridge, self.settings, self.service)
        self.monitor_tab = MonitorTab(self.bridge, self.settings, self.service, self.manager)
        self.files_tab = FilesTab(self.bridge, self.settings, self.manager, self.service)
        self.results_tab = ResultsTab(self.bridge, self.settings, self.service)
        self.settings_tab = SettingsTab(
            self.bridge,
            self.settings,
            self.credentials,
            self.manager,
            self.service,
            self.auth_handler,
            on_login_success=self._on_settings_login_success,
            on_preference_changed=self._on_preference_changed,
        )
        self.tabs.addTab(self.chat_tab, "项目与 Agent 对话")
        self.tabs.addTab(self.design_tab, "设计计算")
        self.tabs.addTab(self.monitor_tab, "任务监控")
        self.tabs.addTab(self.files_tab, "文件与终端")
        self.tabs.addTab(self.results_tab, "结果与报告")
        self.tabs.addTab(self.settings_tab, "连接与设置")
        self.chat_tab.ui_action.connect(self._on_agent_ui_action)
        self.chat_tab.preference_changed.connect(self._on_preference_changed)
        self.design_tab.submitted.connect(self._on_submitted)
        self.monitor_tab.compare_ready.connect(self._on_compare_ready)
        self.monitor_tab.explain_requested.connect(self._explain_run)
        self.monitor_tab.set_cluster(self.settings.last_cluster_id)
        self.tabs.blockSignals(False)
        self.tabs.currentChanged.connect(self._on_tab_changed)

    def _dispose_tabs(self) -> None:
        """Stop timers and delete the previous project's tab widgets.

        Without this the old monitor tab keeps polling a store that
        ``_load_project`` has already closed, which used to flood the console
        with ``sqlite3.ProgrammingError: Cannot operate on a closed database``.
        """
        for name in (
            "chat_tab",
            "design_tab",
            "monitor_tab",
            "files_tab",
            "results_tab",
            "settings_tab",
        ):
            widget = getattr(self, name, None)
            if widget is None:
                continue
            shutdown = getattr(widget, "shutdown", None)
            if callable(shutdown):
                try:
                    shutdown()
                except Exception:  # noqa: BLE001 - disposal must not block switching
                    pass
            try:
                # Hide before unparenting: a visible page reparented to None becomes a
                # top-level window and flashes a blank frame when switching projects.
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
            except RuntimeError:
                pass
            setattr(self, name, None)
    # -- projects ---------------------------------------------------------
    def _open_initial_project(self) -> None:
        last = self.settings.last_project
        if last and (Path(last) / "project.sqlite3").exists():
            try:
                self._load_project(last)
                return
            except Exception:  # noqa: BLE001
                pass
        from ..sample import ensure_sample_project

        try:
            self._load_project(ensure_sample_project())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打开示例失败", str(exc))

    def _new_project(self) -> None:
        name, ok = QInputDialog.getText(self, "新建项目", "项目名称")
        if not ok or not name.strip():
            return
        root = Path(default_projects_dir()) / name.strip()
        if (root / "project.sqlite3").exists():
            QMessageBox.warning(self, "新建项目", "同名项目已存在。")
            return
        try:
            store = ProjectStore.create(root, name.strip())
            store.close()
            self._load_project(root)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "新建项目失败", str(exc))

    def _open_project(self) -> None:
        path = QFileDialog.getExistingDirectory(self, "打开项目", str(default_projects_dir()))
        if not path:
            return
        try:
            self._load_project(path)
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打开项目失败", str(exc))

    def _open_sample(self) -> None:
        from ..sample import ensure_sample_project

        try:
            self._load_project(ensure_sample_project())
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "打开示例失败", str(exc))

    def _load_project(self, root: str | Path) -> None:
        # Open the new project first: if the path is not a project (or is locked) the
        # current one stays usable instead of being closed and leaving a dead UI.
        store = ProjectStore.open(root)
        self._panel_timer.stop()
        self._dispose_tabs()
        previous = self.store
        self.store = store
        self.service = WorkflowService(store, self.settings, self.manager)
        self.service.subscribe(
            lambda event, payload: self._service_events.event.emit(event, payload)
        )
        self.engine = AgentEngine(
            self.service,
            self.settings,
            self.credentials,
            panel_snapshot=lambda: dict(self.panel_state),
        )
        self.settings.remember_project(str(root))
        self.settings.save()
        self.project_label.setText(f"{store.project.name}　{root}")
        self.setWindowTitle(f"{store.project.name} · {APP_NAME_ZH}")
        self._build_tabs()
        self._panel_timer.start()
        self.statusBar().showMessage("项目已打开")
        self._refresh_connection_status()
        if previous is not None and previous is not store:
            previous.close()

    # -- login ------------------------------------------------------------
    def _login_current(self) -> None:
        cluster_id = self.settings.last_cluster_id
        username = self.settings.remembered_username
        if not username:
            username, ok = QInputDialog.getText(self, "登录超算", "上机账号")
            if not ok or not username.strip():
                return
            self.settings.remembered_username = username.strip()
            self.settings.save()
        self.login_badge.setText("登录节点：等待验证…")
        self.login_badge.set_tone("info")
        self.bridge.submit(
            self.manager.get_login(cluster_id, username, "登录"),
            on_done=self._login_done,
            on_error=self._login_error,
        )

    def _login_done(self, transport) -> None:
        self.login_badge.setText(f"登录节点：已连接 {transport.username}")
        self.login_badge.set_tone("ok")
        if self._auth_dialog:
            self._auth_dialog.close()
            self._auth_dialog = None
        self.statusBar().showMessage(f"已连接 {transport.host}")
        if self.monitor_tab is not None:
            self.monitor_tab.set_cluster(self.settings.last_cluster_id)
        self._offer_remember_password(self.settings.last_cluster_id, transport.username)

    def _login_error(self, exc: BaseException) -> None:
        self.login_badge.setText("登录节点：失败")
        self.login_badge.set_tone("error")
        self.auth_handler.discard_entered_password(self.settings.last_cluster_id, self.settings.remembered_username)
        if self._auth_dialog:
            self._auth_dialog.handler.signals.notification.emit("connection_failed", {"error": str(exc)})
            self._auth_dialog.close()
            self._auth_dialog = None
        QMessageBox.warning(
            self,
            "连接失败",
            f"{exc}\n\n若已保存的密码发生变化，请在“连接与设置”中清除已保存密码后重试。",
        )

    def _on_settings_login_success(self, cluster_id: str, username: str) -> None:
        """The settings page logged in: adopt that cluster everywhere, then offer to save the password."""
        if cluster_id and cluster_id != self.settings.last_cluster_id:
            self.settings.last_cluster_id = cluster_id
            self.settings.save()
        if self.monitor_tab is not None:
            self.monitor_tab.set_cluster(cluster_id or self.settings.last_cluster_id)
        if self.design_tab is not None:
            self.design_tab.on_context_changed()
        if self.settings_tab is not None:
            self.settings_tab.refresh_connection_cluster(cluster_id or self.settings.last_cluster_id)
        self._refresh_connection_status()
        self._offer_remember_password(cluster_id, username)

    def _offer_remember_password(self, cluster_id: str, username: str) -> None:
        password = self.auth_handler.take_entered_password(cluster_id, username)
        if not password or self.manager.use_virtual(cluster_id):
            return
        name = ssh_password_name(cluster_id, username)
        if self.credentials.get_secret(name) == password:
            return
        answer = QMessageBox.question(
            self,
            "记住密码",
            f"登录成功。是否把 {username}@{cluster_id} 的密码保存到 Windows 凭据管理器？\n\n"
            "保存后再次连接只需输入手机动态令牌。可随时在“连接与设置”中清除。",
            QMessageBox.Yes | QMessageBox.No,
            QMessageBox.Yes,
        )
        if answer == QMessageBox.Yes:
            try:
                self.credentials.set_secret(name, password)
            except Exception as exc:  # noqa: BLE001 - credential backend may be locked
                QMessageBox.warning(self, "保存密码失败", f"无法写入凭据管理器：{exc}")
            else:
                self.statusBar().showMessage("密码已保存到 Windows 凭据管理器")
        if getattr(self, "settings_tab", None) is not None:
            self.settings_tab.refresh_password_state()

    def _on_auth_challenge(self, challenge) -> None:
        if self._auth_dialog is not None and self._auth_dialog.isVisible():
            if self._auth_dialog.challenge.attempt_id != challenge.attempt_id:
                self._auth_queue.append(challenge)
                return
            self._auth_dialog.update_challenge(challenge)
            return
        self._auth_dialog = AuthDialog(self.auth_handler, challenge, self)
        self._auth_dialog.finished.connect(self._auth_dialog_closed)
        self._auth_dialog.show()

    def _auth_dialog_closed(self, *_args) -> None:
        self._auth_dialog = None
        if self._auth_queue:
            challenge = self._auth_queue.pop(0)
            self._on_auth_challenge(challenge)

    def _on_auth_notification(self, event: str, payload: dict) -> None:
        if event == "connected":
            if self._auth_dialog:
                self._auth_dialog.close()
                self._auth_dialog = None
            self._refresh_connection_status()
        elif event == "disconnected":
            self.statusBar().showMessage("连接中断；作业号和传输进度已保留。")

    def _refresh_connection_status(self) -> None:
        cluster_id = self.settings.last_cluster_id
        login = self.manager.endpoint_state(cluster_id, NodeRole.LOGIN)
        try:
            name = self.settings.cluster(cluster_id).name
        except KeyError:
            name = cluster_id
        self.login_badge.setText(f"{name} 登录节点：{login}")
        self.login_badge.set_tone("ok" if login == "已连接" else "muted")
        if hasattr(self, "cluster_combo"):
            index = self.cluster_combo.findData(cluster_id)
            if index >= 0 and index != self.cluster_combo.currentIndex():
                self.cluster_combo.blockSignals(True)
                self.cluster_combo.setCurrentIndex(index)
                self.cluster_combo.blockSignals(False)

    # -- tab events -------------------------------------------------------
    def _refresh_panel_state(self) -> None:
        if not hasattr(self, "tabs") or self.service is None or self.design_tab is None:
            return
        index = self.tabs.currentIndex()
        active = self.tabs.tabText(index) if index >= 0 else ""
        selected: dict = {}
        context: dict = {}
        form = self.design_tab.form_state()
        selected["structure_id"] = form.get("structure_id", "")
        selected["plan_id"] = form.get("plan_id", "")
        selected["design"] = form
        if self.monitor_tab is not None and self.monitor_tab.table.selectedIndexes():
            rows = sorted({i.row() for i in self.monitor_tab.table.selectedIndexes()})
            runs = [self.monitor_tab._runs[r].id for r in rows if 0 <= r < len(self.monitor_tab._runs)]
            selected["run_ids"] = runs
            if runs:
                selected["run_id"] = runs[0]
        if self.results_tab is not None and self.results_tab.run_list.selectedItems():
            selected["result_run_id"] = self.results_tab.run_list.selectedItems()[0].data(Qt.UserRole)
        if self.files_tab is not None:
            selected["remote_path"] = self.files_tab.remote_path.text()
        if self.chat_tab is not None and self.chat_tab.current_conversation is not None:
            conv = self.chat_tab.current_conversation
            selected["conversation_id"] = conv.id
            pack = self.chat_tab._context_pack
            if pack is not None:
                context = {
                    "used_tokens": pack.used_tokens,
                    "window_tokens": pack.window_tokens,
                    "ratio": round(pack.ratio, 4),
                    "included_messages": pack.included_messages,
                    "omitted_messages": pack.omitted_messages,
                    "summarized_messages": pack.summarized_messages,
                }
        self.panel_state = {
            "active_tab": active,
            "selected": selected,
            "context": context,
            "project": {"id": self.service.store.project.id, "name": self.service.store.project.name},
        }

    def _on_service_event(self, event: str, payload: dict) -> None:
        if event in ("batch.changed", "batch.submitted"):
            if self.design_tab is not None:
                self.design_tab.refresh_batch()
            self._refresh_panel_state()
        elif event == "run.updated":
            if self.monitor_tab is not None:
                self.monitor_tab.refresh_table()
            self._refresh_panel_state()
        elif event == "cluster.updated":
            if self.settings_tab is not None and hasattr(self.settings_tab, "refresh"):
                self.settings_tab.refresh()
            if not payload.get("supports_mem", True):
                self.statusBar().showMessage(
                    "该集群不接受 --mem：已自动改为按核心数分配内存，作业已重新提交", 15000
                )
        elif event == "billing.updated":
            if self.monitor_tab is not None:
                self.monitor_tab.refresh_table()
            if self.settings_tab is not None:
                self.settings_tab.refresh_billing()
            cost = float(payload.get("cost", 0.0) or 0.0)
            if cost:
                self.statusBar().showMessage(f"任务完成，估算机时费 {cost:.2f} 元", 12000)

    def _on_agent_ui_action(self, action: str, payload: dict) -> None:
        if action == "batch_changed":
            if self.design_tab is not None:
                self.design_tab.refresh_batch()
            self._refresh_panel_state()
            return
        if action == "cluster_changed":
            if self.settings_tab is not None:
                self.settings_tab.refresh()
            self.statusBar().showMessage(f"已更新集群设置：{payload.get('cluster_id', '')}", 10000)
            return
        if action == "preference_changed":
            self._on_preference_changed(payload)
            return
        if action == "billing_changed":
            if self.settings_tab is not None:
                self.settings_tab.refresh_billing()
            self.statusBar().showMessage("机时费设置已更新", 8000)
            return
        if action != "focus_panel" or self.design_tab is None:
            return
        tab_names = {
            "chat": 0,
            "design": 1,
            "monitor": 2,
            "files": 3,
            "results": 4,
            "settings": 5,
        }
        tab = str(payload.get("tab", ""))
        object_type = str(payload.get("object_type", ""))
        object_id = str(payload.get("object_id", ""))
        target = tab_names.get(tab)
        if object_type == "plan" and object_id:
            if self.design_tab.load_plan(object_id):
                target = 1
                self.statusBar().showMessage(f"已载入方案 {object_id}")
            else:
                self.statusBar().showMessage(f"未找到方案 {object_id}")
        elif object_type == "structure" and object_id:
            if self.design_tab.focus_structure(object_id):
                target = 1
        elif object_type == "run" and object_id:
            if tab == "results":
                self.results_tab.refresh_runs()
                self.results_tab.focus_run(object_id)
            else:
                self._focus_run_in_monitor(object_id)
                target = 2
        if target == 1:
            self.design_tab.refresh_batch()
        if target is not None:
            self.tabs.setCurrentIndex(target)
        self._refresh_panel_state()

    def _focus_run_in_monitor(self, run_id: str) -> bool:
        """Show a run in the monitor, switching to its cluster's table first."""
        try:
            run = self.service.store.get_run(run_id)
        except KeyError:
            self.statusBar().showMessage(f"未找到运行 {run_id}")
            return False
        if run.cluster_id and run.cluster_id != self.monitor_tab.cluster_id:
            self.monitor_tab.set_cluster(run.cluster_id)
        else:
            self.monitor_tab.refresh_table()
        return self.monitor_tab.focus_run(run_id)

    def _on_submitted(self, run: RunRecord) -> None:
        if run.cluster_id and run.cluster_id != self.monitor_tab.cluster_id:
            self.monitor_tab.set_cluster(run.cluster_id)
        self.monitor_tab.refresh_table()
        self.tabs.setCurrentWidget(self.monitor_tab)
        self.statusBar().showMessage(f"已提交 {run.display_name}")

    def _on_compare_ready(self, result) -> None:
        self.results_tab.set_comparison(result)
        self.tabs.setCurrentWidget(self.results_tab)

    def _on_tab_changed(self, index: int) -> None:
        widget = self.tabs.widget(index)
        if widget is None or self.design_tab is None:
            return
        if widget is self.design_tab:
            self.design_tab.refresh_batch()
        elif widget is self.monitor_tab:
            self.monitor_tab.refresh_table()
        elif widget is self.results_tab:
            self.results_tab.refresh_runs()
        elif widget is self.settings_tab:
            self.settings_tab.refresh()
        elif widget is self.chat_tab:
            self.chat_tab.refresh_project_tree()
            self.chat_tab.refresh_models()
            self.chat_tab._update_context_view()
        self._refresh_panel_state()

    def _explain_run(self, run: RunRecord) -> None:
        if self.service is None:
            return
        report = self.service.report(run)
        checks = self.service.store.list_checks(run.id)
        observations = self.service.store.list_observations(run.id)
        lines = [f"运行 {run.display_name}（作业号 {run.job_id}）的解释："]
        if report and report.job:
            job = report.job
            lines.append(
                f"终止状态 {report.terminated}；电子能量 {job.energy_hartree:.8f} Eh"
                if job.energy_hartree is not None
                else f"终止状态 {report.terminated}；没有读到电子能量"
            )
            if job.thermochemistry.free_energy_hartree is not None:
                lines.append(
                    f"自由能 {job.thermochemistry.free_energy_hartree:.8f} Eh"
                    f"（日志第 {job.thermochemistry.lines.get('sum_g', 0)} 行）"
                )
            if job.imaginary_frequencies:
                lines.append(f"虚频：{job.imaginary_frequencies}")
        for check in checks:
            lines.append(f"检查 {check['name']}：{check['state']} {check['detail']}")
        for obs in observations[:5]:
            lines.append(f"{obs.quantity} = {obs.value:.8g} {obs.unit}（第 {obs.line} 行）")
        conversations = self.service.store.list_conversations()
        if not conversations:
            conversation = self.service.store.create_conversation("结果解释")
            self.chat_tab._load_conversations()
            self.chat_tab.conversation_list.setCurrentRow(0)
        else:
            conversation = conversations[0]
        self.service.store.append_message(
            conversation.id, "assistant", "\n".join(lines), provider="system", model="结果页"
        )
        self.tabs.setCurrentWidget(self.chat_tab)
        self.chat_tab.select_conversation(conversation.id)

    def _about(self) -> None:
        QMessageBox.about(
            self,
            "关于",
            f"{APP_NAME_ZH}\n版本 {__version__}\n\n"
            "面向北大超算的 Gaussian 16 桌面工作台。\n"
            "离线模式使用本地虚拟集群；真实集群需要本人用密码和手机令牌登录。\n"
            "本软件不包含 Gaussian 程序本体。\n\n"
            "致谢\n"
            "—— 波函数分析由 Multiwfn 完成，特别感谢其作者卢天（Tian Lu）博士\n"
            "   以及北京科音自然科学研究中心（Beijing Kein Research Center for Natural Sciences）\n"
            "   长期免费提供这套程序。使用 Multiwfn 得到的结果发表时，请在正文引用：\n"
            "   Tian Lu, Feiwu Chen, J. Comput. Chem. 33, 580 (2012)  DOI: 10.1002/jcc.22885\n"
            "   Tian Lu, J. Chem. Phys. 161, 082503 (2024)  DOI: 10.1063/5.0216272\n"
            "   官网：http://sobereva.com/multiwfn\n"
            "—— 感谢 Gaussian 16（Gaussian, Inc.）提供计算程序；本软件不随包分发。\n"
            "—— 感谢 cclib、3Dmol.js、PySide6/Qt、matplotlib、numpy、pypdf、AsyncSSH 等开源项目。\n\n"
            "引用本软件时请同时引用其使用的第三方程序。",
        )

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        self._panel_timer.stop()
        self._status_timer.stop()
        self._dispose_tabs()
        # Stop the asyncio thread before closing the database: a callback that lands
        # after close() would otherwise hit "Cannot operate on a closed database".
        self.bridge.stop()
        try:
            if self.store:
                self.store.close()
        except Exception:  # noqa: BLE001
            pass
        super().closeEvent(event)
