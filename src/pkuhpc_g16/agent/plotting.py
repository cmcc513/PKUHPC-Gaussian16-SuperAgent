"""Charts the assistant can draw for the user.

Two entry points share one renderer:

* ``render_chart``  — declarative spec (line/scatter/bar/hbar), no code execution.
* ``run_script``    — escape hatch: run a short Python script inside the project so the
  assistant can compute derived quantities and lay out composite figures.

Figures are written to ``<project>/plots`` and returned as project-relative paths so the
conversation can reopen them later.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import time
from pathlib import Path
from shutil import which
from typing import Any

PLOT_DIRNAME = "plots"
DEFAULT_DPI = 160
MAX_DPI = 320
MAX_FIGSIZE = 32.0
MAX_SERIES = 12
MAX_POINTS = 20000
MAX_SCRIPT_SECONDS = 300
DEFAULT_SCRIPT_SECONDS = 60

# Deliberately *not* a security sandbox: it keeps an accidental one-liner from touching
# the network or deleting files, which is enough for a local plotting helper.
BLOCKED_MODULES = {
    "subprocess",
    "socket",
    "shutil",
    "ctypes",
    "multiprocessing",
    "urllib",
    "http",
    "requests",
    "httpx",
    "ftplib",
    "smtplib",
    "telnetlib",
    "pty",
    "webbrowser",
}
BLOCKED_CALLS = {
    ("os", "system"),
    ("os", "popen"),
    ("os", "remove"),
    ("os", "unlink"),
    ("os", "rmdir"),
    ("os", "removedirs"),
    ("os", "rename"),
    ("os", "replace"),
    ("os", "chmod"),
    ("os", "startfile"),
}

RASTER_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
VECTOR_SUFFIXES = {".svg", ".pdf"}

PALETTE = [
    "#a5473a",  # brick red
    "#2f5d9e",  # steel blue
    "#3f8f5b",  # green
    "#7b4f9d",  # purple
    "#c8862b",  # amber
    "#3a7f8f",  # teal
    "#8c564b",  # brown
    "#666666",  # grey
]


class PlotError(Exception):
    """A chart request or script the workbench refuses to run."""


def plots_dir(root: str | Path) -> Path:
    folder = Path(root) / PLOT_DIRNAME
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def safe_name(name: str, suffix: str = ".png") -> str:
    cleaned = "".join(c if c.isalnum() or c in "-_. " else "_" for c in (name or "").strip())
    cleaned = cleaned.strip(" ._")[:80] or "figure"
    if not cleaned.lower().endswith(suffix):
        cleaned += suffix
    return cleaned


def unique_path(folder: Path, name: str) -> Path:
    target = folder / safe_name(name)
    if not target.exists():
        return target
    stem = target.stem
    for index in range(2, 1000):
        candidate = folder / f"{stem}-{index}{target.suffix}"
        if not candidate.exists():
            return candidate
    raise PlotError("同名图片过多，请换一个文件名。")


def _mpl():
    try:
        import matplotlib
    except Exception as exc:  # noqa: BLE001 - optional dependency
        raise PlotError(
            "缺少 matplotlib，无法绘图。请在环境中安装 matplotlib（pip install matplotlib）后重试。"
        ) from exc
    matplotlib.use("Agg", force=True)
    from matplotlib import font_manager, rcParams

    # Chinese labels must not turn into tofu boxes, and glyphs Microsoft YaHei lacks
    # (superscript minus, some math symbols) fall back to DejaVu per character.  Only
    # installed families are listed, otherwise matplotlib logs a findfont warning each draw.
    installed = {entry.name for entry in font_manager.fontManager.ttflist}
    families = [
        name
        for name in (
            "Microsoft YaHei",
            "SimHei",
            "Noto Sans CJK SC",
            "Source Han Sans SC",
            "PingFang SC",
            "DejaVu Sans",
        )
        if name in installed
    ]
    rcParams["font.family"] = families or ["sans-serif"]
    rcParams["font.sans-serif"] = families or ["sans-serif"]
    rcParams["axes.unicode_minus"] = False
    rcParams["figure.facecolor"] = "white"
    rcParams["axes.facecolor"] = "white"
    rcParams["savefig.facecolor"] = "white"
    import matplotlib.pyplot as plt

    return plt


def _numbers(values: Any, label: str) -> list[float]:
    if not isinstance(values, (list, tuple)):
        raise PlotError(f"{label} 必须是数字数组。")
    if len(values) > MAX_POINTS:
        raise PlotError(f"{label} 的点数超过 {MAX_POINTS}，请先降采样。")
    result: list[float] = []
    for item in values:
        try:
            result.append(float(item))
        except (TypeError, ValueError) as exc:
            raise PlotError(f"{label} 含非数字项：{item!r}") from exc
    return result


def _figsize(spec: dict[str, Any]) -> tuple[float, float]:
    raw = spec.get("figsize") or [7.2, 4.6]
    if not isinstance(raw, (list, tuple)) or len(raw) != 2:
        raise PlotError("figsize 必须是 [宽, 高]（英寸）。")
    try:
        width, height = float(raw[0]), float(raw[1])
    except (TypeError, ValueError) as exc:
        raise PlotError("figsize 必须是两个数字。") from exc
    if not (2.0 <= width <= MAX_FIGSIZE and 1.5 <= height <= MAX_FIGSIZE):
        raise PlotError(f"figsize 超出范围（宽 2–{MAX_FIGSIZE:g}，高 1.5–{MAX_FIGSIZE:g} 英寸）。")
    return width, height


def _apply_axes(axes, spec: dict[str, Any]) -> None:
    if spec.get("title"):
        axes.set_title(str(spec["title"])[:200], fontsize=12, pad=10)
    if spec.get("xlabel"):
        axes.set_xlabel(str(spec["xlabel"])[:120])
    if spec.get("ylabel"):
        axes.set_ylabel(str(spec["ylabel"])[:120])
    if spec.get("xlim"):
        axes.set_xlim(*_numbers(spec["xlim"], "xlim"))
    if spec.get("ylim"):
        axes.set_ylim(*_numbers(spec["ylim"], "ylim"))
    if spec.get("grid", True):
        axes.grid(True, color="#d9d9d9", linewidth=0.8, alpha=0.9)
        axes.set_axisbelow(True)
    else:
        axes.grid(False)
    for side in ("top", "right"):
        axes.spines[side].set_visible(bool(spec.get("frame", False)))
    if spec.get("legend", True):
        handles, labels = axes.get_legend_handles_labels()
        if labels:
            axes.legend(frameon=False, fontsize=9)
    axes.tick_params(labelsize=9)


def _annotate(axes, spec: dict[str, Any]) -> None:
    for note in spec.get("annotations") or []:
        if not isinstance(note, dict):
            continue
        text = str(note.get("text", ""))[:200]
        if not text:
            continue
        try:
            x = float(note.get("x", 0))
            y = float(note.get("y", 0))
        except (TypeError, ValueError):
            continue
        axes.annotate(
            text,
            xy=(x, y),
            xytext=(float(note.get("dx", 0) or 0), float(note.get("dy", 0) or 0)),
            textcoords="offset points",
            fontsize=9,
            color=str(note.get("color", "#333333")),
            ha=str(note.get("ha", "left")),
            va=str(note.get("va", "bottom")),
        )


def render_chart(spec: dict[str, Any], folder: str | Path, *, file_name: str = "") -> dict[str, Any]:
    """Draw one figure from a declarative spec and return its path and summary."""
    if not isinstance(spec, dict):
        raise PlotError("绘图参数必须是对象。")
    kind = str(spec.get("kind", "line")).strip().lower()
    if kind not in {"line", "scatter", "bar", "hbar"}:
        raise PlotError(f"不支持的图表类型 {kind}；可用 line / scatter / bar / hbar。")
    plt = _mpl()
    fig, axes = plt.subplots(figsize=_figsize(spec), dpi=int(spec.get("dpi", DEFAULT_DPI)))
    drawn = 0
    try:
        if kind in {"line", "scatter"}:
            series = spec.get("series") or []
            if not isinstance(series, list) or not series:
                raise PlotError("line/scatter 需要 series：至少一组 {x, y}。")
            if len(series) > MAX_SERIES:
                raise PlotError(f"series 最多 {MAX_SERIES} 组。")
            for index, item in enumerate(series):
                if not isinstance(item, dict):
                    raise PlotError("series 的每一项都必须是对象。")
                y = _numbers(item.get("y"), f"series[{index}].y")
                x = _numbers(item.get("x"), f"series[{index}].x") if item.get("x") else list(range(len(y)))
                if len(x) != len(y):
                    raise PlotError(f"series[{index}] 的 x 与 y 长度不一致（{len(x)} vs {len(y)}）。")
                color = str(item.get("color") or PALETTE[index % len(PALETTE)])
                label = str(item.get("label", "") or "")
                if kind == "line":
                    axes.plot(
                        x,
                        y,
                        color=color,
                        linewidth=float(item.get("linewidth", 1.8)),
                        linestyle=str(item.get("linestyle", "-")),
                        marker=str(item.get("marker", "") or None) if item.get("marker") else None,
                        markersize=float(item.get("markersize", 4)),
                        label=label,
                    )
                else:
                    axes.scatter(
                        x,
                        y,
                        s=float(item.get("size", 36)),
                        color=color,
                        marker=str(item.get("marker", "o")),
                        label=label,
                        alpha=float(item.get("alpha", 0.9)),
                    )
                drawn += len(y)
        else:
            categories = spec.get("categories") or []
            if not isinstance(categories, list) or not categories:
                raise PlotError("bar/hbar 需要 categories。")
            if len(categories) > MAX_SERIES * 4:
                raise PlotError("类别过多，请合并或减少。")
            values = _numbers(spec.get("values"), "values")
            if len(values) != len(categories):
                raise PlotError(f"categories 与 values 长度不一致（{len(categories)} vs {len(values)}）。")
            colors = spec.get("colors")
            if isinstance(colors, list) and len(colors) == len(values):
                bar_colors = [str(c) for c in colors]
            else:
                bar_colors = [PALETTE[index % len(PALETTE)] for index in range(len(values))]
            positions = list(range(len(values)))
            drawer = axes.barh if kind == "hbar" else axes.bar
            bars = drawer(positions, values, color=bar_colors, edgecolor="#666666", linewidth=0.6)
            if spec.get("show_values", True):
                for bar, value in zip(bars, values):
                    offset = 4 if value >= 0 else -4
                    if kind == "hbar":
                        axes.annotate(
                            f"{value:g}",
                            xy=(value, bar.get_y() + bar.get_height() / 2),
                            xytext=(offset, 0),
                            textcoords="offset points",
                            va="center",
                            ha="left" if value >= 0 else "right",
                            fontsize=8,
                        )
                    else:
                        axes.annotate(
                            f"{value:g}",
                            xy=(bar.get_x() + bar.get_width() / 2, value),
                            xytext=(0, offset),
                            textcoords="offset points",
                            ha="center",
                            va="bottom" if value >= 0 else "top",
                            fontsize=8,
                        )
            if kind == "hbar":
                axes.set_yticks(positions)
                axes.set_yticklabels([str(c)[:40] for c in categories])
                axes.invert_yaxis()
            else:
                axes.set_xticks(positions)
                axes.set_xticklabels([str(c)[:40] for c in categories])
                axes.get_xaxis().grid(False)
            drawn += len(values)
        _annotate(axes, spec)
        _apply_axes(axes, spec)
        fig.tight_layout()
        target = unique_path(Path(folder), file_name or spec.get("file_name") or f"{kind}-{int(time.time())}")
        fig.savefig(target, dpi=int(spec.get("dpi", DEFAULT_DPI)))
    finally:
        plt.close(fig)
    return {
        "path": str(target),
        "relative": f"{PLOT_DIRNAME}/{target.name}",
        "kind": kind,
        "points": drawn,
        "size_bytes": target.stat().st_size,
    }


def check_script(code: str) -> None:
    """Reject the small set of imports/calls that would be destructive or networked."""
    try:
        tree = ast.parse(code)
    except SyntaxError as exc:
        raise PlotError(f"Python 语法错误：{exc.msg}（第 {exc.lineno} 行）") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                root = alias.name.split(".")[0]
                if root in BLOCKED_MODULES:
                    raise PlotError(f"脚本不能导入 {root}（工作台只允许做数据处理的模块）。")
        elif isinstance(node, ast.ImportFrom):
            root = (node.module or "").split(".")[0]
            if root in BLOCKED_MODULES:
                raise PlotError(f"脚本不能导入 {root}（工作台只允许做数据处理的模块）。")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            owner = node.func.value
            if isinstance(owner, ast.Name) and (owner.id, node.func.attr) in BLOCKED_CALLS:
                raise PlotError(f"脚本不能调用 {owner.id}.{node.func.attr}。")


def _python_executable() -> str:
    """The interpreter used for plotting scripts.

    Frozen builds do not ship a Python they can re-launch, so they use an interpreter the
    user points at (``PKUHPC_PYTHON``) or one already on PATH.
    """
    if not getattr(sys, "frozen", False):
        return sys.executable
    for candidate in (os.environ.get("PKUHPC_PYTHON", ""), which("python"), which("python3")):
        if candidate and Path(candidate).exists():
            return candidate
    raise PlotError(
        "便携版没有内置可调用的 Python，无法运行绘图脚本。请改用 plot_chart 声明式绘图；"
        "或安装 Python（含 matplotlib）后用环境变量 PKUHPC_PYTHON 指向它。"
    )


def run_script(
    code: str,
    root: str | Path,
    *,
    timeout_seconds: int = DEFAULT_SCRIPT_SECONDS,
    file_name: str = "",
) -> dict[str, Any]:
    """Run a short plotting script inside the project and collect the figures it wrote."""
    code = (code or "").strip()
    if not code:
        raise PlotError("脚本为空。")
    if len(code) > 40_000:
        raise PlotError("脚本过长（上限 4 万字符）。")
    check_script(code)
    interpreter = _python_executable()
    folder = plots_dir(root)
    timeout = max(1, min(MAX_SCRIPT_SECONDS, int(timeout_seconds or DEFAULT_SCRIPT_SECONDS)))
    script = unique_path(folder, file_name or f"script-{int(time.time())}").with_suffix(".py")
    script.write_text(code, encoding="utf-8")
    started = time.time()
    roots = [Path(root), folder]
    before = {
        candidate.resolve(): candidate.stat().st_mtime_ns
        for base in roots
        for candidate in list(base.iterdir())
        if candidate.is_file()
    }
    env = {
        "PATH": os.environ.get("PATH", ""),
        "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
        "TEMP": os.environ.get("TEMP", str(folder)),
        "TMP": os.environ.get("TMP", str(folder)),
        "MPLBACKEND": "Agg",
        "MPLCONFIGDIR": str(folder / ".mplconfig"),
        "PYTHONIOENCODING": "utf-8",
        "PYTHONUTF8": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
    }
    try:
        completed = subprocess.run(  # noqa: S603 - fixed interpreter, no shell
            [interpreter, "-I", "-X", "utf8", str(script)],
            cwd=str(Path(root)),
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            stdin=subprocess.DEVNULL,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "timed_out": True,
            "stdout": "",
            "stderr": f"脚本超过 {timeout} 秒被终止；请简化代码或拆成多步。",
            "images": [],
            "vectors": [],
            "seconds": round(time.time() - started, 1),
        }
    images, vectors = _collect_outputs(roots, before)
    return {
        "ok": completed.returncode == 0,
        "timed_out": False,
        "returncode": completed.returncode,
        "stdout": (completed.stdout or "")[-8000:],
        "stderr": (completed.stderr or "")[-8000:],
        "images": images,
        "vectors": vectors,
        "seconds": round(time.time() - started, 1),
    }


def _collect_outputs(roots: list[Path], before: dict[Path, int]) -> tuple[list[str], list[str]]:
    """Files the script created or rewrote, split into raster figures and vector output."""
    images: list[str] = []
    vectors: list[str] = []
    for base in roots:
        for candidate in base.iterdir():
            if not candidate.is_file():
                continue
            suffix = candidate.suffix.lower()
            if suffix not in RASTER_SUFFIXES | VECTOR_SUFFIXES:
                continue
            try:
                stat = candidate.stat()
            except OSError:
                continue
            if before.get(candidate.resolve()) == stat.st_mtime_ns:
                continue
            (images if suffix in RASTER_SUFFIXES else vectors).append(str(candidate))
    return sorted(images), sorted(vectors)
