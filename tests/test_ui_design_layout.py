"""Design tab layout: collapsed sections must not grow the window, and preview stays usable."""

from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QApplication

from pkuhpc_g16.ui.async_bridge import AsyncBridge
from pkuhpc_g16.ui.design_tab import FORM_HEADER_HEIGHT, DesignTab


def _flush(app: QApplication) -> None:
    app.processEvents()
    app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    app.processEvents()


def _tab(hpc):
    app = QApplication.instance() or QApplication([])
    bridge = AsyncBridge()
    tab = DesignTab(bridge, hpc.settings, hpc.service)
    tab.resize(1000, 560)
    tab.show()
    _flush(app)
    return app, bridge, tab


def test_form_sections_start_collapsed_without_a_scrollbar(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        assert not tab.structure_box.isChecked()
        assert not tab.method_box.isChecked()
        assert tab.form_scroll.verticalScrollBar().maximum() == 0
        assert tab.form_scroll.height() >= FORM_HEADER_HEIGHT
    finally:
        tab.deleteLater()
        bridge.stop()


def test_expanding_a_section_never_raises_the_minimum_height(hpc):
    app, bridge, tab = _tab(hpc)
    try:
        collapsed_min = tab.minimumSizeHint().height()
        tab.structure_box.set_expanded(True)
        _flush(app)
        assert tab.form_scroll.height() >= FORM_HEADER_HEIGHT
        tab.method_box.set_expanded(True)
        _flush(app)
        assert tab.minimumSizeHint().height() == collapsed_min
        assert tab.form_scroll.height() <= 430
        assert tab.form_scroll.minimumHeight() == FORM_HEADER_HEIGHT
    finally:
        tab.deleteLater()
        bridge.stop()


def test_preview_offers_a_structure_view_of_the_raw_input(hpc, monkeypatch):
    app, bridge, tab = _tab(hpc)
    shown: list = []
    try:
        assert tab.view_input_button.text() == "查看三维结构"

        class FakeViewer:
            def __init__(self, structure, parent=None):
                shown.append(structure)

            def exec(self):
                return 0

        monkeypatch.setattr("pkuhpc_g16.ui.design_tab.StructureViewerDialog", FakeViewer)
        gjf = (
            "%chk=water\n%nprocshared=2\n%mem=2GB\n#p b3lyp/6-31g(d) opt\n\nwater\n\n0 1\n"
            "O 0.0000 0.0000 0.1173\nH 0.0000 0.7572 -0.4692\nH 0.0000 -0.7572 -0.4692\n\n"
        )
        tab.input_preview.setPlainText(gjf)
        tab.view_input_button.click()
        _flush(app)
        assert len(shown) == 1
        assert len(shown[0].atoms) == 3
        assert shown[0].source_format == "gjf"
    finally:
        tab.deleteLater()
        bridge.stop()
