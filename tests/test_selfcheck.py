"""The packaged build must be able to prove it works: --selfcheck covers each layer."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from pkuhpc_g16 import selfcheck

ROOT = Path(__file__).resolve().parents[1]


def test_selfcheck_passes_and_writes_a_report(tmp_path):
    report = tmp_path / "selfcheck.txt"
    code = selfcheck.run_selfcheck(report)
    text = report.read_text(encoding="utf-8")
    assert code == 0, text
    assert "结论：全部通过" in text
    for name in ("依赖导入", "内置技能", "绘图与结构渲染", "几何工具与约束审计"):
        assert f"[通过] {name}" in text


def test_selfcheck_runs_as_a_module_and_returns_zero(tmp_path):
    report = tmp_path / "module-report.txt"
    completed = subprocess.run(
        [sys.executable, "-m", "pkuhpc_g16.selfcheck", "--selfcheck", str(report)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert report.exists()
    assert "打包版" not in report.read_text(encoding="utf-8")


def test_selfcheck_reports_a_failure_without_raising(monkeypatch, tmp_path):
    def broken():
        raise RuntimeError("故意失败")

    monkeypatch.setattr(selfcheck, "CHECKS", [("故意失败项", broken)])
    report = tmp_path / "broken.txt"
    code = selfcheck.run_selfcheck(report)
    text = report.read_text(encoding="utf-8")
    assert code == 1
    assert "[失败] 故意失败项" in text and "故意失败" in text
    assert "1 项失败" in text


def test_launcher_routes_selfcheck_before_starting_the_gui():
    source = (ROOT / "scripts" / "launcher.py").read_text(encoding="utf-8")
    assert 'arg.startswith("--selfcheck")' in source
    assert source.index("selfcheck") < source.index("from pkuhpc_g16.app import main")
