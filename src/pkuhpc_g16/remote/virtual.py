"""In-process virtual PKU HPC cluster for offline development and tests.

It implements the subset of SSH/SFTP/Slurm/Gaussian behaviour the workbench
uses: per-user home directories, an in-memory POSIX file system, ``module``,
``sbatch``/``squeue``/``sacct``/``scontrol``/``scancel``, and a Gaussian 16
emulator.  Production code talks to it through the same ``Transport``
interface as the AsyncSSH client, so nothing in the workflow layer is faked.
"""

from __future__ import annotations

import asyncio
import fnmatch
import hashlib
import io
import posixpath
import re
import shlex
import tarfile
import time
from dataclasses import dataclass, field
from typing import Any, Iterable

from ..domain.errors import AuthenticationFailed, ClusterUnavailable
from ..domain.models import NodeRole
from .auth import AuthBroker
from .transport import ExecResult, RemoteFileInfo, Transport


# ---------------------------------------------------------------------------
# file system
# ---------------------------------------------------------------------------

@dataclass
class VirtualEntry:
    data: bytes = b""
    is_dir: bool = False
    mtime: float = field(default_factory=time.time)
    mode: int = 0o644


class VirtualFS:
    def __init__(self):
        self.entries: dict[str, VirtualEntry] = {"/": VirtualEntry(is_dir=True, mode=0o755)}

    @staticmethod
    def normalize(path: str) -> str:
        path = posixpath.normpath(path)
        return path if path.startswith("/") else "/" + path

    def exists(self, path: str) -> bool:
        return self.normalize(path) in self.entries

    def is_dir(self, path: str) -> bool:
        entry = self.entries.get(self.normalize(path))
        return bool(entry and entry.is_dir)

    def mkdir(self, path: str) -> None:
        path = self.normalize(path)
        if path in self.entries:
            return
        parent = posixpath.dirname(path)
        if parent and parent != "/" and parent not in self.entries:
            self.mkdir(parent)
        self.entries[path] = VirtualEntry(is_dir=True, mode=0o755)

    def write(self, path: str, data: bytes) -> None:
        path = self.normalize(path)
        self.mkdir(posixpath.dirname(path))
        self.entries[path] = VirtualEntry(data=data)

    def read(self, path: str) -> bytes:
        entry = self.entries.get(self.normalize(path))
        if entry is None or entry.is_dir:
            raise FileNotFoundError(path)
        return entry.data

    def remove(self, path: str, recursive: bool = False) -> None:
        path = self.normalize(path)
        if path not in self.entries:
            raise FileNotFoundError(path)
        if self.entries[path].is_dir:
            children = [p for p in self.entries if p.startswith(path.rstrip("/") + "/")]
            if children and not recursive:
                raise OSError(f"目录非空：{path}")
            for child in children:
                self.entries.pop(child, None)
        self.entries.pop(path, None)

    def listdir(self, path: str) -> list[str]:
        path = self.normalize(path).rstrip("/") or "/"
        prefix = path.rstrip("/") + "/"
        names = set()
        for candidate in self.entries:
            if candidate.startswith(prefix):
                rest = candidate[len(prefix) :]
                if rest and "/" not in rest:
                    names.add(rest)
        return sorted(names)

    def walk(self, path: str) -> Iterable[str]:
        for name in self.listdir(path):
            child = posixpath.join(path, name)
            yield child
            if self.is_dir(child):
                yield from self.walk(child)

    def glob(self, pattern: str) -> list[str]:
        if "*" not in pattern and "?" not in pattern:
            return [pattern] if self.exists(pattern) else []
        parent = posixpath.dirname(pattern) or "/"
        base = posixpath.basename(pattern)
        return [
            posixpath.join(parent, name)
            for name in self.listdir(parent)
            if fnmatch.fnmatch(name, base)
        ]


# ---------------------------------------------------------------------------
# scheduler
# ---------------------------------------------------------------------------

@dataclass
class VirtualJob:
    id: str
    user: str
    name: str
    script_path: str
    workdir: str
    partition: str = "cpu"
    qos: str = ""
    nproc: int = 1
    mem: str = ""
    walltime: str = ""
    state: str = "PENDING"
    reason: str = "Priority"
    exit_code: str = "0:0"
    submitted_at: float = field(default_factory=time.time)
    started_at: float = 0.0
    ended_at: float = 0.0
    elapsed: str = "00:00:00"
    output_path: str = ""
    ticks: int = 0
    emulator: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# shell
# ---------------------------------------------------------------------------

class _ShellExit(Exception):
    def __init__(self, status: int):
        self.status = status


@dataclass
class ShellResult:
    stdout: str = ""
    stderr: str = ""
    status: int = 0


