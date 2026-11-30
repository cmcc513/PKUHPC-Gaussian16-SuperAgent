"""Connection, Gaussian environment, model and search configuration."""

from __future__ import annotations

from pathlib import Path
from typing import Callable

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..credentials import api_key_name, ssh_password_name
from ..domain.models import ModelConfig, NodeRole, SearchConfig, utcnow
from ..providers import SearchService, create_model_provider
from ..providers.search import SearchResult
from ..workflows.service import WorkflowService
from .widgets import Badge


class SettingsSignals(QObject):
    install_progress = Signal(int, int)


class SettingsTab(QWidget):
    def __init__(
        self,
        bridge,
        settings,
        credentials,
        manager,
        service: WorkflowService,
        auth_handler=None,
        on_login_success: Callable[[str, str], None] | None = None,
        on_preference_changed: Callable[[dict], None] | None = None,
        parent=None,
    ):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.credentials = credentials
        self.manager = manager
        self.service = service
        self.auth_handler = auth_handler
        self.on_login_success = on_login_success
        self.on_preference_changed = on_preference_changed
        self._login_cluster_id = ""
        self.signals = SettingsSignals(self)
        self.signals.install_progress.connect(self._on_install_progress)
        self._build()
        self.refresh()

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        self.tabs.addTab(self._connection_page(), "超算连接")
        self.tabs.addTab(self._gaussian_page(), "Gaussian 环境")
        self.tabs.addTab(self._model_page(), "大模型 API")
        self.tabs.addTab(self._search_page(), "搜索 API")
        self.tabs.addTab(self._agent_page(), "Agent")
        self.tabs.addTab(self._billing_page(), "机时费与余额")
        self.tabs.addTab(self._external_page(), "外部程序")
        self.tabs.addTab(self._extensions_page(), "模板与扩展")

    # -- connection -------------------------------------------------------
    def _connection_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.cluster_combo = QComboBox()
        for cluster in self.settings.clusters:
            self.cluster_combo.addItem(f"{cluster.name}（{cluster.id}）", cluster.id)
        self.cluster_combo.currentIndexChanged.connect(self._refresh_connection_labels)
        form.addRow("集群", self.cluster_combo)
        self.username_input = QLineEdit(self.settings.remembered_username)
        self.username_input.textChanged.connect(self.refresh_password_state)
        self.username_input.textChanged.connect(lambda _t: self.refresh_billing())
        form.addRow("上机账号", self.username_input)
        self.virtual_check = QCheckBox("使用本地虚拟集群（离线演示，不连接网络）")
        self.virtual_check.setChecked(self.settings.virtual_mode)
        form.addRow("", self.virtual_check)
        layout.addLayout(form)

        status_row = QHBoxLayout()
        self.login_badge = Badge("登录节点：未连接")
        status_row.addWidget(self.login_badge)
        status_row.addStretch(1)
        layout.addLayout(status_row)
        self.cluster_notes = QLabel()
        self.cluster_notes.setWordWrap(True)
        self.cluster_notes.setStyleSheet("color:#8b949e;")
        layout.addWidget(self.cluster_notes)
        self.fingerprint_label = QLabel()
        self.fingerprint_label.setWordWrap(True)
        self.fingerprint_label.setStyleSheet("color:#8b949e; font-family:Consolas, monospace;")
        layout.addWidget(self.fingerprint_label)
        self.password_state = QLabel()
        self.password_state.setWordWrap(True)
        self.password_state.setStyleSheet("color:#8b949e;")
        layout.addWidget(self.password_state)

        self.mem_check = QCheckBox("作业脚本写 #SBATCH --mem（申请总内存）")
        self.mem_check.toggled.connect(self._toggle_supports_mem)
        layout.addWidget(self.mem_check)
        self.mem_hint = QLabel(
            "集群报“sbatch: error: --mem is disabled!”时取消勾选：该集群的内存随申请的核心数分配，"
            "脚本里不再写 --mem。提交时若遇到该报错，应用会自动取消勾选并重试一次。"
        )
        self.mem_hint.setWordWrap(True)
        self.mem_hint.setStyleSheet("color:#8b949e;")
        layout.addWidget(self.mem_hint)

        layout.addWidget(QLabel("<b>计算偏好</b>（Agent 与设计页共用；不设置则保持原行为）"))
        from .widgets import ComputePreferenceWidget

        self.preference_widget = ComputePreferenceWidget(self.settings, page)
        self.preference_widget.changed.connect(self._preference_saved)
        layout.addWidget(self.preference_widget)
        self.preference_hint = QLabel("")
        self.preference_hint.setWordWrap(True)
        self.preference_hint.setStyleSheet("color:#8b949e;")
        layout.addWidget(self.preference_hint)
        self.refresh_preference()

        buttons = QHBoxLayout()
        test_button = QPushButton("登录测试")
        test_button.clicked.connect(self._test_login)
        buttons.addWidget(test_button)
        clear_password = QPushButton("清除已保存密码")
        clear_password.clicked.connect(self._clear_saved_password)
        buttons.addWidget(clear_password)
        disconnect = QPushButton("断开连接")
        disconnect.clicked.connect(self._disconnect)
        buttons.addWidget(disconnect)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        layout.addWidget(
            QLabel(
                "登录只需要登录节点；密码可选择保存到 Windows 凭据管理器，"
                "手机动态令牌仍需每次输入。首次连接会显示主机指纹，请与超算中心公布的值核对。"
            )
        )
        self.status_label = QLabel("")
        self.status_label.setWordWrap(True)
        self.status_label.setStyleSheet("color:#79c0ff;")
        layout.addWidget(self.status_label)
        layout.addStretch(1)
        return page

    def _refresh_connection_labels(self) -> None:
        cluster_id = self.cluster_combo.currentData() or self.settings.last_cluster_id
        cluster = self.settings.cluster(cluster_id)
        login_state = self.manager.endpoint_state(cluster_id, NodeRole.LOGIN)
        self.login_badge.setText(f"登录节点：{login_state}")
        self.login_badge.set_tone("ok" if login_state == "已连接" else "warn" if "待" in login_state else "muted")
        mem_mode = "脚本写入 --mem" if cluster.supports_mem else "按核心数分配（脚本不写 --mem）"
        self.cluster_notes.setText(
            f"{cluster.notes}\n登录端点：{cluster.login.host}:{cluster.login.port}"
            f"\n默认分区：{cluster.default_partition}　建议核数上限：{cluster.max_nproc}"
            f"\n内存申请：{mem_mode}"
        )
        self.mem_check.blockSignals(True)
        self.mem_check.setChecked(bool(cluster.supports_mem))
        self.mem_check.blockSignals(False)
        fingerprint = self.settings.trusted_fingerprints.get(cluster.login.host, "")
        self.fingerprint_label.setText(f"已信任指纹：{fingerprint or '尚未核对'}")
        self.refresh_password_state()
        self.refresh_preference()
        self.refresh_billing()

    def _toggle_supports_mem(self, checked: bool) -> None:
        cluster_id = self.cluster_combo.currentData() or self.settings.last_cluster_id
        cluster = self.settings.cluster(cluster_id)
        if bool(cluster.supports_mem) == bool(checked):
            return
        cluster.supports_mem = bool(checked)
        self.settings.save()
        self._refresh_connection_labels()

    # -- compute preference -----------------------------------------------
    def refresh_preference(self) -> None:
        if not hasattr(self, "preference_widget"):
            return
        from .. import billing

        self.preference_widget.refresh()
        preference = self.settings.compute_preference
        cluster_id = self.cluster_combo.currentData() or self.settings.last_cluster_id
        partition = billing.partition_for(cluster_id, preference.node_type) if preference.node_type else ""
        self.preference_hint.setText(
            f"当前：{billing.preference_summary(self.settings)}"
            + (f"；{cluster_id} 对应分区 {partition}" if partition else "")
            + "。偏好会在 Agent 新建方案时自动生效，也可直接对 Agent 说“以后每个任务最多 16 核、用胖节点”。"
        )

    def _preference_saved(self, payload: dict) -> None:
        self.refresh_preference()
        if self.on_preference_changed is not None:
            self.on_preference_changed(payload)
        else:
            self.status_label.setText(f"计算偏好已保存：{payload.get('summary', '')}")

    def refresh_connection_cluster(self, cluster_id: str) -> None:
        """Select a cluster chosen from the top bar."""
        index = self.cluster_combo.findData(cluster_id)
        if index >= 0:
            self.cluster_combo.blockSignals(True)
            self.cluster_combo.setCurrentIndex(index)
            self.cluster_combo.blockSignals(False)
        self._refresh_connection_labels()
        self.refresh_billing()

    def refresh_password_state(self) -> None:
        if not hasattr(self, "password_state"):
            return
        cluster_id = self.cluster_combo.currentData() or self.settings.last_cluster_id
        username = self.username_input.text().strip()
        saved = bool(
            cluster_id
            and username
            and self.credentials.get_secret(ssh_password_name(cluster_id, username))
        )
        self.password_state.setText(
            "已保存密码：是（下次只需输入动态令牌）" if saved else "已保存密码：否"
        )

    def _clear_saved_password(self) -> None:
        cluster_id = self.cluster_combo.currentData() or self.settings.last_cluster_id
        username = self.username_input.text().strip()
        if not cluster_id or not username:
            return
        self.credentials.delete_secret(ssh_password_name(cluster_id, username))
        self.refresh_password_state()

    def _test_login(self) -> None:
        cluster_id = self.cluster_combo.currentData()
        username = self.username_input.text().strip()
        if not username:
            QMessageBox.information(self, "登录", "请填写上机账号。")
            return
        self._login_cluster_id = cluster_id
        self.settings.remembered_username = username
        self.settings.last_cluster_id = cluster_id
        self.settings.virtual_mode = self.virtual_check.isChecked()
        self.settings.save()
        self.login_badge.setText("登录节点：等待验证…")
        self.login_badge.set_tone("info")
        self.bridge.submit(
            self.manager.get_login(cluster_id, username, "登录测试"),
            on_done=self._login_ok,
            on_error=self._login_failed,
        )

    def _login_ok(self, transport) -> None:
        self.login_badge.setText("登录节点：已连接")
        self.login_badge.set_tone("ok")
        if self.on_login_success is not None:
            self.on_login_success(self._login_cluster_id or self.settings.last_cluster_id, transport.username)
        self.refresh_password_state()

    def _login_failed(self, exc: BaseException) -> None:
        self.login_badge.setText("登录节点：认证/网络失败")
        self.login_badge.set_tone("error")
        if self.auth_handler is not None:
            self.auth_handler.discard_entered_password(
                self._login_cluster_id or self.settings.last_cluster_id, self.settings.remembered_username
            )
        QMessageBox.warning(
            self,
            "连接失败",
            f"{exc}\n\n若已保存的密码发生变化，请点击“清除已保存密码”后重试。",
        )

    def _disconnect(self) -> None:
        cluster_id = self.cluster_combo.currentData()
        self.bridge.submit(self.manager.close(cluster_id), on_done=lambda _: self._refresh_connection_labels())
        self._refresh_connection_labels()

    # -- Gaussian ---------------------------------------------------------
    def _gaussian_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        top = QHBoxLayout()
        probe_button = QPushButton("探测 Gaussian")
        probe_button.clicked.connect(self._probe)
        top.addWidget(probe_button)
        verify_button = QPushButton("验证 Gaussian（水分子单点）")
        verify_button.clicked.connect(self._verify)
        top.addWidget(verify_button)
        top.addStretch(1)
        layout.addLayout(top)

        self.candidates = QTableWidget(0, 5)
        self.candidates.setHorizontalHeaderLabels(["来源", "版本", "g16root", "profile/module", "备注"])
        self.candidates.setSelectionBehavior(QTableWidget.SelectRows)
        self.candidates.setMaximumHeight(150)
        layout.addWidget(self.candidates)

        self.env_summary = QTextBrowser()
        self.env_summary.setMaximumHeight(110)
        layout.addWidget(self.env_summary)

        install_box = QGroupBox("一键安装 Gaussian 16")
        install_layout = QFormLayout(install_box)
        self.archive_input = QLineEdit()
        archive_row = QHBoxLayout()
        archive_row.addWidget(self.archive_input, 1)
        browse = QPushButton("选择 g16.tbz")
        browse.clicked.connect(self._browse_archive)
        archive_row.addWidget(browse)
        install_layout.addRow("安装介质", archive_row)
        self.install_root = QLineEdit("~/g16/16.C.01")
        install_layout.addRow("安装目录", self.install_root)
        self.version_input = QLineEdit("16.C.01")
        install_layout.addRow("版本", self.version_input)
        self.sha_input = QLineEdit()
        self.sha_input.setPlaceholderText("可选：可信 SHA256，留空则只做上传后校验")
        install_layout.addRow("SHA256", self.sha_input)
        install_buttons = QHBoxLayout()
        install_button = QPushButton("一键安装")
        install_button.clicked.connect(self._install)
        install_buttons.addWidget(install_button)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        install_buttons.addWidget(self.progress, 1)
        install_layout.addRow("", install_buttons)
        self.install_log = QTextBrowser()
        self.install_log.setMaximumHeight(120)
        install_layout.addRow("日志", self.install_log)
        layout.addWidget(install_box)
        layout.addStretch(1)
        return page

    def _probe(self) -> None:
        cluster_id = self.cluster_combo.currentData() or self.settings.last_cluster_id
        username = self.username_input.text().strip()
        self.env_summary.setHtml("<p>正在探测模块、课题组安装和用户目录安装…</p>")
        self.bridge.submit(
            self.service.probe_environment(cluster_id, username),
            on_done=self._probed,
            on_error=lambda exc: self.env_summary.setHtml(f"<p style='color:#ff7b72'>探测失败：{exc}</p>"),
        )

    def _probed(self, result) -> None:
        self.candidates.setRowCount(0)
        for index, env in enumerate(result.candidates):
            self.candidates.insertRow(index)
            values = [env.source, env.version, env.root, env.profile or env.module, env.notes]
            for column, value in enumerate(values):
                item = QTableWidgetItem(str(value))
                item.setData(Qt.UserRole, env)
                self.candidates.setItem(index, column, item)
        chosen = result.chosen
        if chosen:
            self.env_summary.setHtml(
                f"<b>当前选择</b>：{chosen.source}　{chosen.version}<br>"
                f"g16root：{chosen.root}<br>激活：{chosen.activation_command() or '—'}<br>"
                f"说明：{chosen.notes or '—'}"
            )
        else:
            self.env_summary.setHtml("<p>没有找到可用的 Gaussian 16。可以一键安装。</p>")
        if result.notes:
            self.install_log.setPlainText("\n".join(result.notes))

    def _verify(self) -> None:
        cluster_id = self.cluster_combo.currentData()
        username = self.username_input.text().strip()
        self.env_summary.setHtml("<p>正在提交水分子单点能验证作业…</p>")
        self.bridge.submit(
            self.service.verify_gaussian(cluster_id, username),
            on_done=self._verified,
            on_error=lambda exc: self.env_summary.setHtml(f"<p style='color:#ff7b72'>验证失败：{exc}</p>"),
        )

    def _verified(self, result) -> None:
        color = "#7ee787" if result.ok else "#ff7b72"
        self.env_summary.setHtml(
            f"<p style='color:{color}'><b>{result.message}</b></p>"
            f"<p>作业号：{result.job_id or '—'}　版本：{result.version or '—'}　"
            f"SCF 能量：{'' if result.energy_hartree is None else f'{result.energy_hartree:.8f} Eh'}</p>"
        )

    def _browse_archive(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Gaussian 安装包", "", "Gaussian 安装包 (*.tbz *.bz2 *.tar.gz *.tgz);;所有文件 (*)")
        if path:
            self.archive_input.setText(path)

    def _install(self) -> None:
        archive = self.archive_input.text().strip()
        if not archive:
            QMessageBox.information(self, "安装", "请选择本机 g16.tbz，或先在“文件与终端”上传到集群。")
            return
        cluster_id = self.cluster_combo.currentData()
        username = self.username_input.text().strip()
        root = self.install_root.text().strip() or "~/g16/16.C.01"
        version = self.version_input.text().strip() or "16.C.01"
        sha = self.sha_input.text().strip()
        self.progress.setVisible(True)
        self.progress.setRange(0, 0)
        self.install_log.setPlainText("开始上传安装介质…")

        def progress(p):
            self.signals.install_progress.emit(p.transferred, p.total)

        self.bridge.submit(
            self.service.install_gaussian(
                cluster_id,
                username,
                archive=Path(archive),
                install_root=root,
                version=version,
                expected_sha256=sha,
                progress=progress,
            ),
            on_done=self._installed,
            on_error=self._install_failed,
        )

    def _on_install_progress(self, transferred: int, total: int) -> None:
        self.progress.setRange(0, max(1, total))
        self.progress.setValue(transferred)

    def _installed(self, result) -> None:
        environment, env_path = result
        self.progress.setVisible(False)
        self.install_log.setPlainText(
            f"安装完成：{environment.root}\n环境文件：{env_path}\n请点击“验证 Gaussian”提交水分子单点能作业。"
        )
        self._probe()

    def _install_failed(self, exc: BaseException) -> None:
        self.progress.setVisible(False)
        self.install_log.setPlainText(f"安装失败：{exc}")
        QMessageBox.warning(self, "安装失败", str(exc))

    # -- model ------------------------------------------------------------
    def _model_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        self.model_list = QComboBox()
        self._reload_model_list()
        self.model_list.currentIndexChanged.connect(self._load_model_config)
        row.addWidget(QLabel("配置"))
        row.addWidget(self.model_list, 1)
        add = QPushButton("新增")
        add.clicked.connect(self._add_model)
        row.addWidget(add)
        remove = QPushButton("删除")
        remove.clicked.connect(self._remove_model)
        row.addWidget(remove)
        layout.addLayout(row)

        form = QFormLayout()
        self.model_name = QLineEdit()
        form.addRow("配置名称", self.model_name)
        self.model_provider = QComboBox()
        self.model_provider.addItems(["openai", "anthropic", "gemini", "deepseek"])
        form.addRow("服务商", self.model_provider)
        self.model_id = QLineEdit()
        form.addRow("模型 ID", self.model_id)
        self.model_base = QLineEdit()
        self.model_base.setPlaceholderText("留空使用官方端点；实验室网关可填这里")
        form.addRow("端点", self.model_base)
        self.model_key = QLineEdit()
        self.model_key.setEchoMode(QLineEdit.Password)
        self.model_key.setPlaceholderText("保存在 Windows 凭据管理器；不会写入项目")
        form.addRow("API 密钥", self.model_key)
        self.model_timeout = QDoubleSpinBox()
        self.model_timeout.setRange(5, 600)
        self.model_timeout.setValue(90)
        form.addRow("超时（秒）", self.model_timeout)
        self.model_tokens = QSpinBox()
        self.model_tokens.setRange(256, 384000)
        self.model_tokens.setValue(4096)
        form.addRow("输出上限", self.model_tokens)
        self.model_context = QSpinBox()
        self.model_context.setRange(0, 2_000_000)
        self.model_context.setSingleStep(1000)
        self.model_context.setSpecialValueText("自动（按服务商）")
        self.model_context.setValue(0)
        form.addRow("上下文窗口", self.model_context)
        self.model_enabled = QCheckBox("启用")
        self.model_enabled.setChecked(True)
        form.addRow("", self.model_enabled)
        self.model_vision = QCheckBox("支持图片输入（多模态）")
        self.model_vision.setToolTip(
            "勾选后，对话里的图片附件会以 base64 直接发给该模型。"
            "OpenAI / Anthropic / Gemini 默认支持；DeepSeek 文本模型不支持，"
            "若用的是自建或第三方多模态端点可手动勾选。"
        )
        form.addRow("", self.model_vision)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        save = QPushButton("保存")
        save.clicked.connect(self._save_model)
        buttons.addWidget(save)
        test = QPushButton("测试模型")
        test.clicked.connect(lambda: self._test_model(False))
        buttons.addWidget(test)
        test_tools = QPushButton("测试工具调用")
        test_tools.clicked.connect(lambda: self._test_model(True))
        buttons.addWidget(test_tools)
        default = QPushButton("设为默认")
        default.clicked.connect(self._set_default_model)
        buttons.addWidget(default)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.model_status = QLabel()
        self.model_status.setWordWrap(True)
        layout.addWidget(self.model_status)
        layout.addStretch(1)
        return page

    def _reload_model_list(self) -> None:
        current = self.model_list.currentData() if hasattr(self, "model_list") else None
        self.model_list.blockSignals(True)
        self.model_list.clear()
        for config in self.settings.model_configs:
            self.model_list.addItem(f"{config.name} · {config.provider}/{config.model}", config.id)
        self.model_list.blockSignals(False)
        if current:
            index = self.model_list.findData(current)
            if index >= 0:
                self.model_list.setCurrentIndex(index)

    def _current_model(self) -> ModelConfig | None:
        config_id = self.model_list.currentData()
        return next((c for c in self.settings.model_configs if c.id == config_id), None)

    def _load_model_config(self) -> None:
        config = self._current_model()
        if config is None:
            return
        self.model_name.setText(config.name)
        self.model_provider.setCurrentText(config.provider)
        self.model_id.setText(config.model)
        self.model_base.setText(config.base_url)
        self.model_key.clear()
        self.model_key.setPlaceholderText(
            "已保存密钥（留空不修改）" if self.credentials.get_secret(api_key_name(config.id)) else "填写 API 密钥"
        )
        self.model_timeout.setValue(config.timeout_s)
        self.model_tokens.setValue(config.max_output_tokens)
        self.model_context.setValue(config.context_window)
        self.model_enabled.setChecked(config.enabled)
        self.model_vision.setChecked(config.vision_enabled)
        self.model_status.setText(
            f"最近测试：{config.last_test or '未测试'}　{config.last_test_result or ''}"
            f"　上下文：{config.context_window:,} tokens"
            f"　图片：{'支持' if config.vision_enabled else '不支持'}"
        )

    def _add_model(self) -> None:
        config = ModelConfig(
            id=f"model-{utcnow()}-{len(self.settings.model_configs)}",
            name="新配置",
            provider="deepseek",
            model="deepseek-flash",
        )
        self.settings.model_configs.append(config)
        self._reload_model_list()
        self.model_list.setCurrentIndex(self.model_list.count() - 1)
        self._load_model_config()

    def _remove_model(self) -> None:
        config = self._current_model()
        if config is None:
            return
        self.settings.model_configs = [c for c in self.settings.model_configs if c.id != config.id]
        self.credentials.delete_secret(api_key_name(config.id))
        self._reload_model_list()
        self.settings.save()

    def _save_model(self) -> None:
        config = self._current_model()
        if config is None:
            return
        config.name = self.model_name.text().strip() or "未命名"
        config.provider = self.model_provider.currentText()
        config.model = self.model_id.text().strip()
        config.base_url = self.model_base.text().strip()
        config.timeout_s = self.model_timeout.value()
        config.max_output_tokens = self.model_tokens.value()
        config.context_window = self.model_context.value()
        if config.context_window <= 0 and config.provider == "deepseek":
            config.context_window = 1_000_000
        config.supports_thinking = config.provider == "deepseek"
        config.supports_vision = self.model_vision.isChecked()
        config.enabled = self.model_enabled.isChecked()
        key = self.model_key.text().strip()
        if key:
            self.credentials.set_secret(api_key_name(config.id), key)
            self.model_key.clear()
        self.settings.save()
        self._reload_model_list()
        self.model_status.setText("已保存。")

    def _set_default_model(self) -> None:
        config = self._current_model()
        if config:
            self.settings.default_model_config_id = config.id
            self.settings.save()
            self.model_status.setText(f"已设默认：{config.name}")

    def _test_model(self, tool_test: bool) -> None:
        config = self._current_model()
        if config is None:
            return
        key = self.credentials.get_secret(api_key_name(config.id)) or ""
        if not key:
            QMessageBox.information(self, "测试", "请先填写并保存 API 密钥。")
            return
        self.model_status.setText("正在测试…")
        provider = create_model_provider(config, key)

        async def run():
            return await provider.test(tool_test=tool_test)

        def done(result):
            config.last_test = utcnow()
            config.last_test_result = result.message
            self.settings.save()
            self.model_status.setText(f"{result.message}　{result.detail}")

        self.bridge.submit(run(), on_done=done, on_error=lambda exc: self.model_status.setText(f"测试失败：{exc}"))

    # -- search -----------------------------------------------------------
    def _search_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        row = QHBoxLayout()
        self.search_list = QComboBox()
        self._reload_search_list()
        self.search_list.currentIndexChanged.connect(self._load_search_config)
        row.addWidget(QLabel("配置"))
        row.addWidget(self.search_list, 1)
        add = QPushButton("新增")
        add.clicked.connect(self._add_search)
        row.addWidget(add)
        layout.addLayout(row)
        form = QFormLayout()
        self.search_name = QLineEdit()
        form.addRow("配置名称", self.search_name)
        self.search_provider = QComboBox()
        self.search_provider.addItems(["deepseek", "tavily", "brave"])
        form.addRow("服务商", self.search_provider)
        self.search_base = QLineEdit()
        self.search_base.setPlaceholderText("留空使用官方端点；DeepSeek 官方为 https://api.deepseek.com")
        form.addRow("端点", self.search_base)
        self.search_key = QLineEdit()
        self.search_key.setEchoMode(QLineEdit.Password)
        form.addRow("API 密钥", self.search_key)
        self.search_count = QSpinBox()
        self.search_count.setRange(1, 20)
        self.search_count.setValue(5)
        form.addRow("每次结果数", self.search_count)
        self.search_timeout = QDoubleSpinBox()
        self.search_timeout.setRange(5, 120)
        self.search_timeout.setValue(30)
        form.addRow("超时（秒）", self.search_timeout)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        save = QPushButton("保存")
        save.clicked.connect(self._save_search)
        buttons.addWidget(save)
        test = QPushButton("测试搜索")
        test.clicked.connect(self._test_search)
        buttons.addWidget(test)
        default = QPushButton("设为默认")
        default.clicked.connect(self._set_default_search)
        buttons.addWidget(default)
        buttons.addStretch(1)
        layout.addLayout(buttons)
        self.search_status = QLabel()
        self.search_status.setWordWrap(True)
        layout.addWidget(self.search_status)
        self.search_results = QTextBrowser()
        layout.addWidget(self.search_results, 1)
        return page

    def _reload_search_list(self) -> None:
        self.search_list.blockSignals(True)
        self.search_list.clear()
        for config in self.settings.search_configs:
            self.search_list.addItem(f"{config.name} · {config.provider}", config.id)
        self.search_list.blockSignals(False)

    def _current_search(self) -> SearchConfig | None:
        config_id = self.search_list.currentData()
        return next((c for c in self.settings.search_configs if c.id == config_id), None)

    def _load_search_config(self) -> None:
        config = self._current_search()
        if config is None:
            return
        self.search_name.setText(config.name)
        self.search_provider.setCurrentText(config.provider)
        self.search_base.setText(config.base_url)
        self.search_key.clear()
        if config.provider == "deepseek":
            placeholder = "可留空并复用 DeepSeek 模型密钥"
        elif self.credentials.get_secret(api_key_name(config.id)):
            placeholder = "已保存密钥（留空不修改）"
        else:
            placeholder = "填写 API 密钥"
        self.search_key.setPlaceholderText(placeholder)
        self.search_count.setValue(config.max_results)
        self.search_timeout.setValue(config.timeout_s)
        self.search_status.setText(f"最近测试：{config.last_test or '未测试'}　{config.last_test_result or ''}")

    def _add_search(self) -> None:
        config = SearchConfig(
            id=f"search-{utcnow()}-{len(self.settings.search_configs)}",
            name="新搜索",
            provider="tavily",
        )
        self.settings.search_configs.append(config)
        self._reload_search_list()
        self.search_list.setCurrentIndex(self.search_list.count() - 1)
        self._load_search_config()

    def _save_search(self) -> None:
        config = self._current_search()
        if config is None:
            return
        config.name = self.search_name.text().strip() or "搜索"
        config.provider = self.search_provider.currentText()
        config.base_url = self.search_base.text().strip()
        config.max_results = self.search_count.value()
        config.timeout_s = self.search_timeout.value()
        key = self.search_key.text().strip()
        if key:
            self.credentials.set_secret(api_key_name(config.id), key)
            self.search_key.clear()
        self.settings.save()
        self._reload_search_list()
        self.search_status.setText("已保存。")

    def _set_default_search(self) -> None:
        config = self._current_search()
        if config:
            self.settings.default_search_config_id = config.id
            self.settings.save()
            self.search_status.setText(f"已设默认：{config.name}")

    def _test_search(self) -> None:
        config = self._current_search()
        if config is None:
            return
        key = self.credentials.get_secret(api_key_name(config.id)) or ""
        service = SearchService(config.provider, key, config.max_results, config.timeout_s)
        self.search_status.setText("正在测试搜索…")

        async def run():
            return await service.search("Gaussian 16 frequency calculation", 3)

        def done(results: list[SearchResult]):
            config.last_test = utcnow()
            config.last_test_result = f"{len(results)} 条结果"
            self.settings.save()
            self.search_status.setText(f"搜索测试通过（{len(results)} 条）")
            self.search_results.setHtml(
                "<br>".join(
                    f"<b>{r.title}</b><br><a href='{r.url}'>{r.url}</a><br>{r.snippet[:200]}<hr>" for r in results
                )
                or "没有结果"
            )

        self.bridge.submit(run(), on_done=done, on_error=lambda exc: self.search_status.setText(f"失败：{exc}"))

    # -- external programs ------------------------------------------------
    def _external_page(self) -> QWidget:
        from ..multiwfn import locator

        page = QWidget()
        layout = QVBoxLayout(page)
        self.multiwfn_check = QCheckBox("启用 Multiwfn（本机波函数分析：分子轨道 / QTAIM / 原子电荷）")
        self.multiwfn_check.setChecked(bool(self.settings.multiwfn.enabled))
        self.multiwfn_check.toggled.connect(self._save_multiwfn)
        layout.addWidget(self.multiwfn_check)

        path_row = QHBoxLayout()
        self.multiwfn_path = QLineEdit(self.settings.multiwfn.exe_path)
        self.multiwfn_path.setPlaceholderText(r"例如 C:\Multiwfn\Multiwfn.exe")
        self.multiwfn_path.editingFinished.connect(self._save_multiwfn)
        path_row.addWidget(self.multiwfn_path, 1)
        browse = QPushButton("浏览…")
        browse.clicked.connect(self._browse_multiwfn)
        path_row.addWidget(browse)
        layout.addLayout(path_row)

        form = QFormLayout()
        self.multiwfn_threads = QSpinBox()
        self.multiwfn_threads.setRange(1, 128)
        self.multiwfn_threads.setValue(max(1, int(self.settings.multiwfn.nthreads)))
        self.multiwfn_threads.valueChanged.connect(self._save_multiwfn)
        form.addRow("线程数", self.multiwfn_threads)
        self.multiwfn_quality = QComboBox()
        for value, label in (("low", "低（约 12.5 万点）"), ("medium", "中（约 51 万点）"), ("high", "高（约 173 万点）")):
            self.multiwfn_quality.addItem(label, value)
        self.multiwfn_quality.setCurrentIndex(
            max(0, self.multiwfn_quality.findData(self.settings.multiwfn.quality))
        )
        self.multiwfn_quality.currentIndexChanged.connect(self._save_multiwfn)
        form.addRow("默认网格质量", self.multiwfn_quality)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        test = QPushButton("测试")
        test.clicked.connect(self._test_multiwfn)
        buttons.addWidget(test)
        site = QPushButton("打开官网")
        site.clicked.connect(self._open_multiwfn_site)
        buttons.addWidget(site)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.multiwfn_status = QLabel("")
        self.multiwfn_status.setWordWrap(True)
        layout.addWidget(self.multiwfn_status)

        licence = QLabel(
            "Multiwfn 是第三方免费程序，本软件不随包分发：请从官网下载后在上面的路径里指向 Multiwfn.exe"
            "（发行包需完整解压，同目录必须有 libiomp5md.dll）。\n\n"
            + locator.CITATION_TEXT
            + "\n（要求写在正文，而不是补充材料。）"
        )
        licence.setWordWrap(True)
        licence.setStyleSheet("color:#8b949e;")
        layout.addWidget(licence)
        layout.addStretch(1)
        self.refresh_multiwfn()
        return page

    def refresh_multiwfn(self) -> None:
        if not hasattr(self, "multiwfn_status"):
            return
        from ..multiwfn import locator

        info = locator.probe(self.settings.multiwfn)
        if info.usable:
            self.multiwfn_status.setText(
                f"可用：Multiwfn {info.version}（{info.exe_path}，{info.nthreads} 线程）"
            )
            self.multiwfn_status.setStyleSheet("color:#3fb950;")
        else:
            self.multiwfn_status.setText(f"{locator.UNAVAILABLE_TEXT}\n原因：{info.detail or info.error}")
            self.multiwfn_status.setStyleSheet("color:#f85149;")

    def _save_multiwfn(self) -> None:
        config = self.settings.multiwfn
        config.enabled = self.multiwfn_check.isChecked()
        config.exe_path = self.multiwfn_path.text().strip()
        config.nthreads = int(self.multiwfn_threads.value())
        config.quality = str(self.multiwfn_quality.currentData() or "medium")
        config.probe_cache = {}
        self.settings.save()
        self.refresh_multiwfn()

    def _browse_multiwfn(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "选择 Multiwfn.exe", "", "可执行文件 (*.exe);;所有文件 (*)")
        if not path:
            return
        self.multiwfn_path.setText(path)
        if not self.multiwfn_check.isChecked():
            self.multiwfn_check.setChecked(True)
        self._save_multiwfn()

    def _test_multiwfn(self) -> None:
        from ..multiwfn import locator

        self._save_multiwfn()
        info = locator.probe(self.settings.multiwfn, use_cache=False)
        self.settings.save()
        if info.usable:
            self.multiwfn_status.setText(
                f"测试通过：Multiwfn {info.version} · DLL 已就绪 · {info.nthreads} 线程"
                f"（探测 {info.probe_seconds:.1f} s）"
            )
            self.multiwfn_status.setStyleSheet("color:#3fb950;")
        else:
            self.multiwfn_status.setText(f"{locator.UNAVAILABLE_TEXT}\n原因：{info.detail or info.error}")
            self.multiwfn_status.setStyleSheet("color:#f85149;")

    def _open_multiwfn_site(self) -> None:
        from PySide6.QtCore import QUrl
        from PySide6.QtGui import QDesktopServices

        from ..multiwfn import locator

        QDesktopServices.openUrl(QUrl(locator.OFFICIAL_SITE))

    # -- extensions -------------------------------------------------------
    def _agent_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.max_rounds_spin = QSpinBox()
        self.max_rounds_spin.setRange(1, 1000)
        self.max_rounds_spin.setValue(max(1, int(self.settings.agent_max_tool_rounds)))
        self.max_rounds_spin.setToolTip("一次提问里 Agent 最多连续调用多少轮工具；默认 100。")
        form.addRow("单轮最大工具调用次数", self.max_rounds_spin)
        self.compact_ratio_spin = QSpinBox()
        self.compact_ratio_spin.setRange(20, 95)
        self.compact_ratio_spin.setSuffix(" %")
        self.compact_ratio_spin.setValue(int(round(self.settings.auto_compact_ratio * 100)))
        self.compact_ratio_spin.setToolTip("上下文用到该比例时自动压缩较早的对话；默认 50%。")
        form.addRow("自动压缩阈值", self.compact_ratio_spin)
        self.allow_python_check = QCheckBox("允许 Agent 运行 Python 绘图脚本（run_python）")
        self.allow_python_check.setChecked(bool(self.settings.allow_agent_python))
        self.allow_python_check.setToolTip(
            "开启后 Agent 可以在项目目录里运行 matplotlib 脚本画多面板图；\n"
            "脚本在独立进程中运行、限时、不能联网或调用系统命令。关闭后只能用 plot_chart。"
        )
        form.addRow("绘图脚本", self.allow_python_check)
        layout.addLayout(form)
        hint = QLabel(
            "工具上限默认 100，调大可以让 Agent 连续完成更多步骤；到达上限会追加提示而不是静默停止。"
            "自动压缩阈值默认 50%：上下文用到该比例时，引擎会自动把较早的轮次摘要掉，"
            "只保留摘要与最近消息，长任务不会因窗口耗尽而中断。"
            "绘图：plot_chart 用声明式参数直接出图（折线/散点/柱状），图片保存到项目 plots/ 并显示在对话里；"
            "run_python 用于需要自己算派生量或多面板排版的场景。保存后下一轮回答生效。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8b949e;")
        layout.addWidget(hint)
        self.agent_status = QLabel("")
        self.agent_status.setStyleSheet("color:#8b949e;")
        layout.addWidget(self.agent_status)
        row = QHBoxLayout()
        save = QPushButton("保存")
        save.clicked.connect(self._save_agent_settings)
        row.addWidget(save)
        row.addStretch(1)
        layout.addLayout(row)
        layout.addStretch(1)
        return page

    def _save_agent_settings(self) -> None:
        self.settings.agent_max_tool_rounds = max(1, self.max_rounds_spin.value())
        self.settings.auto_compact_ratio = self.compact_ratio_spin.value() / 100.0
        self.settings.allow_agent_python = self.allow_python_check.isChecked()
        self.settings.save()
        self.agent_status.setText(
            f"已保存：单轮最多 {self.settings.agent_max_tool_rounds} 次工具调用；"
            f"上下文用到 {self.settings.auto_compact_ratio:.0%} 时自动压缩；"
            f"绘图脚本{'启用' if self.settings.allow_agent_python else '禁用'}。"
        )

    def _billing_page(self) -> QWidget:
        from PySide6.QtWidgets import QDoubleSpinBox

        page = QWidget()
        layout = QVBoxLayout(page)
        self.billing_account_label = QLabel("")
        self.billing_account_label.setStyleSheet("font-weight:600;")
        layout.addWidget(self.billing_account_label)

        form = QFormLayout()
        self.billing_limit_spin = QDoubleSpinBox()
        self.billing_limit_spin.setRange(0.0, 1_000_000.0)
        self.billing_limit_spin.setDecimals(2)
        self.billing_limit_spin.setSuffix(" 元")
        self.billing_limit_spin.setToolTip("限额是管理账号可用的机时费额度；0 表示不设限额。")
        form.addRow("机时费限额", self.billing_limit_spin)
        self.billing_alert_spin = QDoubleSpinBox()
        self.billing_alert_spin.setRange(0.0, 1_000_000.0)
        self.billing_alert_spin.setDecimals(2)
        self.billing_alert_spin.setSuffix(" 元")
        self.billing_alert_spin.setToolTip("余额低于该值时，下次打开应用到该值以下会弹出充值提醒；0 表示只在余额用完时提醒。")
        form.addRow("低余额提醒阈值", self.billing_alert_spin)
        layout.addLayout(form)

        buttons = QHBoxLayout()
        save = QPushButton("保存限额")
        save.clicked.connect(self._save_billing_limit)
        buttons.addWidget(save)
        cancel = QPushButton("取消限额")
        cancel.setToolTip("清除限额，只继续统计已用金额")
        cancel.clicked.connect(self._cancel_billing_limit)
        buttons.addWidget(cancel)
        reset = QPushButton("清零已用金额")
        reset.setToolTip("充值后把已用金额清零（限额保留）")
        reset.clicked.connect(self._reset_billing_spent)
        buttons.addWidget(reset)
        buttons.addStretch(1)
        layout.addLayout(buttons)

        self.billing_summary = QLabel("")
        self.billing_summary.setWordWrap(True)
        layout.addWidget(self.billing_summary)

        self.billing_table = QTableWidget(0, 7)
        self.billing_table.setHorizontalHeaderLabels(
            ["任务", "机时费（元）", "计费核数", "分区", "QOS", "运行时长", "时间"]
        )
        self.billing_table.setSelectionBehavior(QTableWidget.SelectRows)
        self.billing_table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.billing_table.horizontalHeader().setStretchLastSection(True)
        for column, width in enumerate((180, 110, 90, 130, 80, 100)):
            self.billing_table.setColumnWidth(column, width)
        self.billing_table.verticalHeader().setDefaultSectionSize(26)
        layout.addWidget(self.billing_table, 1)

        hint = QLabel(
            "计费口径按北京大学高性能计算平台公布的收费标准估算："
            "CPU 机时 = MAX(核心数, ⌈内存 / 每核心平均内存⌉) × 运行时长 × 单价，"
            "单价随节点类型（普通/胖节点）与 QOS 变化，结果保留到 0.01 元。"
            "任务结束时用调度器返回的运行时长自动记账；没有运行时长的任务不计费。"
            "本模块只在本机记账，不能代替平台账单。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8b949e;")
        layout.addWidget(hint)
        self.billing_status_label = QLabel("")
        self.billing_status_label.setStyleSheet("color:#79c0ff;")
        layout.addWidget(self.billing_status_label)
        self.refresh_billing()
        return page

    # -- billing ----------------------------------------------------------
    def _billing_identity(self) -> tuple[str, str]:
        cluster_id = self.settings.last_cluster_id
        username = self.username_input.text().strip() or self.settings.remembered_username
        return cluster_id, username

    def refresh_billing(self) -> None:
        if not hasattr(self, "billing_table"):
            return
        from .. import billing as billing_module

        cluster_id, username = self._billing_identity()
        report = billing_module.account_report(self.settings, cluster_id, username)
        self.billing_account_label.setText(
            f"机时费：{cluster_id} / {username or '未填写上机账号'}"
            "（切换集群或修改上机账号后自动对应）"
        )
        self.billing_limit_spin.blockSignals(True)
        self.billing_limit_spin.setValue(float(report["limit"]))
        self.billing_limit_spin.blockSignals(False)
        self.billing_alert_spin.blockSignals(True)
        self.billing_alert_spin.setValue(float(report["alert_below"]))
        self.billing_alert_spin.blockSignals(False)
        if report["has_limit"]:
            left = float(report["remaining"] or 0.0)
            tone = "#ff7b72" if left <= 0 else "#e3b341" if report["alert_below"] and left < report["alert_below"] else "#7ee787"
            self.billing_summary.setText(
                f"限额 {report['limit']:.2f} 元　已用 {report['spent']:.2f} 元　"
                f"<span style='color:{tone}'>余额 {left:.2f} 元</span>"
                + ("（已用完，请充值）" if left <= 0 else "")
            )
        else:
            self.billing_summary.setText(f"未设置限额　已累计 {report['spent']:.2f} 元")
        entries = report["entries"]
        self.billing_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            values = [
                str(entry.get("name") or entry.get("run_id") or "—"),
                f"{float(entry.get('cost', 0.0)):.2f}",
                str(entry.get("billing_cores", 0)),
                str(entry.get("partition") or "—"),
                str(entry.get("qos") or "—"),
                f"{int(entry.get('seconds', 0))} 秒",
                str(entry.get("at", "")).replace("T", " ")[:19],
            ]
            for column, value in enumerate(values):
                self.billing_table.setItem(row, column, QTableWidgetItem(value))

    def _save_billing_limit(self) -> None:
        from .. import billing as billing_module

        cluster_id, username = self._billing_identity()
        limit = float(self.billing_limit_spin.value())
        alert = float(self.billing_alert_spin.value())
        if limit <= 0:
            billing_module.cancel_limit(self.settings, cluster_id, username)
            message = "已取消限额（继续统计已用金额）。"
        else:
            billing_module.set_limit(
                self.settings, cluster_id, username, limit, alert_below=alert
            )
            message = f"已保存限额 {limit:.2f} 元，提醒阈值 {alert:.2f} 元。"
        self.refresh_billing()
        self.billing_status_label.setText(message)

    def _cancel_billing_limit(self) -> None:
        from .. import billing as billing_module

        cluster_id, username = self._billing_identity()
        billing_module.cancel_limit(self.settings, cluster_id, username)
        self.refresh_billing()
        self.billing_status_label.setText("已取消限额。")

    def _reset_billing_spent(self) -> None:
        from .. import billing as billing_module

        cluster_id, username = self._billing_identity()
        billing_module.reset_spent(self.settings, cluster_id, username)
        self.refresh_billing()
        self.billing_status_label.setText("已把已用金额清零（限额与历史明细保留）。")

    def _extensions_page(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        from ..agent import skills as skills_module

        grouped: dict[str, list] = {}
        for entry in skills_module.SKILLS:
            grouped.setdefault(entry.category or "核心", []).append(entry)
        blocks = []
        for category, entries in grouped.items():
            items = "".join(
                f"<li><b>{entry.name}</b>（{entry.id}）：{entry.description}</li>" for entry in entries
            )
            blocks.append(f"<h3>{category}</h3><ul>{items}</ul>")
        layout.addWidget(
            QTextBrowser(
                html=(
                    f"<h3>内置技能（共 {len(skills_module.SKILLS)} 个）</h3>"
                    "<p>技能随程序内置，对话中按需加载：Agent 用 list_skills 查看目录、read_skill 读取正文。"
                    "技能库源文件位于仓库 skills/ 目录（SKILL.md + manifest.json）。</p>"
                    + "".join(blocks)
                    + "<h3>集群模板</h3>"
                    "<p>未名一号 / 未名生科一号 / 未名二号 / 未名教学二号。分区、QoS 与计费账户需按本人账号权限确认；"
                    "未验证的集群会标为“待联调”。</p>"
                    "<h3>扩展边界</h3>"
                    "<p>程序插件通过带版本的独立进程接口接收结构化请求；出错只终止当前调用，保留任务状态。"
                    "技能清单声明版本、输入、适用体系、所需工具、资源范围和结果判据。</p>"
                    "<h3>离线测试</h3>"
                    "<p>“本地虚拟集群”实现了 SSH 认证、SFTP、Slurm 与 Gaussian 输出模拟，可在无校园网时演示完整流程。"
                    "真实联调仍需本人 OTP 登录。</p>"
                )
            )
        )
        return page

    # -- refresh ----------------------------------------------------------
    def refresh(self) -> None:
        self.username_input.setText(self.settings.remembered_username)
        index = self.cluster_combo.findData(self.settings.last_cluster_id)
        if index >= 0:
            self.cluster_combo.setCurrentIndex(index)
        self.virtual_check.setChecked(self.settings.virtual_mode)
        self.max_rounds_spin.setValue(max(1, int(self.settings.agent_max_tool_rounds)))
        self.compact_ratio_spin.setValue(int(round(self.settings.auto_compact_ratio * 100)))
        self.allow_python_check.setChecked(bool(self.settings.allow_agent_python))
        self._refresh_connection_labels()
        self.refresh_password_state()
        self.refresh_preference()
        self.refresh_billing()
        self._reload_model_list()
        self._reload_search_list()
        if self.model_list.count():
            self.model_list.setCurrentIndex(0)
            self._load_model_config()
        if self.search_list.count():
            self.search_list.setCurrentIndex(0)
            self._load_search_config()
        env = self.service.cached_environment(self.settings.last_cluster_id, self.settings.remembered_username)
        if env:
            self.env_summary.setHtml(
                f"<b>当前 Gaussian</b>：{env.source} {env.version}<br>g16root：{env.root}<br>"
                f"激活：{env.activation_command() or '—'}"
            )
