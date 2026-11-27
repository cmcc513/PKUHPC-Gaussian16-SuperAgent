"""Remote transport contracts shared by the real SSH client and the simulator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from ..domain.models import NodeRole


@dataclass
class ExecResult:
    command: str
    stdout: str = ""
    stderr: str = ""
    exit_status: int = 0
    duration_s: float = 0.0

    @property
    def ok(self) -> bool:
        return self.exit_status == 0

    @property
    def combined(self) -> str:
        return (self.stdout + ("\n" if self.stdout and self.stderr else "") + self.stderr).strip()


@dataclass
class RemoteFileInfo:
    path: str
    name: str
    size: int = 0
    is_dir: bool = False
    mtime: float = 0.0
    mode: int = 0

    @property
    def is_file(self) -> bool:
        return not self.is_dir


@dataclass
class TransferProgress:
    direction: str
    local_path: str
    remote_path: str
    transferred: int
    total: int
    status: str = "running"
    error: str = ""

    @property
    def fraction(self) -> float:
        return (self.transferred / self.total) if self.total else 0.0


@runtime_checkable
class SftpSession(Protocol):
    async def listdir(self, path: str) -> list[RemoteFileInfo]: ...

    async def stat(self, path: str) -> RemoteFileInfo | None: ...

    async def read_bytes(self, path: str, offset: int = 0, length: int = -1) -> bytes: ...

    async def write_bytes(self, path: str, data: bytes, offset: int = 0) -> None: ...

    async def mkdir(self, path: str, exist_ok: bool = True) -> None: ...

    async def remove(self, path: str) -> None: ...

    async def rename(self, source: str, target: str) -> None: ...

    async def exists(self, path: str) -> bool: ...


@runtime_checkable
class PtySession(Protocol):
    async def read(self) -> bytes: ...

    async def write(self, data: str) -> None: ...

    async def resize(self, cols: int, rows: int) -> None: ...

    async def close(self) -> None: ...


@runtime_checkable
class Transport(Protocol):
    cluster_id: str
    host: str
    username: str
    role: NodeRole

    async def run(
        self,
        command: str,
        timeout: float | None = None,
        login_shell: bool = True,
    ) -> ExecResult: ...

    async def sftp(self) -> SftpSession: ...

    async def open_pty(self, cols: int = 80, rows: int = 24) -> PtySession: ...

    async def close(self) -> None: ...

    @property
    def closed(self) -> bool: ...


@dataclass
class ConnectionInfo:
    cluster_id: str
    host: str
    username: str
    role: NodeRole
    fingerprint: str = ""
    transport: Transport | None = None
    connected_at: str = ""
    detail: str = ""


class TransportFactory(Protocol):
    async def connect(
        self,
        cluster_id: str,
        host: str,
        username: str,
        role: NodeRole,
        purpose: str = "",
    ) -> Transport: ...


def quote(value: str) -> str:
    """POSIX single-quote a string for remote commands."""
    return "'" + value.replace("'", "'\"'\"'") + "'"


def remote_join(*parts: str) -> str:
    cleaned = [p.strip("/") for p in parts if p and p.strip("/")]
    return "/" + "/".join(cleaned) if cleaned else "/"


def expand_home(path: str, home: str) -> str:
    if path == "~":
        return home
    if path.startswith("~/"):
        return home.rstrip("/") + path[1:]
    return path
