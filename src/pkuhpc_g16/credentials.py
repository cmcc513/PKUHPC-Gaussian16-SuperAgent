"""Credential storage.

Secrets (SSH passwords, phone OTPs, API keys) never enter project databases,
logs or conversation history. Long-lived API keys and opt-in saved SSH
passwords live in the Windows Credential Manager through ``keyring``. The OTP
always exists only in memory for one authentication attempt.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Protocol

SERVICE_NAME = "PKUHPC-Gaussian16-SuperAgent"


class CredentialStore(Protocol):
    def set_secret(self, name: str, secret: str) -> None: ...

    def get_secret(self, name: str) -> str | None: ...

    def delete_secret(self, name: str) -> None: ...


class KeyringCredentialStore:
    """Windows Credential Manager (or the platform equivalent) via keyring."""

    def __init__(self, service: str = SERVICE_NAME):
        import keyring  # imported lazily so headless tests do not require it

        self._keyring = keyring
        self._service = service

    def set_secret(self, name: str, secret: str) -> None:
        self._keyring.set_password(self._service, name, secret)

    def get_secret(self, name: str) -> str | None:
        return self._keyring.get_password(self._service, name)

    def delete_secret(self, name: str) -> None:
        try:
            self._keyring.delete_password(self._service, name)
        except Exception:  # noqa: BLE001 - deleting a missing entry is fine
            pass


class FileCredentialStore:
    """DPAPI-protected fallback when no credential backend is available.

    The file is encrypted with the current Windows user's DPAPI key, so it is
    not readable by other accounts on the machine.
    """

    def __init__(self, path: Path):
        self.path = path
        self._data: dict[str, str] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = self.path.read_bytes()
            self._data = json.loads(self._unprotect(raw).decode("utf-8"))
        except Exception:  # noqa: BLE001 - a corrupt store must not crash startup
            self._data = {}

    def _save(self) -> None:
        payload = json.dumps(self._data).encode("utf-8")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_bytes(self._protect(payload))
        os.replace(tmp, self.path)

    @staticmethod
    def _protect(data: bytes) -> bytes:
        if not sys.platform.startswith("win"):
            return data
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        if not ctypes.windll.crypt32.CryptProtectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise OSError("CryptProtectData failed")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)

    @staticmethod
    def _unprotect(data: bytes) -> bytes:
        if not sys.platform.startswith("win"):
            return data
        import ctypes
        from ctypes import wintypes

        class DATA_BLOB(ctypes.Structure):
            _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]

        blob_in = DATA_BLOB(len(data), ctypes.cast(ctypes.create_string_buffer(data), ctypes.POINTER(ctypes.c_char)))
        blob_out = DATA_BLOB()
        if not ctypes.windll.crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, None, None, None, 0, ctypes.byref(blob_out)
        ):
            raise OSError("CryptUnprotectData failed")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            ctypes.windll.kernel32.LocalFree(blob_out.pbData)

    def set_secret(self, name: str, secret: str) -> None:
        self._data[name] = secret
        self._save()

    def get_secret(self, name: str) -> str | None:
        return self._data.get(name)

    def delete_secret(self, name: str) -> None:
        if name in self._data:
            del self._data[name]
            self._save()


class MemoryCredentialStore:
    """In-memory store for tests."""

    def __init__(self) -> None:
        self._data: dict[str, str] = {}

    def set_secret(self, name: str, secret: str) -> None:
        self._data[name] = secret

    def get_secret(self, name: str) -> str | None:
        return self._data.get(name)

    def delete_secret(self, name: str) -> None:
        self._data.pop(name, None)


def create_credential_store(data_dir: Path) -> CredentialStore:
    if os.environ.get("PKUHPC_DISABLE_KEYRING") == "1":
        return FileCredentialStore(data_dir / "credentials.bin")
    try:
        store = KeyringCredentialStore()
        store.set_secret("__probe__", "ok")
        store.delete_secret("__probe__")
        return store
    except Exception:  # noqa: BLE001 - keyring backend may be missing or locked
        return FileCredentialStore(data_dir / "credentials.bin")


def api_key_name(config_id: str) -> str:
    return f"api-key:{config_id}"


def ssh_password_name(cluster_id: str, username: str) -> str:
    return f"ssh-password:{cluster_id}:{username}"
