"""Real AsyncSSH transport against an in-process SSH server."""

from __future__ import annotations

import asyncio

import asyncssh
import pytest

from pkuhpc_g16.domain.errors import AuthenticationFailed, HostKeyUnknown
from pkuhpc_g16.domain.models import NodeRole
from pkuhpc_g16.remote.asyncssh_transport import AsyncSSHTransportFactory, HostKeyPolicy
from pkuhpc_g16.remote.auth import AuthBroker, ScriptedAuthHandler


class PasswordServer(asyncssh.SSHServer):
    def begin_auth(self, username):
        return True

    def password_auth_supported(self):
        return True

    def validate_password(self, username, password):
        return username == "demo" and password == "pku-demo"


class OTPKbdServer(asyncssh.SSHServer):
    """Keyboard-interactive with password and 6-digit code in one round."""

    def begin_auth(self, username):
        return True

    def kbdint_auth_supported(self):
        return True

    def get_kbdint_challenge(self, name, lang, submethods):
        return (
            "Phone Token",
            "Enter password and the 6-digit verification code",
            "en-US",
            [("Password:", False), ("Verification Code:", False)],
        )

    def validate_kbdint_response(self, username, response):
        return list(response) == ["pku-demo", "123456"]


async def _handle_process(process):
    """Minimal exec handler so the transport's run() can be exercised."""
    command = process.command or ""
    child = await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stdout, stderr = await child.communicate()
    if stdout:
        process.stdout.write(stdout.decode("utf-8", errors="replace"))
    if stderr:
        process.stderr.write(stderr.decode("utf-8", errors="replace"))
    process.exit(child.returncode or 0)


@pytest.fixture
async def ssh_server(tmp_path):
    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(
        PasswordServer,
        "127.0.0.1",
        0,
        server_host_keys=[key],
        process_factory=_handle_process,
        sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(tmp_path)),
        reuse_address=True,
    )
    port = server.sockets[0].getsockname()[1]
    yield server, port, key, tmp_path
    server.close()
    await server.wait_closed()


async def test_password_login_run_and_sftp(ssh_server):
    server, port, key, root = ssh_server
    broker = AuthBroker(ScriptedAuthHandler(["pku-demo"]))
    policy = HostKeyPolicy(trusted={"127.0.0.1": key.get_fingerprint("sha256")})
    factory = AsyncSSHTransportFactory(broker, policy, login_timeout=10, port=port)
    transport = await factory.connect("pku-wm1", "127.0.0.1", "demo", NodeRole.LOGIN)
    try:
        result = await transport.run("echo hello-pku")
        assert result.ok
        assert "hello-pku" in result.stdout
        sftp = await transport.sftp()
        await sftp.mkdir("/remote")
        await sftp.write_bytes("/remote/test.txt", b"abc")
        assert await sftp.read_bytes("/remote/test.txt") == b"abc"
        info = await sftp.stat("/remote/test.txt")
        assert info is not None and info.size == 3
        names = [entry.name for entry in await sftp.listdir("/remote")]
        assert "test.txt" in names
    finally:
        await transport.close()
    assert transport.closed


async def test_unknown_host_key_is_rejected_before_credentials(ssh_server):
    server, port, key, root = ssh_server
    handler = ScriptedAuthHandler(["pku-demo"])
    broker = AuthBroker(handler)
    factory = AsyncSSHTransportFactory(broker, HostKeyPolicy(), login_timeout=10, port=port)
    with pytest.raises(HostKeyUnknown) as exc:
        await factory.connect("pku-wm1", "127.0.0.1", "demo", NodeRole.LOGIN)
    assert exc.value.fingerprint
    assert handler.challenges == []  # no password was asked before key verification


async def test_wrong_password_is_reported(ssh_server):
    server, port, key, root = ssh_server
    broker = AuthBroker(ScriptedAuthHandler(["wrong"]))
    policy = HostKeyPolicy(trusted={"127.0.0.1": key.get_fingerprint("sha256")})
    factory = AsyncSSHTransportFactory(broker, policy, login_timeout=10, port=port)
    with pytest.raises(AuthenticationFailed):
        await factory.connect("pku-wm1", "127.0.0.1", "demo", NodeRole.LOGIN)


async def test_keyboard_interactive_password_and_otp():
    key = asyncssh.generate_private_key("ssh-ed25519")
    server = await asyncssh.create_server(
        OTPKbdServer, "127.0.0.1", 0, server_host_keys=[key], reuse_address=True
    )
    port = server.sockets[0].getsockname()[1]
    try:
        handler = ScriptedAuthHandler([["pku-demo", "123456"]])
        broker = AuthBroker(handler)
        policy = HostKeyPolicy(trusted={"127.0.0.1": key.get_fingerprint("sha256")})
        factory = AsyncSSHTransportFactory(broker, policy, login_timeout=10, port=port)
        transport = await factory.connect("pku-wm1", "127.0.0.1", "demo", NodeRole.LOGIN)
        assert transport.username == "demo"
        assert handler.challenges[0].kind == "otp"
        assert len(handler.challenges[0].fields) == 2
        await transport.close()
    finally:
        server.close()
        await server.wait_closed()
