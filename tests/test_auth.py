"""Password + six-digit OTP flow, including cancellation and late answers."""

from __future__ import annotations

import asyncio

import pytest

from pkuhpc_g16.domain.errors import AuthenticationFailed
from pkuhpc_g16.domain.models import NodeRole
from pkuhpc_g16.remote.auth import AuthBroker, AuthChallenge, ScriptedAuthHandler
from pkuhpc_g16.remote.virtual import VirtualTransportFactory, reset_virtual_cluster


class BlockingHandler:
    def __init__(self):
        self.challenge: AuthChallenge | None = None
        self.ready = asyncio.Event()

    async def request(self, challenge: AuthChallenge):
        self.challenge = challenge
        self.ready.set()
        await asyncio.Event().wait()  # never answered by the handler

    async def notify(self, event, payload):
        return None


async def test_password_then_six_digit_otp_with_leading_zero():
    cluster = reset_virtual_cluster()
    cluster.users["demo"].otp = "012345"
    handler = ScriptedAuthHandler(["pku-demo", "012345"])
    broker = AuthBroker(handler)
    transport = await VirtualTransportFactory(cluster, broker).connect(
        "virtual", "127.0.0.1", "demo", NodeRole.LOGIN
    )
    assert transport.username == "demo"
    assert [c.kind for c in handler.challenges] == ["password", "otp"]
    assert handler.challenges[1].six_digit_only
    assert handler.challenges[1].masked


@pytest.mark.parametrize("bad", ["12345", "1234567", "12345a", " 12345"])
async def test_bad_otp_is_rejected(bad):
    cluster = reset_virtual_cluster()
    handler = ScriptedAuthHandler(["pku-demo", bad])
    broker = AuthBroker(handler)
    with pytest.raises(AuthenticationFailed):
        await VirtualTransportFactory(cluster, broker).connect(
            "virtual", "127.0.0.1", "demo", NodeRole.LOGIN
        )


async def test_wrong_otp_is_rejected():
    cluster = reset_virtual_cluster()
    handler = ScriptedAuthHandler(["pku-demo", "999999"])
    broker = AuthBroker(handler)
    with pytest.raises(AuthenticationFailed):
        await VirtualTransportFactory(cluster, broker).connect(
            "virtual", "127.0.0.1", "demo", NodeRole.LOGIN
        )


async def test_cancel_releases_the_attempt():
    cluster = reset_virtual_cluster()
    handler = ScriptedAuthHandler(["pku-demo", None])
    broker = AuthBroker(handler)
    with pytest.raises(AuthenticationFailed):
        await VirtualTransportFactory(cluster, broker).connect(
            "virtual", "127.0.0.1", "demo", NodeRole.LOGIN
        )
    assert broker.pending == []


async def test_submit_rejects_five_digits_and_accepts_six():
    broker = AuthBroker(ScriptedAuthHandler([]))
    attempt = broker.begin_attempt("virtual", "h", "u")
    challenge = AuthChallenge(
        id="chl_1",
        cluster_id="virtual",
        host="h",
        username="u",
        attempt_id=attempt,
        round_index=1,
        kind="otp",
        title="otp",
        fields=[],
    )
    broker._pending[challenge.id] = challenge  # exercise the UI-facing validation
    assert await broker.submit("chl_1", ["12345"]) is False
    assert await broker.submit("chl_1", ["012345"]) is True
    assert challenge.values == ["012345"]


async def test_late_answer_is_discarded_after_cancel():
    broker = AuthBroker(BlockingHandler())
    attempt = broker.begin_attempt("virtual", "h", "u")
    task = asyncio.create_task(
        broker.password_requested(cluster_id="virtual", host="h", username="u", attempt_id=attempt)
    )
    await asyncio.sleep(0.05)
    challenge = broker.pending[0]
    await broker.cancel(challenge.id)
    broker.cancel_attempt(attempt)
    assert await broker.submit(challenge.id, ["secret"]) is False
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass
    assert broker.pending == []


async def test_same_endpoint_serialises_dialogs():
    active = 0
    peak = 0

    class Handler:
        async def request(self, challenge):
            nonlocal active, peak
            active += 1
            peak = max(peak, active)
            await asyncio.sleep(0.05)
            active -= 1
            return ["answer"]

        async def notify(self, event, payload):
            return None

    broker = AuthBroker(Handler())
    attempt = broker.begin_attempt("virtual", "h", "u")
    await asyncio.gather(
        broker.password_requested(cluster_id="virtual", host="h", username="u", attempt_id=attempt),
        broker.password_requested(cluster_id="virtual", host="h", username="u", attempt_id=attempt),
    )
    assert peak == 1
