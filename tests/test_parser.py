"""Log parsing against emulated and reference logs."""

from __future__ import annotations

from pathlib import Path

import pytest

from pkuhpc_g16.gaussian.emulator import EmulatorConfig, render_gaussian_log
from pkuhpc_g16.gaussian.gjf import parse_gjf
from pkuhpc_g16.gaussian.input_builder import build_input
from pkuhpc_g16.domain.models import GaussianOptions, TaskKind
from pkuhpc_g16.gaussian.parser import parse_gaussian_log

ROOT = Path(__file__).resolve().parents[1]

WATER_GJF = """%chk=water.chk
%nprocshared=4
%mem=8GB

#p b3lyp/6-31g(d) opt freq

water

0 1
O 0.000000 0.000000 0.117300
H 0.000000 0.757200 -0.469200
H 0.000000 -0.757200 -0.469200
"""


def _log(fail: str = "", same: bool = False) -> str:
    gjf = parse_gjf(WATER_GJF)
    _, text = build_input(
        GaussianOptions(task_kind=TaskKind.OPT_FREQ, nproc=4, mem="8GB"), gjf.atoms, chk_name="water"
    )
    return render_gaussian_log(text, EmulatorConfig(fail=fail))


def test_normal_opt_freq_has_two_internal_steps():
    report = parse_gaussian_log(_log())
    assert report.program == "Gaussian 16"
    assert report.version == "C.01"
    assert report.terminated == "normal"
    assert report.complete
    assert len(report.jobs) == 2
    opt, freq = report.jobs
    assert opt.optimization_completed
    assert opt.normal_termination is False
    assert len(opt.geometry) == 3
    assert len(freq.frequencies) == 3
    assert freq.thermochemistry.sum_electronic_thermal_gibbs_hartree is not None
    assert freq.thermochemistry.temperature_k == pytest.approx(298.15)
    assert freq.mulliken_charges
    assert freq.geometry_line > 0
    assert freq.thermochemistry.lines["sum_g"] > 0


def test_frequency_failure_is_reported_not_hidden():
    report = parse_gaussian_log(_log("freq"))
    assert report.terminated == "error"
    assert not report.complete
    assert "l716" in report.jobs[-1].error_message


def test_scf_failure():
    report = parse_gaussian_log(_log("scf"))
    assert report.terminated == "error"
    assert report.jobs[-1].scf_converged is False


def test_optimisation_step_limit():
    report = parse_gaussian_log(_log("opt_not_converged"))
    assert "最大优化步数" in report.jobs[-1].optimization_failure
    assert report.terminated == "error"


def test_imaginary_mode_is_listed():
    report = parse_gaussian_log(_log("imaginary"))
    assert report.jobs[-1].imaginary_frequencies
    assert report.jobs[-1].imaginary_frequencies[0] < 0


def test_truncated_log_is_incomplete():
    report = parse_gaussian_log(_log("truncated"))
    assert report.terminated == "incomplete"
    assert not report.complete


def test_reference_plugin_fixtures():
    td = parse_gaussian_log(ROOT / "tests" / "fixtures" / "gaussian16-log" / "td-open-shell.log")
    job = td.job
    assert job.charge == 1 and job.multiplicity == 2
    assert job.orbitals and job.orbitals.gap_ev is not None
    assert len(job.excited_states) == 3
    assert job.thermochemistry.temperature_k == pytest.approx(298.15)
    failed = parse_gaussian_log(ROOT / "tests" / "fixtures" / "gaussian16-log" / "failed-opt.log")
    assert failed.terminated == "error"
    truncated = parse_gaussian_log(ROOT / "tests" / "fixtures" / "gaussian16-log" / "truncated.log")
    assert truncated.terminated == "incomplete"


def test_separate_link1_jobs_are_not_merged():
    text = """ Entering Link 1 =
 #p hf/sto-3g

 first

 0 1
 O 0.0 0.0 0.0

 SCF Done:  E(RHF) =  -74.000000000     A.U. after    5 cycles
 Normal termination of Gaussian 16 at Mon Jan  1 00:00:00 2024.
 Entering Link 1 =
 #p hf/sto-3g

 second

 0 1
 O 0.0 0.0 0.1

 SCF Done:  E(RHF) =  -74.100000000     A.U. after    5 cycles
 Normal termination of Gaussian 16 at Mon Jan  1 00:00:01 2024.
"""
    report = parse_gaussian_log(text)
    assert len(report.jobs) == 2
    assert report.jobs[0].scf_energies[-1].energy_hartree == pytest.approx(-74.0)
    assert report.jobs[1].scf_energies[-1].energy_hartree == pytest.approx(-74.1)


def test_real_gaussian_link1_noise_and_multiple_mulliken_tables():
    text = """ Entering Link 1 =
 #p B3LYP/6-31G(d) sp int=ultrafine
 ----------------------------------
 1/38=1,172=1/1;
 4//1;
 -----
 water
 -----
 0 1
 O 0.000000 0.000000 0.117300
 H 0.000000 0.757200 -0.469200
 H 0.000000 -0.757200 -0.469200

 SCF Done:  E(RB3LYP) =  -76.4087309161     A.U. after    9 cycles
 Mulliken charges:
               1
     1  O   -0.778130
     2  H    0.389065
     3  H    0.389065
 Sum of Mulliken charges =  -0.00000
 Mulliken charges with hydrogens summed into heavy atoms:
               1
     1  O   -0.000000
 Dipole moment (field-independent basis, Debye):
    X=             -0.0000    Y=              0.0000    Z=             -2.0790  Tot=              2.0790
 Normal termination of Gaussian 16 at Fri Nov 20 22:19:59 2026.
"""
    report = parse_gaussian_log(text)
    job = report.job
    assert report.terminated == "normal"
    assert job.normal_termination
    assert job.route.startswith("#p B3LYP/6-31G(d)")
    assert job.title == "water"
    assert job.dipole_debye == pytest.approx(2.079)
    assert len(job.mulliken_charges) == 4


def test_non_log_is_rejected():
    with pytest.raises(ValueError):
        parse_gaussian_log("hello world\nthis is not a log\n")
