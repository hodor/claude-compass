"""A build of the review service ends with no process of its own still running.

Adversarial theme: a tool that the build starts (the telemetry uploader of the
MSVC linker is one) outlives `build.py`, holds what the caller waits on, and
makes the test run that built the binary fail.

The build runs in a job, so what is left is found by membership and ended by
that job alone.
"""

import subprocess
import sys
import time

import pytest

import proctree
from tests.test_service_build_post import BUILD_WRAPPER, copy_crate, edit

SETTLE_SECONDS = 5


def list_left_running(job):
    """The ids still in `job` once processes on their way out have gone."""
    deadline = time.monotonic() + SETTLE_SECONDS
    while True:
        pids = job.pids()
        assert pids is not None, "the job cannot be queried"
        if not pids or time.monotonic() > deadline:
            return pids
        time.sleep(0.1)


@pytest.mark.skipif(sys.platform != "win32", reason="membership is read from a Windows job")
def test_a_host_build_leaves_no_process_running(tmp_path):
    """Adversarial where: the link starts a process that stays after the build
    has ended."""
    service = copy_crate(tmp_path / "copia")
    # A changed source makes cargo link the binary again.
    edit(service / "src" / "main.rs", f"\n// {tmp_path.name}\n")
    with open(tmp_path / "build.log", "wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-c", BUILD_WRAPPER, str(service / "build.py"), str(tmp_path / "target")],
            stdout=log, stderr=subprocess.STDOUT, **proctree.popen_kwargs())
        job = proctree.assign(process)
        try:
            assert job is not None, "the build could not be put in a job"
            assert process.wait(timeout=900) == 0, (tmp_path / "build.log").read_text(errors="replace")[-3000:]
            left = list_left_running(job)
            table = proctree.process_table() or {}
            assert left == [], f"left running: {[(pid, table.get(pid)) for pid in left]}"
        finally:
            proctree.release(job)
            if process.poll() is None:
                process.kill()
                process.wait()