class VirtualShell:
    """A deliberately small POSIX shell for the commands the app emits."""

    def __init__(self, cluster: "VirtualCluster", username: str, cwd: str | None = None):
        self.cluster = cluster
        self.username = username
        self.home = cluster.user_home(username)
        self.cwd = cwd or self.home
        self.env: dict[str, str] = {
            "HOME": self.home,
            "USER": username,
            "LOGNAME": username,
            "SHELL": "/bin/bash",
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOSTNAME": "login01",
        }
        self.modules: list[str] = []
        self.last_status = 0
        self._install_module_env()

    # -- public ----------------------------------------------------------
    def run(self, command: str, stdin: str = "") -> ShellResult:
        stdout_parts: list[str] = []
        stderr_parts: list[str] = []
        status = 0
        try:
            for line in self._script_lines(command):
                out, err, code = self._run_line(line, stdin)
                stdout_parts.append(out)
                stderr_parts.append(err)
                status = code
                self.last_status = code
        except _ShellExit as exc:
            status = exc.status
        return ShellResult("".join(stdout_parts), "".join(stderr_parts), status)

    def _script_lines(self, text: str) -> Iterable[str]:
        buffer = ""
        for raw in text.split("\n"):
            line = raw.rstrip("\r")
            if buffer:
                line = buffer + line
                buffer = ""
            if line.endswith("\\"):
                buffer = line[:-1] + " "
                continue
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if stripped.startswith("#!"):
                continue
            yield line

    def _run_line(self, line: str, stdin: str) -> tuple[str, str, int]:
        out = ""
        err = ""
        status = 0
        for segment, joiner in self._split_sequence(line):
            if joiner == "&&" and status != 0:
                continue
            if joiner == "||" and status == 0:
                continue
            segment_out, segment_err, segment_status = self._run_pipeline(segment, stdin)
            out += segment_out
            err += segment_err
            status = segment_status
        return out, err, status

    @staticmethod
    def _split_sequence(line: str) -> list[tuple[str, str]]:
        segments: list[tuple[str, str]] = []
        current = []
        quote = ""
        joiner = ""
        index = 0
        while index < len(line):
            char = line[index]
            if quote:
                current.append(char)
                if char == quote:
                    quote = ""
                index += 1
                continue
            if char in ("'", '"'):
                quote = char
                current.append(char)
                index += 1
                continue
            two = line[index : index + 2]
            if two in ("&&", "||"):
                segments.append(("".join(current), joiner))
                current = []
                joiner = two
                index += 2
                continue
            if char == ";":
                segments.append(("".join(current), joiner))
                current = []
                joiner = ";"
                index += 1
                continue
            current.append(char)
            index += 1
        segments.append(("".join(current), joiner))
        return [(s.strip(), j) for s, j in segments if s.strip()]

    def _run_pipeline(self, segment: str, stdin: str) -> tuple[str, str, int]:
        stages = self._split_top(segment, "|")
        out, err, status = stdin, "", 0
        for stage in stages:
            out, stage_err, status = self._run_stage(stage, out)
            err += stage_err
        return out, err, status

    @staticmethod
    def _split_top(text: str, separator: str) -> list[str]:
        parts, current, quote = [], [], ""
        for char in text:
            if quote:
                current.append(char)
                if char == quote:
                    quote = ""
                continue
            if char in ("'", '"'):
                quote = char
                current.append(char)
                continue
            if char == separator:
                parts.append("".join(current))
                current = []
                continue
            current.append(char)
        parts.append("".join(current))
        return [p.strip() for p in parts if p.strip()]

    def _run_stage(self, stage: str, stdin: str) -> tuple[str, str, int]:
        stage, redirects = self._extract_redirects(stage)
        if "stdin" in redirects:
            try:
                stdin = self.cluster.fs.read(self.resolve(redirects["stdin"])).decode(
                    "utf-8", errors="replace"
                )
            except FileNotFoundError:
                return "", f"bash: {redirects['stdin']}: No such file or directory\n", 1
        try:
            tokens = shlex.split(stage, posix=True)
        except ValueError as exc:
            return "", f"bash: {exc}\n", 2
        if not tokens:
            return "", "", 0
        out, err, status = "", "", 0
        if tokens[0] in ("bash", "sh"):
            flags = [t for t in tokens[1:] if t.startswith("-")]
            if any("c" in flag for flag in flags):
                script_index = next((i for i, t in enumerate(tokens) if t.startswith("-")), 1)
                script = tokens[script_index + 1] if script_index + 1 < len(tokens) else ""
                result = self.run(script, stdin)
                out, err, status = result.stdout, result.stderr, result.status
            else:
                script = tokens[1] if len(tokens) > 1 else ""
                if script:
                    out, err, status = self._run_script(
                        self.resolve(self._expand(script)),
                        [self._expand(t) for t in tokens[2:]],
                        stdin,
                    )
                else:
                    status = 0
        else:
            tokens = [self._expand(token) for token in tokens]
            out, err, status = self._dispatch(tokens[0], tokens[1:], stdin)
        if "stdout" in redirects:
            target = self._expand(redirects["stdout"])
            self._write_file(target, out, append=redirects.get("stdout_mode") == ">>")
            out = ""
        if "stderr" in redirects:
            target = self._expand(redirects["stderr"])
            self._write_file(target, err, append=False)
            err = ""
        if redirects.get("merge_stderr"):
            out += err
            err = ""
        return out, err, status

    def _extract_redirects(self, stage: str) -> tuple[str, dict[str, Any]]:
        redirects: dict[str, Any] = {}
        cleaned: list[str] = []
        quote = ""
        index = 0
        while index < len(stage):
            char = stage[index]
            if quote:
                cleaned.append(char)
                if char == quote:
                    quote = ""
                index += 1
                continue
            if char in ("'", '"'):
                quote = char
                cleaned.append(char)
                index += 1
                continue
            if stage[index : index + 3] == "2>&1":
                redirects["merge_stderr"] = True
                index += 3
                continue
            match = re.match(r"(2)?(>>?|<)\s*([^\s;&|]+|\"[^\"]*\"|'[^']*')", stage[index:])
            if match:
                fd, operator, target = match.group(1), match.group(2), match.group(3)
                target = target.strip("\"'")
                if operator == "<":
                    redirects["stdin"] = target
                elif fd == "2":
                    redirects["stderr"] = target
                else:
                    redirects["stdout"] = target
                    redirects["stdout_mode"] = operator
                index += len(match.group(0))
                continue
            cleaned.append(char)
            index += 1
        return "".join(cleaned).strip(), redirects

    @staticmethod
    def _strip_bash_flags(tokens: list[str]) -> list[str]:
        remaining = tokens[1:]
        while remaining and remaining[0].startswith("-"):
            flag = remaining.pop(0)
            if "c" in flag and remaining:
                return [remaining[0]]
        return remaining

    def _expand(self, token: str) -> str:
        token = token.replace("$?", str(getattr(self, "last_status", 0)))
        if token == "~":
            return self.home
        if token.startswith("~/"):
            token = self.home + token[1:]

        def replace(match: re.Match[str]) -> str:
            name = match.group(1) or match.group(2)
            return self.env.get(name, "")

        token = re.sub(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)", replace, token)
        if any(ch in token for ch in "*?") and not token.startswith("-"):
            candidates = self.cluster.fs.glob(self.resolve(token))
            if candidates:
                return " ".join(candidates)
        return token

    def resolve(self, path: str) -> str:
        if not path:
            return self.cwd
        if path.startswith("~"):
            path = self.home + path[1:]
        if not path.startswith("/"):
            path = posixpath.join(self.cwd, path)
        return self.cluster.fs.normalize(path)

    def _env_path(self, path: str) -> str:
        return self.resolve(self._expand(path))

    def _write_file(self, path: str, text: str, append: bool = False) -> None:
        full = self.resolve(path)
        if append and self.cluster.fs.exists(full):
            existing = self.cluster.fs.read(full)
            self.cluster.fs.write(full, existing + text.encode("utf-8"))
        else:
            self.cluster.fs.write(full, text.encode("utf-8"))

    # -- commands --------------------------------------------------------
    def _dispatch(self, command: str, args: list[str], stdin: str) -> tuple[str, str, int]:
        name = posixpath.basename(command)
        assignment = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)=(.*)$", command, re.DOTALL)
        if assignment:
            self.env[assignment.group(1)] = assignment.group(2)
            return "", "", 0
        if name in ("echo",):
            return self._cmd_echo(args)
        if name == "printf":
            return self._cmd_printf(args)
        if name == "export":
            for arg in args:
                key, separator, value = arg.partition("=")
                if separator:
                    self.env[key] = self._expand(value)
                else:
                    self.env.setdefault(key, "")
            return "", "", 0
        if name == "unset":
            for arg in args:
                self.env.pop(arg, None)
            return "", "", 0
        if name == "cd":
            target = self.resolve(args[0] if args else "~")
            if not self.cluster.fs.is_dir(target):
                return "", f"bash: cd: {args[0] if args else ''}: No such file or directory\n", 1
            self.cwd = target
            return "", "", 0
        if name in ("source", "."):
            if not args:
                return "", "bash: source: filename argument required\n", 2
            path = self.resolve(args[0])
            try:
                text = self.cluster.fs.read(path).decode("utf-8", errors="replace")
            except FileNotFoundError:
                return "", f"bash: {args[0]}: No such file or directory\n", 1
            result = self.run(text, stdin)
            return result.stdout, result.stderr, result.status
        if name == "set":
            return "", "", 0
        if name == "exit":
            raise _ShellExit(int(args[0]) if args and args[0].isdigit() else 0)
        if name == "module":
            return self._cmd_module(args)
        if name in ("mkdir",):
            return self._cmd_mkdir(args)
        if name == "ls":
            return self._cmd_ls(args)
        if name == "cat":
            return self._cmd_cat(args)
        if name in ("rm",):
            return self._cmd_rm(args)
        if name in ("mv", "cp"):
            return self._cmd_mv(args, copy=name == "cp")
        if name == "touch":
            for arg in args:
                self.cluster.fs.write(self.resolve(arg), b"")
            return "", "", 0
        if name == "chmod":
            return "", "", 0
        if name == "test" or name == "[":
            return self._cmd_test([a for a in args if a != "]"])
        if name in ("which", "command", "type"):
            return self._cmd_which(args)
        if name == "sha256sum":
            return self._cmd_sha256(args)
        if name == "stat":
            return self._cmd_stat(args)
        if name == "wc":
            return self._cmd_wc(args, stdin)
        if name == "head":
            return self._cmd_head(args, stdin)
        if name == "tail":
            return self._cmd_tail(args, stdin)
        if name == "grep":
            return self._cmd_grep(args, stdin)
        if name == "du":
            return self._cmd_du(args)
        if name == "df":
            return "Filesystem      Size  Used Avail Use% Mounted on\n/dev/vdb1       100T   42T   58T  42% /home\n", "", 0
        if name == "tar":
            return self._cmd_tar(args)
        if name == "sbatch":
            return self._cmd_sbatch(args)
        if name == "sinfo":
            return self._cmd_sinfo(args)
        if name == "squeue":
            return self._cmd_squeue(args)
        if name == "sacct":
            return self._cmd_sacct(args)
        if name == "scontrol":
            return self._cmd_scontrol(args)
        if name == "scancel":
            return self._cmd_scancel(args)
        if name in ("g16", "g09"):
            return self._cmd_g16(args, stdin)
        if name == "formchk":
            return self._cmd_formchk(args)
        if name in ("wget", "curl"):
            return "", f"{name}: unable to resolve host address (login node has no internet access)\n", 4
        if name == "hostname":
            return f"{self.env.get('SLURM_NODELIST', 'login01')}\n", "", 0
        if name == "whoami":
            return f"{self.username}\n", "", 0
        if name == "id":
            return f"uid=1000({self.username}) gid=1000({self.username}) groups=1000({self.username})\n", "", 0
        if name == "date":
            return time.strftime("%a %b %d %H:%M:%S %Z %Y") + "\n", "", 0
        if name == "uname":
            return "Linux login01 5.15.0-91-generic x86_64 GNU/Linux\n", "", 0
        if name in ("sleep", "true"):
            return "", "", 0
        if name == "false":
            return "", "", 1
        if command.startswith("./") or command.startswith("/") or command.endswith(".sh"):
            return self._run_script(self.resolve(command), args, stdin)
        return "", f"bash: {name}: command not found\n", 127

    def _cmd_echo(self, args: list[str]) -> tuple[str, str, int]:
        newline = True
        if args and args[0] == "-n":
            newline = False
            args = args[1:]
        return " ".join(args) + ("\n" if newline else ""), "", 0

    def _cmd_printf(self, args: list[str]) -> tuple[str, str, int]:
        if not args:
            return "", "", 0
        fmt = args[0].replace("\\n", "\n").replace("\\t", "\t")
        values = args[1:]
        if "%s" in fmt:
            out = fmt
            for value in values:
                out = out.replace("%s", value, 1)
            out = out.replace("%s", "")
            return out, "", 0
        return fmt, "", 0

    def _run_script(self, path: str, args: list[str], stdin: str) -> tuple[str, str, int]:
        try:
            text = self.cluster.fs.read(path).decode("utf-8", errors="replace")
        except FileNotFoundError:
            return "", f"bash: {path}: No such file or directory\n", 127
        self.env["0"] = path
        for index, arg in enumerate(args, start=1):
            self.env[str(index)] = arg
        result = self.run(text, stdin)
        return result.stdout, result.stderr, result.status

    def _cmd_module(self, args: list[str]) -> tuple[str, str, int]:
        if not args:
            return "", "module: missing subcommand\n", 2
        sub = args[0]
        if sub == "avail":
            if not self.cluster.module_available:
                return "No modulefiles found.\n", "", 0
            return (
                "---------------- /opt/modulefiles ----------------\n"
                "gaussian/16.C.01\n"
                "gaussian/09.E.01\n",
                "",
                0,
            )
        if sub == "list":
            if not self.modules:
                return "No modules loaded\n", "", 0
            return "Currently Loaded Modulefiles:\n  " + "  ".join(self.modules) + "\n", "", 0
        if sub in ("load", "add"):
            for name in args[1:]:
                if not self.cluster.module_available or not name.startswith("gaussian/"):
                    return "", f"module: Unable to locate module {name}\n", 1
                self.modules.append(name)
                self._install_module_env()
            return "", "", 0
        if sub in ("unload", "rm"):
            for name in args[1:]:
                if name in self.modules:
                    self.modules.remove(name)
            self._install_module_env()
            return "", "", 0
        return "", f"module: unknown subcommand {sub}\n", 1

    def _install_module_env(self) -> None:
        if any(name.startswith("gaussian/16") for name in self.modules):
            self.env["g16root"] = "/opt/gaussian"
            self.env["GAUSS_EXEDIR"] = "/opt/gaussian/g16"
            self.env["PATH"] = "/opt/gaussian/g16:" + self.env.get("PATH", "")
        elif any(name.startswith("gaussian/09") for name in self.modules):
            self.env["g09root"] = "/opt/gaussian"
            self.env["PATH"] = "/opt/gaussian/g09:" + self.env.get("PATH", "")

    def gaussian_command(self) -> str | None:
        candidate = posixpath.join(self.env.get("g16root", ""), "g16", "g16")
        if self.env.get("g16root") and self.cluster.fs.exists(candidate):
            return candidate
        for name in self.modules:
            if name.startswith("gaussian/16"):
                installed = "/opt/gaussian/g16/g16"
                if self.cluster.fs.exists(installed):
                    return installed
        return None

    def _cmd_mkdir(self, args: list[str]) -> tuple[str, str, int]:
        parents = any(a in ("-p", "--parents") for a in args)
        for arg in [a for a in args if not a.startswith("-")]:
            path = self.resolve(arg)
            if self.cluster.fs.exists(path) and not parents:
                return "", f"mkdir: cannot create directory '{arg}': File exists\n", 1
            self.cluster.fs.mkdir(path)
        return "", "", 0

    def _cmd_ls(self, args: list[str]) -> tuple[str, str, int]:
        long_format = any(a in ("-l", "-la", "-al", "-lh", "-lha") for a in args)
        show_all = any("a" in a for a in args if a.startswith("-"))
        targets = [a for a in args if not a.startswith("-")] or [self.cwd]
        lines: list[str] = []
        status = 0
        for target in targets:
            expanded = self.cluster.fs.glob(self.resolve(target))
            if not expanded:
                lines.append(f"ls: cannot access '{target}': No such file or directory")
                status = 2
                continue
            for path in expanded:
                if self.cluster.fs.is_dir(path):
                    for name in self.cluster.fs.listdir(path):
                        if not show_all and name.startswith("."):
                            continue
                        child = posixpath.join(path, name)
                        lines.append(self._format_ls_line(child, name, long_format))
                else:
                    lines.append(self._format_ls_line(path, posixpath.basename(path), long_format))
        return "\n".join(lines) + ("\n" if lines else ""), "", status

    def _format_ls_line(self, path: str, name: str, long_format: bool) -> str:
        entry = self.cluster.fs.entries.get(path)
        if entry is None:
            return name
        if not long_format:
            return name + ("/" if entry.is_dir else "")
        kind = "d" if entry.is_dir else "-"
        size = 4096 if entry.is_dir else len(entry.data)
        stamp = time.strftime("%b %d %H:%M", time.localtime(entry.mtime))
        return f"{kind}rw-r--r-- 1 {self.username} {self.username} {size:8d} {stamp} {name}"

    def _cmd_cat(self, args: list[str]) -> tuple[str, str, int]:
        if not args:
            return "", "", 0
        out, err, status = "", "", 0
        for arg in args:
            path = self.resolve(arg)
            if self.cluster.fs.is_dir(path):
                err += f"cat: {arg}: Is a directory\n"
                status = 1
                continue
            try:
                out += self.cluster.fs.read(path).decode("utf-8", errors="replace")
            except FileNotFoundError:
                err += f"cat: {arg}: No such file or directory\n"
                status = 1
        return out, err, status

    def _cmd_rm(self, args: list[str]) -> tuple[str, str, int]:
        recursive = any("r" in a for a in args if a.startswith("-"))
        force = any("f" in a for a in args if a.startswith("-"))
        status = 0
        for arg in [a for a in args if not a.startswith("-")]:
            path = self.resolve(arg)
            try:
                self.cluster.fs.remove(path, recursive=recursive)
            except FileNotFoundError:
                if not force:
                    status = 1
            except OSError:
                status = 1
        return "", "", status

    def _cmd_mv(self, args: list[str], copy: bool = False) -> tuple[str, str, int]:
        paths = [a for a in args if not a.startswith("-")]
        if len(paths) != 2:
            return "", "mv: missing destination\n", 1
        source, target = self.resolve(paths[0]), self.resolve(paths[1])
        if not self.cluster.fs.exists(source):
            return "", f"mv: cannot stat '{paths[0]}': No such file or directory\n", 1
        if self.cluster.fs.is_dir(target):
            target = posixpath.join(target, posixpath.basename(source))
        if self.cluster.fs.is_dir(source):
            for child in list(self.cluster.fs.walk(source)):
                relative = posixpath.relpath(child, source)
                destination = posixpath.join(target, relative)
                if self.cluster.fs.is_dir(child):
                    self.cluster.fs.mkdir(destination)
                else:
                    self.cluster.fs.write(destination, self.cluster.fs.read(child))
            if not copy:
                self.cluster.fs.remove(source, recursive=True)
        else:
            self.cluster.fs.write(target, self.cluster.fs.read(source))
            if not copy:
                self.cluster.fs.remove(source)
        return "", "", 0

    def _cmd_test(self, args: list[str]) -> tuple[str, str, int]:
        if not args:
            return "", "", 1
        if args[0] == "!":
            _, _, status = self._cmd_test(args[1:])
            return "", "", 0 if status else 1
        if args[0] == "-f":
            path = self.resolve(args[1]) if len(args) > 1 else ""
            ok = self.cluster.fs.exists(path) and not self.cluster.fs.is_dir(path)
            return "", "", 0 if ok else 1
        if args[0] == "-d":
            path = self.resolve(args[1]) if len(args) > 1 else ""
            return "", "", 0 if self.cluster.fs.is_dir(path) else 1
        if args[0] == "-e":
            path = self.resolve(args[1]) if len(args) > 1 else ""
            return "", "", 0 if self.cluster.fs.exists(path) else 1
        if args[0] == "-s":
            path = self.resolve(args[1]) if len(args) > 1 else ""
            try:
                ok = len(self.cluster.fs.read(path)) > 0
            except FileNotFoundError:
                ok = False
            return "", "", 0 if ok else 1
        if args[0] == "-z":
            return "", "", 0 if not (args[1] if len(args) > 1 else "") else 1
        if len(args) == 3 and args[1] in ("=", "==", "!="):
            equal = args[0] == args[2]
            if args[1] == "!=":
                equal = not equal
            return "", "", 0 if equal else 1
        return "", "", 1

    def _cmd_which(self, args: list[str]) -> tuple[str, str, int]:
        if args and args[0] == "-v":
            args = args[1:]
        if not args:
            return "", "", 1
        target = args[-1]
        if target in ("g16", "g09"):
            command = self.gaussian_command()
            if command:
                return command + "\n", "", 0
            return "", "", 1
        if target in ("sbatch", "sinfo", "squeue", "sacct", "scancel", "scontrol", "module", "bash", "python3"):
            return f"/usr/bin/{target}\n", "", 0
        return "", "", 1

    def _cmd_sha256(self, args: list[str]) -> tuple[str, str, int]:
        out, err, status = "", "", 0
        for arg in args:
            path = self.resolve(arg)
            try:
                digest = hashlib.sha256(self.cluster.fs.read(path)).hexdigest()
                out += f"{digest}  {arg}\n"
            except FileNotFoundError:
                err += f"sha256sum: {arg}: No such file or directory\n"
                status = 1
        return out, err, status

    def _cmd_stat(self, args: list[str]) -> tuple[str, str, int]:
        fmt = ""
        paths = []
        index = 0
        while index < len(args):
            if args[index] == "-c" and index + 1 < len(args):
                fmt = args[index + 1]
                index += 2
                continue
            if args[index].startswith("-"):
                index += 1
                continue
            paths.append(args[index])
            index += 1
        if not paths:
            return "", "stat: missing operand\n", 1
        path = self.resolve(paths[0])
        entry = self.cluster.fs.entries.get(path)
        if entry is None:
            return "", f"stat: cannot statx '{paths[0]}': No such file or directory\n", 1
        if fmt.strip() == "%s":
            return f"{0 if entry.is_dir else len(entry.data)}\n", "", 0
        if fmt.strip() == "%Y":
            return f"{int(entry.mtime)}\n", "", 0
        return (
            f"  File: {paths[0]}\n  Size: {len(entry.data)}\tBlocks: 8\tIO Block: 4096 regular file\n",
            "",
            0,
        )

    def _cmd_wc(self, args: list[str], stdin: str) -> tuple[str, str, int]:
        lines_only = any("l" in a for a in args if a.startswith("-"))
        paths = [a for a in args if not a.startswith("-")]
        out = ""
        if not paths:
            data = stdin
            out = f"{data.count(chr(10))}\n" if lines_only else f"{data.count(chr(10)):8d}{len(data.split()):8d}{len(data):8d}\n"
            return out, "", 0
        for arg in paths:
            try:
                data = self.cluster.fs.read(self.resolve(arg)).decode("utf-8", errors="replace")
            except FileNotFoundError:
                return "", f"wc: {arg}: No such file or directory\n", 1
            if lines_only:
                out += f"{data.count(chr(10)):8d} {arg}\n"
            else:
                out += f"{data.count(chr(10)):8d}{len(data.split()):8d}{len(data):8d} {arg}\n"
        return out, "", 0

    def _cmd_head(self, args: list[str], stdin: str) -> tuple[str, str, int]:
        count = 10
        paths = []
        index = 0
        while index < len(args):
            if args[index] == "-n" and index + 1 < len(args):
                count = int(args[index + 1]) if args[index + 1].lstrip("-").isdigit() else 10
                index += 2
                continue
            if args[index].startswith("-") and args[index][1:].isdigit():
                count = int(args[index][1:])
                index += 1
                continue
            paths.append(args[index])
            index += 1
        if not paths:
            return "\n".join(stdin.split("\n")[:count]) + "\n", "", 0
        out = ""
        for arg in paths:
            try:
                data = self.cluster.fs.read(self.resolve(arg)).decode("utf-8", errors="replace")
            except FileNotFoundError:
                return "", f"head: cannot open '{arg}' for reading: No such file or directory\n", 1
            out += "\n".join(data.split("\n")[:count]) + "\n"
        return out, "", 0

    def _cmd_tail(self, args: list[str], stdin: str) -> tuple[str, str, int]:
        count = 10
        paths = []
        index = 0
        while index < len(args):
            if args[index] == "-n" and index + 1 < len(args):
                count = int(args[index + 1]) if args[index + 1].lstrip("-").isdigit() else 10
                index += 2
                continue
            if args[index].startswith("-") and args[index][1:].isdigit():
                count = int(args[index][1:])
                index += 1
                continue
            paths.append(args[index])
            index += 1
        if not paths:
            return "\n".join(stdin.split("\n")[-count:]), "", 0
        out = ""
        for arg in paths:
            try:
                data = self.cluster.fs.read(self.resolve(arg)).decode("utf-8", errors="replace")
            except FileNotFoundError:
                return "", f"tail: cannot open '{arg}' for reading: No such file or directory\n", 1
            out += "\n".join(data.split("\n")[-count:])
        return out, "", 0

    def _cmd_grep(self, args: list[str], stdin: str) -> tuple[str, str, int]:
        ignore_case = False
        pattern = ""
        paths = []
        index = 0
        while index < len(args):
            arg = args[index]
            if arg.startswith("-") and not pattern:
                if "i" in arg:
                    ignore_case = True
                index += 1
                continue
            if not pattern:
                pattern = arg
            else:
                paths.append(arg)
            index += 1
        if not pattern:
            return "", "grep: missing pattern\n", 2
        flags = re.IGNORECASE if ignore_case else 0
        try:
            regex = re.compile(pattern, flags)
        except re.error:
            regex = re.compile(re.escape(pattern), flags)
        texts = []
        if paths:
            for path in paths:
                try:
                    texts.append(self.cluster.fs.read(self.resolve(path)).decode("utf-8", errors="replace"))
                except FileNotFoundError:
                    return "", f"grep: {path}: No such file or directory\n", 2
        else:
            texts = [stdin]
        matches = [line for text in texts for line in text.split("\n") if regex.search(line)]
        return ("\n".join(matches) + "\n" if matches else ""), "", 0 if matches else 1

    def _cmd_du(self, args: list[str]) -> tuple[str, str, int]:
        human = "-h" in args
        paths = [a for a in args if not a.startswith("-")] or [self.cwd]
        total = 0
        for path in paths:
            full = self.resolve(path)
            if not self.cluster.fs.exists(full):
                continue
            if self.cluster.fs.is_dir(full):
                total += sum(
                    len(self.cluster.fs.entries[p].data)
                    for p in self.cluster.fs.walk(full)
                    if not self.cluster.fs.entries[p].is_dir
                )
            else:
                total += len(self.cluster.fs.read(full))
        if human:
            return f"{total / 1024 / 1024:.1f}M\t{paths[0]}\n", "", 0
        return f"{total // 1024}\t{paths[0]}\n", "", 0

    def _cmd_tar(self, args: list[str]) -> tuple[str, str, int]:
        archive = ""
        target = self.cwd
        index = 0
        while index < len(args):
            arg = args[index]
            if arg == "-C" and index + 1 < len(args):
                target = self.resolve(args[index + 1])
                index += 2
                continue
            if arg.startswith("-") or not archive:
                if not archive and (arg.endswith(".tbz") or arg.endswith(".tar.bz2") or arg.endswith(".tgz") or arg.endswith(".tar.gz") or arg.endswith(".tar")):
                    archive = arg
                index += 1
                continue
            index += 1
        if not archive:
            # flags may be bundled, e.g. -xjf file
            for i, arg in enumerate(args):
                if arg.startswith("-") and i + 1 < len(args):
                    candidate = args[i + 1]
                    if candidate.endswith((".tbz", ".tar.bz2", ".tgz", ".tar.gz", ".tar")):
                        archive = candidate
                        break
        if not archive:
            return "", "tar: missing archive\n", 2
        path = self.resolve(archive)
        try:
            data = self.cluster.fs.read(path)
        except FileNotFoundError:
            return "", f"tar: {archive}: Cannot open: No such file or directory\n", 2
        self.cluster.fs.mkdir(target)
        try:
            with tarfile.open(fileobj=io.BytesIO(data), mode="r:*") as tar:
                for member in tar.getmembers():
                    name = member.name.replace("\\", "/").lstrip("./")
                    if name.startswith("/") or ".." in name.split("/"):
                        continue
                    destination = posixpath.join(target, name)
                    if member.isdir():
                        self.cluster.fs.mkdir(destination)
                    elif member.isfile():
                        extracted = tar.extractfile(member)
                        content = extracted.read() if extracted else b""
                        self.cluster.fs.write(destination, content)
                        if member.mode:
                            self.cluster.fs.entries[destination].mode = member.mode
        except tarfile.TarError as exc:
            return "", f"tar: {exc}\n", 2
        return "", "", 0

    # -- scheduler commands ---------------------------------------------
    def _cmd_sinfo(self, args: list[str]) -> tuple[str, str, int]:
        fmt = ""
        for index, arg in enumerate(args):
            if arg in ("-o", "--format") and index + 1 < len(args):
                fmt = args[index + 1]
        rows = self.cluster.partitions
        if not rows:
            return "", "", 0
        header = not ("-h" in args or "--noheader" in args)
        if "%P" in fmt or not fmt:
            lines = [
                "|".join([row["partition"], row["available"], row["timelimit"], row["nodes"]]) for row in rows
            ]
        else:
            lines = [row["partition"] for row in rows]
        text = "\n".join(lines)
        if header and "%P" not in fmt:
            text = "PARTITION|AVAIL|TIMELIMIT|NODES\n" + text
        return text + ("\n" if text else ""), "", 0

    def _cmd_sbatch(self, args: list[str]) -> tuple[str, str, int]:
        parsable = "--parsable" in args
        filtered = [a for a in args if not a.startswith("-")]
        if not filtered:
            return "", "sbatch: error: No job script specified\n", 1
        script = filtered[-1]
        stdout, stderr, status = self.cluster.submit_job(self, script)
        if parsable and status == 0:
            match = re.search(r"(\d+)", stdout)
            if match:
                return match.group(1) + "\n", stderr, status
        return stdout, stderr, status

    def _cmd_squeue(self, args: list[str]) -> tuple[str, str, int]:
        fmt = None
        job_ids: list[str] = []
        user = None
        no_header = "-h" in args or "--noheader" in args
        index = 0
        while index < len(args):
            arg = args[index]
            if arg in ("-o", "--format") and index + 1 < len(args):
                fmt = args[index + 1]
                index += 2
                continue
            if arg.startswith("--format="):
                fmt = arg.split("=", 1)[1]
                index += 1
                continue
            if arg == "-j" and index + 1 < len(args):
                job_ids.extend(args[index + 1].split(","))
                index += 2
                continue
            if arg.startswith("-j") and len(arg) > 2:
                job_ids.extend(arg[2:].split(","))
                index += 1
                continue
            if arg == "-u" and index + 1 < len(args):
                user = args[index + 1]
                index += 2
                continue
            index += 1
        self.cluster.advance()
        jobs = self.cluster.jobs_for(self.username, user)
        if job_ids:
            jobs = [job for job in jobs if job.id in job_ids]
            missing = [jid for jid in job_ids if jid not in {j.id for j in self.cluster.jobs}]
            if missing:
                return "", "slurm_load_jobs error: Invalid job id specified\n", 1
        lines = []
        if fmt is None and not no_header:
            lines.append("JOBID PARTITION NAME USER ST TIME NODES NODELIST(REASON)")
        for job in jobs:
            if job.state not in ("PENDING", "RUNNING", "COMPLETING"):
                continue
            lines.append(self.cluster.format_squeue(job, fmt))
        return ("\n".join(lines) + ("\n" if lines else "")), "", 0

    def _cmd_sacct(self, args: list[str]) -> tuple[str, str, int]:
        job_ids: list[str] = []
        fmt = None
        parsable = "-P" in args or "--parsable2" in args
        no_header = "-n" in args or "--noheader" in args
        index = 0
        while index < len(args):
            arg = args[index]
            if arg == "-j" and index + 1 < len(args):
                job_ids.extend(args[index + 1].split(","))
                index += 2
                continue
            if arg.startswith("-j") and len(arg) > 2:
                job_ids.extend(arg[2:].split(","))
                index += 1
                continue
            if arg in ("-o", "--format") and index + 1 < len(args):
                fmt = args[index + 1]
                index += 2
                continue
            if arg.startswith("--format="):
                fmt = arg.split("=", 1)[1]
                index += 1
                continue
            index += 1
        self.cluster.advance()
        jobs = self.cluster.jobs
        if job_ids:
            jobs = [job for job in jobs if job.id in job_ids]
        if not jobs:
            return "", "", 0
        fields = [f.strip() for f in fmt.split(",")] if fmt else ["JobID", "State", "ExitCode", "Elapsed"]
        lines = []
        if not no_header:
            lines.append("|".join(fields) if parsable else " ".join(fields))
        for job in jobs:
            values = [self.cluster.sacct_field(job, field) for field in fields]
            lines.append("|".join(values) if parsable else " ".join(values))
        return "\n".join(lines) + "\n", "", 0

    def _cmd_scontrol(self, args: list[str]) -> tuple[str, str, int]:
        if args[:1] != ["show"] or args[1:2] != ["job"]:
            return "", "scontrol: unsupported command\n", 1
        if len(args) < 3:
            return "", "scontrol: missing job id\n", 1
        self.cluster.advance()
        job = self.cluster.job(args[2])
        if job is None:
            return "", "slurm_load_jobs error: Invalid job id specified\n", 1
        return self.cluster.format_scontrol(job) + "\n", "", 0

    def _cmd_scancel(self, args: list[str]) -> tuple[str, str, int]:
        job_ids = [a for a in args if not a.startswith("-")]
        if not job_ids:
            return "", "scancel: error: No job identification provided\n", 1
        status = 0
        for jid in job_ids:
            job = self.cluster.job(jid)
            if job is None or job.user != self.username:
                status = 1
                continue
            self.cluster.cancel(job)
        return "", "", status

    def _cmd_g16(self, args: list[str], stdin: str) -> tuple[str, str, int]:
        if not self.gaussian_command():
            return "", "g16: command not found (Gaussian environment is not loaded)\n", 127
        data = stdin
        output_path = ""
        filtered = [a for a in args if not a.startswith("-")]
        if len(filtered) >= 1 and not data:
            try:
                data = self.cluster.fs.read(self.resolve(filtered[0])).decode("utf-8", errors="replace")
            except FileNotFoundError:
                return "", f"g16: cannot open {filtered[0]}\n", 2
        if len(filtered) >= 2:
            output_path = self.resolve(filtered[1])
        log, status = self.cluster.emulate_g16(data, dict(self.env))
        if output_path:
            self.cluster.fs.write(output_path, log.encode("utf-8"))
        # A real run writes the checkpoint named by %chk; the emulator stores the
        # input there so the offline formchk step has something to convert.
        try:
            from ..gaussian.gjf import chk_name_of

            chk = chk_name_of(data)
        except Exception:  # noqa: BLE001 - emulator must never fail because of this
            chk = ""
        if chk:
            self.cluster.fs.write(
                self.resolve(chk), ("#emulated checkpoint\n" + data).encode("utf-8")
            )
        if output_path:
            return "", "", status
        return log, "", status

    def _cmd_formchk(self, args: list[str]) -> tuple[str, str, int]:
        files = [a for a in args if not a.startswith("-")]
        if not files:
            return "", "formchk: missing input file\n", 2
        source = self.resolve(files[0])
        if not self.cluster.fs.exists(source):
            return "", f"formchk: cannot open {files[0]}: No such file or directory\n", 2
        target = self.resolve(files[1]) if len(files) > 1 else source[:-4] + ".fch"
        text = self.cluster.fs.read(source).decode("utf-8", errors="replace")
        self.cluster.fs.write(target, synthetic_fchk(text).encode("utf-8"))
        return f" Read {files[0]} and wrote {posixpath.basename(target)}\n", "", 0


