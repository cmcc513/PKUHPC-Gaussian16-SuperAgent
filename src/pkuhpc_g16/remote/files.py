"""SFTP helpers with resume, verification and atomic local writes."""

from __future__ import annotations

import hashlib
import json
import os
import posixpath
from pathlib import Path
from typing import Callable

from .transport import RemoteFileInfo, SftpSession, TransferProgress, Transport

CHUNK = 4 * 1024 * 1024


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


async def ensure_dir(sftp: SftpSession, path: str) -> None:
    parts = [p for p in path.split("/") if p]
    current = "/" if path.startswith("/") else ""
    for part in parts:
        current = posixpath.join(current, part) if current else part
        if await sftp.exists(current):
            continue
        await sftp.mkdir(current, exist_ok=True)


async def expand_remote_home(transport: Transport, path: str) -> str:
    """Turn ``~/...`` into an absolute path on the remote host."""
    if path == "~" or path.startswith("~/"):
        home = (await transport.run("echo $HOME")).stdout.strip()
        if home:
            return home.rstrip("/") + path[1:]
    return path


async def upload_file(
    transport: Transport,
    local_path: Path,
    remote_path: str,
    *,
    progress: Callable[[TransferProgress], None] | None = None,
) -> tuple[int, str]:
    sftp = await transport.sftp()
    local_path = Path(local_path)
    total = local_path.stat().st_size
    await ensure_dir(sftp, posixpath.dirname(remote_path) or "/")
    existing = await sftp.stat(remote_path)
    offset = existing.size if existing and 0 < existing.size < total else 0
    if existing and existing.size == total:
        offset = total
    transferred = offset
    if offset < total:
        with local_path.open("rb") as handle:
            handle.seek(offset)
            while True:
                chunk = handle.read(CHUNK)
                if not chunk:
                    break
                await sftp.write_bytes(remote_path, chunk, offset=transferred)
                transferred += len(chunk)
                if progress:
                    progress(
                        TransferProgress(
                            direction="upload",
                            local_path=str(local_path),
                            remote_path=remote_path,
                            transferred=transferred,
                            total=total,
                        )
                    )
    info = await sftp.stat(remote_path)
    if info is None or info.size != total:
        raise OSError(f"上传后大小不一致：{remote_path}（期望 {total}）")
    return total, sha256_file(local_path)


async def remote_sha256(transport: Transport, path: str) -> str:
    result = await transport.run(f"sha256sum {_q(path)}")
    if result.ok:
        first = result.stdout.strip().split()
        if first and len(first[0]) == 64:
            return first[0].lower()
    sftp = await transport.sftp()
    data = await sftp.read_bytes(path)
    return hashlib.sha256(data).hexdigest()


async def download_file(
    transport: Transport,
    remote_path: str,
    local_path: Path,
    *,
    progress: Callable[[TransferProgress], None] | None = None,
    expected_sha: str = "",
) -> tuple[int, str]:
    sftp = await transport.sftp()
    info = await sftp.stat(remote_path)
    if info is None:
        raise FileNotFoundError(remote_path)
    local_path = Path(local_path)
    local_path.parent.mkdir(parents=True, exist_ok=True)
    part = local_path.with_suffix(local_path.suffix + ".part")
    meta_path = part.with_suffix(part.suffix + ".json")
    offset = 0
    if part.exists() and meta_path.exists():
        try:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            meta = {}
        if (
            meta.get("remote_path") == remote_path
            and int(meta.get("remote_size", -1)) == info.size
            and float(meta.get("remote_mtime", -1)) == float(info.mtime)
            and part.stat().st_size <= info.size
        ):
            offset = part.stat().st_size
    if offset == 0:
        meta_path.write_text(
            json.dumps({"remote_path": remote_path, "remote_size": info.size, "remote_mtime": info.mtime}),
            encoding="utf-8",
        )
    total = info.size
    digest = hashlib.sha256()
    with part.open("ab" if offset else "wb") as handle:
        while offset < total:
            length = min(CHUNK, total - offset)
            chunk = await sftp.read_bytes(remote_path, offset=offset, length=length)
            if not chunk:
                break
            handle.write(chunk)
            digest.update(chunk)
            offset += len(chunk)
            if progress:
                progress(
                    TransferProgress(
                        direction="download",
                        local_path=str(local_path),
                        remote_path=remote_path,
                        transferred=offset,
                        total=total,
                    )
                )
    size = part.stat().st_size
    if size != total:
        raise OSError(f"下载不完整：{remote_path}（{size}/{total} 字节）")
    os.replace(part, local_path)
    try:
        meta_path.unlink(missing_ok=True)
    except OSError:
        pass
    checksum = sha256_file(local_path)
    if expected_sha and expected_sha.lower() != checksum.lower():
        raise OSError(f"下载后 SHA256 不一致：{remote_path}")
    return size, checksum


async def read_text(transport: Transport, path: str, encoding: str = "utf-8") -> str:
    sftp = await transport.sftp()
    return (await sftp.read_bytes(path)).decode(encoding, errors="replace")


async def write_text_atomic(transport: Transport, path: str, text: str) -> None:
    sftp = await transport.sftp()
    temp = path + ".tmp"
    await sftp.write_bytes(temp, text.encode("utf-8"))
    try:
        await sftp.remove(path)
    except Exception:  # noqa: BLE001 - destination may not exist
        pass
    await sftp.rename(temp, path)


async def listdir(transport: Transport, path: str) -> list[RemoteFileInfo]:
    sftp = await transport.sftp()
    return await sftp.listdir(path)


async def exists(transport: Transport, path: str) -> bool:
    sftp = await transport.sftp()
    return await sftp.exists(path)


async def verify_shared_workspace(
    login: Transport,
    data: Transport,
    directory: str,
    *,
    token: str = "",
) -> tuple[bool, str]:
    """Check that the login and data endpoints see the same project folder."""
    token = token or os.urandom(8).hex()
    probe = posixpath.join(directory, f".pkuhpc-shared-{token}")
    try:
        login_sftp = await login.sftp()
        await ensure_dir(login_sftp, directory)
        await login_sftp.write_bytes(probe, token.encode())
        data_sftp = await data.sftp()
        if not await data_sftp.exists(probe):
            return False, "数据节点看不到登录节点写入的探针文件"
        content = (await data_sftp.read_bytes(probe)).decode("utf-8", errors="replace")
        return (content == token, "共享目录一致" if content == token else "探针内容不一致")
    except Exception as exc:  # noqa: BLE001
        return False, str(exc)
    finally:
        try:
            login_sftp = await login.sftp()
            await login_sftp.remove(probe)
        except Exception:  # noqa: BLE001
            pass


def _q(value: str) -> str:
    return "'" + value.replace("'", "'\"'\"'") + "'"
