"""Post-build self check: verify the frozen bundle can actually do its job.

Run with ``PKUHPC-Gaussian16-SuperAgent.exe --selfcheck`` (or
``python -m pkuhpc_g16.selfcheck`` from a source checkout).  The frozen build has no
console, so the report is written to a file next to the executable (or to the path
given after ``--selfcheck``) and the exit code is 0 only when every check passes.
"""

from __future__ import annotations

import json
import sys
import tempfile
import traceback
from pathlib import Path
from typing import Callable

from . import __version__
from .agent import skills as skills_module
from .agent import plotting as plotting_module
from dataclasses import replace

from .domain.models import Atom, GaussianOptions, TaskKind
from .gaussian import geometry
from .gaussian.emulator import render_gaussian_log
from .gaussian.gjf import parse_gjf, parse_structure
from .gaussian.input_builder import build_input
from .gaussian.parser import parse_gaussian_log
from .storage.database import SCHEMA_VERSION, migration_dirs

WATER_GJF = """%nprocshared=2
%mem=2GB
#p b3lyp/6-31g(d) opt freq

self check water

0 1
O   0.000000   0.000000   0.117300
H   0.000000   0.757200  -0.469200
H   0.000000  -0.757200  -0.469200

"""


def _check_imports() -> str:
    import cclib  # noqa: F401
    import keyring  # noqa: F401
    import matplotlib
    import numpy
    import pypdf
    import PySide6
    from PySide6 import QtWidgets  # noqa: F401 - the GUI toolkit must load

    return (
        f"PySide6 {PySide6.__version__}, matplotlib {matplotlib.__version__}, "
        f"numpy {numpy.__version__}, pypdf {pypdf.__version__}"
    )


def _check_fonts() -> str:
    from matplotlib import font_manager

    names = {entry.name for entry in font_manager.fontManager.ttflist}
    cjk = [name for name in ("Microsoft YaHei", "SimHei", "Noto Sans CJK SC") if name in names]
    return f"可用中文字体：{'、'.join(cjk) if cjk else '无（图表请用英文标签）'}"


def _check_skills() -> str:
    library = skills_module.library_skills()
    if len(library) < 19:
        raise RuntimeError(f"技能库只有 {len(library)} 个技能，预期 19 个")
    body, _remaining = skills_module.read_skill_text("gaussian-ts-search")
    if "预测卡" not in body:
        raise RuntimeError("gaussian-ts-search 技能正文缺少“预测卡”一节")
    return f"{len(library)} 个技能，目录 {len(skills_module.skills_prompt().splitlines())} 行"


def _check_input_pipeline() -> str:
    parsed = parse_gjf(WATER_GJF)
    gjf, text = build_input(
        replace(GaussianOptions(), task_kind=TaskKind.OPT_FREQ, nproc=2, mem="2GB"),
        parsed.atoms,
        title="self check",
    )
    if "%nprocshared=2" not in text or "%mem=2GB" not in text:
        raise RuntimeError("生成的 input.gjf 缺少 %nprocshared/%mem")
    log = render_gaussian_log(text)
    report = parse_gaussian_log_text(log)
    if "normal" not in report.terminated.lower():
        raise RuntimeError(f"模拟日志解析异常：{report.terminated}")
    return f"{len(gjf.atoms)} 原子输入生成与日志解析正常（{report.terminated}）"


def parse_gaussian_log_text(text: str):
    with tempfile.TemporaryDirectory(prefix="pkuhpc-selfcheck-") as tmp:
        path = Path(tmp) / "gaussian.log"
        path.write_text(text, encoding="utf-8")
        return parse_gaussian_log(path)


def _check_plotting() -> str:
    with tempfile.TemporaryDirectory(prefix="pkuhpc-selfcheck-") as tmp:
        folder = plotting_module.plots_dir(tmp)
        figure = plotting_module.render_chart(
            {
                "kind": "bar",
                "title": "自检：丁烷构象相对自由能（B3LYP/6-31G(d)，298 K）",
                "categories": ["anti", "gauche"],
                "values": [0.0, 0.62],
                "ylabel": "ΔG / kcal mol⁻¹",
            },
            folder,
            file_name="selfcheck-bar",
        )
        data = Path(figure["path"]).read_bytes()
        if not data.startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("plot_chart 没有生成合法 PNG")
        structure = parse_structure(
            "4\nbutane\nC 0 0 0\nC 0 0 1.52\nC 0 1.2 2.0\nC 0 2.4 1.4\n", "butane"
        )
        image = geometry.render_png(structure.atoms, folder / "selfcheck-structure.png", title="自检结构")
        if not Path(image).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise RuntimeError("render_structure 没有生成合法 PNG")
        return f"绘图 {figure['size_bytes'] // 1024} KB，结构渲染 {Path(image).stat().st_size // 1024} KB"