# ---------------------------------------------------------------------------
# cluster
# ---------------------------------------------------------------------------

@dataclass
class VirtualUser:
    username: str
    password: str = "pku-demo"
    otp: str = "123456"
    needs_otp: bool = True
    preinstalled_gaussian: bool = False


def synthetic_fchk(source_text: str) -> str:
    """Turn an emulated checkpoint back into a minimal Gaussian fchk.

    Only the fields the workbench reads are populated (atoms, electrons, a few
    orbital energies); Multiwfn itself is never run against these files.
    """
    from ..gaussian.gjf import parse_gjf

    try:
        data = parse_gjf(source_text)
        atoms = data.atoms
        charge = data.charge
        multiplicity = data.multiplicity
    except Exception:  # noqa: BLE001 - fall back to a water molecule
        atoms = []
        charge = 0
        multiplicity = 1
    if not atoms:
        from ..domain.models import Atom

        atoms = [
            Atom("O", 0.0, 0.0, 0.0),
            Atom("H", 0.757, 0.586, 0.0),
            Atom("H", -0.757, 0.586, 0.0),
        ]
    from ..gaussian.gjf import ATOMIC_NUMBER

    numbers = [ATOMIC_NUMBER.get(atom.symbol, 6) for atom in atoms]
    total_z = sum(numbers)
    electrons = total_z - charge
    nalpha = (electrons + (multiplicity - 1)) // 2
    nbeta = electrons - nalpha
    nmo = max(nalpha + 3, len(atoms) * 2)
    b2a = 1.0 / 0.529177210903
    lines = ["Title Card Required", "SP        REMUL  B3LYP"]
    lines.append(f"{'Number of atoms':<40} I   {len(atoms):12d}")
    lines.append(f"{'Charge':<40} I   {charge:12d}")
    lines.append(f"{'Multiplicity':<40} I   {multiplicity:12d}")
    lines.append(f"{'Number of electrons':<40} I   {electrons:12d}")
    lines.append(f"{'Number of alpha electrons':<40} I   {nalpha:12d}")
    lines.append(f"{'Number of beta electrons':<40} I   {nbeta:12d}")
    lines.append(f"{'Number of basis functions':<40} I   {nmo:12d}")
    lines.append(f"{'Number of independent functions':<40} I   {nmo:12d}")
    lines.append(f"{'Atomic numbers':<40} I   N={len(atoms):12d}")
    for start in range(0, len(numbers), 6):
        lines.append("".join(f"{value:12d}" for value in numbers[start : start + 6]))
    lines.append(f"{'Nuclear charges':<40} R   N={len(atoms):12d}")
    for start in range(0, len(numbers), 5):
        lines.append(
            "".join(f"{float(value):16.8E}" for value in numbers[start : start + 5])
        )
    coords: list[float] = []
    for atom in atoms:
        coords.extend((atom.x * b2a, atom.y * b2a, atom.z * b2a))
    lines.append(f"{'Current cartesian coordinates':<40} R   N={len(coords):12d}")
    for start in range(0, len(coords), 5):
        lines.append("".join(f"{value:16.8E}" for value in coords[start : start + 5]))
    energies = [-0.70 + 0.02 * index for index in range(nalpha)]
    energies += [0.05 + 0.02 * index for index in range(nmo - nalpha)]
    lines.append(f"{'Alpha Orbital Energies':<40} R   N={len(energies):12d}")
    for start in range(0, len(energies), 5):
        lines.append("".join(f"{value:16.8E}" for value in energies[start : start + 5]))
    return "\n".join(lines) + "\n"


