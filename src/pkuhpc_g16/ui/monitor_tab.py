"""Task monitor: scheduler state, Gaussian stage, sync and comparison.

Each cluster gets its own table page, so switching the active cluster switches the
whole view instead of mixing runs from different machines (which used to happen
because 未名二号 became the default cluster).  A cluster that is not logged in shows
an empty table — there is nothing meaningful to poll there.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtCore import QUrl
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..domain.models import NodeRole, RunRecord, RunState, ScienceState
from ..domain.errors import StoreClosedError
from ..workflows.service import WorkflowService
from .widgets import section_title

STATE_TONES = {
    RunState.PENDING: QColor("#3b2b0f"),
    RunState.RUNNING: QColor("#132b45"),
    RunState.COMPLETED: QColor("#12351f"),
    RunState.FAILED: QColor("#3b1d1d"),
    RunState.CANCELLED: QColor("#21262d"),
    RunState.SUBMIT_UNVERIFIED: QColor("#3b2b0f"),
    RunState.UNKNOWN: QColor("#21262d"),
}

COLUMNS = (
    "任务名称",
    "任务类型",
    "集群作业号",
    "运行状态",
    "排队原因",
    "Gaussian 阶段",
    "科学检查",
    "最后更新",
    "尝试",
    "机时费",
)
COLUMN_WIDTHS = (180, 130, 120, 100, 110, 110, 100, 175, 60)


@dataclass
class ClusterPage:
    """Widgets belonging to one cluster's table."""

    cluster_id: str
    page: QWidget
    table: QTableWidget
    details: QTextBrowser
    runs: list[RunRecord] = field(default_factory=list)


