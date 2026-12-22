"""Every pytest run of this repository is a test run of `runtmp`: it keeps its
temporary files in a run folder that is removed at the end, and it ends and
fails on every process it leaves running.

The run is installed when this file is imported, which is before any other
conftest or test module.
"""

import sys
from pathlib import Path

import pytest

sys.path.append(str(Path(__file__).resolve().parent / "plugin" / "cli"))

import runtmp  # noqa: E402

RUN = runtmp.install()


@pytest.fixture(scope="session", autouse=True)
def compass_test_tmp():
    """Hold every temporary file of the session in the run folder. Yields the
    folder."""
    RUN.redirect()
    yield RUN.path


@pytest.hookimpl(wrapper=True)
def pytest_sessionfinish(session, exitstatus):
    """After every session fixture is torn down, end the processes the run
    left running, fail the session if there were any, and remove the run
    folder."""
    result = yield
    report = RUN.finish()
    if report:
        sys.stderr.write("\n" + report)
        session.exitstatus = pytest.ExitCode.TESTS_FAILED
    return result


def pytest_unconfigure(config):
    RUN.release()