class VirtualCluster:
    def __init__(self, cluster_id: str = "virtual"):
        self.cluster_id = cluster_id
        self.fs = VirtualFS()
        self.users: dict[str, VirtualUser] = {}
        self.jobs: list[VirtualJob] = []
        self.next_job_id = 1001
        self.module_available = False
        self.pending_ticks = 1
        self.running_ticks = 1
        self.data_shares_storage = True
        self.refuse_mem = False
        # sinfo 的报告内容：分区名、可用状态、时限、节点数。
        self.partitions: list[dict[str, str]] = [
            {"partition": "cpu", "available": "up", "timelimit": "04:00:00", "nodes": "8"},
            {"partition": "C032M0128G", "available": "up", "timelimit": "120:00:00", "nodes": "32"},
        ]
        self.emulator_defaults: dict[str, Any] = {}
        self.forced_geometry: list | None = None
        self._sequence = 0
        self.add_user("student", "pku-demo", "123456")
        self.add_user("demo", "pku-demo", "123456", preinstalled_gaussian=True)

    # -- setup ------------------------------------------------------------
    def add_user(self, username: str, password: str = "pku-demo", otp: str = "123456", preinstalled_gaussian: bool = False) -> VirtualUser:
        user = VirtualUser(username, password, otp, True, preinstalled_gaussian)
        self.users[username] = user
        self.fs.mkdir(f"/home/{username}")
        self.fs.mkdir(f"/home/{username}/pkuhpc")
        if preinstalled_gaussian:
            self._create_gaussian_tree(f"/home/{username}/g16/16.C.01")
            profile = f"/home/{username}/pkuhpc/g16-16.C.01.env"
            self.fs.write(
                profile,
                (
                    f"export g16root=/home/{username}/g16/16.C.01\n"
                    f". $g16root/g16/bsd/g16.profile\n"
                    f'export GAUSS_SCRDIR="$HOME/pkuhpc/scratch"\n'
                    f'mkdir -p "$GAUSS_SCRDIR"\n'
                ).encode(),
            )
        return user

    def _create_gaussian_tree(self, root: str) -> None:
        fs = self.fs
        fs.mkdir(posixpath.join(root, "g16", "bsd"))
        fs.write(
            posixpath.join(root, "g16", "g16"),
            b"#!/bin/bash\n# Gaussian 16 emulator marker\n# Gaussian 16, Revision C.01\n",
        )
        fs.write(
            posixpath.join(root, "g16", "bsd", "g16.profile"),
            (
                "GAUSS_EXEDIR=$g16root/g16\n"
                "export GAUSS_EXEDIR\n"
                "PATH=$GAUSS_EXEDIR:$PATH\n"
                "export PATH\n"
            ).encode(),
        )
        fs.write(
            posixpath.join(root, "g16", "bsd", "install"),
            b"#!/bin/bash\n# BSD install shim for the virtual cluster\necho 'Gaussian 16 installed'\n",
        )

    def user_home(self, username: str) -> str:
        return f"/home/{username}"

    def enable_module(self, version: str = "C.01") -> None:
        """Expose a system Gaussian module (as on a real cluster)."""
        self.module_available = True
        if not self.fs.exists("/opt/gaussian/g16/g16"):
            self._create_gaussian_tree("/opt/gaussian")
            self.fs.write(
                "/opt/gaussian/g16/g16",
                f"#!/bin/bash\n# Gaussian 16, Revision {version}\nexit 0\n".encode(),
            )

    def authenticate(self, username: str, password: str, otp: str | None) -> bool:
        user = self.users.get(username)
        if user is None or user.password != password:
            return False
        if user.needs_otp and otp != user.otp:
            return False
        return True

    def has_otp(self, username: str) -> bool:
        user = self.users.get(username)
        return bool(user and user.needs_otp)

    # -- jobs -------------------------------------------------------------
    def submit_job(self, shell: VirtualShell, script: str) -> tuple[str, str, int]:
        path = shell.resolve(script)
        try:
            text = self.fs.read(path).decode("utf-8", errors="replace")
        except FileNotFoundError:
            return "", f"sbatch: error: Unable to open file {script}\n", 1
        directives = self._parse_sbatch_directives(text)
        emulator = self._parse_emulator_markers(text)
        if self.refuse_mem and "mem" in directives:
            return (
                "",
                "sbatch: error: --mem is disabled!\n"
                "sbatch: error: Batch job submission failed: Unspecified error\n",
                1,
            )
        job_id = str(self.next_job_id)
        self.next_job_id += 1
        workdir = posixpath.dirname(path)
        job = VirtualJob(
            id=job_id,
            user=shell.username,
            name=directives.get("job_name") or f"job-{job_id}",
            script_path=path,
            workdir=workdir,
            partition=directives.get("partition", "cpu"),
            qos=directives.get("qos", ""),
            nproc=int(directives.get("ntasks", "1") or 1),
            mem=directives.get("mem", ""),
            walltime=directives.get("time", ""),
            emulator=emulator,
        )
        self.jobs.append(job)
        return f"Submitted batch job {job_id}\n", "", 0

    @staticmethod
    def _parse_sbatch_directives(text: str) -> dict[str, str]:
        result: dict[str, str] = {}
        keys = {
            "-J": "job_name",
            "--job-name": "job_name",
            "-p": "partition",
            "--partition": "partition",
            "-n": "ntasks",
            "--ntasks": "ntasks",
            "--mem": "mem",
            "-t": "time",
            "--time": "time",
            "--qos": "qos",
            "-A": "account",
            "--account": "account",
        }
        for line in text.split("\n"):
            stripped = line.strip()
            if not stripped.startswith("#SBATCH"):
                continue
            tokens = shlex.split(stripped[len("#SBATCH") :].strip())
            index = 0
            while index < len(tokens):
                token = tokens[index]
                if "=" in token and token.startswith("--"):
                    key, _, value = token.partition("=")
                    if key in keys:
                        result[keys[key]] = value
                    index += 1
                    continue
                if token in keys and index + 1 < len(tokens):
                    result[keys[token]] = tokens[index + 1]
                    index += 2
                    continue
                index += 1
        return result

    @staticmethod
    def _parse_emulator_markers(text: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for line in text.split("\n"):
            stripped = line.strip()
            if not stripped.startswith("#PKU_EMU"):
                continue
            for token in stripped[len("#PKU_EMU") :].strip().split():
                key, _, value = token.partition("=")
                if key == "fail":
                    result["fail"] = value
                elif key == "energy_shift":
                    result["energy_shift_hartree"] = float(value)
                elif key == "same_geometry":
                    result["same_geometry"] = value.lower() in ("1", "true", "yes")
        return result

    def advance(self) -> None:
        for job in self.jobs:
            if job.state == "PENDING":
                job.ticks += 1
                if job.ticks >= self.pending_ticks:
                    job.state = "RUNNING"
                    job.reason = "None"
                    job.started_at = time.time()
                    job.ticks = 0
                    self._write_progress(job)
            elif job.state == "RUNNING":
                job.ticks += 1
                if job.ticks >= self.running_ticks:
                    self._finish(job)

    def _script_output_path(self, text: str) -> str:
        match = re.search(r">\s*([^\s;&|]+\.(?:log|out))", text)
        if match:
            return match.group(1)
        match = re.search(r"g16\s+\S+\s+(\S+\.(?:log|out))", text)
        if match:
            return match.group(1)
        return "gaussian.log"

    def _script_input_path(self, text: str) -> str:
        match = re.search(r"g16\s*<\s*([^\s;&|]+)", text)
        if match:
            return match.group(1)
        match = re.search(r"g16\s+(\S+\.(?:gjf|com))", text)
        if match:
            return match.group(1)
        return ""

    def _write_progress(self, job: VirtualJob) -> None:
        text = self.fs.read(job.script_path).decode("utf-8", errors="replace")
        input_name = self._script_input_path(text)
        output_name = self._script_output_path(text)
        input_path = posixpath.join(job.workdir, input_name) if input_name else ""
        try:
            gjf = self.fs.read(input_path).decode("utf-8", errors="replace")
        except (FileNotFoundError, TypeError):
            return
        from ..gaussian.emulator import render_progress_log

        log = render_progress_log(gjf, 0.4)
        self.fs.write(posixpath.join(job.workdir, output_name), log.encode("utf-8"))

    def _finish(self, job: VirtualJob) -> None:
        job.state = "COMPLETED"
        job.reason = "None"
        job.ended_at = time.time()
        job.elapsed = "00:0%d:12" % min(9, max(0, int(job.ended_at - job.submitted_at)))
        shell = VirtualShell(self, job.user, job.workdir)
        shell.env["SLURM_JOB_ID"] = job.id
        shell.env["SLURM_JOB_NAME"] = job.name
        shell.env["SLURM_SUBMIT_DIR"] = job.workdir
        shell.env["SLURM_NTASKS"] = str(job.nproc)
        shell.env["PKU_EMU_FAIL"] = str(job.emulator.get("fail", ""))
        if job.emulator.get("energy_shift_hartree"):
            shell.env["PKU_EMU_ENERGY_SHIFT"] = str(job.emulator["energy_shift_hartree"])
        if job.emulator.get("same_geometry"):
            shell.env["PKU_EMU_SAME_GEOMETRY"] = "1"
        try:
            script = self.fs.read(job.script_path).decode("utf-8", errors="replace")
        except FileNotFoundError:
            script = ""
        result = shell.run(script)
        output_path = posixpath.join(job.workdir, f"slurm-{job.id}.out")
        self.fs.write(output_path, result.stdout.encode("utf-8"))
        job.output_path = output_path
        if result.status != 0 or job.emulator.get("fail") in ("freq", "scf", "opt_not_converged"):
            job.state = "FAILED"
            job.exit_code = f"{result.status}:0" if result.status else "1:0"
        else:
            job.state = "COMPLETED"
            job.exit_code = "0:0"

    def cancel(self, job: VirtualJob) -> None:
        if job.state in ("PENDING", "RUNNING"):
            job.state = "CANCELLED"
            job.reason = "None"
            job.ended_at = time.time()

    def job(self, job_id: str) -> VirtualJob | None:
        return next((job for job in self.jobs if job.id == job_id), None)

    def jobs_for(self, username: str, requested_user: str | None = None) -> list[VirtualJob]:
        return [job for job in self.jobs if job.user == (requested_user or username)]

    def format_squeue(self, job: VirtualJob, fmt: str | None) -> str:
        if fmt:
            text = fmt
            replacements = {
                "%T": job.state,
                "%r": job.reason,
                "%j": job.name,
                "%i": job.id,
                "%u": job.user,
                "%P": job.partition,
                "%M": job.elapsed,
                "%C": str(job.nproc),
            }
            for token, value in replacements.items():
                text = text.replace(token, value)
            return text
        return f"{job.id} {job.partition} {job.name} {job.user} R {job.elapsed} 1 node01"

    def sacct_field(self, job: VirtualJob, field: str) -> str:
        field = field.strip().rstrip("+")
        mapping = {
            "JobID": job.id,
            "JobIDRaw": job.id,
            "JobName": job.name,
            "State": job.state,
            "ExitCode": job.exit_code,
            "Elapsed": job.elapsed,
            "Partition": job.partition,
            "Account": "",
            "User": job.user,
            "AllocCPUS": str(job.nproc),
            "ReqMem": job.mem,
            "Timelimit": job.walltime,
            "Start": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(job.started_at or job.submitted_at)),
            "End": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(job.ended_at or time.time())),
        }
        return mapping.get(field, "")

    def format_scontrol(self, job: VirtualJob) -> str:
        return (
            f"JobId={job.id} JobName={job.name}\n"
            f"   UserId={job.user}(1000) GroupId={job.user}(1000)\n"
            f"   JobState={job.state} Reason={job.reason}\n"
            f"   Partition={job.partition} QOS={job.qos}\n"
            f"   NumNodes=1 NumCPUs={job.nproc} NumTasks={job.nproc}\n"
            f"   WorkDir={job.workdir}\n"
            f"   StdOut={job.workdir}/slurm-{job.id}.out\n"
        )

    def emulate_g16(self, gjf_text: str, env: dict[str, str]) -> tuple[str, int]:
        from ..gaussian.emulator import EmulatorConfig, render_gaussian_log

        options = dict(self.emulator_defaults)
        env_fail = env.get("PKU_EMU_FAIL", "")
        if env_fail:
            options["fail"] = env_fail
        if env.get("PKU_EMU_ENERGY_SHIFT"):
            options["energy_shift_hartree"] = float(env["PKU_EMU_ENERGY_SHIFT"])
        forced = self.forced_geometry if env.get("PKU_EMU_SAME_GEOMETRY") or options.get("same_geometry") else None
        config = EmulatorConfig(
            fail=options.get("fail", ""),
            energy_shift_hartree=float(options.get("energy_shift_hartree", 0.0)),
            forced_geometry=forced,
        )
        log = render_gaussian_log(gjf_text, config)
        status = 0 if "Normal termination" in log and "Error termination" not in log else 1
        return log, status