class MonitorTab(QWidget):
    compare_ready = Signal(object)
    explain_requested = Signal(object)

    def __init__(self, bridge, settings, service: WorkflowService, manager=None, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.service = service
        self.manager = manager
        self._pages: dict[str, ClusterPage] = {}
        self._cluster_id = settings.last_cluster_id
        self._runs: list[RunRecord] = []
        self._shut = False
        self._build()
        self.set_service(service)
        self.timer = QTimer(self)
        self.timer.setInterval(15000)
        self.timer.timeout.connect(lambda: self._refresh(selected_only=False, silent=True))
        self.timer.start()

    def shutdown(self) -> None:
        """Stop polling before the project behind this tab is closed."""
        self._shut = True
        timer = getattr(self, "timer", None)
        if timer is not None:
            timer.stop()

    # -- per-cluster pages ------------------------------------------------
    def _make_page(self, cluster_id: str) -> ClusterPage:
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        table = QTableWidget(0, len(COLUMNS))
        table.setHorizontalHeaderLabels(list(COLUMNS))
        table.setSelectionBehavior(QTableWidget.SelectRows)
        table.setSelectionMode(QTableWidget.ExtendedSelection)
        table.horizontalHeader().setStretchLastSection(True)
        header = table.horizontalHeader()
        for column, width in enumerate(COLUMN_WIDTHS):
            header.setSectionResizeMode(column, QHeaderView.Interactive)
            table.setColumnWidth(column, width)
        table.verticalHeader().setDefaultSectionSize(28)
        table.itemSelectionChanged.connect(self._show_details)
        table.itemDoubleClicked.connect(self._rename_from_item)
        table.setContextMenuPolicy(Qt.CustomContextMenu)
        table.customContextMenuRequested.connect(self._table_menu)
        layout.addWidget(table, 1)
        details = QTextBrowser()
        details.setMinimumHeight(150)
        layout.addWidget(details)
        entry = ClusterPage(cluster_id=cluster_id, page=page, table=table, details=details)
        self.stack.addWidget(page)
        self._pages[cluster_id] = entry
        return entry

    def _page(self, cluster_id: str = "") -> ClusterPage:
        target = cluster_id or self._cluster_id
        return self._pages.get(target) or self._make_page(target)

    @property
    def cluster_id(self) -> str:
        return self._cluster_id

    @property
    def table(self) -> QTableWidget:
        return self._page().table

    @property
    def details(self) -> QTextBrowser:
        return self._page().details

    def set_cluster(self, cluster_id: str) -> None:
        """Switch to another cluster's table ('' or unknown keeps an empty page)."""
        self._cluster_id = cluster_id or ""
        page = self._page()
        self.stack.setCurrentWidget(page.page)
        self.refresh_table()

    def _cluster_logged_in(self) -> bool:
        if self.manager is None:
            # No connection manager (e.g. embedded/offline use): keep showing runs.
            return True
        try:
            return self.manager.endpoint_state(self._cluster_id, NodeRole.LOGIN) == "已连接"
        except Exception:  # noqa: BLE001 - a broken manager must not break the table
            return False

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(section_title("任务监控"))
        self.cluster_label = QLabel("")
        self.cluster_label.setStyleSheet("color:#8b949e;")
        top.addWidget(self.cluster_label)
        self.summary = QLabel("")
        top.addWidget(self.summary, 1)
        self.auto_check = QCheckBox("自动刷新")
        self.auto_check.setChecked(True)
        self.auto_check.toggled.connect(lambda on: self.timer.start() if on else self.timer.stop())
        top.addWidget(self.auto_check)
        layout.addLayout(top)

        self.stack = QStackedWidget()
        layout.addWidget(self.stack, 1)
        self._page()

        controls = QHBoxLayout()
        refresh = QPushButton("刷新")
        refresh.clicked.connect(lambda: self._refresh(selected_only=False))
        controls.addWidget(refresh)
        sync = QPushButton("同步并解析")
        sync.clicked.connect(self._sync)
        controls.addWidget(sync)
        self.fchk_button = QPushButton("formchk 并下载 fchk")
        self.fchk_button.setToolTip("把该运行的 chk 转成 fchk 并下载到本机，用于「结果与报告 → 波函数分析」")
        self.fchk_button.setEnabled(False)
        self.fchk_button.clicked.connect(self._prepare_fchk)
        controls.addWidget(self.fchk_button)
        cancel = QPushButton("取消作业")
        cancel.clicked.connect(self._cancel)
        controls.addWidget(cancel)
        compare = QPushButton("比较选中")
        compare.clicked.connect(self._compare)
        controls.addWidget(compare)
        explain = QPushButton("在对话中解释")
        explain.clicked.connect(self._explain)
        controls.addWidget(explain)
        open_dir = QPushButton("打开运行目录")
        open_dir.clicked.connect(self._open_local)
        controls.addWidget(open_dir)
        controls.addStretch(1)
        layout.addLayout(controls)

    def set_service(self, service: WorkflowService) -> None:
        self.service = service
        self._shut = False
        self.refresh_table()

    def _store_available(self) -> bool:
        if self._shut:
            return False
        store = getattr(self.service, "store", None)
        return store is not None and not getattr(store, "closed", False)

    # -- table ------------------------------------------------------------
    def refresh_table(self) -> None:
        if not self._store_available():
            return
        page = self._page()
        try:
            runs = self.service.store.list_runs()
        except StoreClosedError:
            return
        cluster = None
        try:
            cluster = self.settings.cluster(self._cluster_id)
        except KeyError:
            cluster = None
        self.cluster_label.setText(f"{cluster.name}（{self._cluster_id}）" if cluster else self._cluster_id or "未选择集群")
        if not self._cluster_logged_in():
            page.runs = []
            page.table.setRowCount(0)
            page.details.clear()
            self._runs = []
            self.summary.setText(f"未登录 {self._cluster_id or '集群'}：登录后显示该集群的任务")
            return
        page.runs = [run for run in runs if run.cluster_id == self._cluster_id]
        if page is self._pages.get(self._cluster_id):
            self._runs = page.runs
        page.table.setRowCount(len(page.runs))
        for row, run in enumerate(page.runs):
            values = [
                run.display_name,
                self.service.task_type(run) or "—",
                run.job_id or "—",
                run.state.label_zh,
                run.queue_reason or "—",
                run.gaussian_stage.label_zh,
                run.science_state.label_zh,
                run.updated_at.replace("T", " ")[:19],
                str(run.attempt),
                f"{run.cost:.2f}" if run.elapsed else "—",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                item.setData(Qt.UserRole, run.id)
                if column == 3:
                    item.setBackground(STATE_TONES.get(run.state, QColor("#21262d")))
                    item.setForeground(QColor("#e6edf3"))
                if column == 0:
                    item.setToolTip(f"双击或右键重命名；作业名 {run.job_name}")
                if column == 9:
                    item.setToolTip(
                        f"{run.partition or '—'} / QOS {run.qos or '—'} / "
                        f"{run.nproc or '?'} 核 / {run.elapsed or '时长未知'}"
                    )
                page.table.setItem(row, column, item)
        self.summary.setText(f"共 {len(page.runs)} 个任务")
        if page.runs and not page.table.selectedItems():
            page.table.selectRow(0)
        self._show_details()

    # -- renaming ---------------------------------------------------------
    def _table_menu(self, pos) -> None:
        item = self.table.itemAt(pos)
        if item is None:
            return
        menu = QMenu(self)
        rename = menu.addAction("重命名任务…")
        action = menu.exec(self.table.viewport().mapToGlobal(pos))
        if action is rename:
            self._rename_run(self._runs[item.row()] if 0 <= item.row() < len(self._runs) else None)

    def _rename_from_item(self, item: QTableWidgetItem) -> None:
        row = item.row()
        if 0 <= row < len(self._runs):
            self._rename_run(self._runs[row])

    def _rename_run(self, run: RunRecord | None) -> None:
        if run is None:
            return
        name, ok = QInputDialog.getText(self, "重命名任务", "任务名称", text=run.display_name)
        if not ok or not name.strip():
            return
        try:
            renamed = self.service.rename_run(run.id, name)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user
            QMessageBox.warning(self, "重命名失败", str(exc))
            return
        self.refresh_table()
        self.summary.setText(f"已重命名为 {renamed.display_name}")

    def _selected_runs(self) -> list[RunRecord]:
        rows = sorted({index.row() for index in self.table.selectedIndexes()})
        return [self._runs[row] for row in rows if 0 <= row < len(self._runs)]

    def focus_run(self, run_id: str) -> bool:
        for row, run in enumerate(self._runs):
            if run.id == run_id:
                self.table.selectRow(row)
                self.table.scrollToItem(self.table.item(row, 0))
                self._show_details()
                return True
        return False

    def _show_details(self) -> None:
        runs = self._selected_runs()
        self._refresh_fchk_button(runs)
        if not runs:
            self.details.clear()
            return
        run = runs[0]
        checks = self.service.store.list_checks(run.id)
        observations = self.service.store.list_observations(run.id)
        files = self.service.store.list_files(run.id)
        lines = [
            f"<b>{run.display_name}</b>　<span style='color:#8b949e'>任务类型：{self.service.task_type(run) or '—'}</span>",
            f"运行 ID：{run.id}　作业号：{run.job_id or '—'}　尝试：{run.attempt}",
            f"集群作业名：{run.job_name}",
            f"远端目录：{run.remote_dir}",
            f"本地目录：{run.local_dir}",
            f"状态：{run.state.label_zh}　阶段：{run.gaussian_stage.label_zh}　检查：{run.science_state.label_zh}",
            f"资源：{run.partition or '—'} / QOS {run.qos or '—'} / {run.nproc or '?'} 核 / "
            f"{run.mem or '—'} / 运行时长 {run.elapsed or '未知'} / 机时费 {run.cost:.2f} 元",
        ]
        if run.last_error:
            lines.append(f"<span style='color:#ff7b72'>错误：{run.last_error}</span>")
        if checks:
            lines.append("<b>科学检查</b>")
            lines.extend(
                f"· {check['name']}：{ScienceState(check['state']).label_zh if check['state'] in ScienceState._value2member_map_ else check['state']} {check['detail']}"
                for check in checks
            )
        if observations:
            lines.append("<b>观测值</b>")
            lines.extend(f"· {o.quantity} = {o.value:.8g} {o.unit}（第 {o.line} 行）" for o in observations[:8])
        if files:
            lines.append("<b>文件</b>")
            lines.extend(f"· {f.role}: {f.local_relpath}（{f.size} 字节）" for f in files)
        self.details.setHtml("<br>".join(lines))

    # -- actions ----------------------------------------------------------
    def _refresh_fchk_button(self, runs: list[RunRecord]) -> None:
        button = getattr(self, "fchk_button", None)
        if button is None:
            return
        run = runs[0] if len(runs) == 1 else None
        button.setEnabled(bool(run and run.state.terminal and run.job_id))

    def _prepare_fchk(self) -> None:
        runs = self._selected_runs()
        if len(runs) != 1:
            QMessageBox.information(self, "formchk", "请选择一个已结束的运行。")
            return
        run = runs[0]
        if not run.state.terminal:
            QMessageBox.information(self, "formchk", "作业还没有结束，无法提取 fchk。")
            return
        self.fchk_button.setEnabled(False)

        def progress(stage: str, done: int, total: int) -> None:
            if total:
                self.summary.setText(f"{stage} {done / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MB")
            else:
                self.summary.setText(stage)

        async def work():
            return await self.service.prepare_fchk(run, on_progress=progress)

        self.bridge.submit(
            work(),
            on_done=self._fchk_ready,
            on_error=self._fchk_failed,
        )

    def _fchk_ready(self, record) -> None:
        if not self._store_available():
            return
        path = self.service.store.abspath(record.local_relpath)
        size_mb = record.size / (1024 * 1024)
        self.summary.setText(f"已下载 {path.name}（{size_mb:.2f} MB）")
        self.refresh_table()
        QMessageBox.information(
            self,
            "fchk 已下载",
            f"{path}\n{size_mb:.2f} MB\nSHA256 {record.sha256[:16]}…\n\n"
            "到「结果与报告 → 波函数分析」即可做分子轨道 / QTAIM / 原子电荷分析。",
        )

    def _fchk_failed(self, error) -> None:
        if not self._store_available():
            return
        self.summary.setText(str(error))
        self._refresh_fchk_button(self._selected_runs())
        QMessageBox.warning(self, "提取 fchk 失败", str(error))

    def _refresh(self, selected_only: bool = True, silent: bool = False) -> None:
        if not self._store_available():
            return
        runs = self._selected_runs() if selected_only else self._runs
        runs = [r for r in runs if r.job_id]
        if not runs:
            if not silent:
                self.summary.setText("没有需要刷新的作业")
            return

        async def refresh_all():
            updated = []
            for run in runs:
                try:
                    updated.append(await self.service.refresh(run))
                except Exception as exc:  # noqa: BLE001
                    updated.append((run, exc))
            return updated

        self.bridge.submit(refresh_all(), on_done=self._refreshed, on_error=lambda exc: self.summary.setText(str(exc)))

    def _refreshed(self, updated) -> None:
        if not self._store_available():
            return
        errors = [item for item in updated if isinstance(item, tuple)]
        self.refresh_table()
        if errors:
            self.summary.setText(f"刷新完成，{len(errors)} 个失败：{errors[0][1]}")
        else:
            self.summary.setText(f"刷新完成（{len(updated)} 个运行）")

    def _sync(self) -> None:
        runs = self._selected_runs() or [r for r in self._runs if r.state.terminal][:1]
        if not runs:
            QMessageBox.information(self, "同步", "请选择已完成的运行。")
            return

        async def sync_all():
            results = []
            for run in runs:
                try:
                    if run.state.active:
                        run = await self.service.refresh(run)
                    if not run.state.terminal:
                        results.append((run.display_name, "作业尚未结束", None))
                        continue
                    report = await self.service.sync_and_parse(run)
                    results.append((run.display_name, run.science_state.label_zh, report))
                except Exception as exc:  # noqa: BLE001
                    results.append((run.display_name, f"失败：{exc}", None))
            return results

        self.bridge.submit(sync_all(), on_done=self._synced, on_error=lambda exc: QMessageBox.warning(self, "同步失败", str(exc)))

    def _synced(self, results) -> None:
        if not self._store_available():
            return
        self.refresh_table()
        text = "；".join(f"{name}：{status}" for name, status, _ in results)
        self.summary.setText(text)
        QMessageBox.information(self, "同步完成", text)

    def _cancel(self) -> None:
        runs = self._selected_runs()
        if not runs:
            return
        run = runs[0]
        answer = QMessageBox.question(
            self,
            "取消作业",
            f"确定取消 {run.display_name}（作业号 {run.job_id}）？这会终止正在运行的计算。",
        )
        if answer != QMessageBox.Yes:
            return
        self.bridge.submit(
            self.service.cancel(run),
            on_done=lambda ok: (self.refresh_table(), self.summary.setText("已请求取消")),
            on_error=lambda exc: QMessageBox.warning(self, "取消失败", str(exc)),
        )

    def _compare(self) -> None:
        runs = self._selected_runs()
        if len(runs) < 2:
            QMessageBox.information(self, "比较", "请选择两个或多个运行。")
            return
        for run in runs:
            if self.service.report(run) is None:
                QMessageBox.information(self, "比较", f"{run.display_name} 还没有本地日志，请先同步。")
                return
        result = self.service.compare([run.id for run in runs])
        self.compare_ready.emit(result)

    def _explain(self) -> None:
        runs = self._selected_runs()
        if runs:
            self.explain_requested.emit(runs[0])

    def _open_local(self) -> None:
        runs = self._selected_runs()
        if not runs:
            return
        path = Path(self.service.store.abspath(runs[0].local_dir))
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))
