"""Read-only 3D structure viewer backed by the bundled 3Dmol.js."""

from __future__ import annotations

import base64
import json
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from ..domain.models import Structure, angle, dihedral, distance
from ..paths import viewer_dir

try:
    from PySide6.QtWebEngineWidgets import QWebEngineView
except ImportError:  # pragma: no cover - WebEngine is optional at runtime
    QWebEngineView = None


class StructureViewerDialog(QDialog):
    def __init__(self, structure: Structure, parent: QWidget | None = None):
        super().__init__(parent)
        self.structure = structure
        self.setWindowTitle(f"{structure.name} · {structure.formula}")
        self.resize(900, 620)
        layout = QHBoxLayout(self)
        self.web = None
        self.fallback_label: QLabel | None = None
        if QWebEngineView is not None:
            try:
                self.web = QWebEngineView(self)
                page = viewer_dir() / "index.html"
                self.web.load(QUrl.fromLocalFile(str(page)))
                self.web.loadFinished.connect(self._inject)
                layout.addWidget(self.web, 1)
            except Exception:  # noqa: BLE001 - fall back to text
                self.web = None
        if self.web is None:
            text = QLabel(
                "三维显示组件不可用。\n\n"
                + structure.to_xyz()
                + "\n提示：安装 PySide6-WebEngine 后可以旋转查看。"
            )
            text.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.fallback_label = text
            layout.addWidget(text, 1)
        layout.addWidget(self._measurement_panel())

    def _measurement_panel(self) -> QWidget:
        panel = QWidget()
        panel.setMaximumWidth(250)
        layout = QVBoxLayout(panel)
        layout.addWidget(QLabel("<b>测量</b>"))
        self.kind = QComboBox()
        self.kind.addItems(["距离 (Å)", "键角 (°)", "二面角 (°)"])
        self.kind.currentIndexChanged.connect(self._measure)
        layout.addWidget(self.kind)
        self.selectors = []
        for _ in range(4):
            row = QHBoxLayout()
            label = QLabel(f"原子 {len(self.selectors) + 1}")
            spin = QSpinBox()
            spin.setRange(1, max(1, len(self.structure.atoms)))
            spin.valueChanged.connect(self._measure)
            row.addWidget(label)
            row.addWidget(spin)
            layout.addLayout(row)
            self.selectors.append(spin)
        self.result = QLabel("—")
        self.result.setStyleSheet("font-size:15px; color:#79c0ff;")
        self.result.setWordWrap(True)
        layout.addWidget(self.result)
        layout.addWidget(QLabel("<b>组成</b>"))
        formula = QLabel(f"{self.structure.formula}\n{len(self.structure.atoms)} 个原子\n电荷 {self.structure.charge}，多重度 {self.structure.multiplicity}")
        formula.setWordWrap(True)
        layout.addWidget(formula)
        export_png = QPushButton("导出 PNG 图片…")
        export_png.clicked.connect(self._export_png)
        layout.addWidget(export_png)
        self.export_status = QLabel("")
        self.export_status.setWordWrap(True)
        self.export_status.setStyleSheet("color:#8b949e; font-size:11px;")
        layout.addWidget(self.export_status)
        layout.addStretch(1)
        self._update_visibility()
        return panel

    def _export_png(self) -> None:
        path, _ = QFileDialog.getSaveFileName(
            self,
            "导出结构图片",
            f"{self.structure.name}.png",
            "PNG 图片 (*.png)",
        )
        if not path:
            return
        self._png_target = path
        self.export_status.setText("正在导出 PNG…")
        if self.web is not None:
            self.web.page().runJavaScript(
                "(typeof viewer !== 'undefined' && viewer) ? viewer.pngURI() : ''",
                self._png_from_data_uri,
            )
            return
        self._grab_and_save(path)

    def _png_from_data_uri(self, data_uri) -> None:
        if isinstance(data_uri, str) and "," in data_uri:
            try:
                payload = data_uri.split(",", 1)[1]
                Path(self._png_target).write_bytes(base64.b64decode(payload))
            except Exception:  # noqa: BLE001 - fall back to a viewport grab
                self._grab_and_save(self._png_target)
                return
            self.export_status.setText(f"已导出 {self._png_target}")
            return
        self._grab_and_save(getattr(self, "_png_target", "structure.png"))

    def _grab_and_save(self, path: str) -> None:
        source = self.web if self.web is not None else self.fallback_label
        if source is None:
            QMessageBox.warning(self, "导出失败", "当前没有可导出的结构视图。")
            return
        pixmap = source.grab()
        if pixmap.isNull() or not pixmap.save(path, "PNG"):
            QMessageBox.warning(self, "导出失败", f"无法写入 {path}")
            return
        self.export_status.setText(f"已导出 {path}")

    def _update_visibility(self) -> None:
        needed = [2, 3, 4][self.kind.currentIndex()]
        for index, spin in enumerate(self.selectors):
            spin.setEnabled(index < needed)

    def _measure(self) -> None:
        self._update_visibility()
        atoms = self.structure.atoms
        indices = [s.value() - 1 for s in self.selectors]
        try:
            if self.kind.currentIndex() == 0:
                value = distance(atoms[indices[0]], atoms[indices[1]])
                self.result.setText(f"r = {value:.3f} Å")
            elif self.kind.currentIndex() == 1:
                value = angle(atoms[indices[0]], atoms[indices[1]], atoms[indices[2]])
                self.result.setText(f"∠ = {value:.2f}°")
            else:
                value = dihedral(atoms[indices[0]], atoms[indices[1]], atoms[indices[2]], atoms[indices[3]])
                self.result.setText(f"φ = {value:.2f}°")
        except IndexError:
            self.result.setText("—")

    def _inject(self, ok: bool) -> None:
        if not ok or self.web is None:
            return
        xyz = json.dumps(self.structure.to_xyz())
        self.web.page().runJavaScript(f"showMolecule({xyz});")


def show_structure(structure: Structure, parent: QWidget | None = None) -> None:
    StructureViewerDialog(structure, parent).exec()
