"""Native Qt authentication window for password + six-digit phone OTP."""

from __future__ import annotations

import asyncio
from typing import Callable

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..remote.auth import AuthChallenge, PromptField


class AuthSignalBridge(QObject):
    challenge = Signal(object)
    notification = Signal(str, object)


class QtAuthHandler:
    """Shows one dialog per authentication attempt and resolves broker futures."""

    def __init__(self, bridge, loop, password_lookup: Callable[[str, str], str | None] | None = None):
        self.bridge = bridge
        self.loop = loop
        self.signals = AuthSignalBridge()
        self._futures: dict[str, asyncio.Future] = {}
        self._cancelled: set[str] = set()
        self.password_lookup = password_lookup
        self._saved_password_attempts: set[str] = set()
        self._entered_passwords: dict[tuple[str, str], str] = {}

    async def request(self, challenge: AuthChallenge):
        if challenge.kind == "password" and challenge.attempt_id not in self._saved_password_attempts:
            self._saved_password_attempts.add(challenge.attempt_id)
            saved = None
            if self.password_lookup is not None:
                try:
                    saved = self.password_lookup(challenge.cluster_id, challenge.username)
                except Exception:  # noqa: BLE001 - a locked credential store must fall back to a prompt
                    saved = None
            if saved:
                return [saved]
        future = self.loop.create_future()
        self._futures[challenge.id] = future
        self.signals.challenge.emit(challenge)
        try:
            return await future
        finally:
            self._futures.pop(challenge.id, None)

    def remember_entered_password(self, challenge: AuthChallenge, values: list[str]) -> None:
        if challenge.kind == "password" and values:
            self._entered_passwords[(challenge.cluster_id, challenge.username)] = values[0]

    def take_entered_password(self, cluster_id: str, username: str) -> str:
        return self._entered_passwords.pop((cluster_id, username), "")

    def discard_entered_password(self, cluster_id: str, username: str) -> None:
        self._entered_passwords.pop((cluster_id, username), None)

    async def notify(self, event: str, payload: dict) -> None:
        self.signals.notification.emit(event, payload)

    def resolve(self, challenge_id: str, values: list[str] | None) -> None:
        future = self._futures.get(challenge_id)
        if future is None or future.done():
            return
        self.loop.call_soon_threadsafe(future.set_result, values)

    def cancel(self, challenge_id: str) -> None:
        self.resolve(challenge_id, None)


