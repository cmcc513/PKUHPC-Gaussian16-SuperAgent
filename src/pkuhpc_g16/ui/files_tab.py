"""Files and terminal tab: dual-pane SFTP and an interactive PTY."""

from __future__ import annotations

import posixpath
from pathlib import Path

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..remote import files
from ..workflows.service import WorkflowService
from .widgets import section_title


class TerminalSignals(QObject):
    output = Signal(str)


class FilesTab(QWidget):
    def __init__(self, bridge, settings, manager, service: WorkflowService, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.manager = manager
        self.service = service
        self.pty = None
        self.term_signals = TerminalSignals(self)
        self.term_signals.output.connect(self._append_terminal)
        self.remote_cwd = ""
        self.local_cwd = str(service.store.root)
        self._build()
        self.set_service(service)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        tabs = QTabWidget()
        layout.addWidget(tabs)

        files_page = QWidget()
        files_layout = QVBoxLayout(files_page)
        splitter = QSplitter(Qt.Horizontal)

        local = QWidget()
        local_layout = QVBoxLayout(local)
        local_layout.addWidget(section_title("本地"))
        local_path_row = QHBoxLayout()
        self.local_path = QLineEdit(self.local_cwd)
        self.local_path.returnPressed.connect(self._refresh_local)
        local_path_row.addWidget(self.local_path, 1)
        self.local_up_button = QPushButton("↑ 上一级")
        self.local_up_button.setToolTip("返回本地上一级目录")
        self.local_up_button.clicked.connect(self._go_parent_local)
        local_path_row.addWidget(self.local_up_button)
        local_layout.addLayout(local_path_row)
        self.local_list = QListWidget()
        self.local_list.itemDoubleClicked.connect(self._open_local_item)
        local_layout.addWidget(self.local_list, 1)
        splitter.addWidget(local)

        remote = QWidget()
        remote_layout = QVBoxLayout(remote)
        remote_layout.addWidget(section_title("远端 · 登录节点"))
        remote_path_row = QHBoxLayout()
        self.remote_path = QLineEdit("")
        self.remote_path.returnPressed.connect(self._refresh_remote)
        remote_path_row.addWidget(self.remote_path, 1)
        self.remote_up_button = QPushButton("↑ 上一级")
        self.remote_up_button.setToolTip("返回远端上一级目录")
        self.remote_up_button.clicked.connect(self._go_parent_remote)
        remote_path_row.addWidget(self.remote_up_button)
        remote_layout.addLayout(remote_path_row)
        self.remote_list = QListWidget()
        self.remote_list.itemDoubleClicked.connect(self._open_remote_item)
        remote_layout.addWidget(self.remote_list, 1)
        splitter.addWidget(remote)
        splitter.setSizes([450, 450])
        files_layout.addWidget(splitter, 1)

        actions = QHBoxLayout()
        for text, handler in (
            ("刷新远端", self._refresh_remote),
            ("上传选中", self._upload),
            ("下载选中", self._download),
            ("新建远端目录", self._mkdir_remote),
        ):
            button = QPushButton(text)
            button.clicked.connect(handler)
            actions.addWidget(button)
        actions.addStretch(1)
        files_layout.addLayout(actions)

        self.transfers = QTableWidget(0, 4)
        self.transfers.setHorizontalHeaderLabels(["方向", "文件", "进度", "状态"])
        self.transfers.setMaximumHeight(120)
        files_layout.addWidget(self.transfers)
        tabs.addTab(files_page, "双栏文件")

        terminal_page = QWidget()
        terminal_layout = QVBoxLayout(terminal_page)
        bar = QHBoxLayout()
        self.term_status = QLabel("未打开终端")
        bar.addWidget(self.term_status, 1)
        open_button = QPushButton("打开终端")
        open_button.clicked.connect(self._open_terminal)
        bar.addWidget(open_button)
        close_button = QPushButton("关闭终端")
        close_button.clicked.connect(self._close_terminal)
        bar.addWidget(close_button)
        terminal_layout.addLayout(bar)
        self.terminal = QPlainTextEdit()
        self.terminal.setReadOnly(True)
        self.terminal.setStyleSheet("background:#111827; color:#e5e7eb; font-family:Consolas, monospace;")
        terminal_layout.addWidget(self.terminal, 1)
        self.term_input = QLineEdit()
        self.term_input.setPlaceholderText("输入命令后按 Enter；关闭终端页只关闭该通道")
        self.term_input.returnPressed.connect(self._send_terminal)
        terminal_layout.addWidget(self.term_input)
        tabs.addTab(terminal_page, "SSH 终端")

    def set_service(self, service: WorkflowService) -> None:
        self.service = service
        self.local_cwd = str(service.store.root)
        self.local_path.setText(self.local_cwd)
        self.remote_cwd = f"{self.settings.default_remote_base.rstrip('/')}/{service.store.project.id}"
        self.remote_path.setText(self.remote_cwd)
        self._refresh_local()
        self.remote_list.clear()
        self.transfers.setRowCount(0)

    # -- local ------------------------------------------------------------
    def _refresh_local(self) -> None:
        path = Path(self.local_path.text().strip() or self.local_cwd)
        if not path.exists():
            return
        self.local_cwd = str(path)
        self.local_list.clear()
        parent = QListWidgetItem("..")
        parent.setData(Qt.UserRole, str(path.parent))
        parent.setData(Qt.UserRole + 1, "dir")
        self.local_list.addItem(parent)
        try:
            entries = sorted(path.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError as exc:
            QMessageBox.warning(self, "读取本地目录失败", str(exc))
            return
        for entry in entries:
            if entry.name.startswith("."):
                continue
            item = QListWidgetItem(f"[目录] {entry.name}" if entry.is_dir() else f"{entry.name}  ({entry.stat().st_size} B)")
            item.setData(Qt.UserRole, str(entry))
            item.setData(Qt.UserRole + 1, "dir" if entry.is_dir() else "file")
            self.local_list.addItem(item)

    def _open_local_item(self, item: QListWidgetItem) -> None:
        if item.data(Qt.UserRole + 1) == "dir":
            self.local_path.setText(item.data(Qt.UserRole))
            self._refresh_local()

    def _go_parent_local(self) -> None:
        path = Path(self.local_path.text().strip() or self.local_cwd)
        parent = path.parent
        if parent == path:
            return
        self.local_path.setText(str(parent))
        self._refresh_local()

    # -- remote -----------------------------------------------------------
    def _refresh_remote(self) -> None:
        path = self.remote_path.text().strip() or self.remote_cwd
        self.bridge.submit(
            self._list_remote(path),
            on_done=self._remote_listed,
            on_error=lambda exc: QMessageBox.warning(self, "读取远端目录失败", str(exc)),
        )

    async def _list_remote(self, path: str):
        transport = await self.manager.get_login(self.settings.last_cluster_id, self.settings.remembered_username, "浏览文件")
        absolute = await files.expand_remote_home(transport, path)
        return absolute, await files.listdir(transport, absolute)

    def _remote_listed(self, result) -> None:
        path, entries = result
        self.remote_cwd = path
        self.remote_path.setText(path)
        self.remote_list.clear()
        parent = posixpath.dirname(self.remote_cwd.rstrip("/")) or "/"
        self.remote_list.addItem(self._remote_item("..", parent, True))
        for entry in entries:
            item = QListWidgetItem(
                f"[目录] {entry.name}" if entry.is_dir else f"{entry.name}  ({entry.size} B)"
            )
            item.setData(Qt.UserRole, entry.path)
            item.setData(Qt.UserRole + 1, "dir" if entry.is_dir else "file")
            self.remote_list.addItem(item)

    def _remote_item(self, name: str, path: str, is_dir: bool) -> QListWidgetItem:
        item = QListWidgetItem(name)
        item.setData(Qt.UserRole, path)
        item.setData(Qt.UserRole + 1, "dir" if is_dir else "file")
        return item

    def _open_remote_item(self, item: QListWidgetItem) -> None:
        if item.data(Qt.UserRole + 1) == "dir":
            self.remote_path.setText(item.data(Qt.UserRole))
            self._refresh_remote()

    def _go_parent_remote(self) -> None:
        path = (self.remote_cwd or self.remote_path.text()).rstrip("/") or "/"
        parent = posixpath.dirname(path) or "/"
        if parent == path:
            return
        self.remote_path.setText(parent)
        self._refresh_remote()

    # -- transfers --------------------------------------------------------
    def _add_transfer(self, direction: str, name: str, status: str = "进行中") -> int:
        row = self.transfers.rowCount()
        self.transfers.insertRow(row)
        self.transfers.setItem(row, 0, QTableWidgetItem(direction))
        self.transfers.setItem(row, 1, QTableWidgetItem(name))
        self.transfers.setItem(row, 2, QTableWidgetItem(""))
        self.transfers.setItem(row, 3, QTableWidgetItem(status))
        return row

    def _upload(self) -> None:
        item = self.local_list.currentItem()
        if item is None or item.data(Qt.UserRole + 1) != "file":
            QMessageBox.information(self, "上传", "请选择一个本地文件。")
            return
        local = Path(item.data(Qt.UserRole))
        row = self._add_transfer("上传", local.name)

        async def upload():
            transport = await self.manager.get_login(self.settings.last_cluster_id, self.settings.remembered_username, "上传文件")
            directory = await files.expand_remote_home(transport, self.remote_cwd)
            return await files.upload_file(transport, local, posixpath.join(directory, local.name))

        def done(result):
            size, checksum = result
            self.transfers.setItem(row, 2, QTableWidgetItem(f"{size} B"))
            self.transfers.setItem(row, 3, QTableWidgetItem(f"完成 {checksum[:8]}"))
            self._refresh_remote()

        self.bridge.submit(upload(), on_done=done, on_error=lambda exc: self._transfer_failed(row, exc))

    def _download(self) -> None:
        item = self.remote_list.currentItem()
        if item is None or item.data(Qt.UserRole + 1) != "file":
            QMessageBox.information(self, "下载", "请选择一个远端文件。")
            return
        remote = item.data(Qt.UserRole)
        target_dir = Path(self.service.store.root) / "exports" / "downloads"
        target_dir.mkdir(parents=True, exist_ok=True)
        local = target_dir / posixpath.basename(remote)
        row = self._add_transfer("下载", posixpath.basename(remote))

        async def download():
            transport = await self.manager.get_login(self.settings.last_cluster_id, self.settings.remembered_username, "下载文件")
            return await files.download_file(transport, remote, local)

        def done(result):
            size, checksum = result
            self.transfers.setItem(row, 2, QTableWidgetItem(f"{size} B"))
            self.transfers.setItem(row, 3, QTableWidgetItem(f"完成 {checksum[:8]}"))

        self.bridge.submit(download(), on_done=done, on_error=lambda exc: self._transfer_failed(row, exc))

    def _transfer_failed(self, row: int, exc: BaseException) -> None:
        self.transfers.setItem(row, 3, QTableWidgetItem(f"失败：{exc}"))

    def _mkdir_remote(self) -> None:
        from PySide6.QtWidgets import QInputDialog

        name, ok = QInputDialog.getText(self, "新建目录", "目录名")
        if not ok or not name.strip():
            return
        path = posixpath.join(self.remote_cwd, name.strip())

        async def make():
            transport = await self.manager.get_login(self.settings.last_cluster_id, self.settings.remembered_username, "新建目录")
            absolute = await files.expand_remote_home(transport, path)
            sftp = await transport.sftp()
            await files.ensure_dir(sftp, absolute)

        self.bridge.submit(make(), on_done=lambda _: self._refresh_remote(), on_error=lambda exc: QMessageBox.warning(self, "失败", str(exc)))

    # -- terminal ---------------------------------------------------------
    def _open_terminal(self) -> None:
        if self.pty is not None:
            return
        self.term_status.setText("正在连接…")

        async def open_pty():
            transport = await self.manager.get_login(
                self.settings.last_cluster_id, self.settings.remembered_username, "交互终端"
            )
            return await transport.open_pty(120, 32)

        def opened(pty):
            self.pty = pty
            self.term_status.setText(f"已连接 {self.settings.last_cluster_id} 登录节点")
            self._pump_terminal()

        self.bridge.submit(open_pty(), on_done=opened, on_error=lambda exc: self.term_status.setText(f"连接失败：{exc}"))

    def _pump_terminal(self) -> None:
        if self.pty is None:
            return

        async def pump():
            try:
                while True:
                    data = await self.pty.read()
                    if not data:
                        break
                    self.term_signals.output.emit(data.decode("utf-8", errors="replace"))
            except Exception as exc:  # noqa: BLE001
                self.term_signals.output.emit(f"\n[连接中断：{exc}]\n")
            finally:
                self.term_signals.output.emit("\n[终端已关闭]\n")

        self.bridge.submit(pump(), on_done=lambda _: None, on_error=lambda exc: None)

    def _append_terminal(self, text: str) -> None:
        self.terminal.moveCursor(QTextCursor.MoveOperation.End)
        self.terminal.insertPlainText(text)
        self.terminal.moveCursor(QTextCursor.MoveOperation.End)

    def _send_terminal(self) -> None:
        text = self.term_input.text()
        self.term_input.clear()
        if self.pty is None:
            self.term_status.setText("请先打开终端")
            return
        self.bridge.submit(
            self.pty.write(text + "\n"),
            on_done=lambda _: None,
            on_error=lambda exc: self.term_status.setText(f"发送失败：{exc}"),
        )

    def _close_terminal(self) -> None:
        if self.pty is None:
            return
        pty = self.pty
        self.pty = None
        self.bridge.submit(pty.close(), on_done=lambda _: None, on_error=lambda exc: None)
        self.term_status.setText("终端已关闭")
