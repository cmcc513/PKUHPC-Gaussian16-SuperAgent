"""Run one Multiwfn recipe in an isolated working directory.

Design rules (see the integration spec):

* arguments are always a list — never ``shell=True`` and never string building;
* stdout goes straight to a file so a chatty run cannot block on a pipe;
* the exit code is only one of three signals: artefacts and keywords must agree;
* a run that hangs on ``Press ENTER`` is killed after the recipe timeout.
"""

from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

from .recipe import Recipe

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
FAILURE_MARKERS = ("error:", "cannot be found", "failed")
STDOUT_NAME = "stdout.log"
SAFETY_INPUT = ("", "q", "")


@dataclass
class RunOutcome:
    ok: bool
    status: str  # ok | failed | timeout
    returncode: int
    workdir: Path
    stdout_path: Path
    stdout_tail: str = ""
    artifacts: list[Path] = field(default_factory=list)
    error: str = ""
    duration_s: float = 0.0
    settings_sha256: str = ""

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "status": self.status,
            "returncode": self.returncode,
            "workdir": str(self.workdir),
            "stdout": str(self.stdout_path),
            "artifacts": [item.name for item in self.artifacts],
            "error": self.error,
            "duration_s": round(self.duration_s, 2),
        }


def decode_output(data: bytes) -> str:
    """UTF-8 → GBK → latin-1, then drop ANSI colours and carriage-return redraws."""
    for encoding in ("utf-8", "cp936", "latin-1"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:  # pragma: no cover - latin-1 never fails
        text = data.decode("latin-1", errors="replace")
    text = ANSI_RE.sub("", text)
    lines = []
    for raw in text.split("\n"):
        chunks = [chunk for chunk in raw.split("\r") if chunk.strip()]
        lines.append(chunks[-1] if chunks else "")
    return "\n".join(lines)


def tail_lines(text: str, count: int = 40) -> str:
    lines = text.strip().splitlines()
    return "\n".join(lines[-count:])


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(1 << 20), b""):
                digest.update(chunk)
    except OSError:
        return ""
    return digest.hexdigest()


def _creation_flags() -> int:
    if os.name != "nt":
        return 0
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(
        subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0
    )


def collect_artifacts(workdir: Path, patterns: list[str], *, exclude: set[str]) -> tuple[list[Path], list[str]]:
    """Resolve every output glob; return ``(files, missing_patterns)``."""
    found: list[Path] = []
    missing: list[str] = []
    for pattern in patterns:
        matched = [
            item
            for item in sorted(workdir.glob(pattern))
            if item.is_file() and item.name not in exclude and item.stat().st_size > 0
        ]
        if not matched:
            missing.append(pattern)
        found.extend(matched)
    # De-duplicate while keeping order.
    seen: set[Path] = set()
    unique: list[Path] = []
    for item in found:
        if item not in seen:
            seen.add(item)
            unique.append(item)
    return unique, missing


def run_recipe(
    recipe: Recipe,
    stdin_lines: list[str],
    *,
    exe_path: str,
    workdir: Path,
    input_name: str,
    settings_path: Path,
    launcher: list[str] | None = None,
    timeout_s: int | float | None = None,
    extra_excludes: set[str] | None = None,
) -> RunOutcome:
    """Execute ``recipe`` inside ``workdir`` and validate its output."""
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)
    stdout_path = workdir / STDOUT_NAME
    payload = "\n".join(list(stdin_lines) + list(SAFETY_INPUT)) + "\n"
    command = list(launcher or []) + [
        str(exe_path),
        input_name,
        "-set",
        str(Path(settings_path).name),
        "-silent",
    ]
    timeout = float(timeout_s if timeout_s is not None else recipe.timeout_s)
    started = time.monotonic()
    timed_out = False
    returncode = -1
    try:
        with stdout_path.open("wb") as handle:
            process = subprocess.Popen(
                command,
                cwd=str(workdir),
                stdin=subprocess.PIPE,
                stdout=handle,
                stderr=subprocess.STDOUT,
                creationflags=_creation_flags(),
            )
            try:
                process.communicate(payload.encode("utf-8"), timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:  # pragma: no cover - very rare
                        pass
            returncode = process.returncode if process.returncode is not None else -1
    except OSError as exc:
        return RunOutcome(
            ok=False,
            status="failed",
            returncode=-1,
            workdir=workdir,
            stdout_path=stdout_path,
            error=f"无法启动 Multiwfn：{exc}",
            duration_s=time.monotonic() - started,
        )
    duration = time.monotonic() - started
    text = decode_output(stdout_path.read_bytes() if stdout_path.exists() else b"")
    tail = tail_lines(text)

    if timed_out:
        return RunOutcome(
            ok=False,
            status="timeout",
            returncode=returncode,
            workdir=workdir,
            stdout_path=stdout_path,
            stdout_tail=tail,
            error=f"运行超过 {timeout:.0f} 秒被终止；最后输出：\n{tail}",
            duration_s=duration,
            settings_sha256=_sha256(Path(settings_path)),
        )

    excludes = {stdout_path.name, Path(input_name).name, Path(settings_path).name}
    excludes |= extra_excludes or set()
    artifacts, missing = collect_artifacts(workdir, recipe.outputs, exclude=excludes)
    lowered = text.lower()
    markers = [marker for marker in FAILURE_MARKERS if marker in lowered]
    missing_keywords = [keyword for keyword in recipe.expect if keyword not in text]

    problems: list[str] = []
    if missing:
        problems.append("没有生成产物：" + "、".join(missing))
    if markers:
        problems.append("输出中出现失败标记：" + "、".join(markers))
    if missing_keywords:
        problems.append("输出缺少关键字：" + "、".join(missing_keywords))
    if returncode != 0:
        problems.append(f"返回码 {returncode}")
    if problems:
        return RunOutcome(
            ok=False,
            status="failed",
            returncode=returncode,
            workdir=workdir,
            stdout_path=stdout_path,
            stdout_tail=tail,
            artifacts=artifacts,
            error="；".join(problems) + f"\n最后输出：\n{tail}",
            duration_s=duration,
            settings_sha256=_sha256(Path(settings_path)),
        )
    return RunOutcome(
        ok=True,
        status="ok",
        returncode=returncode,
        workdir=workdir,
        stdout_path=stdout_path,
        stdout_tail=tail,
        artifacts=artifacts,
        duration_s=duration,
        settings_sha256=_sha256(Path(settings_path)),
    )