# ---------------------------------------------------------------------------
# transport
# ---------------------------------------------------------------------------

class VirtualSftp:
    def __init__(self, cluster: VirtualCluster, username: str):
        self.cluster = cluster
        self.username = username
        self.home = cluster.user_home(username)

    def _resolve(self, path: str) -> str:
        if path.startswith("~"):
            path = self.home + path[1:]
        if not path.startswith("/"):
            path = posixpath.join(self.home, path)
        return VirtualFS.normalize(path)

    async def listdir(self, path: str) -> list[RemoteFileInfo]:
        full = self._resolve(path)
        if not self.cluster.fs.is_dir(full):
            raise FileNotFoundError(path)
        result = []
        for name in self.cluster.fs.listdir(full):
            child = posixpath.join(full, name)
            info = await self.stat(child)
            if info:
                result.append(info)
        return result

    async def stat(self, path: str) -> RemoteFileInfo | None:
        full = self._resolve(path)
        entry = self.cluster.fs.entries.get(full)
        if entry is None:
            return None
        return RemoteFileInfo(
            path=full,
            name=posixpath.basename(full),
            size=0 if entry.is_dir else len(entry.data),
            is_dir=entry.is_dir,
            mtime=entry.mtime,
            mode=entry.mode,
        )

    async def read_bytes(self, path: str, offset: int = 0, length: int = -1) -> bytes:
        data = self.cluster.fs.read(self._resolve(path))
        if offset:
            data = data[offset:]
        if length is not None and length >= 0:
            data = data[:length]
        return data

    async def write_bytes(self, path: str, data: bytes, offset: int = 0) -> None:
        full = self._resolve(path)
        if offset:
            try:
                existing = self.cluster.fs.read(full)
            except FileNotFoundError:
                existing = b""
            if len(existing) < offset:
                existing += b"\x00" * (offset - len(existing))
            existing = existing[:offset] + data
            self.cluster.fs.write(full, existing)
        else:
            self.cluster.fs.write(full, data)

    async def mkdir(self, path: str, exist_ok: bool = True) -> None:
        full = self._resolve(path)
        if self.cluster.fs.exists(full) and not exist_ok:
            raise FileExistsError(path)
        self.cluster.fs.mkdir(full)

    async def remove(self, path: str) -> None:
        self.cluster.fs.remove(self._resolve(path))

    async def rename(self, source: str, target: str) -> None:
        data = self.cluster.fs.read(self._resolve(source))
        self.cluster.fs.write(self._resolve(target), data)
        self.cluster.fs.remove(self._resolve(source))

    async def exists(self, path: str) -> bool:
        return self.cluster.fs.exists(self._resolve(path))