class AuthDialog(QDialog):
    """One window that moves from password to OTP without reopening."""

    def __init__(self, handler: QtAuthHandler, challenge: AuthChallenge, parent: QWidget | None = None):
        super().__init__(parent)
        self.handler = handler
        self.challenge = challenge
        self._answered = False
        self._closed_by_user = False
        self.setWindowTitle("超算登录验证")
        self.setModal(False)
        self.setMinimumWidth(440)
        self._build()
        self.update_challenge(challenge)
        self.handler.signals.notification.connect(self._on_notification)

    def _build(self) -> None:
        layout = QVBoxLayout(self)
        self.header = QLabel()
        self.header.setStyleSheet("font-size: 16px; font-weight: 600;")
        layout.addWidget(self.header)
        self.meta = QLabel()
        self.meta.setWordWrap(True)
        self.meta.setStyleSheet("color:#8b949e;")
        layout.addWidget(self.meta)

        self.form = QFormLayout()
        self.inputs: list[QLineEdit] = []
        self.form_widget = QWidget()
        self.form_widget.setLayout(self.form)
        layout.addWidget(self.form_widget)
        self._fields_signature = ""

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:#e3b341;")
        layout.addWidget(self.hint)
        self.error = QLabel()
        self.error.setWordWrap(True)
        self.error.setStyleSheet("color:#ff7b72;")
        layout.addWidget(self.error)
        self.progress = QLabel()
        self.progress.setStyleSheet("color:#79c0ff;")
        layout.addWidget(self.progress)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self._cancel)
        self.submit_button = QPushButton("下一步")
        self.submit_button.setDefault(True)
        self.submit_button.clicked.connect(self._submit)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.submit_button)
        layout.addLayout(buttons)

    def _rebuild_inputs(self, challenge: AuthChallenge) -> None:
        signature = "|".join(f.text for f in challenge.fields) + f"#{challenge.kind}"
        if signature == self._fields_signature:
            return
        self._fields_signature = signature
        while self.form.rowCount():
            self.form.removeRow(0)
        self.inputs = []
        fields = challenge.fields or [PromptField("密码" if challenge.kind == "password" else "验证码", False)]
        for field in fields:
            line = QLineEdit()
            line.setEchoMode(QLineEdit.Password if (challenge.kind in ("password", "otp") or not field.echo) else QLineEdit.Normal)
            line.setMaxLength(12 if challenge.kind == "otp" and len(fields) == 1 else 128)
            line.setPlaceholderText(
                "6 位数字，可粘贴，保留前导零"
                if challenge.kind == "otp" and len(fields) == 1
                else field.text
            )
            line.returnPressed.connect(self._submit)
            line.textChanged.connect(self._validate)
            self.form.addRow(field.text or "输入", line)
            self.inputs.append(line)
        if self.inputs:
            self.inputs[0].setFocus()

    @property
    def field(self) -> QLineEdit:
        return self.inputs[0]

    def update_challenge(self, challenge: AuthChallenge) -> None:
        if self._closed_by_user:
            self.handler.cancel(challenge.id)
            self.close()
            return
        self.challenge = challenge
        self._answered = False
        self.error.clear()
        self.progress.clear()
        self.header.setText(challenge.title)
        self.meta.setText(
            f"集群：{challenge.cluster_id}　　主机：{challenge.host}　　账号：{challenge.username}"
        )
        self._rebuild_inputs(challenge)
        for line in self.inputs:
            line.clear()
            line.setEnabled(True)
        if challenge.kind == "password":
            self.submit_button.setText("下一步")
            self.hint.setText(
                "密码只用于认证；登录成功后可以选择保存到 Windows 凭据管理器，"
                "这样下次只需输入手机动态令牌。"
            )
        elif challenge.kind == "otp":
            self.submit_button.setText("验证")
            self.hint.setText(
                (challenge.instruction or "请输入手机上的 6 位超算动态令牌")
                + "　令牌与学校统一认证令牌不是同一个。"
            )
        else:
            self.submit_button.setText("验证")
            self.hint.setText(challenge.instruction or "请输入服务要求的内容。")
        self.submit_button.setEnabled(challenge.kind != "otp")
        self._validate()
        if not self.isVisible():
            self.show()
        self.raise_()
        self.activateWindow()
        if self.inputs:
            self.inputs[0].setFocus()

    def _validate(self) -> None:
        if not self.inputs:
            self.submit_button.setEnabled(False)
            return
        if self.challenge.kind == "otp" and len(self.inputs) == 1:
            text = self.inputs[0].text()
            valid = len(text) == 6 and text.isascii() and text.isdigit()
            self.submit_button.setEnabled(valid and not self.progress.text())
        else:
            valid = all(line.text() for line in self.inputs)
            self.submit_button.setEnabled(valid and not self.progress.text())

    def _submit(self) -> None:
        if not self.submit_button.isEnabled():
            return
        values = [line.text() for line in self.inputs]
        if self.challenge.kind == "otp" and len(values) == 1:
            values = [values[0].strip()]
        remember = getattr(self.handler, "remember_entered_password", None)
        if remember is not None:
            remember(self.challenge, values)
        for line in self.inputs:
            line.setEnabled(False)
        self.submit_button.setEnabled(False)
        self.progress.setText("正在验证…")
        self._answered = True
        self.handler.resolve(self.challenge.id, values)

    def _discard_entered_password(self) -> None:
        discard = getattr(self.handler, "discard_entered_password", None)
        if discard is not None:
            discard(self.challenge.cluster_id, self.challenge.username)

    def _cancel(self) -> None:
        self._discard_entered_password()
        self.handler.cancel(self.challenge.id)
        self.close()

    def _on_notification(self, event: str, payload: dict) -> None:
        if event == "submitted":
            self.progress.setText("已提交，等待服务器确认…")
        elif event == "connection_failed":
            self.progress.clear()
            self.error.setText(str(payload.get("error", "认证未通过")))
            for line in self.inputs:
                line.setEnabled(True)
            self.submit_button.setEnabled(True)

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt API
        if not self._answered:
            self._closed_by_user = True
            self._discard_entered_password()
            self.handler.cancel(self.challenge.id)
        super().closeEvent(event)
