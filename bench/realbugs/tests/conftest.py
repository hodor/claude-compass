"""Shared fixtures for the realbugs suite.

The fake_venv fixture replaces the copy's virtual environment with a copy of this
interpreter, so no test creates a real environment or installs a package.
"""

import os
import shutil
import sys
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parents[1]
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import mine  # noqa: E402


@pytest.fixture(autouse=True)
def fake_venv(monkeypatch):
    """A stand-in for the copy's virtual environment.

    The stand-in holds a copy of this interpreter at the venv's python path,
    so a command that names `python` still runs, without an environment of
    its own and without an install.
    """
    def make_venv(copy):
        venv = Path(copy) / ".venv"
        scripts = venv / ("Scripts" if os.name == "nt" else "bin")
        scripts.mkdir(parents=True)
        (venv / "pyvenv.cfg").write_text(
            f"home = {Path(sys.executable).parent}\n"
            f"include-system-site-packages = false\n"
            f"version = {sys.version.split()[0]}\n",
            encoding="utf-8",
        )
        target = scripts / ("python.exe" if os.name == "nt" else "python")
        shutil.copy2(sys.executable, target)
        return venv

    monkeypatch.setattr(mine, "_make_venv", make_venv)
