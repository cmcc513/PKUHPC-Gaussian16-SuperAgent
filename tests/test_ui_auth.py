"""Qt authentication dialog validation (M1 acceptance)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication

from pkuhpc_g16.remote.auth import AuthChallenge, PromptField
from pkuhpc_g16.ui.auth_dialog import AuthDialog, QtAuthHandler


@pytest.fixture(scope="module")
def qt_app():
    app = QApplication.instance() or QApplication([])
    yield app


class FakeHandler:
    def __init__(self):
        self.resolved: list[tuple[str, list[str] | None]] = []
        from PySide6.QtCore import QObject, Signal

        class Signals(QObject):
            notification = Signal(str, object)

        self.signals = Signals()

    def resolve(self, challenge_id, values):
        self.resolved.append((challenge_id, values))

    def cancel(self, challenge_id):
        self.resolve(challenge_id, None)


def _otp_challenge() -> AuthChallenge:
    return AuthChallenge(
        id="chl_otp",
        cluster_id="virtual",
        host="127.0.0.1",
        username="demo",
        attempt_id="att",
        round_index=2,
        kind="otp",
        title="请输入手机上的 6 位超算动态令牌",
        instruction="Verification Code:",
        fields=[PromptField("Verification Code:", False)],
    )


def test_otp_requires_exactly_six_ascii_digits(qt_app):
    handler = FakeHandler()
    dialog = AuthDialog(handler, _otp_challenge())
    for value in ("", "12345", "1234567", "12345a", "１２３４５６"):
        dialog.field.setText(value)
        assert not dialog.submit_button.isEnabled(), value
    dialog.field.setText("123456")
    assert dialog.submit_button.isEnabled()
    dialog.submit_button.click()
    assert handler.resolved == [("chl_otp", ["123456"])]
    dialog.close()


def test_otp_keeps_leading_zero(qt_app):
    handler = FakeHandler()
    dialog = AuthDialog(handler, _otp_challenge())
    dialog.field.setText("012345")
    assert dialog.submit_button.isEnabled()
    dialog.submit_button.click()
    assert handler.resolved == [("chl_otp", ["012345"])]
    dialog.close()


async def test_saved_password_is_used_without_showing_dialog(qt_app):
    import asyncio

    lookups: list[tuple[str, str]] = []
    handler = QtAuthHandler(
        None,
        asyncio.get_running_loop(),
        password_lookup=lambda cluster_id, username: lookups.append((cluster_id, username)) or "stored-secret",
    )
    password = AuthChallenge(
        id="chl_saved",
        cluster_id="pku-wm2",
        host="wm2-login.pku.edu.cn",
        username="demo",
        attempt_id="att-saved",
        round_index=1,
        kind="password",
        title="登录",
        fields=[PromptField("密码", False)],
    )
    values = await handler.request(password)
    assert values == ["stored-secret"]
    assert lookups == [("pku-wm2", "demo")]


def test_dialog_moves_from_password_to_otp(qt_app):
    handler = FakeHandler()
    password = AuthChallenge(
        id="chl_pwd",
        cluster_id="virtual",
        host="127.0.0.1",
        username="demo",
        attempt_id="att",
        round_index=1,
        kind="password",
        title="登录",
        fields=[PromptField("密码", False)],
    )
    dialog = AuthDialog(handler, password)
    dialog.field.setText("pku-demo")
    assert dialog.submit_button.isEnabled()
    dialog.submit_button.click()
    assert handler.resolved == [("chl_pwd", ["pku-demo"])]
    dialog.update_challenge(_otp_challenge())
    assert dialog.submit_button.text() == "验证"
    assert not dialog.submit_button.isEnabled()
    dialog.field.setText("012345")
    assert dialog.submit_button.isEnabled()
    dialog.close()