class VirtualPty:
    def __init__(self, cluster: VirtualCluster, username: str):
        self.shell = VirtualShell(cluster, username)
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()
        self.closed = False
        self.queue.put_nowait(b"Welcome to the PKU HPC virtual login node.\r\n$ ")

    async def read(self) -> bytes:
        if self.closed and self.queue.empty():
            return b""
        return await self.queue.get()

    async def write(self, data: str) -> None:
        if self.closed:
            return
        text = data.replace("\r", "")
        if text in ("\n", "\r\n") or text.endswith("\n"):
            command = text.strip()
            if command in ("exit", "logout"):
                await self.close()
                return
            result = self.shell.run(command)
            output = (result.stdout + result.stderr).replace("\n", "\r\n")
            await self.queue.put(output.encode("utf-8"))
            await self.queue.put(b"$ ")
        else:
            await self.queue.put(data.encode("utf-8"))

    async def resize(self, cols: int, rows: int) -> None:
        return None

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
        self.queue.put_nowait(b"")


class VirtualTransport:
    def __init__(self, cluster: VirtualCluster, username: str, role: NodeRole):
        self.cluster = cluster
        self.cluster_id = cluster.cluster_id
        self.username = username
        self.role = role
        self.host = "127.0.0.1"
        self._closed = False

    async def run(self, command: str, timeout: float | None = None, login_shell: bool = True) -> ExecResult:
        start = time.perf_counter()
        if self._closed:
            return ExecResult(command, "", "Connection is closed", 255)
        shell = VirtualShell(self.cluster, self.username)
        result = shell.run(command)
        return ExecResult(
            command=command,
            stdout=result.stdout,
            stderr=result.stderr,
            exit_status=result.status,
            duration_s=time.perf_counter() - start,
        )

    async def sftp(self) -> VirtualSftp:
        return VirtualSftp(self.cluster, self.username)

    async def open_pty(self, cols: int = 80, rows: int = 24) -> VirtualPty:
        return VirtualPty(self.cluster, self.username)

    async def close(self) -> None:
        self._closed = True

    @property
    def closed(self) -> bool:
        return self._closed


