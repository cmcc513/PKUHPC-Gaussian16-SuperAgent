"""「波函数分析」sub-page of the results tab.

One run (or one local wavefunction file) at a time:

* left: the 3D viewer (molecule + orbital isosurface),
* right: a table (QTAIM critical points / atomic charges) or an orbital summary,
* bottom: run / cancel / export / explain.

Everything goes through :class:`MultiwfnService`, exactly like the agent tools.
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSplitter,
    QStackedWidget,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..domain.errors import AppError
from ..domain.models import RunRecord
from ..multiwfn import locator
from ..multiwfn.artifacts import downsample_cube, cube_text, read_cube
from ..multiwfn.fchk import FchkInput, parse_fchk
from ..multiwfn.service import CUBE_PREVIEW_MAX_POINTS, SCHEME_RECIPES, MultiwfnService
from ..workflows.service import WorkflowService
from .viewer import ViewerWidget
from .widgets import section_title


class WavefunctionPanel(QWidget):
    def __init__(self, bridge, settings, service: WorkflowService, parent=None):
        super().__init__(parent)
        self.bridge = bridge
        self.settings = settings
        self.service = service
        self.multiwfn = MultiwfnService(settings, service)
        self.run: RunRecord | None = None
        self.wavefunction: FchkInput | None = None
        self._calls: list = []
        self._send_call_id = ""
        self._busy = False
        self._explain: str = ""
        self._build()

    # -- construction ------------------------------------------------------
    def _build(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)

        top = QHBoxLayout()
        top.addWidget(section_title("波函数分析"))
        self.fchk_label = QLabel("未选择运行")
        self.fchk_label.setStyleSheet("color:#8b949e;")
        top.addWidget(self.fchk_label, 1)
        self.history_combo = QComboBox()
        self.history_combo.setMinimumWidth(150)
        self.history_combo.setToolTip("查看该运行之前各次分析的图与表")
        self.history_combo.currentIndexChanged.connect(self._history_changed)
        top.addWidget(QLabel("历史"))
        top.addWidget(self.history_combo)
        layout.addLayout(top)

        row = QHBoxLayout()
        self.download_button = QPushButton("formchk 并下载 fchk")
        self.download_button.setToolTip("在集群上把 chk 转成 fchk 并下载到本机（不弹确认框）")
        self.download_button.clicked.connect(self._download_fchk)
        row.addWidget(self.download_button)
        self.pick_button = QPushButton("选择本地 fchk…")
        self.pick_button.setToolTip("直接引用本地 .fchk/.fch/.molden/.wfn/.wfx，不复制进项目")
        self.pick_button.clicked.connect(self._pick_local)
        row.addWidget(self.pick_button)
        row.addStretch(1)
        layout.addLayout(row)

        controls = QHBoxLayout()
        controls.addWidget(QLabel("分析类型"))
        self.kind_combo = QComboBox()
        self.kind_combo.addItem("分子轨道", "orbitals.cube")
        self.kind_combo.addItem("QTAIM 拓扑", "qtaim.topology")
        self.kind_combo.addItem("原子电荷", "charges")
        self.kind_combo.currentIndexChanged.connect(self._kind_changed)
        controls.addWidget(self.kind_combo)
        self.params = QStackedWidget()
        self.params.addWidget(self._orbital_params())
        qtaim_hint = QLabel("从核位置、原子对中点与三原子中心搜临界点，并生成键路径。")
        qtaim_hint.setStyleSheet("color:#8b949e;")
        self.params.addWidget(qtaim_hint)
        self.params.addWidget(self._charge_params())
        controls.addWidget(self.params, 1)
        layout.addLayout(controls)

        splitter = QSplitter(Qt.Horizontal)
        self.viewer = ViewerWidget(self, eager=False)
        splitter.addWidget(self.viewer)
        self.table = QTableWidget(0, 0)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setMinimumWidth(280)
        splitter.addWidget(self.table)
        self.summary = QLabel("")
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color:#8b949e;")
        self.summary.setMinimumHeight(60)
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self.table, 1)
        right_layout.addWidget(self.summary)
        splitter.addWidget(right)
        splitter.setSizes([520, 380])
        layout.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.run_button = QPushButton("运行")
        self.run_button.clicked.connect(self._start)
        bottom.addWidget(self.run_button)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self._cancel)
        bottom.addWidget(self.cancel_button)
        self.export_png_button = QPushButton("导出 PNG")
        self.export_png_button.clicked.connect(self._export_png)
        bottom.addWidget(self.export_png_button)
        self.export_csv_button = QPushButton("导出 CSV")
        self.export_csv_button.clicked.connect(self._export_csv)
        bottom.addWidget(self.export_csv_button)
        bottom.addStretch(1)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        bottom.addWidget(self.status, 1)
        layout.addLayout(bottom)
        self._refresh_gate()

    def _orbital_params(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("轨道"))
        self.orbitals_input = QLineEdit("HOMO,LUMO")
        self.orbitals_input.setToolTip("支持 HOMO,LUMO、HOMO-1、LUMO+2 或 21-22")
        row.addWidget(self.orbitals_input, 2)
        row.addWidget(QLabel("质量"))
        self.quality_combo = QComboBox()
        for value, label in (("low", "低"), ("medium", "中"), ("high", "高")):
            self.quality_combo.addItem(label, value)
        self.quality_combo.setCurrentIndex(max(0, self.quality_combo.findData(self.settings.multiwfn.quality)))
        row.addWidget(self.quality_combo)
        row.addWidget(QLabel("等值面"))
        self.iso_spin = QDoubleSpinBox()
        self.iso_spin.setDecimals(3)
        self.iso_spin.setRange(0.001, 0.5)
        self.iso_spin.setSingleStep(0.005)
        self.iso_spin.setValue(0.02)
        row.addWidget(self.iso_spin)
        return page

    def _charge_params(self) -> QWidget:
        page = QWidget()
        row = QHBoxLayout(page)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel("电荷方案"))
        self.scheme_combo = QComboBox()
        for value in sorted(SCHEME_RECIPES):
            self.scheme_combo.addItem(value, value)
        row.addWidget(self.scheme_combo)
        row.addStretch(1)
        return page

    # -- wiring ------------------------------------------------------------
    def set_service(self, service: WorkflowService) -> None:
        self.service = service
        self.multiwfn = MultiwfnService(self.settings, service)
        self.run = None
        self.wavefunction = None
        self._refresh_gate()

    def set_run(self, run: RunRecord | None) -> None:
        self.run = run
        if run is None:
            self.fchk_label.setText("未选择运行")
        else:
            try:
                path = self.service.local_fchk(run.id) if run.id else None
            except Exception:  # noqa: BLE001 - a stale selection must not break the page
                path = None
            if path is not None and path.exists():
                self.fchk_label.setText(f"已就绪 {path.name} · {path.stat().st_size / (1024 * 1024):.1f} MB")
            else:
                self.fchk_label.setText("未下载 fchk（点“formchk 并下载 fchk”，或选择本地文件）")
            self.wavefunction = None
            self._load_history()
        self._refresh_gate()

    def refresh_gate(self) -> None:
        self._refresh_gate()

    def _refresh_gate(self) -> None:
        info = self.multiwfn.status()
        enabled = info.usable
        # The run button stays clickable so the click can explain *why* it cannot run;
        # hiding or disabling it silently is explicitly not allowed.
        self.run_button.setEnabled(not self._busy)
        self.download_button.setEnabled(self.run is not None and self.run.state.terminal and not self._busy)
        if not enabled:
            self.status.setText(locator.UNAVAILABLE_TEXT + "\n下一步：" + locator.SETUP_HINT)
            self.status.setStyleSheet("color:#d29922;")
            self.summary.setText("未启用 Multiwfn：启用并设置路径后即可运行分子轨道 / QTAIM / 原子电荷分析。")
        elif self.status.styleSheet():
            self.status.setStyleSheet("")
        self.iso_spin.setEnabled(enabled)

    def _kind_changed(self, index: int) -> None:
        self.params.setCurrentIndex(max(0, min(index, self.params.count() - 1)))

    # -- actions -----------------------------------------------------------
    def _download_fchk(self) -> None:
        if self.run is None:
            QMessageBox.information(self, "波函数分析", "先在上面的运行列表里选一个已结束的任务。")
            return
        run = self.run
        self._set_busy(True, "正在 formchk…")

        async def work():
            return await self.service.prepare_fchk(
                run, on_progress=lambda stage, done, total: self._progress(stage, done, total)
            )

        self._send_call_id = self.bridge.submit(work(), on_done=self._fchk_ready, on_error=self._failed)

    def _progress(self, stage: str, done: int, total: int) -> None:
        if total:
            self.status.setText(f"{stage} {done / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MB")
        else:
            self.status.setText(stage)

    def _fchk_ready(self, record) -> None:
        self._set_busy(False)
        path = self.service.store.abspath(record.local_relpath)
        self.fchk_label.setText(f"已就绪 {path.name} · {record.size / (1024 * 1024):.1f} MB")
        self.status.setText(f"已下载 {path.name}（{record.size / (1024 * 1024):.2f} MB）")
        QMessageBox.information(
            self, "fchk 已就绪", f"{path}\n{record.size / (1024 * 1024):.2f} MB\nSHA256 {record.sha256[:16]}…"
        )
        self._refresh_gate()

    def _pick_local(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择本地波函数文件",
            "",
            "波函数 (*.fchk *.fch *.molden *.wfn *.wfx);;所有文件 (*)",
        )
        if not path:
            return
        try:
            self.wavefunction = self.multiwfn.resolve_input(fchk_path=path)
        except AppError as exc:
            QMessageBox.warning(self, "无法使用该文件", exc.user_text())
            return
        size_mb = self.wavefunction.size / (1024 * 1024)
        self.fchk_label.setText(f"外部文件 {Path(path).name} · 已校验（{size_mb:.1f} MB）")
        self.status.setText("已登记外部 fchk（只引用，不复制进项目）")

    def _start(self) -> None:
        if self._busy:
            return
        if not self.multiwfn.status().usable:
            QMessageBox.warning(self, "未配置 Multiwfn", locator.UNAVAILABLE_TEXT + "\n\n" + locator.SETUP_HINT)
            return
        kind = self.kind_combo.currentData()
        recipe_id = kind
        params: dict = {}
        if kind == "charges":
            recipe_id = SCHEME_RECIPES[str(self.scheme_combo.currentData())]
        if kind == "orbitals.cube":
            params = {
                "orbitals": self.orbitals_input.text().strip() or "HOMO,LUMO",
                "quality": self.quality_combo.currentData(),
            }
        run_id = self.run.id if self.run is not None and self.wavefunction is None else ""
        fchk_path = str(self.wavefunction.path) if self.wavefunction is not None else ""
        if not run_id and not fchk_path:
            QMessageBox.information(self, "波函数分析", "先选一个运行并下载 fchk，或选择一个本地 fchk 文件。")
            return
        self._set_busy(True, "正在运行 Multiwfn…")

        async def work():
            return await self.multiwfn.analyze(
                recipe_id, run_id=run_id, fchk_path=fchk_path, params=params
            )

        self._send_call_id = self.bridge.submit(work(), on_done=self._analyzed, on_error=self._failed)

    def _cancel(self) -> None:
        if self._send_call_id:
            self.bridge.cancel(self._send_call_id)
        self._set_busy(False, "已取消")

    def _failed(self, error) -> None:
        self._set_busy(False)
        if isinstance(error, AppError):
            self.status.setText(error.user_text())
        else:
            self.status.setText(f"失败：{error}")

    def _analyzed(self, result) -> None:
        self._set_busy(False)
        self.status.setText(result.content)
        self._load_history(select=result.call.id)
        self._render_call(result.call.id)

    def _set_busy(self, busy: bool, message: str = "") -> None:
        self._busy = busy
        self.cancel_button.setEnabled(busy)
        self.run_button.setEnabled(not busy)
        if message:
            self.status.setText(message)

    # -- history -----------------------------------------------------------
    def _load_history(self, select: str = "") -> None:
        try:
            self._calls = self.multiwfn.history(self.run.id if self.run is not None else "")
        except Exception:  # noqa: BLE001 - unknown/removed run
            self._calls = []
        self.history_combo.blockSignals(True)
        self.history_combo.clear()
        for call in self._calls:
            label = f"{call.started_at[11:19]} · {call.recipe_id.replace('.', ' ')} · {call.status}"
            self.history_combo.addItem(label, call.id)
        index = self.history_combo.findData(select) if select else 0
        if index >= 0:
            self.history_combo.setCurrentIndex(index)
        self.history_combo.blockSignals(False)
        if self._calls:
            self._render_call(self._calls[max(0, index)].id)

    def _history_changed(self, index: int) -> None:
        call_id = self.history_combo.currentData()
        if call_id:
            self._render_call(str(call_id))

    def _render_call(self, call_id: str) -> None:
        call = self.multiwfn.get_call(call_id)
        if call is None:
            return
        try:
            data = json.loads(call.result_json or "{}")
        except ValueError:
            data = {}
        self._explain = self._explain_text(call, data)
        if call.status != "ok":
            self.status.setText(f"{call.recipe_id} 失败：{call.error}")
            self.table.setRowCount(0)
            self.table.setColumnCount(0)
            self.summary.setText(call.error)
            return
        if call.recipe_id == "orbitals.cube":
            self._render_orbitals(call, data)
        elif call.recipe_id.startswith("qtaim"):
            self._fill_table(
                ["#", "类型", "原子", "ρ (a.u.)", "∇²ρ (a.u.)", "ε"],
                [
                    [
                        str(cp.get("index", "")),
                        cp.get("type", ""),
                        "-".join(str(atom.get("element")) for atom in cp.get("atoms") or []),
                        _fmt(cp.get("rho")),
                        _fmt(cp.get("laplacian")),
                        _fmt(cp.get("ellipticity"), 4),
                    ]
                    for cp in (data.get("bcp") or [])
                ],
            )
            self.summary.setText(
                f"{data.get('cp_count', 0)} 个临界点：{len(data.get('bcp') or [])} 个 BCP、"
                f"{len(data.get('rcp') or [])} 个 RCP；ρ/∇²ρ/ε 来自 CPprop.txt"
            )
            self._show_image(call, "qtaim.png")
        else:
            self._fill_table(
                ["原子", "元素", "电荷 (e)"],
                [
                    [str(item.get("atom", "")), item.get("element", ""), _fmt(item.get("charge"), 4)]
                    for item in (data.get("atoms") or [])
                ],
            )
            total = sum(float(item.get("charge") or 0) for item in data.get("atoms") or [])
            self.summary.setText(f"{data.get('scheme', '')} 电荷，总和 {total:+.4f} e")
            self._show_image(call, "charges.png")

    def _render_orbitals(self, call, data: dict) -> None:
        cubes = data.get("cubes") or []
        self._fill_table(
            ["轨道", "#", "能量 (a.u.)", "cube"],
            [
                [item.get("label", ""), str(item.get("index", "")), _fmt(item.get("energy"), 5), item.get("file", "")]
                for item in cubes
            ],
        )
        gap = data.get("gap")
        self.summary.setText(
            "、".join(f"{item.get('label')} = {item.get('energy'):.5f} a.u." for item in cubes)
            + (f"；gap = {gap:.5f} a.u." if isinstance(gap, float) else "")
        )
        folder = self.service.store.root / "multiwfn" / call.id
        preferred = next((item for item in cubes if item.get("label") == "HOMO"), cubes[0] if cubes else None)
        if preferred:
            cube_path = folder / preferred["file"]
            if cube_path.exists():
                try:
                    cube = read_cube(cube_path)
                    lighter, _steps = downsample_cube(cube, CUBE_PREVIEW_MAX_POINTS)
                    try:
                        info = parse_fchk(self._wavefunction_path(call))
                        xyz = _xyz_from_fchk(info)
                    except Exception:  # noqa: BLE001 - viewer still works without atoms
                        xyz = ""
                    self.viewer.show_volume(
                        cube_text(lighter, f"{preferred['label']}"),
                        xyz=xyz,
                        iso=float(self.iso_spin.value()),
                    )
                    self.status.setText(
                        f"已显示 {preferred['label']} 等值面（网格 {lighter.counts[0]}×{lighter.counts[1]}×{lighter.counts[2]}）"
                    )
                except Exception as exc:  # noqa: BLE001 - keep the table usable
                    self.status.setText(f"等值面渲染失败：{exc}")

    def _wavefunction_path(self, call) -> Path:
        for candidate in (
            self.service.store.abspath(call.input_relpath) if call.input_relpath else None,
            Path(call.input_relpath) if call.input_relpath else None,
        ):
            if candidate is not None and candidate.exists():
                return candidate
        raise FileNotFoundError(call.input_relpath)

    def _show_image(self, call, name: str) -> None:
        path = self.service.store.root / "multiwfn" / call.id / name
        if not path.exists():
            return
        try:
            info = parse_fchk(self._wavefunction_path(call))
            self.viewer.show_molecule(_xyz_from_fchk(info))
        except Exception:  # noqa: BLE001 - the table is still useful without a 3D view
            pass
        self.status.setText(f"配图：{path}")

    def _fill_table(self, headers: list[str], rows: list[list[str]]) -> None:
        self.table.setColumnCount(len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.setRowCount(len(rows))
        for row_index, row in enumerate(rows):
            for column, value in enumerate(row):
                item = QTableWidgetItem(str(value))
                item.setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
                self.table.setItem(row_index, column, item)
        self.table.resizeColumnsToContents()

    # -- export ------------------------------------------------------------
    def _export_png(self) -> None:
        name = self.history_combo.currentText() or "wavefunction"
        path, _ = QFileDialog.getSaveFileName(
            self, "导出图片", f"{name.replace(' ', '_')}.png", "PNG 图片 (*.png)"
        )
        if not path:
            return

        def done(ok: bool, message: str) -> None:
            self.status.setText(f"已导出 {message}" if ok else message)

        self.viewer.export_png(path, done)

    def _export_csv(self) -> None:
        if self.table.rowCount() == 0:
            QMessageBox.information(self, "导出 CSV", "当前没有可导出的表格。")
            return
        path, _ = QFileDialog.getSaveFileName(self, "导出 CSV", "wavefunction.csv", "CSV (*.csv)")
        if not path:
            return
        with open(path, "w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.writer(handle)
            headers = [self.table.horizontalHeaderItem(i).text() for i in range(self.table.columnCount())]
            writer.writerow(headers)
            for row in range(self.table.rowCount()):
                writer.writerow(
                    [
                        self.table.item(row, column).text() if self.table.item(row, column) else ""
                        for column in range(self.table.columnCount())
                    ]
                )
        self.status.setText(f"已导出 {path}")

    def explain_text(self) -> str:
        return self._explain

    def _explain_text(self, call, data: dict) -> str:
        head = f"波函数分析（{call.recipe_id}，Multiwfn {call.multiwfn_version}）"
        if call.recipe_id == "orbitals.cube":
            cubes = data.get("cubes") or []
            body = "；".join(
                f"{item.get('label')}(#{item.get('index')}) {item.get('energy'):.5f} a.u." for item in cubes
            )
            gap = data.get("gap")
            return f"{head}：{body}" + (f"，HOMO-LUMO gap {gap:.5f} a.u." if isinstance(gap, float) else "")
        if call.recipe_id.startswith("qtaim"):
            return (
                f"{head}：{data.get('cp_count', 0)} 个临界点，"
                f"{len(data.get('bcp') or [])} 个键临界点；可用 ρ 与 ε 讨论键的强弱与共价性。"
            )
        atoms = data.get("atoms") or []
        return f"{head}：{len(atoms)} 个原子的电荷，总和 {sum(float(a.get('charge') or 0) for a in atoms):+.4f} e。"


def _fmt(value, digits: int = 3) -> str:
    if value is None:
        return "—"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return str(value)


def _xyz_from_fchk(info) -> str:
    from ..multiwfn.render import ELEMENTS

    lines = [str(info.natoms), "wavefunction"]
    for number, coords in zip(info.atomic_numbers, info.coords_bohr):
        symbol = ELEMENTS[number - 1] if 1 <= number <= len(ELEMENTS) else "C"
        x, y, z = (value * 0.529177210903 for value in coords)
        lines.append(f"{symbol} {x:.6f} {y:.6f} {z:.6f}")
    return "\n".join(lines) + "\n"
