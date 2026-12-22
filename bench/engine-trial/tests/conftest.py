"""Fixtures of the engine trial tests: no test opens a window or a launcher."""

import os
import sys
from pathlib import Path

import pytest

TRIAL_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TRIAL_DIR))


@pytest.fixture(autouse=True)
def no_launch(monkeypatch):
    monkeypatch.setenv("COMPASS_NO_LAUNCH", "1")
