"""Read-only 3D viewer backed by the bundled 3Dmol.js.

``ViewerWidget`` is the reusable piece: the structure dialog and the
「波函数分析」sub-page both embed it, so molecules, orbital isosurfaces and PNG
export all go through one code path.
"""

from __future__ import annotations

import base64
import json
from pathlib import Path
from typing import Callable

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


class ViewerWidget(QWidget):
    """3Dmol view with graceful fallback to a text label (no WebEngine).

    ``eager=False`` defers creating the Chromium view until something is actually
    rendered — creating one per tab is slow and left nothing but teardown crashes
    in tests that never look at the 3D view.
    """

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        hint: str = "左键旋转 · 滚轮缩放 · 右键平移",
        eager: bool = True,
    ):
        super().__init__(parent)
        self.web = None
        self.fallback_label: QLabel | None = None
        self._pending: list[str] = []
        self._loaded = False
        self._hint = hint
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        if eager:
            self.ensure_view()

    def ensure_view(self) -> bool:
        """Create the WebEngine view on demand; returns ``True`` when available."""
        if self.web is not None:
            return True
        if self.fallback_label is not None:
            return False
        if QWebEngineView is None:
            self._make_fallback()
            return False
        try:
            self.web = QWebEngineView(self)
            self.web.load(QUrl.fromLocalFile(str(viewer_dir() / "index.html")))
            self.web.loadFinished.connect(self._on_loaded)
            self._layout.addWidget(self.web, 1)
            return True
        except Exception:  # noqa: BLE001 - fall back to text
            self.web = None
            self._make_fallback()
            return False

    def _make_fallback(self) -> None:
        self.fallback_label = QLabel(f"三维显示组件不可用。\n\n{self._hint}")
        self.fallback_label.setWordWrap(True)
        self.fallback_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        self._layout.addWidget(self.fallback_label, 1)

    # -- rendering --------------------------------------------------------
    def _on_loaded(self, ok: bool) -> None:
        self._loaded = bool(ok)
        if not ok:
            return
        pending, self._pending = self._pending, []
        for script in pending:
            self._run(script)

    def _run(self, script: str) -> None:
        self.ensure_view()
        if self.web is None:
            return
        if not self._loaded:
            self._pending.append(script)
            return
        self.web.page().runJavaScript(script)

    def show_molecule(self, xyz: str) -> None:
        self._run(f"showMolecule({json.dumps(xyz)});")

    def show_volume(
        self,
        cube_text: str,
        *,
        xyz: str = "",
        iso: float = 0.02,
        positive: str = "#e5484d",
        negative: str = "#3fb0f0",
        opacity: float = 0.85,
        clear: bool = True,
    ) -> None:
        payload = json.dumps(
            {
                "cube": cube_text,
                "xyz": xyz,
                "iso": float(iso),
                "pos": positive,
                "neg": negative,
                "opacity": float(opacity),
                "clear": bool(clear),
            }
        )
        self._run(f"showVolume({payload});")

    def reset_view(self) -> None:
        self._run("if (viewer) { viewer.removeAllShapes(); viewer.removeAllSurfaces(); viewer.render(); }")

    # -- export -----------------------------------------------------------
    def export_png(self, path: str | Path, on_done: Callable[[bool, str], None] | None = None) -> None:
        target = str(path)

        def finish(ok: bool, message: str) -> None:
            if on_done is not None:
                on_done(ok, message)

        if self.web is None:
            pixmap = self.fallback_label.grab() if self.fallback_label is not None else None
            if pixmap is None or pixmap.isNull() or not pixmap.save(target, "PNG"):
                finish(False, f"无法写入 {target}")
                return
            finish(True, target)
            return

        def receive(data_uri) -> None:
            if isinstance(data_uri, str) and "," in data_uri:
                try:
                    Path(target).write_bytes(base64.b64decode(data_uri.split(",", 1)[1]))
                    finish(True, target)
                    return
                except Exception:  # noqa: BLE001 - fall back to a viewport grab
                    pass
            pixmap = self.web.grab() if self.web is not None else None
            if pixmap is None or pixmap.isNull() or not pixmap.save(target, "PNG"):
                finish(False, f"无法写入 {target}")
                return
            finish(True, target)

        self.web.page().runJavaScript(
            "(typeof viewer !== 'undefined' && viewer) ? viewer.pngURI() : ''", receive
        )


class StructureViewerDialog(QDialog):
    def __init__(self, structure: Structure, parent: QWidget | None = None):
        super().__init__(parent)
        self.structure = structure
        self.setWindowTitle(f"{structure.name} · {structure.formula}")
        self.resize(900, 620)
        layout = QHBoxLayout(self)
        self.viewer = ViewerWidget(
            self,
            hint=structure.to_xyz() + "\n提示：安装 PySide6-WebEngine 后可以旋转查看。",
            eager=True,
        )
        # Kept for callers that poke at the raw widgets (existing tests do this).
        self.web = self.viewer.web
        self.fallback_label = self.viewer.fallback_label
        layout.addWidget(self.viewer, 1)
        layout.addWidget(self._measurement_panel())
        if self.web is not None:
            self.web.loadFinished.connect(self._inject)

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
        formula = QLabel(
            f"{self.structure.formula}\n{len(self.structure.atoms)} 个原子\n"
            f"电荷 {self.structure.charge}，多重度 {self.structure.multiplicity}"
        )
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
        self.viewer.show_molecule(self.structure.to_xyz())


def show_structure(structure: Structure, parent: QWidget | None = None) -> None:
    StructureViewerDialog(structure, parent).exec()
