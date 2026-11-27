"""Markdown message rendering and the unified dark palette."""

from __future__ import annotations

import os
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QApplication, QFileDialog, QLabel

from pkuhpc_g16.ui.theme import apply_dark_theme
from pkuhpc_g16.ui.viewer import StructureViewerDialog
from pkuhpc_g16.ui.widgets import MessageCard


def test_agent_messages_render_markdown_with_dark_palette():
    app = QApplication.instance() or QApplication([])
    apply_dark_theme(app)
    assert app.palette().color(QPalette.ColorRole.Window).name() == "#0d1117"

    card = MessageCard(
        "assistant",
        "助手",
        "## 结论\n\n| 构象 | ΔG |\n|---|---|\n| s-cis | 0.0 |\n\n**加粗**",
    )
    labels = card.findChildren(QLabel)
    body = next(label for label in labels if "结论" in label.text())
    assert body.textFormat() is Qt.TextFormat.MarkdownText
    assert body.openExternalLinks() is True
    card.deleteLater()


def test_structure_viewer_exports_png(monkeypatch, tmp_path):
    app = QApplication.instance() or QApplication([])
    assert app is not None
    target = tmp_path / "water.png"
    monkeypatch.setattr(
        QFileDialog, "getSaveFileName", lambda *a, **k: (str(target), "PNG 图片 (*.png)")
    )
    viewer = SimpleNamespace(
        structure=SimpleNamespace(name="water"),
        web=None,
        fallback_label=QLabel("water structure"),
        export_status=QLabel(),
    )
    viewer._grab_and_save = lambda path: StructureViewerDialog._grab_and_save(viewer, path)
    StructureViewerDialog._export_png(viewer)
    assert target.exists()
    assert target.stat().st_size > 0
    assert "已导出" in viewer.export_status.text()
