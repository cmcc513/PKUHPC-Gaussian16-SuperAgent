"""Reusable widgets and styling helpers."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

IMAGE_MAX_WIDTH = 680
IMAGE_MAX_HEIGHT = 440


ROLE_STYLES = {
    "user": ("#172a46", "#cfe3ff"),
    "assistant": ("#161b22", "#e6edf3"),
    "tool": ("#1c2128", "#c9d1d9"),
    "system": ("#2b2415", "#f0d58c"),
    "error": ("#3b1d1d", "#ffb4ab"),
}


class MessageCard(QFrame):
    def __init__(self, role: str, title: str, body: str, meta: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        background, color = ROLE_STYLES.get(role, ROLE_STYLES["assistant"])
        self.setStyleSheet(
            f"QFrame {{ background:{background}; border:1px solid #30363d; border-radius:8px; }}"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        header = QHBoxLayout()
        label = QLabel(f"<b>{title}</b>")
        label.setStyleSheet(f"color:{color};")
        header.addWidget(label)
        header.addStretch(1)
        if meta:
            meta_label = QLabel(meta)
            meta_label.setStyleSheet("color:#8b949e; font-size:11px;")
            header.addWidget(meta_label)
        layout.addLayout(header)
        text = QLabel()
        text.setTextFormat(Qt.MarkdownText if role in {"assistant", "user"} else Qt.PlainText)
        text.setText(body)
        text.setWordWrap(True)
        text.setOpenExternalLinks(True)
        text.setTextInteractionFlags(
            Qt.TextSelectableByMouse | Qt.TextSelectableByKeyboard | Qt.LinksAccessibleByMouse
        )
        text.setStyleSheet(
            f"QLabel {{ color:{color}; background:transparent; border:none; "
            "font-family:'Microsoft YaHei UI','Segoe UI'; }"
        )
        text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        layout.addWidget(text)


class ImageCard(QFrame):
    """A figure the assistant produced: scaled preview, click to open the original."""

    def __init__(self, path: str | Path, caption: str = "", parent: QWidget | None = None):
        super().__init__(parent)
        self.path = str(path)
        self.setStyleSheet(
            "QFrame { background:#0f141b; border:1px solid #30363d; border-radius:8px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setStyleSheet("border:none; background:transparent;")
        pixmap = QPixmap(self.path)
        if pixmap.isNull():
            self.preview.setText("（图片无法读取，可能已被移动或删除）")
            self.preview.setStyleSheet("color:#ff7b72; border:none;")
            self.preview.setWordWrap(True)
        else:
            self._original = pixmap
            self._apply_scale(IMAGE_MAX_WIDTH)
            self.preview.setToolTip("点击用系统看图工具打开原图")
            self.preview.setCursor(Qt.PointingHandCursor)
            self.preview.mouseReleaseEvent = self._open  # type: ignore[assignment]
        layout.addWidget(self.preview)

        footer = QHBoxLayout()
        name = Path(self.path).name
        label = QLabel(f"<span style='color:#8b949e'>{caption or name}</span>")
        label.setWordWrap(True)
        label.setStyleSheet("border:none; background:transparent;")
        label.setToolTip(self.path)
        footer.addWidget(label, 1)
        open_button = QPushButton("打开原图")
        open_button.setToolTip(self.path)
        open_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(self.path)))
        footer.addWidget(open_button)
        layout.addLayout(footer)

    def _apply_scale(self, width: int) -> None:
        pixmap = getattr(self, "_original", None)
        if pixmap is None or pixmap.isNull():
            return
        if pixmap.width() <= width and pixmap.height() <= IMAGE_MAX_HEIGHT:
            self.preview.setPixmap(pixmap)
            return
        self.preview.setPixmap(
            pixmap.scaled(width, IMAGE_MAX_HEIGHT, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        )

    def resizeEvent(self, event):  # noqa: N802 - Qt API
        self._apply_scale(max(240, min(IMAGE_MAX_WIDTH, self.width() - 24)))
        super().resizeEvent(event)

    def _open(self, _event) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(self.path))


class CollapsibleText(QFrame):
    """Collapsible long text (reasoning trace, structured tool result)."""

    def __init__(
        self,
        title: str,
        body: str,
        *,
        expanded: bool = False,
        tone: str = "#1c2128",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setStyleSheet(f"QFrame {{ background:{tone}; border:1px solid #30363d; border-radius:6px; }}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 6)
        self.button = QToolButton()
        self.button.setText(title)
        self.button.setCheckable(True)
        self.button.setChecked(expanded)
        self.button.setStyleSheet("QToolButton { border:none; color:#c9d1d9; font-size:12px; }")
        layout.addWidget(self.button)
        self.body = QTextBrowser()
        self.body.setPlainText(body)
        self.body.setOpenExternalLinks(True)
        self.body.setStyleSheet(
            "QTextBrowser { background:transparent; color:#c9d1d9; border:none; "
            "font-family:Consolas,'Microsoft YaHei UI'; }"
        )
        self.body.setVisible(expanded)
        self.body.setMinimumHeight(70)
        self.body.setMaximumHeight(260)
        layout.addWidget(self.body)
        self.button.toggled.connect(self.body.setVisible)


class ToolCallCard(QFrame):
    """Collapsed one-line summary for a tool call; click to read the raw output."""

    def __init__(
        self,
        title: str,
        detail: str,
        *,
        ok: bool = True,
        structured: str = "",
        meta: str = "",
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setStyleSheet("QFrame { background:#1c2128; border:1px solid #30363d; border-radius:6px; }")
        accent = "#3fb950" if ok else "#f85149"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 3, 8, 3)
        row = QHBoxLayout()
        self.button = QToolButton()
        self.button.setText(title)
        self.button.setCheckable(True)
        self.button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.button.setArrowType(Qt.RightArrow)
        self.button.setStyleSheet(
            f"QToolButton {{ border:none; color:{accent}; font-size:12px; }}"
        )
        row.addWidget(self.button)
        row.addStretch(1)
        if meta:
            meta_label = QLabel(meta)
            meta_label.setStyleSheet("color:#8b949e; font-size:11px;")
            row.addWidget(meta_label)
        layout.addLayout(row)
        self.body = QTextBrowser()
        text = detail
        if structured:
            text = f"{detail}\n\n—— 结构化结果 ——\n{structured}" if detail else structured
        self.body.setPlainText(text)
        self.body.setOpenExternalLinks(True)
        self.body.setStyleSheet(
            "QTextBrowser { background:transparent; color:#c9d1d9; border:none; "
            "font-family:Consolas,'Microsoft YaHei UI'; font-size:12px; }"
        )
        self.body.setMinimumHeight(70)
        self.body.setMaximumHeight(280)
        self.body.setVisible(False)
        layout.addWidget(self.body)
        self.button.toggled.connect(self._toggled)

    def _toggled(self, checked: bool) -> None:
        self.button.setArrowType(Qt.DownArrow if checked else Qt.RightArrow)
        self.body.setVisible(checked)


class CollapsibleSection(QGroupBox):
    """A titled group that can collapse to its header, keeping the page compact."""

    def __init__(self, title: str, *, expanded: bool = False, parent: QWidget | None = None):
        super().__init__(title, parent)
        self.setCheckable(True)
        self.setChecked(expanded)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(8, 6, 8, 8)
        self.body = QWidget()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self.body)
        self.toggled.connect(self._apply_state)
        self._apply_state(expanded)

    def _apply_state(self, expanded: bool) -> None:
        self.body.setVisible(expanded)
        self.setFlat(not expanded)

    def set_expanded(self, expanded: bool) -> None:
        self.setChecked(expanded)
        self._apply_state(expanded)


class HandoffCard(QFrame):
    def __init__(self, handoff: dict, on_approve, on_cancel, parent: QWidget | None = None):
        super().__init__(parent)
        self.handoff = handoff
        is_cancel = handoff.get("type") == "cancel"
        self.setStyleSheet(
            "QFrame { background:#2b1d16; border:1px solid #d29922; border-radius:8px; }"
            if is_cancel
            else "QFrame { background:#12261a; border:1px solid #2ea043; border-radius:8px; }"
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        title = QLabel("<b>确认取消这个作业？</b>" if is_cancel else "<b>需要你确认后才会提交</b>")
        title.setStyleSheet("color:#e3b341;" if is_cancel else "color:#7ee787;")
        layout.addWidget(title)
        summary = QLabel(handoff.get("summary", ""))
        summary.setWordWrap(True)
        layout.addWidget(summary)
        if handoff.get("issues"):
            issues = QLabel("；".join(handoff["issues"][:4]))
            issues.setWordWrap(True)
            issues.setStyleSheet("color:#d29922; font-size:12px;")
            layout.addWidget(issues)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        cancel = QPushButton("保留作业" if is_cancel else "暂不提交")
        cancel.clicked.connect(lambda: on_cancel(handoff))
        approve = QPushButton("确认取消" if is_cancel else "批准并提交")
        approve.setStyleSheet(
            "QPushButton { background:#9e6a03; color:white; padding:6px 14px; border-radius:4px; }"
            if is_cancel
            else "QPushButton { background:#238636; color:white; padding:6px 14px; border-radius:4px; }"
        )
        approve.clicked.connect(lambda: on_approve(handoff))
        buttons.addWidget(cancel)
        buttons.addWidget(approve)
        layout.addLayout(buttons)


class Badge(QLabel):
    def __init__(self, text: str = "", tone: str = "muted", parent: QWidget | None = None):
        super().__init__(text, parent)
        self.setAlignment(Qt.AlignCenter)
        self.set_tone(tone)

    def set_tone(self, tone: str) -> None:
        colors = {
            "ok": ("#12351f", "#7ee787"),
            "warn": ("#3b2b0f", "#e3b341"),
            "error": ("#3b1d1d", "#ffb4ab"),
            "info": ("#132b45", "#79c0ff"),
            "muted": ("#21262d", "#8b949e"),
        }
        background, color = colors.get(tone, colors["muted"])
        self.setStyleSheet(
            f"QLabel {{ background:{background}; color:{color}; border-radius:8px; padding:2px 8px; font-size:11px; }}"
        )


def section_title(text: str) -> QLabel:
    label = QLabel(f"<b>{text}</b>")
    label.setStyleSheet("font-size: 13px; padding-top: 4px;")
    return label


class ComputePreferenceWidget(QWidget):
    """Max cores / node class / QOS, shared by the Agent panel and the settings page.

    Both places edit the same ``AppSettings.compute_preference``; the widget emits
    ``changed`` after saving so the other one can refresh.
    """

    changed = Signal(object)

    def __init__(self, settings, parent: QWidget | None = None, *, compact: bool = False):
        super().__init__(parent)
        from PySide6.QtWidgets import QComboBox, QFormLayout, QSpinBox

        self.settings = settings
        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        self.max_nproc_spin = QSpinBox()
        self.max_nproc_spin.setRange(0, 512)
        self.max_nproc_spin.setSpecialValueText("不限")
        self.max_nproc_spin.setSuffix(" 核")
        self.max_nproc_spin.setToolTip("单任务最多用多少核；Agent 新建任务时不会超过它。0 表示不设上限。")
        layout.addRow("单任务最大核数", self.max_nproc_spin)
        self.node_combo = QComboBox()
        self.node_combo.addItem("不设偏好", "")
        self.node_combo.addItem("普通节点", "standard")
        self.node_combo.addItem("胖节点（大内存）", "fat")
        self.node_combo.setToolTip("选择胖节点时，新建任务会自动使用该集群的胖节点分区。")
        layout.addRow("节点类型", self.node_combo)
        self.qos_combo = QComboBox()
        self.qos_combo.addItem("不设偏好", "")
        self.qos_combo.addItem("low（优先级最低，单价最低）", "low")
        self.qos_combo.addItem("normal（默认）", "normal")
        self.qos_combo.addItem("high（优先级最高，单价最高）", "high")
        self.qos_combo.setToolTip("QOS 决定排队优先级和机时费单价。")
        layout.addRow("QOS 等级", self.qos_combo)
        if compact:
            for widget in (self.max_nproc_spin, self.node_combo, self.qos_combo):
                widget.setMinimumWidth(120)
        for widget in (self.max_nproc_spin, self.node_combo, self.qos_combo):
            if hasattr(widget, "currentIndexChanged"):
                widget.currentIndexChanged.connect(self._save)
            else:
                widget.valueChanged.connect(self._save)
        self.refresh()

    def refresh(self) -> None:
        preference = self.settings.compute_preference
        for widget, value in (
            (self.max_nproc_spin, preference.max_nproc),
            (self.node_combo, preference.node_type),
            (self.qos_combo, preference.qos),
        ):
            widget.blockSignals(True)
            if widget is self.max_nproc_spin:
                widget.setValue(int(value or 0))
            else:
                index = widget.findData(value or "")
                widget.setCurrentIndex(index if index >= 0 else 0)
            widget.blockSignals(False)

    def _save(self, *_args) -> None:
        from ..billing import preference_summary

        preference = self.settings.compute_preference
        max_nproc = int(self.max_nproc_spin.value())
        node_type = str(self.node_combo.currentData() or "")
        qos = str(self.qos_combo.currentData() or "")
        if (
            max_nproc == preference.max_nproc
            and node_type == preference.node_type
            and qos == preference.qos
        ):
            return
        preference.max_nproc = max_nproc
        preference.node_type = node_type
        preference.qos = qos
        self.settings.save()
        self.changed.emit(
            {
                "max_nproc": max_nproc,
                "node_type": node_type,
                "qos": qos,
                "summary": preference_summary(self.settings),
            }
        )


def separator() -> QFrame:
    line = QFrame()
    line.setFrameShape(QFrame.HLine)
    line.setStyleSheet("color:#30363d;")
    return line
