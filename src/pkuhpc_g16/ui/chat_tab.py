"""Project chat tab: conversations, tool progress, approval cards."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..agent import attachments as attachments_module
from ..agent.engine import AgentEngine
from ..domain.models import ChatMessage, Conversation, utcnow
from ..gaussian.gjf import parse_structure
from ..workflows.service import WorkflowService
from .widgets import (
    CollapsibleText,
    HandoffCard,
    ImageCard,
    MessageCard,
    ToolCallCard,
    section_title,
)

THINKING_OPTIONS = [
    ("自动（模型默认）", "auto"),
    ("关闭思考", "off"),
    ("低", "low"),
    ("中", "medium"),
    ("高", "high"),
    ("最高", "max"),
]


class ChatSignals(QObject):
    event = Signal(str, object)


class ChatTab(QWidget):
    status_message = Signal(str)
    ui_action = Signal(str, object)
    preference_changed = Signal(object)

    def __init__(self, bridge, settings, service: WorkflowService, engine: AgentEngine, manager=None, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.service = service
        self.engine = engine
        self.manager = manager
        self.signals = ChatSignals(self)
        self.signals.event.connect(self._on_engine_event)
        self.current_conversation: Conversation | None = None
        self._all_conversations: list[Conversation] = []
        self._context_pack = None
        self._busy = False
        self._send_call_id = ""
        self._active_turn: int | None = None
        self._finished_unseen = False
        self._unseen_output = False
        self._pending_attachments: list = []
        self._shut = False
        self._pending_scroll = (False, 0)
        self._scroll_timer = QTimer(self)
        self._scroll_timer.setSingleShot(True)
        self._scroll_timer.setInterval(0)
        self._scroll_timer.timeout.connect(self._apply_pending_scroll)
        self._draft_timer = QTimer(self)
        self._draft_timer.setSingleShot(True)
        self._draft_timer.setInterval(600)
        self._draft_timer.timeout.connect(self._save_draft)
        self._build()
        self.set_service(service, engine)

    def _build(self) -> None:
        outer = QVBoxLayout(self)
        splitter = QSplitter(Qt.Horizontal)
        outer.addWidget(splitter)

        left = QWidget()
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 6, 0)
        left_layout.addWidget(section_title("会话"))
        self.conversation_filter = QLineEdit()
        self.conversation_filter.setPlaceholderText("搜索会话标题")
        self.conversation_filter.textChanged.connect(self._filter_conversations)
        left_layout.addWidget(self.conversation_filter)
        self.conversation_list = QListWidget()
        self.conversation_list.itemClicked.connect(self._select_conversation)
        self.conversation_list.itemDoubleClicked.connect(self._rename_conversation)
        self.conversation_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.conversation_list.customContextMenuRequested.connect(self._conversation_menu)
        left_layout.addWidget(self.conversation_list, 1)
        new_button = QPushButton("新建会话")
        new_button.clicked.connect(self._new_conversation)
        left_layout.addWidget(new_button)
        left.setMaximumWidth(250)
        splitter.addWidget(left)

        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(6, 0, 6, 0)
        header = QHBoxLayout()
        self.session_title = QLabel("新对话")
        self.session_title.setStyleSheet("font-size:15px; font-weight:600;")
        header.addWidget(self.session_title)
        header.addStretch(1)
        self.context_label = QLabel("上下文 —")
        self.context_label.setStyleSheet("color:#8b949e; font-size:11px;")
        header.addWidget(self.context_label)
        self.context_button = QPushButton("上下文…")
        self.context_button.clicked.connect(self._show_context_dialog)
        header.addWidget(self.context_button)
        center_layout.addLayout(header)
        self.context_bar = QProgressBar()
        self.context_bar.setRange(0, 1000)
        self.context_bar.setValue(0)
        self.context_bar.setFixedHeight(6)
        self.context_bar.setTextVisible(False)
        self.context_bar.setStyleSheet("QProgressBar { background:#21262d; border:none; } QProgressBar::chunk { background:#4c8bf5; }")
        center_layout.addWidget(self.context_bar)

        self.turn_bar = QFrame()
        self.turn_bar.setObjectName("turnBar")
        self.turn_bar.setStyleSheet(
            "QFrame#turnBar { background:#161b22; border:1px solid #30363d; border-radius:8px; }"
            "QLabel#turnQuestion { color:#e6edf3; font-size:13px; }"
        )
        turn_layout = QVBoxLayout(self.turn_bar)
        turn_layout.setContentsMargins(10, 6, 10, 8)
        turn_row = QHBoxLayout()
        self.turn_counter = QLabel("当前提问")
        self.turn_counter.setStyleSheet("color:#8b949e; font-size:11px;")
        turn_row.addWidget(self.turn_counter)
        turn_row.addStretch(1)
        self.turn_combo = QComboBox()
        self.turn_combo.setMinimumWidth(200)
        self.turn_combo.currentIndexChanged.connect(self._jump_to_turn)
        turn_row.addWidget(self.turn_combo)
        self.turn_latest = QPushButton("回到最新")
        self.turn_latest.clicked.connect(self._goto_latest_turn)
        turn_row.addWidget(self.turn_latest)
        self.history_check = QCheckBox("全部历史")
        self.history_check.toggled.connect(lambda _on: self._render_messages(force_scroll=True))
        turn_row.addWidget(self.history_check)
        turn_layout.addLayout(turn_row)
        self.turn_question = QLabel("")
        self.turn_question.setObjectName("turnQuestion")
        self.turn_question.setWordWrap(True)
        self.turn_question.setTextFormat(Qt.MarkdownText)
        self.turn_question.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.LinksAccessibleByMouse
        )
        turn_layout.addWidget(self.turn_question)
        self.turn_attachments = QLabel("")
        self.turn_attachments.setStyleSheet("color:#8b949e; font-size:11px;")
        self.turn_attachments.setWordWrap(True)
        self.turn_attachments.hide()
        turn_layout.addWidget(self.turn_attachments)
        center_layout.addWidget(self.turn_bar)

        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.NoFrame)
        self.message_host = QWidget()
        self.message_layout = QVBoxLayout(self.message_host)
        self.scroll.setWidget(self.message_host)
        self.jump_button = QPushButton("查看运行完成结果 ↓", self.scroll.viewport())
        self.jump_button.setStyleSheet(
            "QPushButton { background:#238636; color:white; border:none; border-radius:12px; "
            "padding:6px 14px; font-size:12px; }"
            "QPushButton:hover { background:#2ea043; }"
        )
        self.jump_button.clicked.connect(self._jump_to_latest_output)
        self.jump_button.hide()
        self.scroll.verticalScrollBar().valueChanged.connect(self._on_scroll_changed)
        self.scroll.verticalScrollBar().rangeChanged.connect(
            lambda _minimum, _maximum: self._refresh_jump_button()
        )
        self.scroll.viewport().installEventFilter(self)
        center_layout.addWidget(self.scroll, 1)

        self.tool_activity = QLabel("")
        self.tool_activity.setStyleSheet("color:#79c0ff; font-size:12px;")
        self.tool_activity.hide()
        center_layout.addWidget(self.tool_activity)

        controls = QHBoxLayout()
        self.model_combo = QComboBox()
        self.model_combo.addItem("本地规则助手（离线）", "")
        for config in self.settings.model_configs:
            if config.enabled:
                label = f"{config.name} · {config.model}"
                if config.vision_enabled:
                    label += " · 可读图"
                self.model_combo.addItem(label, config.id)
        # Long model names must not push the whole window minimum width past a laptop screen.
        self.model_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.model_combo.setMinimumContentsLength(18)
        self.model_combo.currentIndexChanged.connect(self._model_changed)
        self.thinking_combo = QComboBox()
        self.thinking_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.thinking_combo.setMinimumContentsLength(8)
        for label, value in THINKING_OPTIONS:
            self.thinking_combo.addItem(label, value)
        self.thinking_combo.currentIndexChanged.connect(self._thinking_changed)
        self.search_check = QCheckBox("联网搜索")
        self.search_check.toggled.connect(self._toggle_search)
        self.autonomy_combo = QComboBox()
        self.autonomy_combo.addItem("权限：手动运行", "manual")
        self.autonomy_combo.addItem("权限：全自动运行", "auto")
        self.autonomy_combo.setToolTip(
            "手动：提交前必须由你批准，Agent 不会自行轮询作业；\n"
            "全自动：直接提交、自行确认取消，最多每 10 分钟检查一次状态并在任务结束后继续后续工作。"
        )
        self.autonomy_combo.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.autonomy_combo.setMinimumContentsLength(10)
        self.autonomy_combo.currentIndexChanged.connect(self._autonomy_changed)
        self.attach_button = QPushButton("引用结构")
        self.attach_button.clicked.connect(self._attach_structure)
        self.attach_files_button = QPushButton("附件…")
        self.attach_files_button.setToolTip(
            "添加文本、日志、GJF、图片或 PDF 作为本轮提问的附件；支持视觉的模型会直接读图"
        )
        self.attach_files_button.clicked.connect(self._pick_attachments)
        self.preference_button = QPushButton("计算偏好…")
        self.preference_button.setToolTip("单任务最大核数、节点类型（普通/胖节点）与 QOS；与“连接与设置”同步")
        self.preference_button.clicked.connect(self._edit_preference)
        controls.addWidget(QLabel("模型"))
        controls.addWidget(self.model_combo, 2)
        controls.addWidget(QLabel("思考"))
        controls.addWidget(self.thinking_combo, 1)
        controls.addWidget(self.search_check)
        controls.addWidget(self.autonomy_combo)
        controls.addWidget(self.preference_button)
        controls.addWidget(self.attach_button)
        controls.addWidget(self.attach_files_button)
        center_layout.addLayout(controls)
        self.refresh_preference()

        self.attachment_box = QWidget()
        attachment_layout = QVBoxLayout(self.attachment_box)
        attachment_layout.setContentsMargins(0, 0, 0, 0)
        self.attachment_list = QListWidget()
        self.attachment_list.setMaximumHeight(76)
        self.attachment_list.setToolTip("这些附件会随下一条消息发送；双击可移除")
        self.attachment_list.itemDoubleClicked.connect(lambda _item: self._remove_selected_attachment())
        attachment_layout.addWidget(self.attachment_list)
        attachment_row = QHBoxLayout()
        self.attachment_hint = QLabel("")
        self.attachment_hint.setStyleSheet("color:#8b949e; font-size:11px;")
        attachment_row.addWidget(self.attachment_hint, 1)
        remove_attachment = QPushButton("移除选中")
        remove_attachment.clicked.connect(self._remove_selected_attachment)
        attachment_row.addWidget(remove_attachment)
        attachment_layout.addLayout(attachment_row)
        self.attachment_box.hide()
        center_layout.addWidget(self.attachment_box)

        self.input = QPlainTextEdit()
        self.input.setPlaceholderText(
            "例如：比较正丁烷反式和邻位构象的自由能，B3LYP/6-31G(d)，4 核 8GB。"
            "Enter 发送，Shift+Enter 换行。"
        )
        self.input.setFixedHeight(84)
        self.input.installEventFilter(self)
        self.input.textChanged.connect(lambda: self._draft_timer.start())
        center_layout.addWidget(self.input)
        send_row = QHBoxLayout()
        self.status = QLabel("")
        self.status.setStyleSheet("color:#8b949e;")
        send_row.addWidget(self.status, 1)
        self.stop_button = QPushButton("停止生成")
        self.stop_button.setEnabled(False)
        self.stop_button.clicked.connect(self._stop_generation)
        send_row.addWidget(self.stop_button)
        self.send_button = QPushButton("发送")
        self.send_button.setStyleSheet("QPushButton { background:#1f6feb; color:white; padding:6px 16px; border-radius:4px; }")
        self.send_button.clicked.connect(self._send)
        send_row.addWidget(self.send_button)
        center_layout.addLayout(send_row)
        splitter.addWidget(center)

        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(6, 0, 0, 0)
        right_layout.addWidget(section_title("项目资料"))
        self.project_tree = QTreeWidget()
        self.project_tree.setHeaderLabels(["对象", "信息"])
        self.project_tree.itemDoubleClicked.connect(self._on_project_item)
        right_layout.addWidget(self.project_tree, 1)
        right.setMaximumWidth(300)
        splitter.addWidget(right)
        splitter.setSizes([200, 700, 260])

    # -- session ----------------------------------------------------------
    def set_service(self, service: WorkflowService, engine: AgentEngine) -> None:
        self.service = service
        self.engine = engine
        self.current_conversation = None
        self._shut = False
        self.refresh_models()
        self._load_conversations()
        self.refresh_project_tree()

    def shutdown(self) -> None:
        """Stop timers and cancel an in-flight turn before the project is closed."""
        self._shut = True
        for timer in (getattr(self, "_draft_timer", None), getattr(self, "_scroll_timer", None)):
            if timer is not None:
                timer.stop()
        if self._send_call_id:
            try:
                self.bridge.cancel(self._send_call_id)
            except Exception:  # noqa: BLE001 - disposal must not raise
                pass
            self._send_call_id = ""
            self._busy = False

    def _load_conversations(self, select_id: str | None = None) -> None:
        current_id = select_id or (self.current_conversation.id if self.current_conversation else None)
        self._all_conversations = self.service.store.list_conversations()
        if not self._all_conversations:
            self._all_conversations = [
                self.service.store.create_conversation("方法调研", self.settings.default_model_config_id)
            ]
        self._render_conversation_list(current_id)

    def _render_conversation_list(self, current_id: str | None = None) -> None:
        self.conversation_list.blockSignals(True)
        self.conversation_list.clear()
        needle = self.conversation_filter.text().strip().lower() if hasattr(self, "conversation_filter") else ""
        for conversation in self._all_conversations:
            if needle and needle not in conversation.title.lower():
                continue
            item = QListWidgetItem(conversation.title or "未命名会话")
            item.setData(Qt.UserRole, conversation.id)
            item.setToolTip(f"更新：{conversation.last_activity_at}")
            self.conversation_list.addItem(item)
        self.conversation_list.blockSignals(False)
        target_row = 0
        if current_id:
            for row in range(self.conversation_list.count()):
                if self.conversation_list.item(row).data(Qt.UserRole) == current_id:
                    target_row = row
                    break
        if self.conversation_list.count():
            self.conversation_list.setCurrentRow(target_row)
            self._select_conversation(self.conversation_list.item(target_row))
        else:
            self.current_conversation = None
            self._clear_messages()
            self.session_title.setText("没有匹配的会话")
            self._update_context_view()

    def _filter_conversations(self, _text: str) -> None:
        current_id = self.current_conversation.id if self.current_conversation else None
        self._render_conversation_list(current_id)

    def _conversation_menu(self, pos) -> None:
        item = self.conversation_list.itemAt(pos)
        if item is None:
            return
        conversation_id = item.data(Qt.UserRole)
        menu = QMenu(self)
        rename = menu.addAction("重命名")
        duplicate = menu.addAction("复制会话")
        export = menu.addAction("导出 Markdown…")
        clear = menu.addAction("清空消息")
        menu.addSeparator()
        delete = menu.addAction("删除会话")
        action = menu.exec(self.conversation_list.mapToGlobal(pos))
        if action is rename:
            self._rename_conversation(item)
        elif action is duplicate:
            copy = self.service.store.duplicate_conversation(conversation_id)
            self._load_conversations(copy.id)
        elif action is export:
            self._export_conversation(conversation_id)
        elif action is clear:
            self._clear_conversation(conversation_id)
        elif action is delete:
            self._delete_conversation(conversation_id)

    def _clear_conversation(self, conversation_id: str) -> None:
        if QMessageBox.question(self, "清空消息", "删除该会话的全部消息？摘要也会清除。") != QMessageBox.Yes:
            return
        self.service.store.clear_conversation(conversation_id)
        self._clear_pending_attachments()
        self._load_conversations(conversation_id)

    def _delete_conversation(self, conversation_id: str) -> None:
        if QMessageBox.question(self, "删除会话", "永久删除该会话及其全部消息？") != QMessageBox.Yes:
            return
        self.service.store.delete_conversation(conversation_id)
        if self.current_conversation and self.current_conversation.id == conversation_id:
            self.current_conversation = None
        self._load_conversations()

    def _export_conversation(self, conversation_id: str) -> None:
        conversation = self.service.store.get_conversation(conversation_id)
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出会话",
            f"{conversation.title or 'conversation'}.md",
            "Markdown (*.md);;所有文件 (*)",
        )
        if not path:
            return
        lines = [f"# {conversation.title}", "", f"- 模型：{conversation.model_config_id or '本地助手'}",
                 f"- 思考强度：{conversation.thinking_effort}", f"- 创建：{conversation.created_at}", ""]
        if conversation.summary:
            lines += ["## 上下文摘要", "", conversation.summary, ""]
        for message in self.service.store.list_messages(conversation_id):
            lines.append(f"## {message.role} · {message.created_at}")
            if message.attachments:
                names = "、".join(
                    f"{item.get('name', '')}（{item.get('kind', '')}）" for item in message.attachments
                )
                lines += ["", f"附件：{names}"]
            if message.reasoning_content:
                lines += ["", "> 思考过程：", "> " + message.reasoning_content.replace("\n", "\n> ")]
            lines += ["", message.content or "（空）", ""]
        with open(path, "w", encoding="utf-8", newline="\n") as handle:
            handle.write("\n".join(lines))
        self.status.setText(f"已导出 {path}")

    def refresh_models(self) -> None:
        current = self.model_combo.currentData()
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        self.model_combo.addItem("本地规则助手（离线）", "")
        for config in self.settings.model_configs:
            if config.enabled:
                label = f"{config.name} · {config.model}"
                if config.vision_enabled:
                    label += " · 可读图"
                self.model_combo.addItem(label, config.id)
        index = self.model_combo.findData(current)
        if index >= 0:
            self.model_combo.setCurrentIndex(index)
        self.model_combo.blockSignals(False)
        self._update_thinking_options()

    def _model_changed(self) -> None:
        config = self._current_model_config()
        if self.current_conversation is not None:
            self.current_conversation.model_config_id = str(self.model_combo.currentData() or "")
            self.current_conversation.last_activity_at = utcnow()
            self.service.store.update_conversation(self.current_conversation)
        self._update_thinking_options()
        if self._pending_attachments:
            self._refresh_attachment_box()
        self._update_context_view()
        if config is not None and config.context_window:
            self.status.setText(f"模型上下文窗口：{config.context_window:,} tokens")

    def _thinking_changed(self) -> None:
        if self.current_conversation is None:
            return
        self.current_conversation.thinking_effort = str(self.thinking_combo.currentData() or "auto")
        self.service.store.update_conversation(self.current_conversation)

    def _current_model_config(self):
        config_id = str(self.model_combo.currentData() or "")
        return next((c for c in self.settings.model_configs if c.id == config_id), None)

    def _update_thinking_options(self) -> None:
        config = self._current_model_config()
        supported = bool(config and config.supports_thinking)
        self.thinking_combo.setEnabled(supported)
        if not supported:
            self.thinking_combo.blockSignals(True)
            self.thinking_combo.setCurrentIndex(0)
            self.thinking_combo.blockSignals(False)
            if self.current_conversation is not None and self.current_conversation.thinking_effort != "auto":
                self.current_conversation.thinking_effort = "auto"
                self.service.store.update_conversation(self.current_conversation)

    def _toggle_search(self) -> None:
        if self.current_conversation is None:
            return
        self.current_conversation.search_enabled = self.search_check.isChecked()
        self.service.store.update_conversation(self.current_conversation)

    # -- compute preference -----------------------------------------------
    def refresh_preference(self) -> None:
        """Show the shared preference in the button label (other pages edit it too)."""
        if not hasattr(self, "preference_button"):
            return
        from ..billing import preference_summary

        summary = preference_summary(self.settings)
        self.preference_button.setText("计算偏好…")
        self.preference_button.setToolTip(f"当前：{summary}\n点击修改（与“连接与设置”同步）")

    def _edit_preference(self) -> None:
        from PySide6.QtWidgets import QDialog, QDialogButtonBox, QVBoxLayout

        from .widgets import ComputePreferenceWidget

        dialog = QDialog(self)
        dialog.setWindowTitle("计算偏好")
        layout = QVBoxLayout(dialog)
        editor = ComputePreferenceWidget(self.settings, dialog)
        layout.addWidget(editor)
        from PySide6.QtWidgets import QLabel

        hint = QLabel(
            "偏好会在 Agent 新建方案时自动生效：核数不超过上限，节点类型决定分区，QOS 决定优先级与单价。\n"
            "与“连接与设置 → 超算连接”里的设置是同一份，改任意一处都会同步。"
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#8b949e;")
        layout.addWidget(hint)
        buttons = QDialogButtonBox(QDialogButtonBox.Close)
        buttons.rejected.connect(dialog.reject)
        buttons.clicked.connect(lambda _b: dialog.accept())
        layout.addWidget(buttons)
        editor.changed.connect(self._on_preference_edited)
        dialog.exec()

    def _on_preference_edited(self, payload: dict) -> None:
        self.refresh_preference()
        self.preference_changed.emit(payload)

    # -- autonomy ---------------------------------------------------------
    def _apply_autonomy(self, mode: str) -> None:
        index = self.autonomy_combo.findData("auto" if mode == "auto" else "manual")
        self.autonomy_combo.blockSignals(True)
        self.autonomy_combo.setCurrentIndex(index if index >= 0 else 0)
        self.autonomy_combo.blockSignals(False)

    def _autonomy_changed(self) -> None:
        if self.current_conversation is None:
            return
        mode = "auto" if str(self.autonomy_combo.currentData()) == "auto" else "manual"
        self.current_conversation.autonomy = mode
        self.service.store.update_conversation(self.current_conversation)
        if mode == "auto":
            self.status.setText("全自动运行：提交计算无需批准，由 Agent 用 wait_for_runs 自行等待作业结束。")
        elif self._busy:
            self.status.setText("助手正在处理…")
        else:
            self.status.clear()

    def select_conversation(self, conversation_id: str) -> None:
        self._load_conversations(conversation_id)

    def _select_conversation(self, item: QListWidgetItem | None) -> None:
        if item is None:
            return
        self._save_draft()
        previous_id = self.current_conversation.id if self.current_conversation else ""
        selected = self.service.store.get_conversation(item.data(Qt.UserRole))
        same_conversation = bool(previous_id) and previous_id == selected.id
        self.current_conversation = selected
        self._active_turn = None
        self.input.blockSignals(True)
        self.input.setPlainText(self.current_conversation.draft or "")
        self.input.blockSignals(False)
        self.session_title.setText(self.current_conversation.title or "未命名会话")
        self.search_check.blockSignals(True)
        self.search_check.setChecked(self.current_conversation.search_enabled)
        self.search_check.blockSignals(False)
        model_id = self.current_conversation.model_config_id
        self.model_combo.blockSignals(True)
        index = self.model_combo.findData(model_id)
        if index < 0:
            index = 0
        self.model_combo.setCurrentIndex(index)
        self.model_combo.blockSignals(False)
        self._update_thinking_options()
        self._apply_autonomy(getattr(self.current_conversation, "autonomy", "manual") or "manual")
        effort_index = self.thinking_combo.findData(self.current_conversation.thinking_effort or "auto")
        self.thinking_combo.blockSignals(True)
        self.thinking_combo.setCurrentIndex(effort_index if effort_index >= 0 else 0)
        self.thinking_combo.blockSignals(False)
        # A refresh of the same conversation (new reply, sidebar reload) must not yank the
        # reader back to the bottom; only switching to another conversation starts at the end.
        self._render_messages(force_scroll=not same_conversation)
        self._update_context_view()
        if not same_conversation:
            self._discard_drafts_for(selected.id)

    def _new_conversation(self) -> None:
        conversation = self.service.store.create_conversation(
            "新会话", self.settings.default_model_config_id
        )
        self._active_turn = None
        self._clear_pending_attachments()
        self._load_conversations(conversation.id)

    def _save_draft(self) -> None:
        if getattr(self, "_shut", False) or self.current_conversation is None:
            return
        draft = self.input.toPlainText()
        if draft == (self.current_conversation.draft or ""):
            return
        self.current_conversation.draft = draft
        self.service.store.update_conversation(self.current_conversation)

    def _rename_conversation(self, item: QListWidgetItem) -> None:
        conversation_id = item.data(Qt.UserRole)
        conversation = self.service.store.get_conversation(conversation_id)
        title, ok = QInputDialog.getText(self, "重命名会话", "标题", text=conversation.title)
        if ok and title.strip():
            self.service.store.rename_conversation(conversation_id, title.strip())
            self._load_conversations(conversation_id)

    def _update_context_view(self) -> None:
        if self.current_conversation is None or self.engine is None:
            self.context_label.setText("上下文 —")
            self.context_bar.setValue(0)
            return
        try:
            pack = self.engine.context_pack(
                self.current_conversation.id,
                model_config_id=self.current_conversation.model_config_id,
            )
        except Exception:  # noqa: BLE001 - a stale project must not break chat rendering
            self.context_label.setText("上下文不可用")
            self.context_bar.setValue(0)
            return
        self._context_pack = pack
        ratio = min(1.0, pack.ratio)
        self.context_bar.setValue(int(ratio * 1000))
        color = "#f85149" if ratio > 0.85 else "#d29922" if ratio > 0.6 else "#4c8bf5"
        self.context_bar.setStyleSheet(
            f"QProgressBar {{ background:#21262d; border:none; }} QProgressBar::chunk {{ background:{color}; }}"
        )
        self.context_label.setText(
            f"上下文 ≈ {pack.used_tokens:,} / {pack.window_tokens:,} tokens"
            + (f" · 省略 {pack.omitted_messages} 条" if pack.omitted_messages else "")
        )
        self.context_label.setToolTip(
            f"预算 {pack.budget_tokens:,}；已纳入 {pack.included_messages} 条；"
            f"已摘要 {pack.summarized_messages} 条；压缩后会保留摘要和最近消息。"
        )

    def _show_context_dialog(self) -> None:
        if self.current_conversation is None:
            return
        conversation = self.current_conversation
        pack = self._context_pack
        dialog = QDialog(self)
        dialog.setWindowTitle("上下文管理")
        dialog.resize(560, 380)
        layout = QVBoxLayout(dialog)
        info = QLabel()
        info.setWordWrap(True)
        layout.addWidget(info)
        form = QFormLayout()
        limit = QSpinBox()
        model_config = next(
            (c for c in self.settings.model_configs if c.id == conversation.model_config_id), None
        )
        model_window = model_config.context_window if model_config and model_config.context_window else 2_000_000
        limit.setRange(0, max(1, min(2_000_000, model_window)))
        limit.setSingleStep(1000)
        limit.setSpecialValueText("模型默认")
        limit.setValue(min(conversation.context_limit, limit.maximum()))
        form.addRow("上下文上限", limit)
        layout.addLayout(form)
        bar = QProgressBar()
        bar.setRange(0, 1000)
        layout.addWidget(bar)
        status = QLabel("")
        status.setWordWrap(True)
        layout.addWidget(status)
        buttons = QDialogButtonBox()
        compact = buttons.addButton("压缩较早消息", QDialogButtonBox.ActionRole)
        clear = buttons.addButton("清空消息", QDialogButtonBox.DestructiveRole)
        export = buttons.addButton("导出 Markdown", QDialogButtonBox.ActionRole)
        close = buttons.addButton("关闭", QDialogButtonBox.AcceptRole)
        layout.addWidget(buttons)

        def refresh() -> None:
            nonlocal pack
            pack = self.engine.context_pack(conversation.id, model_config_id=conversation.model_config_id)
            self._context_pack = pack
            info.setText(
                f"模型窗口：{pack.window_tokens:,} tokens<br>"
                f"已用：{pack.used_tokens:,} tokens（预算 {pack.budget_tokens:,}）<br>"
                f"纳入消息：{pack.included_messages}；省略：{pack.omitted_messages}；已摘要：{pack.summarized_messages}<br>"
                + (f"摘要截止消息序号：{conversation.summary_upto_seq}" if conversation.summary else "尚无摘要")
            )
            bar.setValue(int(min(1.0, pack.ratio) * 1000))
            self._update_context_view()
            dialog.setWindowTitle(f"上下文管理 · {conversation.title}")

        def limit_changed(value: int) -> None:
            conversation.context_limit = value
            self.service.store.update_conversation(conversation)
            refresh()

        def compact_now() -> None:
            status.setText("正在压缩较早消息…")
            self.bridge.submit(
                self.engine.compact_conversation(
                    conversation.id,
                    model_config_id=conversation.model_config_id,
                    keep_recent=6,
                ),
                on_done=lambda _pack: (
                    status.setText("已压缩；后续请求只带摘要和最近消息。"),
                    refresh(),
                    self._render_messages(),
                ),
                on_error=lambda exc: status.setText(f"压缩失败：{exc}"),
            )

        def clear_now() -> None:
            nonlocal conversation
            if QMessageBox.question(dialog, "清空消息", "清空该会话全部消息？") != QMessageBox.Yes:
                return
            self.service.store.clear_conversation(conversation.id)
            self._clear_pending_attachments()
            conversation = self.service.store.get_conversation(conversation.id)
            self.current_conversation = conversation
            self._render_messages()
            refresh()
            status.setText("消息已清空。")

        limit.valueChanged.connect(limit_changed)
        compact.clicked.connect(compact_now)
        clear.clicked.connect(clear_now)
        export.clicked.connect(lambda: self._export_conversation(conversation.id))
        close.clicked.connect(dialog.accept)
        refresh()
        dialog.exec()

    # -- rendering --------------------------------------------------------
    def _clear_messages(self) -> None:
        while self.message_layout.count():
            item = self.message_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                # hide() first: setParent(None) would turn a still-visible card into a
                # top-level window, which flashed a blank white frame (titled with the app
                # name) on every re-render during tool calls.
                widget.hide()
                widget.deleteLater()
                widget.setParent(None)

    def _render_messages(self, force_scroll: bool = False) -> None:
        bar = self.scroll.verticalScrollBar()
        at_bottom = bar.maximum() - bar.value() <= 24
        previous = bar.value()
        self._clear_messages()
        self.message_layout.addStretch(1)
        if self.current_conversation is None:
            self.turn_bar.setVisible(False)
            self._restore_scroll(force_scroll or at_bottom, previous)
            return
        messages = self.service.store.list_messages(self.current_conversation.id)
        if not messages:
            self.turn_bar.setVisible(False)
            welcome = MessageCard(
                "system",
                "工作台助手",
                "描述你的化学问题，或直接说“比较正丁烷反式和邻位构象的自由能”。"
                "我可以读取当前设计表单、结构、方案和运行，也能把结果切换到你正在看的面板。"
                "未配置大模型时使用本地规则助手；所有提交都需要你在方案卡上批准。",
            )
            self.message_layout.addWidget(welcome)
        else:
            turns = self._group_turns(messages)
            self._sync_turn_bar(turns)
            if self.history_check.isChecked():
                for message in messages:
                    self._render_message(message)
            else:
                user, turn_messages = turns[self._active_turn_index(turns)]
                del user
                for message in turn_messages:
                    self._render_message(message)
        self._restore_scroll(force_scroll or at_bottom, previous)

    @staticmethod
    def _group_turns(messages: list[ChatMessage]) -> list[tuple[ChatMessage | None, list[ChatMessage]]]:
        """Split a conversation into (user question, following output) turns."""
        turns: list[tuple[ChatMessage | None, list[ChatMessage]]] = []
        current_user: ChatMessage | None = None
        current: list[ChatMessage] = []
        for message in messages:
            if message.role == "user":
                if current_user is not None or current:
                    turns.append((current_user, current))
                current_user = message
                current = []
            else:
                current.append(message)
        if current_user is not None or current:
            turns.append((current_user, current))
        return turns or [(None, [])]

    def _active_turn_index(self, turns: list[tuple[ChatMessage | None, list[ChatMessage]]]) -> int:
        if self._active_turn is None:
            return len(turns) - 1
        return max(0, min(self._active_turn, len(turns) - 1))

    def _sync_turn_bar(self, turns: list[tuple[ChatMessage | None, list[ChatMessage]]]) -> None:
        self.turn_bar.setVisible(not self.history_check.isChecked())
        if self.history_check.isChecked() or not turns:
            return
        index = self._active_turn_index(turns)
        if self._active_turn is not None:
            self._active_turn = index
        user, _ = turns[index]
        self.turn_question.setText(
            (user.content if user and user.content.strip() else "（本轮没有文字提问）")
        )
        self._sync_turn_attachments(user)
        self.turn_counter.setText(f"第 {index + 1} / {len(turns)} 轮提问")
        self.turn_combo.blockSignals(True)
        self.turn_combo.clear()
        for position, (turn_user, _messages) in enumerate(turns, 1):
            text = (turn_user.content if turn_user else "（会话开始）").strip().replace("\n", " ")
            self.turn_combo.addItem(f"{position}. {text[:36]}", position - 1)
        self.turn_combo.setCurrentIndex(index)
        self.turn_combo.blockSignals(False)
        self.turn_combo.setVisible(len(turns) > 1)
        self.turn_latest.setEnabled(index != len(turns) - 1)

    def _sync_turn_attachments(self, user: ChatMessage | None) -> None:
        attachments = list(user.attachments) if user else []
        if not attachments:
            self.turn_attachments.hide()
            self.turn_attachments.clear()
            return
        labels = []
        for attachment in attachments:
            kind = attachment.get("kind", "")
            kind_label = {"text": "文本", "image": "图片", "pdf": "PDF"}.get(kind, kind)
            extra = f"，{attachment.get('pages')} 页" if attachment.get("pages") else ""
            labels.append(f"{attachment.get('name', '')}（{kind_label}{extra}）")
            self.turn_attachments.setText(f"附件：{'、'.join(labels)}")
        self.turn_attachments.show()

    def _jump_to_turn(self, combo_index: int) -> None:
        if combo_index < 0 or self.current_conversation is None:
            return
        data = self.turn_combo.itemData(combo_index)
        if data is None:
            return
        self._active_turn = int(data)
        self._render_messages(force_scroll=True)

    def _goto_latest_turn(self) -> None:
        self._active_turn = None
        self.history_check.setChecked(False)
        self._render_messages(force_scroll=True)

    def _restore_scroll(self, scroll_bottom: bool, previous: int) -> None:
        self._pending_scroll = (scroll_bottom, previous)
        self._scroll_timer.start()

    def _apply_pending_scroll(self) -> None:
        scroll_bottom, previous = self._pending_scroll
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum() if scroll_bottom else min(previous, bar.maximum()))
        self._refresh_jump_button()

    # -- floating "new output" bubble -------------------------------------
    @staticmethod
    def _at_bottom(scroll) -> bool:
        bar = scroll.verticalScrollBar()
        return bar.maximum() - bar.value() <= 24

    def _on_scroll_changed(self, _value: int) -> None:
        if self._at_bottom(self.scroll):
            self._finished_unseen = False
            self._unseen_output = False
            self.jump_button.hide()

    def _refresh_jump_button(self) -> None:
        if self._at_bottom(self.scroll):
            self._finished_unseen = False
            self._unseen_output = False
            self.jump_button.hide()
            return
        if not (self._finished_unseen or self._unseen_output):
            self.jump_button.hide()
            return
        finished = self._finished_unseen
        self.jump_button.setText("运行完成，查看结果 ↓" if finished else "有新输出，查看最新 ↓")
        self.jump_button.setStyleSheet(
            "QPushButton { background:#238636; color:white; border:none; border-radius:12px; "
            "padding:6px 14px; font-size:12px; }"
            "QPushButton:hover { background:#2ea043; }"
            if finished
            else
            "QPushButton { background:#1f6feb; color:white; border:none; border-radius:12px; "
            "padding:6px 14px; font-size:12px; }"
            "QPushButton:hover { background:#388bfd; }"
        )
        self._place_jump_button()
        self.jump_button.show()
        self.jump_button.raise_()

    def _place_jump_button(self) -> None:
        viewport = self.scroll.viewport()
        self.jump_button.adjustSize()
        x = viewport.width() - self.jump_button.width() - 18
        y = viewport.height() - self.jump_button.height() - 14
        self.jump_button.move(max(0, x), max(0, y))

    def _jump_to_latest_output(self) -> None:
        self._finished_unseen = False
        self._unseen_output = False
        self.jump_button.hide()
        if self._active_turn is not None or self.history_check.isChecked():
            self._goto_latest_turn()
            return
        bar = self.scroll.verticalScrollBar()
        bar.setValue(bar.maximum())

    # -- tool activity line ------------------------------------------------
    def _show_tool_activity(self, text: str) -> None:
        if not text:
            self.tool_activity.hide()
            return
        self.tool_activity.setText(text)
        self.tool_activity.show()

    def _render_message(self, message: ChatMessage) -> None:
        role = message.role
        title = {"user": "你", "assistant": "助手", "tool": "工具结果"}.get(role, role)
        if message.status == "error":
            role = "error"
            title = "错误"
        meta = " ".join(filter(None, [message.provider, message.model]))
        body = message.content or ""
        structured = ""
        marker = "\n\n[structured_result]\n"
        if role == "tool" and marker in body:
            body, structured = body.split(marker, 1)

        if role == "tool":
            self._render_tool_message(message, body, structured)
            return
        if role == "assistant" and not body.strip():
            # A round that only called tools has no prose: keep the transcript short and
            # leave just the collapsed thinking trace, if any.
            if message.reasoning_content:
                self.message_layout.addWidget(
                    CollapsibleText("思考过程（点击展开）", message.reasoning_content, tone="#161b22")
                )
            self._render_handoffs(message)
            return

        card = MessageCard(role, title, body or "（空）", meta)
        self.message_layout.addWidget(card)
        if message.attachments:
            labels = []
            for attachment in message.attachments:
                kind = attachment.get("kind", "")
                kind_label = {"text": "文本", "image": "图片", "pdf": "PDF"}.get(kind, kind)
                extra = f"，{attachment.get('pages')} 页" if attachment.get("pages") else ""
                labels.append(f"{attachment.get('name', '')}（{kind_label}{extra}）")
            attachments_label = QLabel(f"附件：{'、'.join(labels)}")
            attachments_label.setWordWrap(True)
            attachments_label.setStyleSheet("color:#8b949e; font-size:11px; padding-left:14px;")
            attachments_label.setToolTip(
                "\n".join(
                    f"{item.get('id', '')} · {item.get('name', '')} · {item.get('note', '')}"
                    for item in message.attachments
                )
            )
            self.message_layout.addWidget(attachments_label)
        if message.reasoning_content:
            self.message_layout.addWidget(
                CollapsibleText("思考过程（点击展开）", message.reasoning_content, tone="#161b22")
            )
        self._render_handoffs(message)

    def _render_tool_message(self, message: ChatMessage, body: str, structured: str) -> None:
        call = next((c for c in message.tool_calls if c.get("name")), {}) if message.tool_calls else {}
        name = str(call.get("name") or "工具")
        ok = bool(call.get("ok", True))
        skipped = bool(call.get("skipped"))
        title = (
            f"未执行 · {name}" if skipped else f"{'已调用工具' if ok else '工具失败'} · {name}"
        )
        meta = "" if skipped else f"{len(body):,} 字符"
        self.message_layout.addWidget(
            ToolCallCard(title, body or "（无输出）", ok=ok and not skipped, structured=structured, meta=meta)
        )
        self._render_tool_images(call)
        dropped = call.get("handoff")
        if dropped:
            self._render_handoff(dict(dropped), str(call.get("tool_call_id") or message.id))

    def _render_tool_images(self, call: dict) -> None:
        """Show figures a plotting tool produced (paths are stored in the tool result)."""
        data = call.get("data") if isinstance(call.get("data"), dict) else {}
        raw = data.get("images") or []
        if not isinstance(raw, list):
            return
        for item in raw[:6]:
            path = self._resolve_image(str(item))
            if path is None:
                continue
            self.message_layout.addWidget(ImageCard(path, Path(path).name))

    def _resolve_image(self, path_text: str) -> Path | None:
        if not path_text:
            return None
        path = Path(path_text)
        if not path.is_absolute():
            try:
                path = self.service.store.abspath(path_text)
            except Exception:  # noqa: BLE001 - a stale project must not break rendering
                return None
        return path if path.exists() else None

    def _render_handoffs(self, message: ChatMessage) -> None:
        for call in message.tool_calls:
            if call.get("type") == "handoff":
                self._render_handoff(dict(call), message.id)

    def _render_handoff(self, handoff: dict, key: str = "") -> None:
        if key and self.service.store.handoff_resolution(key):
            return
        if handoff.get("plan_id") and handoff.get("snapshot_hash") and self.service.store.has_approval(
            handoff["plan_id"], handoff["snapshot_hash"]
        ):
            return
        if handoff.get("type") == "batch_approval":
            current = set(self.service.batch_plan_ids())
            if not current.intersection(handoff.get("plan_ids") or []):
                return
        if key:
            handoff["_key"] = key
        self.message_layout.addWidget(
            HandoffCard(handoff, self._approve_handoff, self._dismiss_handoff)
        )

    def _resolve_handoff(self, handoff: dict, resolution: str) -> None:
        key = str(handoff.get("_key") or "")
        if key:
            self.service.store.resolve_handoff(key, resolution)
        self._render_messages()

    def _on_project_item(self, item: QTreeWidgetItem, column: int) -> None:
        kind = item.data(0, Qt.UserRole)
        value = item.data(1, Qt.UserRole)
        if kind == "structure" and value:
            QMessageBox.information(self, "结构", item.text(0) + "\n" + item.text(1))

    # -- sending ----------------------------------------------------------
    def eventFilter(self, obj, event):  # noqa: N802 - Qt API
        from PySide6.QtCore import QEvent

        if obj is getattr(self, "input", None) and event.type() == QEvent.KeyPress:
            if event.key() in (Qt.Key_Return, Qt.Key_Enter) and not (event.modifiers() & Qt.ShiftModifier):
                self._send()
                return True
        if obj is self.scroll.viewport() and event.type() == QEvent.Resize:
            if self.jump_button.isVisible():
                self._place_jump_button()
        return super().eventFilter(obj, event)

    def _send(self) -> None:
        if self._busy or self.current_conversation is None:
            return
        text = self.input.toPlainText().strip()
        pending = list(self._pending_attachments)
        if not text and not pending:
            return
        self.input.clear()
        self._pending_attachments = []
        self._refresh_attachment_box()
        self._busy = True
        self._finished_unseen = False
        self._unseen_output = False
        self._show_tool_activity("")
        self.jump_button.hide()
        self.send_button.setEnabled(False)
        self.stop_button.setEnabled(True)
        self.status.setText("助手正在处理…")
        conversation = self.current_conversation
        conversation.draft = ""
        conversation.last_activity_at = utcnow()
        config_id = str(self.model_combo.currentData() or "")
        effort = str(self.thinking_combo.currentData() or "auto")
        conversation.model_config_id = config_id
        conversation.thinking_effort = effort
        conversation.search_enabled = self.search_check.isChecked()
        self.service.store.update_conversation(conversation)
        user_message = self.service.store.append_message(
            conversation.id, "user", text or "（见附件）",
        )
        if pending:
            self.service.store.link_attachments(
                user_message.id, [attachment.id for attachment in pending]
            )
        self._active_turn = None
        self.history_check.setChecked(False)
        self._render_messages(force_scroll=True)
        self._send_call_id = self.bridge.submit(
            self.engine.send(
                conversation.id,
                text or "（见附件）",
                model_config_id=config_id,
                username=self.settings.remembered_username,
                thinking_effort=effort,
                on_event=lambda event, payload: self.signals.event.emit(event, payload),
                persist_user=False,
            ),
            on_done=self._on_reply,
            on_error=self._on_error,
        )

    def _stop_generation(self) -> None:
        if self._send_call_id:
            self.bridge.cancel(self._send_call_id)
        self._send_call_id = ""
        self._busy = False
        self.send_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.status.setText("已停止本轮回复与循环等待；已提交的作业仍在超算上运行，可用“任务监控”查看。")

    def _on_reply(self, message) -> None:
        if getattr(self, "_shut", False):
            return
        self._send_call_id = ""
        self._busy = False
        self.send_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.status.clear()
        self._show_tool_activity("")
        self._finished_unseen = True
        self._unseen_output = True
        self._render_messages()
        self._load_conversations(self.current_conversation.id if self.current_conversation else None)
        self.refresh_project_tree()
        self._update_context_view()

    def _on_error(self, error: BaseException) -> None:
        if getattr(self, "_shut", False):
            return
        self._send_call_id = ""
        self._busy = False
        self.send_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self._show_tool_activity("")
        self.status.setText("请求失败")
        from concurrent.futures import CancelledError

        if isinstance(error, CancelledError):
            self.status.setText("已停止生成")
            return
        QMessageBox.warning(self, "请求失败", str(error))

    def _on_engine_event(self, event: str, payload: dict) -> None:
        if getattr(self, "_shut", False):
            return
        if event == "assistant_delta":
            self.status.setText("正在生成…")
            return
        if event == "tool_start":
            name = payload.get("name", "")
            if name == "wait_for_runs":
                self._show_tool_activity("正在循环等待计算：查询作业状态…")
                self.status.setText("循环等待计算中…")
            else:
                self._show_tool_activity(f"正在调用工具：{name}…")
                self.status.setText("正在调用工具")
            return
        if event == "context":
            used = payload.get("used_tokens", 0)
            window = payload.get("window_tokens", 0)
            ratio = payload.get("ratio", 0.0)
            self.context_label.setText(f"上下文 ≈ {used:,} / {window:,} tokens")
            self.context_bar.setValue(int(min(1.0, ratio) * 1000))
            return
        if event == "ui_action":
            action = str(payload.get("action", ""))
            data = payload.get("payload", {}) or {}
            if action == "wait_progress":
                states = str(data.get("states", ""))
                self._show_tool_activity(
                    f"循环等待计算：{states}（第 {data.get('checks', 0)} 次查询，"
                    f"已等 {data.get('elapsed_minutes', 0)} 分钟 / 上限 {data.get('timeout_minutes', 0):g} 分钟）"
                )
                self.status.setText("循环等待计算中…")
                self.refresh_project_tree()
                return
            self.ui_action.emit(action, data)
            return
        if event in ("assistant", "tool_result", "error", "handoff"):
            if event == "tool_result":
                name = payload.get("name", "")
                self._show_tool_activity(f"已调用工具：{name}" if name else "")
            self._unseen_output = True
            self._render_messages()
            self.refresh_project_tree()
            self._update_context_view()
            if event == "handoff":
                self.status.setText("等待你批准方案")
            elif event == "tool_result":
                self.status.setText("工具执行完成")

    # -- handoffs ---------------------------------------------------------
    def _approve_handoff(self, handoff: dict) -> None:
        handoff_type = str(handoff.get("type") or "")
        if handoff_type == "cancel":
            self._cancel_from_handoff(handoff)
            return
        requested_batch = list(handoff.get("plan_ids") or [])
        if handoff_type == "batch_approval" or requested_batch:
            current = set(self.service.batch_plan_ids())
            batch_ids = [plan_id for plan_id in requested_batch if plan_id in current]
            if not batch_ids:
                self.status.setText("该批次已提交或已从批次移除。")
                self._resolve_handoff(handoff, "stale")
                return
            self.status.setText(f"正在提交批次（{len(batch_ids)} 个方案）…")
            self._resolve_handoff(handoff, "approved")
            self.bridge.submit(
                self.service.submit_batch(batch_ids),
                on_done=self._batch_submitted,
                on_error=self._on_error,
            )
            return
        plan_id = handoff.get("plan_id")
        snapshot = handoff.get("snapshot_hash")
        if not plan_id or not snapshot:
            self._resolve_handoff(handoff, "dismissed")
            return
        try:
            self.service.approve(plan_id, snapshot, approved_by="user")
        except Exception as exc:  # noqa: BLE001
            QMessageBox.warning(self, "批准失败", str(exc))
            return
        self.status.setText("正在提交…")
        self._resolve_handoff(handoff, "approved")
        self.bridge.submit(
            self.service.submit(plan_id, snapshot, approved_by="user"),
            on_done=self._submitted,
            on_error=self._on_error,
        )

    def _cancel_from_handoff(self, handoff: dict) -> None:
        run_id = str(handoff.get("run_id") or "")
        if not run_id:
            self._resolve_handoff(handoff, "dismissed")
            return
        try:
            run = self.service.store.get_run(run_id)
        except KeyError:
            self.status.setText("该运行已不存在。")
            self._resolve_handoff(handoff, "stale")
            return
        self.status.setText(f"正在取消 {run.display_name}…")
        self._resolve_handoff(handoff, "approved")

        def done(ok: bool) -> None:
            self.status.setText(
                f"已取消 {run.display_name}。" if ok else f"{run.display_name} 的取消请求已发出，但尚未确认终态。"
            )
            if self.current_conversation:
                self.service.store.append_message(
                    self.current_conversation.id,
                    "assistant",
                    f"用户确认取消 {run.display_name}（作业号 {run.job_id or '—'}）"
                    f"{'，已确认终态。' if ok else '，取消请求已发出但尚未确认终态。'}",
                    provider="system",
                    model="",
                )
                self._render_messages()
            self.refresh_project_tree()

        self.bridge.submit(self.service.cancel(run), on_done=done, on_error=self._on_error)

    def _submitted(self, run) -> None:
        self.status.setText(f"已提交 {run.display_name}（作业号 {run.job_id or '待核实'}）")
        self.refresh_project_tree()
        if self.current_conversation:
            self.service.store.append_message(
                self.current_conversation.id,
                "assistant",
                f"已提交运行 {run.display_name}，作业号 {run.job_id or '待核实'}，当前状态 {run.state.label_zh}。",
                provider="system",
                model="",
            )
            self._render_messages()

    def _batch_submitted(self, results: list[dict]) -> None:
        ok = [item for item in results if item.get("run") and item["run"].job_id]
        failed = [item for item in results if item not in ok]
        lines = [f"批次提交完成：{len(ok)} 个成功，{len(failed)} 个未成功。"]
        for item in ok:
            run = item["run"]
            lines.append(f"- {run.display_name}：作业号 {run.job_id}（{run.state.label_zh}）")
        for item in failed:
            run = item.get("run")
            if item.get("error"):
                lines.append(f"- {item.get('name') or item.get('plan_id')}：失败 {item['error']}")
            elif run is not None:
                reason = (run.last_error or "调度器没有返回作业号").strip().replace("\n", "；")
                lines.append(f"- {run.display_name}：未取到作业号（{reason}）")
            else:
                lines.append(f"- {item.get('name') or item.get('plan_id')}：失败")
        self.status.setText(f"批次提交：{len(ok)} 成功，{len(failed)} 未成功")
        self.ui_action.emit("batch_changed", {"plan_ids": self.service.batch_plan_ids()})
        self.refresh_project_tree()
        if self.current_conversation:
            self.service.store.append_message(
                self.current_conversation.id,
                "assistant",
                "\n".join(lines),
                provider="system",
                model="",
            )
            self._render_messages()

    def _dismiss_handoff(self, handoff: dict) -> None:
        if handoff.get("type") == "cancel":
            self.status.setText("已保留作业，未取消。")
            note = "用户选择保留该作业，没有取消。"
        else:
            self.status.setText("已保留方案，未提交。可在“设计计算”页继续修改。")
            note = "用户选择暂不提交，方案保留在设计页。"
        if self.current_conversation:
            self.service.store.append_message(
                self.current_conversation.id,
                "assistant",
                note,
                provider="system",
                model="",
            )
        self._resolve_handoff(handoff, "dismissed")

    # -- project tree -----------------------------------------------------
    def refresh_project_tree(self) -> None:
        self.project_tree.clear()
        if not self.service:
            return
        structures = QTreeWidgetItem(["结构", f"{len(self.service.store.list_structures())} 个"])
        for structure in self.service.store.list_structures():
            child = QTreeWidgetItem([structure.name, structure.formula])
            child.setData(0, Qt.UserRole, "structure")
            child.setData(1, Qt.UserRole, structure.id)
            structures.addChild(child)
        self.project_tree.addTopLevelItem(structures)
        plans = QTreeWidgetItem(["方案", f"{len(self.service.store.list_plans())} 个"])
        for plan in self.service.store.list_plans()[:10]:
            child = QTreeWidgetItem(
                [plan.name, f"v{plan.revision} · {plan.options.method}/{plan.options.basis}"]
            )
            child.setData(0, Qt.UserRole, "plan")
            child.setData(1, Qt.UserRole, plan.id)
            plans.addChild(child)
        self.project_tree.addTopLevelItem(plans)
        runs = QTreeWidgetItem(["运行", f"{len(self.service.store.list_runs())} 个"])
        for run in self.service.store.list_runs()[:10]:
            child = QTreeWidgetItem(
                [run.display_name, f"{run.state.label_zh} · {run.gaussian_stage.label_zh}"]
            )
            child.setData(0, Qt.UserRole, "run")
            child.setData(1, Qt.UserRole, run.id)
            runs.addChild(child)
        self.project_tree.addTopLevelItem(runs)
        self.project_tree.expandAll()

    def _attach_structure(self) -> None:
        structures = self.service.store.list_structures()
        if not structures:
            path, _ = QFileDialog.getOpenFileName(self, "导入结构", "", "结构文件 (*.xyz *.sdf *.gjf *.com);;所有文件 (*)")
            if not path:
                return
            text = open(path, encoding="utf-8", errors="replace").read()
            structure = parse_structure(text, __import__("pathlib").Path(path).stem)
            added = self.service.add_structure(
                structure.name,
                structure.source_format,
                structure.source_text,
                structure.atoms,
                structure.charge,
                structure.multiplicity,
            )
            structures = [added]
        labels = [f"{s.name}（{s.formula}）" for s in structures]
        label, ok = QInputDialog.getItem(self, "引用结构", "选择结构", labels, 0, False)
        if ok and label:
            index = labels.index(label)
            self.input.insertPlainText(f"\n引用结构：{structures[index].id}（{structures[index].name}）")
        self.refresh_project_tree()

    # -- chat attachments -------------------------------------------------
    def _pick_attachments(self) -> None:
        if self.current_conversation is None:
            QMessageBox.information(self, "附件", "请先新建或选择一个会话。")
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "添加附件", "", attachments_module.DIALOG_FILTER)
        if not paths:
            return
        errors: list[str] = []
        added = 0
        for path in paths:
            try:
                attachment = attachments_module.ingest(
                    self.service.store, self.current_conversation.id, path
                )
            except attachments_module.AttachmentError as exc:
                errors.append(str(exc))
                continue
            except OSError as exc:
                errors.append(f"{Path(path).name}：{exc}")
                continue
            self._pending_attachments.append(attachment)
            added += 1
        self._refresh_attachment_box()
        if errors:
            QMessageBox.warning(self, "部分附件未添加", "\n".join(errors[:6]))
        if added:
            self.status.setText(f"已添加 {added} 个附件，随下一条消息发送。")

    def _refresh_attachment_box(self) -> None:
        self.attachment_list.clear()
        for attachment in self._pending_attachments:
            label = {"text": "文本", "image": "图片", "pdf": "PDF"}.get(
                attachment.kind, attachment.kind
            )
            detail = f"{attachment.pages} 页 · " if attachment.pages else ""
            item = QListWidgetItem(
                f"{attachment.name}（{label} · {detail}{attachment.size / 1024:.0f} KB）"
            )
            item.setData(Qt.UserRole, attachment.id)
            item.setToolTip(attachment.note or attachment.name)
            self.attachment_list.addItem(item)
        has_items = bool(self._pending_attachments)
        self.attachment_box.setVisible(has_items)
        if has_items:
            vision = self._vision_enabled()
            images = sum(1 for a in self._pending_attachments if a.kind == "image")
            hint = f"将随下一条消息发送 {len(self._pending_attachments)} 个附件；双击可移除。"
            if images and not vision:
                hint += " 当前模型不支持读图，图片只能作为记录，请另附文字说明。"
            self.attachment_hint.setText(hint)
            self.attachment_list.setCurrentRow(len(self._pending_attachments) - 1)

    def _remove_selected_attachment(self) -> None:
        item = self.attachment_list.currentItem()
        if item is None:
            return
        attachment_id = str(item.data(Qt.UserRole) or "")
        self.service.store.delete_attachment(attachment_id)
        self._pending_attachments = [
            attachment for attachment in self._pending_attachments if attachment.id != attachment_id
        ]
        self._refresh_attachment_box()

    def _clear_pending_attachments(self) -> None:
        for attachment in self._pending_attachments:
            self.service.store.delete_attachment(attachment.id)
        self._pending_attachments = []
        if hasattr(self, "attachment_box"):
            self._refresh_attachment_box()

    def _vision_enabled(self) -> bool:
        config = self.settings.model_config(str(self.model_combo.currentData() or ""))
        return bool(config and config.vision_enabled)

    def _discard_drafts_for(self, conversation_id: str) -> None:
        """Drop unsent attachments that belong to another conversation."""
        stale = [
            attachment
            for attachment in self._pending_attachments
            if attachment.conversation_id != conversation_id
        ]
        for attachment in stale:
            self.service.store.delete_attachment(attachment.id)
        if stale:
            self._pending_attachments = [
                attachment
                for attachment in self._pending_attachments
                if attachment.conversation_id == conversation_id
            ]
            self._refresh_attachment_box()

