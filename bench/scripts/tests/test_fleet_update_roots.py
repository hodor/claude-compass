"""Tests for the scan roots of bench/scripts/fleet_update.py.

Contract: `scan_roots(argv, environ)` returns each `--root PATH` argument in
order; with none, the paths in COMPASS_FLEET_ROOTS (joined by os.pathsep,
blank entries ignored); with neither, only the home folder.
"""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fleet_update  # noqa: E402


def test_no_argument_and_no_variable_scans_only_the_home_folder():
    assert fleet_update.scan_roots([], {}) == [Path.home()]


def test_root_arguments_are_used_in_order(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    argv = ["--apply", "--root", str(a), "--root", str(b)]
    assert fleet_update.scan_roots(argv, {}) == [a, b]


def test_root_arguments_win_over_the_variable(tmp_path):
    env = {"COMPASS_FLEET_ROOTS": str(tmp_path / "env")}
    assert fleet_update.scan_roots(["--root", str(tmp_path / "arg")], env) == [tmp_path / "arg"]


def test_the_variable_lists_several_roots_and_skips_blanks(tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    env = {"COMPASS_FLEET_ROOTS": os.pathsep.join([str(a), " ", "", str(b)])}
    assert fleet_update.scan_roots([], env) == [a, b]


@pytest.mark.parametrize("value", ["", "   ", os.pathsep, os.pathsep * 3])
def test_a_blank_variable_falls_back_to_the_home_folder(value):
    assert fleet_update.scan_roots([], {"COMPASS_FLEET_ROOTS": value}) == [Path.home()]


def test_a_trailing_root_flag_with_no_path_is_ignored():
    assert fleet_update.scan_roots(["--root"], {}) == [Path.home()]


def test_find_vaults_walks_only_the_given_roots(tmp_path, monkeypatch):
    inside = tmp_path / "inside" / "proj"
    (inside / ".compass" / "meta").mkdir(parents=True)
    (inside / ".compass" / "meta" / "plugin.yaml").write_text("source: x\n", encoding="utf-8")
    outside = tmp_path / "outside" / "proj"
    (outside / ".compass" / "meta").mkdir(parents=True)
    (outside / ".compass" / "meta" / "plugin.yaml").write_text("source: x\n", encoding="utf-8")
    monkeypatch.setattr(fleet_update, "ROOTS", fleet_update.scan_roots(["--root", str(tmp_path / "inside")], {}))
    assert fleet_update.find_vaults() == [inside]
