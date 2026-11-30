"""Probe the real Multiwfn binary: banner, exit behaviour, and menu recording.

Usage:  python scripts/multiwfn_record.py <exe> <input> [lines...]
With no lines it only prints the banner.
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path


_SILENT = True


def run(exe: str, input_file: str, lines: list[str], timeout: int = 120, template: str = "") -> tuple[str, int, bool]:
    workdir = Path(tempfile.mkdtemp(prefix="mwfn-"))
    if template:
        (workdir / "settings.ini").write_bytes(Path(template).read_bytes())
    else:
        (workdir / "settings.ini").write_text(
            "isilent= 1\nnthreads= 4\niaddprefix= 1\niwfntmptype= 2\n"
            "gaupath= none\nformchkpath= none\ncubegenpath= none\n",
            encoding="utf-8",
        )
    stdin_text = "\n".join(lines) + ("\n" if lines else "")
    with (workdir / "stdout.log").open("wb") as log:
        proc = subprocess.Popen(
            [exe, input_file, "-set", "settings.ini"] + (["-silent"] if _SILENT else []),
            cwd=workdir,
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=subprocess.STDOUT,
            creationflags=0,
        )
        timed_out = False
        try:
            proc.communicate(stdin_text.encode("utf-8"), timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.communicate()
    text = (workdir / "stdout.log").read_bytes().decode("utf-8", errors="replace")
    print(f"--- workdir {workdir} returncode={proc.returncode} timeout={timed_out} ---")
    return text, proc.returncode or 0, timed_out


def main() -> int:
    global _SILENT
    args = sys.argv[1:]
    template = ""
    if "--template" in args:
        index = args.index("--template")
        template = args[index + 1]
        del args[index : index + 2]
    if "--no-silent" in args:
        _SILENT = False
        args.remove("--no-silent")
    exe = args[0]
    input_file = args[1]
    lines = args[2:]
    text, code, timed_out = run(exe, input_file, lines, template=template)
    out = Path(tempfile.gettempdir()) / "mwfn_record_last.txt"
    out.write_text(text, encoding="utf-8", errors="replace")
    print(f"full log: {out}")
    print(text[-3000:].encode("utf-8", "replace").decode("utf-8"))
    print(f"=== returncode {code} timeout {timed_out} ===")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
