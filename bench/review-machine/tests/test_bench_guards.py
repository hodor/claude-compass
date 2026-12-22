"""Tests for the guards of the review-machine cost bench.

The contract, in `bench/review-machine/measure.py`:

    check_port(port)     raises for a port from 8760 to 8969
    check_home(path)     raises for a Compass home that is not a scratch folder
    bench_env(home)      the environment of every process the bench starts

No test starts a service, measures anything or opens a window.

Adversarial themes: a range check off by one at either end, the person's own
Compass home reached through another spelling of its path, an empty value that
means that home, and a child process that inherits the caller's home, port or
window launches.
"""

import importlib.util
import os
import sys
from pathlib import Path

import pytest

BENCH = Path(__file__).resolve().parents[1]
GUARDED = range(8760, 8970)
REFUSALS = (ValueError, RuntimeError, SystemExit)
OWN_HOME = Path.home() / ".compass"
BENCH_HOME = r"D:\compass\review-machine\home" if sys.platform == "win32" else str(BENCH / "scratch" / "home")


def measure():
    source = BENCH / "measure.py"
    if str(BENCH) not in sys.path:
        sys.path.append(str(BENCH))
    spec = importlib.util.spec_from_file_location("review_machine_measure", source)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize("port", [8760, 8769, 8770, 8969])
def test_a_port_of_the_review_services_is_refused(port):
    """Adversarial where: the range stops one short at either end, or leaves
    out the main port below the project ports."""
    bench = measure()
    with pytest.raises(REFUSALS):
        bench.check_port(port)


@pytest.mark.parametrize("port", [8759, 8970, 41000])
def test_a_port_outside_the_range_is_taken(port):
    """Adversarial where: the range is one too wide, or every port is
    refused."""
    measure().check_port(port)


@pytest.mark.parametrize("home", [
    str(OWN_HOME),
    str(OWN_HOME) + os.sep,
    OWN_HOME.as_posix(),
    str(OWN_HOME / "sessions"),
    str(Path.home() / "work" / ".." / ".compass"),
    str(Path.home()),
    "",
    None,
    pytest.param(str(OWN_HOME).upper(), marks=pytest.mark.skipif(sys.platform != "win32",
                                                                reason="paths differ by case elsewhere")),
], ids=["own", "trailing separator", "forward slashes", "inside it", "through ..", "user home", "empty",
        "unset", "upper case"])
def test_a_compass_home_that_is_not_scratch_is_refused(home):
    """Adversarial where: the home is compared as text, so another spelling of
    it passes; or no value, which every reader takes as `~/.compass`, passes."""
    bench = measure()
    with pytest.raises(REFUSALS):
        bench.check_home(home)


def test_the_bench_scratch_home_is_taken():
    """Adversarial where: the guard refuses the bench's own scratch drive."""
    measure().check_home(BENCH_HOME)


def test_every_process_of_the_bench_gets_the_scratch_home_a_far_port_and_no_windows(monkeypatch):
    """Adversarial where: a child inherits the caller's Compass home or review
    port, or starts with window launches on because the caller had not turned
    them off."""
    monkeypatch.delenv("COMPASS_NO_LAUNCH", raising=False)
    monkeypatch.setenv("COMPASS_HOME", str(OWN_HOME))
    monkeypatch.setenv("COMPASS_REVIEW_PORT", "8770")
    env = measure().bench_env(BENCH_HOME)
    assert os.path.normcase(env["COMPASS_HOME"]) == os.path.normcase(BENCH_HOME)
    assert env.get("COMPASS_NO_LAUNCH"), "a child of the bench may open a window"
    port = int(env["COMPASS_REVIEW_PORT"])
    assert port >= 41000 and port not in GUARDED


def test_no_environment_is_made_for_the_persons_own_compass_home():
    """Adversarial where: the guard exists but the path to a child process does
    not call it."""
    bench = measure()
    with pytest.raises(REFUSALS):
        bench.bench_env(str(OWN_HOME))
