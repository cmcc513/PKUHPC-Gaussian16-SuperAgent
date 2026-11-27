"""Unified dark visual theme for the desktop workbench."""

from __future__ import annotations

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

BG = "#0d1117"
PANEL = "#161b22"
PANEL_ALT = "#1c2128"
BORDER = "#30363d"
TEXT = "#e6edf3"
MUTED = "#8b949e"
ACCENT = "#58a6ff"
ACCENT_DARK = "#1f6feb"
GREEN = "#238636"
GREEN_HOVER = "#2ea043"
RED = "#da3633"
YELLOW = "#d29922"

STYLESHEET = f"""
QMainWindow, QDialog {{ background: {BG}; }}
QWidget {{ color: {TEXT}; selection-background-color: {ACCENT_DARK}; selection-color: #ffffff; }}
QToolBar {{ background: {PANEL}; border: none; border-bottom: 1px solid {BORDER}; spacing: 8px; }}
QStatusBar {{ background: {PANEL}; color: {MUTED}; border-top: 1px solid {BORDER}; }}
QMenuBar {{ background: {PANEL}; color: {TEXT}; }}
QMenuBar::item:selected {{ background: {PANEL_ALT}; }}
QMenu {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item:selected {{ background: {ACCENT_DARK}; color: #ffffff; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; background: {BG}; }}
QTabBar::tab {{ background: {PANEL}; color: {MUTED}; padding: 7px 14px; border: 1px solid transparent; border-bottom: none; }}
QTabBar::tab:selected {{ background: {BG}; color: {TEXT}; border-color: {BORDER}; }}
QTabBar::tab:hover {{ color: {TEXT}; background: {PANEL_ALT}; }}
QGroupBox {{ background: {PANEL}; border: 1px solid {BORDER}; border-radius: 7px; margin-top: 10px; padding: 10px 8px 8px 8px; }}
QGroupBox::title {{ subcontrol-origin: margin; left: 10px; padding: 0 4px; color: {TEXT}; font-weight: 600; }}
QLineEdit, QPlainTextEdit, QTextBrowser, QTextEdit, QListWidget, QTreeWidget, QTableWidget, QComboBox, QSpinBox, QDoubleSpinBox {{
    background: {BG}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 5px; padding: 4px;
}}
QLineEdit:focus, QPlainTextEdit:focus, QTextBrowser:focus, QListWidget:focus, QTreeWidget:focus, QTableWidget:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus {{
    border-color: {ACCENT};
}}
QLineEdit:disabled, QPlainTextEdit:disabled, QComboBox:disabled, QSpinBox:disabled {{
    color: #6e7681; background: {PANEL};
}}
QComboBox QAbstractItemView {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; selection-background-color: {ACCENT_DARK}; }}
QListWidget::item, QTreeWidget::item {{ padding: 4px; }}
QListWidget::item:selected, QTreeWidget::item:selected, QTableWidget::item:selected {{ background: {ACCENT_DARK}; color: #ffffff; }}
QListWidget::item:hover, QTreeWidget::item:hover {{ background: {PANEL_ALT}; }}
QTableWidget {{ gridline-color: {BORDER}; alternate-background-color: {PANEL}; }}
QHeaderView::section {{ background: {PANEL}; color: {TEXT}; border: none; border-right: 1px solid {BORDER}; border-bottom: 1px solid {BORDER}; padding: 5px; }}
QTableCornerButton::section {{ background: {PANEL}; border: none; }}
QPushButton {{ background: {PANEL_ALT}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 5px; padding: 5px 12px; }}
QPushButton:hover {{ background: #30363d; border-color: #8b949e; }}
QPushButton:pressed {{ background: #21262d; }}
QPushButton:disabled {{ color: #6e7681; background: {PANEL}; border-color: #21262d; }}
QToolButton {{ color: {TEXT}; background: transparent; border: none; }}
QCheckBox, QRadioButton {{ color: {TEXT}; spacing: 6px; }}
QScrollArea {{ border: none; background: transparent; }}
QScrollBar:vertical {{ background: {BG}; width: 12px; margin: 0; }}
QScrollBar::handle:vertical {{ background: #484f58; min-height: 28px; border-radius: 5px; }}
QScrollBar::handle:vertical:hover {{ background: #6e7681; }}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{ height: 0; }}
QScrollBar:horizontal {{ background: {BG}; height: 12px; margin: 0; }}
QScrollBar::handle:horizontal {{ background: #484f58; min-width: 28px; border-radius: 5px; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}
QProgressBar {{ background: {PANEL_ALT}; border: none; border-radius: 3px; }}
QProgressBar::chunk {{ background: {ACCENT_DARK}; border-radius: 3px; }}
QSplitter::handle {{ background: {BORDER}; }}
QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; padding: 4px; }}
"""


def apply_dark_theme(app: QApplication | None) -> None:
    if app is None:
        return
    app.setStyle("Fusion")
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(BG))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Base, QColor(BG))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(PANEL))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(PANEL))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Text, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.Button, QColor(PANEL_ALT))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(TEXT))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT_DARK))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(MUTED))
    for role in (
        QPalette.ColorRole.WindowText,
        QPalette.ColorRole.Text,
        QPalette.ColorRole.ButtonText,
    ):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor("#6e7681"))
    app.setPalette(palette)
    app.setStyleSheet(STYLESHEET)
