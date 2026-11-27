"""Interactive SSH authentication (password + six-digit phone OTP).

The SSH library may ask for a password through ``password_auth_requested`` or
through the first keyboard-interactive round, and the PKU phone token arrives
as a later keyboard-interactive challenge.  This broker turns those callbacks
into explicit, one-time challenges for the desktop window and keeps secrets
out of every persistent surface.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..domain.errors import AuthenticationFailed
from ..domain.models import new_id, utcnow


OTP_HINTS = (
    "verification code",
    "verification",
    "one-time",
    "one time",
    "otp",
    "token",
    "动态",
    "令牌",
    "验证码",
)
PASSWORD_HINTS = ("password", "passwd", "密码")


@dataclass
class PromptField:
    text: str
    echo: bool = False


@dataclass
class AuthChallenge:
    id: str
    cluster_id: str
    host: str
    username: str
    attempt_id: str
    round_index: int
    kind: str  # password | otp | text | notification
    title: str
    instruction: str = ""
    fields: list[PromptField] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    timeout_s: float = 240.0
    state: str = "pending"  # pending | answered | cancelled | expired
    values: list[str] = field(default_factory=list)

    @property
    def expired(self) -> bool:
        return time.time() > self.created_at + self.timeout_s

    @property
    def masked(self) -> bool:
        return self.kind in ("password", "otp") or any(not f.echo for f in self.fields)

    @property
    def six_digit_only(self) -> bool:
        return self.kind == "otp"


class AuthHandler(Protocol):
    """Front end that shows a challenge.  Must be safe to call from asyncio."""

    async def request(self, challenge: AuthChallenge) -> list[str] | None: ...

    async def notify(self, event: str, payload: dict[str, Any]) -> None: ...


class DenyAllHandler:
    async def request(self, challenge: AuthChallenge) -> list[str] | None:
        return None

    async def notify(self, event: str, payload: dict[str, Any]) -> None:
        return None


class ScriptedAuthHandler:
    """Handler for tests and the headless CLI.

    ``answers`` accepts strings ("password", "123456") or lists of strings for
    multi-field keyboard-interactive rounds.  A ``None`` entry cancels the
    challenge.
    """

    def __init__(self, answers: list[str | list[str] | None]):
        self.answers = list(answers)
        self.challenges: list[AuthChallenge] = []
        self.events: list[tuple[str, dict[str, Any]]] = []

    async def request(self, challenge: AuthChallenge) -> list[str] | None:
        self.challenges.append(challenge)
        if not self.answers:
            return None
        answer = self.answers.pop(0)
        if answer is None:
            return None
        if isinstance(answer, str):
            return [answer]
        return list(answer)

    async def notify(self, event: str, payload: dict[str, Any]) -> None:
        self.events.append((event, payload))


class AuthBroker:
    """Coordinates challenges for all transports in one process."""

    def __init__(self, handler: AuthHandler | None = None):
        self._handler: AuthHandler = handler or DenyAllHandler()
        self._pending: dict[str, AuthChallenge] = {}
        self._attempts: dict[str, str] = {}
        self._lock = asyncio.Lock()
        self._endpoint_locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._cancelled_attempts: set[str] = set()
        self._round = 0

    def set_handler(self, handler: AuthHandler) -> None:
        self._handler = handler

    # -- attempts ---------------------------------------------------------
    def begin_attempt(self, cluster_id: str, host: str, username: str) -> str:
        attempt_id = new_id("auth")
        self._attempts[attempt_id] = utcnow()
        self._cancelled_attempts.discard(attempt_id)
        return attempt_id

    def end_attempt(self, attempt_id: str) -> None:
        for challenge in list(self._pending.values()):
            if challenge.attempt_id == attempt_id:
                self._pending.pop(challenge.id, None)
        self._attempts.pop(attempt_id, None)

    def cancel_attempt(self, attempt_id: str) -> None:
        self._cancelled_attempts.add(attempt_id)
        self.end_attempt(attempt_id)

    def cancel_all(self) -> None:
        for challenge in list(self._pending.values()):
            challenge.state = "cancelled"
            self._cancelled_attempts.add(challenge.attempt_id)
        self._pending.clear()

    @property
    def pending(self) -> list[AuthChallenge]:
        return [c for c in self._pending.values() if c.state == "pending"]

    def find(self, challenge_id: str) -> AuthChallenge | None:
        return self._pending.get(challenge_id)

    # -- submission -------------------------------------------------------
    async def submit(self, challenge_id: str, values: list[str]) -> bool:
        challenge = self._pending.get(challenge_id)
        if challenge is None or challenge.state != "pending":
            return False
        if challenge.expired:
            challenge.state = "expired"
            return False
        if challenge.attempt_id in self._cancelled_attempts:
            challenge.state = "cancelled"
            return False
        if challenge.six_digit_only and len(challenge.fields) <= 1:
            joined = "".join(values).strip()
            if not (len(joined) == 6 and joined.isascii() and joined.isdigit()):
                return False
            values = [joined]
        challenge.values = list(values)
        challenge.state = "answered"
        return True

    async def cancel(self, challenge_id: str) -> None:
        challenge = self._pending.get(challenge_id)
        if challenge is not None and challenge.state == "pending":
            challenge.state = "cancelled"
            self._cancelled_attempts.add(challenge.attempt_id)
        self._pending.pop(challenge_id, None)

    async def _ask(
        self,
        *,
        cluster_id: str,
        host: str,
        username: str,
        attempt_id: str,
        kind: str,
        title: str,
        instruction: str,
        fields: list[PromptField],
    ) -> list[str] | None:
        if attempt_id in self._cancelled_attempts:
            return None
        endpoint = (host, username)
        lock = self._endpoint_locks.setdefault(endpoint, asyncio.Lock())
        async with lock:
            self._round += 1
            challenge = AuthChallenge(
                id=new_id("chl"),
                cluster_id=cluster_id,
                host=host,
                username=username,
                attempt_id=attempt_id,
                round_index=self._round,
                kind=kind,
                title=title,
                instruction=instruction,
                fields=fields,
            )
            self._pending[challenge.id] = challenge
            try:
                answer = await self._handler.request(challenge)
            except asyncio.CancelledError:
                challenge.state = "cancelled"
                raise
            finally:
                self._pending.pop(challenge.id, None)
            if answer is None or challenge.state == "cancelled":
                self._cancelled_attempts.add(attempt_id)
                return None
            if challenge.expired:
                challenge.state = "expired"
                return None
            if attempt_id in self._cancelled_attempts:
                return None
            await self._handler.notify(
                "submitted",
                {"challenge_id": challenge.id, "host": host, "username": username, "kind": kind},
            )
            return list(answer)

    # -- SSH callbacks ----------------------------------------------------
    async def password_requested(
        self, *, cluster_id: str, host: str, username: str, attempt_id: str
    ) -> str | None:
        answer = await self._ask(
            cluster_id=cluster_id,
            host=host,
            username=username,
            attempt_id=attempt_id,
            kind="password",
            title=f"登录 {host}",
            instruction="请输入上机账号密码。密码只用于本次认证，不会保存。",
            fields=[PromptField("密码", echo=False)],
        )
        return answer[0] if answer else None

    async def kbdint_requested(
        self,
        *,
        cluster_id: str,
        host: str,
        username: str,
        attempt_id: str,
        name: str,
        instruction: str,
        prompts: list[tuple[str, bool]],
    ) -> list[str] | None:
        if not prompts:
            await self._handler.notify(
                "message", {"host": host, "name": name, "instruction": instruction}
            )
            return []
        joined = " ".join([name or "", instruction or ""] + [p for p, _ in prompts]).lower()
        is_otp = any(hint in joined for hint in OTP_HINTS)
        is_password = (not is_otp) and any(hint in joined for hint in PASSWORD_HINTS)
        if is_otp:
            kind = "otp"
            title = "请输入手机上的 6 位超算动态令牌"
        elif is_password:
            kind = "password"
            title = f"登录 {host}"
        else:
            kind = "text"
            title = f"{host} 要求验证"
        fields = [PromptField(text=p, echo=bool(echo)) for p, echo in prompts]
        answer = await self._ask(
            cluster_id=cluster_id,
            host=host,
            username=username,
            attempt_id=attempt_id,
            kind=kind,
            title=title,
            instruction=instruction or name or "",
            fields=fields,
        )
        if answer is None:
            return None
        if len(answer) != len(prompts):
            return None
        return answer

    # -- transport notifications -----------------------------------------
    async def notify(self, event: str, payload: dict[str, Any]) -> None:
        try:
            await self._handler.notify(event, payload)
        except Exception:  # noqa: BLE001 - UI notification must not break auth
            pass

    def ensure_attempt(self, attempt_id: str) -> None:
        if attempt_id in self._cancelled_attempts:
            raise AuthenticationFailed("认证已取消")