class VirtualTransportFactory:
    """Authenticates against a VirtualCluster through the real AuthBroker."""

    def __init__(self, cluster: VirtualCluster, broker: AuthBroker | None = None):
        self.cluster = cluster
        self.broker = broker

    def set_broker(self, broker: AuthBroker) -> None:
        self.broker = broker

    async def connect(
        self,
        cluster_id: str,
        host: str,
        username: str,
        role: NodeRole,
        purpose: str = "",
        port: int | None = None,
    ) -> Transport:
        broker = self.broker
        if broker is None:
            raise ClusterUnavailable(host, "Virtual transport requires an AuthBroker")
        if username not in self.cluster.users:
            raise AuthenticationFailed(host, "账号不存在")
        attempt = broker.begin_attempt(cluster_id, host, username)
        try:
            password = await broker.password_requested(
                cluster_id=cluster_id, host=host, username=username, attempt_id=attempt
            )
            if password is None:
                raise AuthenticationFailed(host, "已取消密码输入")
            otp = None
            if self.cluster.has_otp(username):
                answers = await broker.kbdint_requested(
                    cluster_id=cluster_id,
                    host=host,
                    username=username,
                    attempt_id=attempt,
                    name="Phone Token",
                    instruction="Verification Code: 请输入手机上的 6 位超算动态令牌",
                    prompts=[("Verification Code:", False)],
                )
                if answers is None:
                    raise AuthenticationFailed(host, "已取消手机令牌输入")
                otp = answers[0].strip()
                if not (len(otp) == 6 and otp.isascii() and otp.isdigit()):
                    raise AuthenticationFailed(host, "令牌格式不正确")
            if not self.cluster.authenticate(username, password, otp):
                raise AuthenticationFailed(host, "密码或手机令牌不正确")
            await broker.notify("connected", {"host": host, "username": username, "role": role.value})
            return VirtualTransport(self.cluster, username, role)
        finally:
            broker.end_attempt(attempt)


# A process-wide registry keeps uploads and installed copies between connects.
_CLUSTERS: dict[str, VirtualCluster] = {}


def virtual_cluster(cluster_id: str = "virtual") -> VirtualCluster:
    if cluster_id not in _CLUSTERS:
        _CLUSTERS[cluster_id] = VirtualCluster(cluster_id)
    return _CLUSTERS[cluster_id]


def reset_virtual_cluster(cluster_id: str = "virtual") -> VirtualCluster:
    _CLUSTERS[cluster_id] = VirtualCluster(cluster_id)
    return _CLUSTERS[cluster_id]
