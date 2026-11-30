"""SQLite access, migrations and backup."""

from __future__ import annotations

import shutil
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from ..domain.errors import StoreClosedError
from ..paths import resource_root

SCHEMA_VERSION = 8
MIGRATIONS_DIR_NAME = "migrations"
_MIGRATIONS = {
    1: "001_init.sql",
    2: "002_agent_sessions.sql",
    3: "003_task_identity.sql",
    4: "004_handoff_resolutions.sql",
    5: "005_attachments.sql",
    6: "006_autonomy.sql",
    7: "007_run_billing.sql",
    8: "008_multiwfn.sql",
}


def migration_dirs() -> list[Path]:
    """Places a migration file may live, in priority order.

    A PyInstaller one-folder build keeps the package in the archive, so ``__file__``
    points inside ``_internal`` and the ``.sql`` files have to be shipped next to it
    (see ``scripts/pkuhpc_g16.spec``).  ``resources/migrations`` is the fallback used
    when the files are copied into the bundled resources instead.
    """
    return [
        Path(__file__).resolve().parent / MIGRATIONS_DIR_NAME,
        resource_root() / MIGRATIONS_DIR_NAME,
    ]


def migration_sql(name: str) -> str:
    for folder in migration_dirs():
        candidate = folder / name
        if candidate.exists():
            return candidate.read_text(encoding="utf-8")
    searched = "、".join(str(folder) for folder in migration_dirs())
    raise FileNotFoundError(
        f"数据库迁移脚本缺失：{name}（已查找：{searched}）。"
        "源码运行时请确认 src/pkuhpc_g16/storage/migrations 完整；"
        "打包版请用 scripts/build_windows.ps1 重新构建（spec 需要把该目录打进 _internal）。"
    )


class Database:
    def __init__(self, path: Path):
        self.path = path
        self._lock = threading.RLock()
        self._closed = False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(
            str(path), timeout=30.0, isolation_level=None, check_same_thread=False
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.execute("PRAGMA journal_mode = WAL")
        self.connection.execute("PRAGMA synchronous = NORMAL")
        self.migrate()

    # -- schema -----------------------------------------------------------
    def migrate(self) -> None:
        with self._lock:
            version = self.connection.execute("PRAGMA user_version").fetchone()[0]
            if version >= SCHEMA_VERSION:
                return
            if version > 0:
                self.backup()
            for target in range(version + 1, SCHEMA_VERSION + 1):
                sql = migration_sql(_MIGRATIONS[target])
                # executescript commits any pending transaction first, so migration
                # scripts run in autocommit mode and set the version explicitly.
                self.connection.executescript(sql)
                self.connection.execute(f"PRAGMA user_version = {target}")

    def backup(self) -> Path | None:
        with self._lock:
            if not self.path.exists():
                return None
            target = self.path.with_suffix(f".backup-{_timestamp()}.sqlite3")
            try:
                destination = sqlite3.connect(str(target))
                with destination:
                    self.connection.backup(destination)
                destination.close()
                return target
            except sqlite3.Error:
                shutil.copy2(self.path, target)
                return target

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            self._ensure_open()
            self.connection.execute("BEGIN IMMEDIATE")
            try:
                yield self.connection
            except Exception:
                self.connection.execute("ROLLBACK")
                raise
            else:
                self.connection.execute("COMMIT")

    def execute(self, sql: str, params: tuple | dict = ()) -> sqlite3.Cursor:
        with self._lock:
            self._ensure_open()
            return self.connection.execute(sql, params)

    def query(self, sql: str, params: tuple | dict = ()) -> list[sqlite3.Row]:
        with self._lock:
            self._ensure_open()
            return self.connection.execute(sql, params).fetchall()

    def query_one(self, sql: str, params: tuple | dict = ()) -> sqlite3.Row | None:
        with self._lock:
            self._ensure_open()
            return self.connection.execute(sql, params).fetchone()

    @property
    def closed(self) -> bool:
        return self._closed

    def _ensure_open(self) -> None:
        if self._closed:
            raise StoreClosedError(str(self.path))

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            try:
                self.connection.close()
            except sqlite3.Error:
                pass


def _timestamp() -> str:
    import datetime as dt

    return dt.datetime.now().strftime("%Y%m%d-%H%M%S")