def _check_geometry() -> str:
    atoms = [
        Atom("C", -1.932, -0.089, -0.184),
        Atom("C", -0.541, 0.521, -0.112),
        Atom("C", 0.541, -0.521, -0.390),
        Atom("C", 1.932, 0.089, -0.318),
    ]
    moved, before, after = geometry.set_dihedral(atoms, 1, 2, 3, 4, 120.0)
    if abs(after - 120.0) > 0.5:
        raise RuntimeError(f"二面角旋转没有收敛到目标值：{after:.2f}")
    rows = geometry.compare_constraints(
        geometry.parse_modredundant(["B 1 2 F"]),
        geometry.parse_modredundant(["B 1 2"]),
        moved,
    )
    if rows[0]["ok"]:
        raise RuntimeError("约束审计没有识别出被丢弃的 F")
    return f"二面角 {before:.1f}° → {after:.1f}°，约束审计可用"


def _check_database() -> str:
    """Create a throw-away project: this is what broke a frozen build that shipped the
    database code but not the .sql migration files."""
    with tempfile.TemporaryDirectory(prefix="pkuhpc-selfcheck-db-") as tmp:
        from .storage.project_store import ProjectStore

        store = ProjectStore.create(Path(tmp) / "project", "自检项目")
        try:
            version = store.db.connection.execute("PRAGMA user_version").fetchone()[0]
            if version != SCHEMA_VERSION:
                raise RuntimeError(f"数据库 schema 版本 {version}，预期 {SCHEMA_VERSION}")
            tables = {
                row[0]
                for row in store.db.connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            required = {
                "structures",
                "plans",
                "runs",
                "conversations",
                "messages",
                "attachments",
                "handoff_resolutions",
            }
            missing = required - tables
            if missing:
                raise RuntimeError("迁移后缺少数据表：" + "、".join(sorted(missing)))
        finally:
            store.close()
    return f"新建项目与迁移正常（schema v{SCHEMA_VERSION}，迁移目录 {migration_dirs()[0]}）"


def _check_paths() -> str:
    from . import paths

    root = paths.resource_root()
    required = [
        root / "viewer" / "index.html",
        paths.skill_library_dir() / "manifest.json",
    ]
    missing = [str(path) for path in required if not path.exists()]
    if missing:
        raise RuntimeError("缺少随包资源：" + "、".join(missing))
    return f"资源目录 {root}"


CHECKS: list[tuple[str, Callable[[], str]]] = [
    ("依赖导入", _check_imports),
    ("中文字体", _check_fonts),
    ("内置技能", _check_skills),
    ("输入生成与日志解析", _check_input_pipeline),
    ("数据库与项目创建", _check_database),
    ("绘图与结构渲染", _check_plotting),
    ("几何工具与约束审计", _check_geometry),
    ("随包资源", _check_paths),
]


def run_selfcheck(report_path: Path | None = None) -> int:
    frozen = bool(getattr(sys, "frozen", False))
    lines = [
        f"PKUHPC-Gaussian16-SuperAgent {__version__} 自检",
        f"运行方式：{'打包版' if frozen else '源码版'}",
        f"可执行文件：{sys.executable}",
        "",
    ]
    failures = 0
    for name, check in CHECKS:
        try:
            detail = check()
        except Exception as exc:  # noqa: BLE001 - a self check reports, never raises
            failures += 1
            lines.append(f"[失败] {name}：{type(exc).__name__}: {exc}")
            lines.extend("    " + row for row in traceback.format_exc().strip().splitlines()[-6:])
        else:
            lines.append(f"[通过] {name}：{detail}")
    lines.append("")
    lines.append("结论：" + ("全部通过" if failures == 0 else f"{failures} 项失败"))
    report = "\n".join(lines)
    target = report_path
    if target is None:
        base = Path(sys.executable).parent if frozen else Path.cwd()
        target = base / "selfcheck.txt"
    write_error = ""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(report + "\n", encoding="utf-8")
    except OSError as exc:
        # Never hide this: a report that silently goes missing is worse than a failure.
        write_error = f"{type(exc).__name__}: {exc}"
    if not frozen:
        print(report)
        if write_error:
            print(f"（报告写入失败：{write_error}）")
    else:
        # A windowed build cannot print reliably; leave the report where the user can open it.
        print(
            json.dumps(
                {"report": str(target), "ok": failures == 0 and not write_error, "error": write_error},
                ensure_ascii=False,
            )
        )
    return 0 if failures == 0 and not write_error else 1


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    path = None
    for index, arg in enumerate(args):
        if arg == "--selfcheck":
            if index + 1 < len(args) and not args[index + 1].startswith("-"):
                path = Path(args[index + 1])
            break
        if arg.startswith("--selfcheck="):
            path = Path(arg.split("=", 1)[1])
            break
    return run_selfcheck(path)


if __name__ == "__main__":
    raise SystemExit(main())
