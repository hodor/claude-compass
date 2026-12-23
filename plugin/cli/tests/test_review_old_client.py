"""A client of a release that knows no machine service, run against a project
while the machine service runs.

The client is `plugin/cli` and `plugin/obsidian` of release commit
`356a413f7d`, exported from git. It asks `/ping` with no nonce, which the
machine service proves nothing to, so it starts a Python service of its own.

Adversarial themes: an old client that cannot send, wait or stop beside the
machine service; a machine service that keeps serving a project the old client
has taken; a stop that ends a service other than the client's own.
"""

import subprocess
import sys
import time

import pytest

from tests.test_reviewmachine import (
    MACHINE_RECORD,
    NO_WINDOW,
    attach_again,
    check_served,
    export_release,
    is_python,
    world,  # noqa: F401
)
from tests.test_review_serve import port_open
from tests.test_review_serve_projects import mark_served_by, proves, wait_until

import reviewlib
import reviewpost
import reviewserve


@pytest.fixture(scope="module")
def old_compass(tmp_path_factory):
    return export_release(tmp_path_factory.mktemp("release"))


def send_old(world, old_compass, vault):  # noqa: F811
    """The old client sends the documents of `vault`; the review's id and the
    `serve.json` of the service of its own that it started."""
    review_id = world.send(vault, script=old_compass)
    assert (reviewlib.review_dir(vault) / f"{review_id}.request.json").is_file()
    own = reviewserve.read_info(vault)
    assert own is not None and is_python(own["pid"]), own
    world.pids.add(own["pid"])
    assert port_open(own["port"])
    return review_id, own


@pytest.mark.parametrize("attached_first", [False, True], ids=["project_not_attached", "project_attached"])
def test_an_old_client_sends_waits_and_stops_beside_the_machine_service(world, old_compass,  # noqa: F811
                                                                        attached_first):
    """Adversarial where: an older client should exit 0 and write its files with
    a service of its own, and its stop should end that service only."""
    other = world.project("beta")
    held = world.start(other)
    check_served(world, other, held)
    vault = world.reviewed("alpha")
    machine = None
    if attached_first:
        machine = world.start(vault)
        check_served(world, vault, machine)

    review_id, own = send_old(world, old_compass, vault)
    assert machine is None or own["port"] != machine["port"]

    review = reviewlib.review_dir(vault)
    (review / f"{review_id}.seen").write_bytes(b"")
    waiter = subprocess.Popen([sys.executable, str(old_compass), "review", "--wait", review_id], cwd=vault.parent,
                              env=world.env(vault.parent), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, creationflags=NO_WINDOW)
    try:
        time.sleep(1.5)
        assert waiter.poll() is None, waiter.communicate()
        (review / f"{review_id}.closed").write_bytes(b"")
        out, err = waiter.communicate(timeout=30)
    finally:
        if waiter.poll() is None:
            waiter.kill()
            waiter.wait(30)
    assert (waiter.returncode, f"closed {review_id}" in out) == (0, True), (out, err)

    stopped = world.run(vault, "--serve", "--stop", script=old_compass)

    assert stopped.returncode == 0, (stopped.stdout, stopped.stderr)
    assert wait_until(lambda: not reviewpost.is_alive(own["pid"]), 15), "the old client's service stayed"
    assert reviewpost.is_alive(held["pid"]) and proves(held["port"], held["secret"])
    assert (world.home / MACHINE_RECORD).is_file()


@mark_served_by("TASK-786", "the release of a project whose `serve.json` another process took")
def test_the_machine_service_releases_a_project_an_old_client_took(world, old_compass):  # noqa: F811
    """Adversarial where: once an older client's service holds `serve.json`, the
    next attach of the project should release it and leave that file alone."""
    other = world.project("beta")
    world.start(other)
    vault = world.reviewed("alpha")
    machine = world.start(vault)
    check_served(world, vault, machine)
    _, own = send_old(world, old_compass, vault)

    attach_again(world, vault)

    released = wait_until(lambda: not proves(machine["port"], machine["secret"]), 5)
    assert released, "the machine service still serves the project"
    assert reviewserve.read_info(vault) == own
