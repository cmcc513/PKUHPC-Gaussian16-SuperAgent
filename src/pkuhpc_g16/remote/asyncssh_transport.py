"""Real SSH/SFTP/PTY transport using AsyncSSH, including PKU OTP auth."""

from __future__ import annotations

import asyncio
import posixpath
from dataclasses import dataclass, field

from ..domain.errors import (
    AuthenticationFailed,
    ClusterUnavailable,
    HostKeyUnknown,
)
from ..domain.models import NodeRole
from .auth import AuthBroker
from .transport import ExecResult, RemoteFileInfo


@dataclass
class HostKeyPolicy:
    trusted: dict[str, str] = field(default_factory=dict)
    pending: dict[str, str] = field(default_factory=dict)

    def remember(self, host: str, fingerprint: str) -> None:
        self.trusted[host] = fingerprint


class _PKUClient:
    """Mixin turning AsyncSSH callbacks into broker challenges.

    The class is assembled at runtime because AsyncSSH's ``SSHClient`` has to
    be the base class for its cooperative hooks to work.
    """


async def _connect_asyncssh(
    *,
    cluster_id: str,
    host: str,
    port: int,
    username: str,
    broker: AuthBroker,
    policy: HostKeyPolicy,
    login_timeout: float,
):
    import asyncssh

    attempt = broker.begin_attempt(cluster_id, host, username)

    class Client(asyncssh.SSHClient):
        def validate_host_public_key(self, hostname, addr, port_number, key):
            fingerprint = _fingerprint(key)
            if policy.trusted.get(hostname) == fingerprint:
                return True
            policy.pending[hostname] = fingerprint
            return False

        async def password_auth_requested(self):
            return await broker.password_requested(
                cluster_id=cluster_id, host=host, username=username, attempt_id=attempt
            )

        def kbdint_auth_requested(self):
            return ""

        async def kbdint_challenge_received(self, name, instruction, lang, prompts):
            pairs = []
            for prompt in prompts:
                if hasattr(prompt, "prompt"):
                    pairs.append((prompt.prompt, bool(prompt.echo)))
                else:
                    pairs.append((str(prompt[0]), bool(prompt[1])))
            return await broker.kbdint_requested(
                cluster_id=cluster_id,
                host=host,
                username=username,
                attempt_id=attempt,
                name=name or "",
                instruction=instruction or "",
                prompts=pairs,
            )

        def auth_completed(self):
            return None

        def connection_lost(self, exc):
            asyncio.create_task(
                broker.notify("disconnected", {"host": host, "username": username, "error": str(exc or "")})
            )

    try:
        connection = await asyncio.wait_for(
            asyncssh.connect(
                host,
                port=port,
                username=username,
                client_factory=Client,
                # A non-empty sentinel enables AsyncSSH's validation path while
                # contributing no trusted keys, so every key goes through the
                # explicit fingerprint policy below.
                known_hosts=b"# managed by PKUHPC-Gaussian16-SuperAgent\n",
                server_host_key_algs="default",
                kbdint_auth=True,
                preferred_auth=("password", "keyboard-interactive"),
                login_timeout=login_timeout,
                encoding="utf-8",
            ),
            timeout=login_timeout + 10,
        )
    except asyncssh.PermissionDenied as exc:
        raise AuthenticationFailed(host, str(exc)) from exc
    except asyncssh.HostKeyNotVerifiable as exc:
        fingerprint = policy.pending.get(host, "")
        raise HostKeyUnknown(host, fingerprint) from exc
    except (OSError, asyncio.TimeoutError, asyncssh.Error) as exc:
        raise ClusterUnavailable(host, str(exc)) from exc
    finally:
        broker.end_attempt(attempt)
    await broker.notify("connected", {"host": host, "username": username})
    return connection


def _fingerprint(key) -> str:
    try:
        return key.get_fingerprint("sha256")
    except Exception:  # noqa: BLE001 - older key objects
        return str(getattr(key, "fingerprint", ""))


