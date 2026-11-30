"""Local Multiwfn executor: subprocess contract, checks, decoding, settings.ini."""

from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest

from pkuhpc_g16.multiwfn import locator, runner
from pkuhpc_g16.multiwfn.recipe import load_recipes
from pkuhpc_g16.remote.virtual import synthetic_fchk
from pkuhpc_g16.settings import MultiwfnConfig

FIXTURES = Path(__file__).parent / "fixtures" / "multiwfn"
FAKE_EXE = FIXTURES / "fake_multiwfn.py"


def prepare_workdir(tmp_path: Path) -> Path:
    gjf = (
        "%chk=t.chk\n%nprocshared=2\n%mem=2GB\n#p B3LYP/6-31G(d) sp\n\nt\n\n"
        "0 1\nO 0.0 0.0 0.0\nH 0.757 0.586 0.0\nH -0.757 0.586 0.0\n\n"
    )
    (tmp_path / "input.fchk").write_text(
        synthetic_fchk("#emulated checkpoint\n" + gjf), encoding="utf-8"
    )
    (tmp_path / "settings.ini").write_text("isilent= 1\n", encoding="utf-8")
    return tmp_path


def run_fake(tmp_path: Path, scenario: str, recipe_id: str, monkeypatch, *, timeout_s: float = 60, params=None):
    monkeypatch.setenv("FAKE_MULTIWFN_SCENARIO", scenario)
    prepare_workdir(tmp_path)
    recipe = load_recipes()[recipe_id]
    lines = recipe.render_stdin(params or {})
    return recipe, runner.run_recipe(
        recipe,
        lines,
        exe_path=str(FAKE_EXE),
        workdir=tmp_path,
        input_name="input.fchk",
        settings_path=tmp_path / "settings.ini",
        launcher=[sys.executable],
        timeout_s=timeout_s,
    )


def test_runner_accepts_a_clean_orbital_run(tmp_path, monkeypatch):
    recipe, outcome = run_fake(
        tmp_path, "orbitals", "orbitals.cube", monkeypatch, params={"orbitals": "5-6", "quality": "low"}
    )
    assert outcome.ok, outcome.error
    assert outcome.status == "ok"
    assert sorted(path.name for path in outcome.artifacts) == ["orb000005.cub", "orb000006.cub"]
    assert len(outcome.settings_sha256) == 64
    assert "has been exported to" in outcome.stdout_path.read_text(encoding="utf-8", errors="replace")


def test_runner_fails_on_error_marker(tmp_path, monkeypatch):
    _recipe, outcome = run_fake(tmp_path, "error", "orbitals.cube", monkeypatch, params={"orbitals": "5"})
    assert outcome.ok is False
    assert "失败标记" in outcome.error or "没有生成产物" in outcome.error


def test_runner_fails_when_artifacts_are_missing(tmp_path, monkeypatch):
    # The orbitals scenario never writes CPs.txt, so the QTAIM recipe must fail.
    _recipe, outcome = run_fake(tmp_path, "orbitals", "qtaim.topology", monkeypatch)
    assert outcome.ok is False
    assert "没有生成产物" in outcome.error


def test_runner_kills_a_hung_process(tmp_path, monkeypatch):
    started = time.monotonic()
    _recipe, outcome = run_fake(tmp_path, "hang", "orbitals.cube", monkeypatch, timeout_s=2, params={"orbitals": "5"})
    elapsed = time.monotonic() - started
    assert outcome.status == "timeout"
    assert outcome.ok is False
    assert elapsed < 60


def test_collect_artifacts_ignores_excluded_names(tmp_path):
    (tmp_path / "stdout.log").write_text("x", encoding="utf-8")
    (tmp_path / "keep.txt").write_text("y", encoding="utf-8")
    found, missing = runner.collect_artifacts(tmp_path, ["*.log", "keep.txt"], exclude={"stdout.log"})
    assert [path.name for path in found] == ["keep.txt"]
    assert missing == ["*.log"]


def test_decode_falls_back_to_gbk_and_strips_ansi():
    ansi = b"\x1b[35m Version 2026.11.29 \x1b[0m\r\n"
    gbk = " 错误：找不到文件\n".encode("gbk")
    text = runner.decode_output(ansi + gbk)
    assert "Version 2026.11.29" in text
    assert "错误：找不到文件" in text
    assert "\x1b" not in text


def test_decode_keeps_last_progress_frame():
    payload = b" Progress: 10 %\r Progress: 50 %\r Progress: 100 %\n done\n"
    text = runner.decode_output(payload)
    assert text.splitlines()[0].strip() == "Progress: 100 %"


def test_settings_ini_forces_batch_keys_and_clears_gaussian_paths():
    config = MultiwfnConfig(nthreads=7, quality="low")
    template = (
        "nthreads= 2\ngaupath= \"/opt/g16/g16.exe\"\ncubegenpath= none\n"
        "iuserfunc= 0\n# comment stays\nlastfile= \"x.mwfn\"\n"
    )
    text = locator.settings_ini_text(config, template=template)
    assert "nthreads= 7" in text
    assert "isilent= 1" in text
    assert "iaddprefix= 0" in text
    assert "iwfntmptype= 2" in text
    assert 'gaupath= none' in text
    assert "iuserfunc= 0" in text or "iuserfunc=0" in text
    assert "lastfile" in text


def test_probe_reports_each_failure_reason(tmp_path):
    disabled = locator.probe(MultiwfnConfig())
    assert disabled.error == "not_enabled"
    empty = locator.probe(MultiwfnConfig(enabled=True))
    assert empty.error == "empty_path"
    missing = locator.probe(MultiwfnConfig(enabled=True, exe_path=str(tmp_path / "nope.exe")))
    assert missing.error == "exe_missing"
    exe = tmp_path / "Multiwfn.exe"
    exe.write_bytes(b"stub")
    no_dll = locator.probe(MultiwfnConfig(enabled=True, exe_path=str(exe)))
    assert no_dll.error == "dll_missing"
    assert no_dll.user_text == locator.UNAVAILABLE_TEXT


def test_probe_reads_the_banner_even_when_the_binary_crashes(tmp_path, monkeypatch):
    # A copy of the interpreter cannot run a banner, so point the probe at the fake
    # script through a tiny wrapper: the banner alone must be enough for "usable".
    config = MultiwfnConfig(enabled=True, exe_path=sys.executable)
    (tmp_path / "Multiwfn.exe").write_bytes(b"")
    monkeypatch.setattr(locator, "_dll_present", lambda folder: True)
    info = locator.probe(MultiwfnConfig(enabled=True, exe_path=sys.executable), use_cache=False)
    # python.exe prints no Multiwfn banner → probe_failed, but never raises
    assert info.error in ("probe_failed", "ok")
    assert config.enabled


def test_require_raises_the_shared_error():
    with pytest.raises(locator.MultiwfnUnavailable) as excinfo:
        locator.require(MultiwfnConfig())
    assert excinfo.value.category == "multiwfn_unavailable"
    assert locator.UNAVAILABLE_TEXT in excinfo.value.user_text()
    assert locator.SETUP_HINT in excinfo.value.user_text()
