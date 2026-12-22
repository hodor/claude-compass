"""Importing the tests package makes the process a test run of `runtmp`, so
`python -m unittest tests.test_name` keeps its temporary files in a run folder
and leaves no process."""

import os
import sys

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import runtmp  # noqa: E402

runtmp.install()