class AsyncSftp:
    def __init__(self, sftp):
        self._sftp = sftp

    async def listdir(self, path: str) -> list[RemoteFileInfo]:
        import asyncssh

        result = []
        async for item in self._sftp.scandir(path):
            name = item.filename
            if isinstance(name, bytes):
                name = name.decode("utf-8", errors="replace")
            if name in (".", ".."):
                continue
            attrs = item.attrs
            result.append(
                RemoteFileInfo(
                    path=posixpath.join(path, name),
                    name=name,
                    size=attrs.size,
                    is_dir=attrs.type == asyncssh.FILEXFER_TYPE_DIRECTORY,
                    mtime=attrs.mtime,
                    mode=attrs.permissions or 0,
                )
            )
        return result

    async def stat(self, path: str) -> RemoteFileInfo | None:
        import asyncssh

        try:
            attrs = await self._sftp.stat(path)
        except (OSError, asyncssh.Error):
            return None
        return RemoteFileInfo(
            path=path,
            name=posixpath.basename(path),
            size=attrs.size,
            is_dir=attrs.type == asyncssh.FILEXFER_TYPE_DIRECTORY,
            mtime=attrs.mtime,
            mode=attrs.permissions or 0,
        )

    async def read_bytes(self, path: str, offset: int = 0, length: int = -1) -> bytes:
        async with self._sftp.open(path, "rb") as handle:
            if offset:
                await handle.seek(offset)
            return await handle.read(length if length is not None else -1)

    async def write_bytes(self, path: str, data: bytes, offset: int = 0) -> None:
        mode = "r+b" if offset else "wb"
        try:
            handle = await self._sftp.open(path, mode)
        except (OSError, Exception):  # noqa: BLE001 - create when resuming a missing file
            handle = await self._sftp.open(path, "wb")
        async with handle:
            if offset:
                await handle.seek(offset)
            await handle.write(data)

    async def mkdir(self, path: str, exist_ok: bool = True) -> None:
        try:
            await self._sftp.mkdir(path)
        except (OSError, Exception):  # noqa: BLE001
            if not exist_ok:
                raise

    async def remove(self, path: str) -> None:
        await self._sftp.remove(path)

    async def rename(self, source: str, target: str) -> None:
        await self._sftp.rename(source, target)

    async def exists(self, path: str) -> bool:
        return (await self.stat(path)) is not None


class AsyncPty:
    def __init__(self, process):
        self._process = process

    async def read(self) -> bytes:
        return await self._process.stdout.read(4096)

    async def write(self, data: str) -> None:
        self._process.stdin.write(data.encode("utf-8"))
        await self._process.stdin.drain()

    async def resize(self, cols: int, rows: int) -> None:
        self._process.change_terminal_size(cols, rows)

    async def close(self) -> None:
        self._process.close()


class AsyncSSHTransport:
    def __init__(self, connection, cluster_id: str, host: str, username: str, role: NodeRole):
        self._connection = connection
        self.cluster_id = cluster_id
        self.host = host
        self.username = username
        self.role = role
        self._closed = False
        self._sftp: AsyncSftp | None = None

    async def run(self, command: str, timeout: float | None = None, login_shell: bool = True) -> ExecResult:
        import asyncssh

        start = asyncio.get_event_loop().time()
        try:
            result = await self._connection.run(command, check=False, timeout=timeout)
            return ExecResult(
                command=command,
                stdout=result.stdout or "",
                stderr=result.stderr or "",
                exit_status=result.exit_status,
                duration_s=asyncio.get_event_loop().time() - start,
            )
        except asyncssh.TimeoutError as exc:
            raise ClusterUnavailable(self.host, f"命令超时：{command[:120]}") from exc

    async def sftp(self) -> AsyncSftp:
        if self._sftp is None:
            self._sftp = AsyncSftp(await self._connection.start_sftp_client())
        return self._sftp

    async def open_pty(self, cols: int = 80, rows: int = 24) -> AsyncPty:
        process = await self._connection.create_process(
            term_type="xterm-256color",
            term_size=(cols, rows),
            encoding=None,
        )
        return AsyncPty(process)

    async def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._connection.close()
                await self._connection.wait_closed()
            except Exception:  # noqa: BLE001
                pass

    @property
    def closed(self) -> bool:
        return self._closed or self._connection.is_closed()


class AsyncSSHTransportFactory:
    def __init__(
        self,
        broker: AuthBroker,
        policy: HostKeyPolicy,
        login_timeout: float = 60.0,
        port: int = 22,
    ):
        self.broker = broker
        self.policy = policy
        self.login_timeout = login_timeout
        self.port = port

    async def connect(
        self,
        cluster_id: str,
        host: str,
        username: str,
        role: NodeRole,
        purpose: str = "",
        port: int | None = None,
    ) -> AsyncSSHTransport:
        connection = await _connect_asyncssh(
            cluster_id=cluster_id,
            host=host,
            port=port or self.port,
            username=username,
            broker=self.broker,
            policy=self.policy,
            login_timeout=self.login_timeout,
        )
        return AsyncSSHTransport(connection, cluster_id, host, username, role)
