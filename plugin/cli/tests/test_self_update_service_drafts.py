"""The drafts a killed service install leaves in a project's `service/bin/`.

Adversarial themes: a binary-sized draft that stays for good, and an install
that removes the draft another running install is writing.
"""

import subprocess
import sys

from commands import self_update
from tests.test_reviewmachine_binary import (
    NO_WINDOW, TARGETS, binary_name, host_target, invent_builds, waiting_process, write_build)


def test_an_install_removes_the_drafts_of_ended_installs_and_keeps_those_of_running_ones(tmp_path):
    plugin = tmp_path / "plugin"
    write_build(plugin / "service" / "bin", invent_builds(), present=TARGETS)
    dest = tmp_path / "project" / ".claude" / "service"
    host = host_target()
    ended = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=NO_WINDOW)
    ended.wait()

    with waiting_process() as running:
        def drafts(pid):
            return [dest / "bin" / f"manifest.json.{pid}.new",
                    dest / "bin" / host / f"{binary_name(host)}.{pid}.new"]

        for path in [*drafts(ended.pid), *drafts(running.pid)]:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"half a draft")

        assert self_update.run(["--install-service", str(plugin), str(dest)]) == 0

        assert [path.name for path in drafts(ended.pid) if path.exists()] == []
        assert all(path.read_bytes() == b"half a draft" for path in drafts(running.pid))
        assert running.poll() is None
