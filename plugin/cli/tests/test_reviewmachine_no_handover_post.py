"""Which projects a later copy hands on for a service that knows no handover, and
that it stops: those that service serves, each with its own address.

The tests run the shipped binary that knows no handover on a scratch Compass home
and scratch ports, with invented projects.

Adversarial themes: a `serve.json` that outlived its project's service or came
with a copied folder; a recorded folder that does not answer; a file that another
program holds for a moment.
"""

import os
import shutil
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewserve  # noqa: E402
from tests import servicevaults  # noqa: E402
from tests.test_review_serve_projects import proves  # noqa: E402
from tests.test_reviewhome_guards import without_handover  # noqa: E402,F401  (fixture)
from tests.test_reviewhome_post import WINDOWS_ONLY, held_alone  # noqa: E402
from tests.test_reviewmachine import world  # noqa: E402,F401  (fixture)
from tests.test_reviewmachine_replace import copies, serve  # noqa: E402,F401  (`copies` is a fixture)


@pytest.fixture
def older(copies, without_handover):  # noqa: F811
    return copies("no handover", without_handover)


def end_service(world):  # noqa: F811
    """Ends the service as a later copy does; `{vault: port}` of the projects its
    record hands on."""
    assert reviewmachine.stop_all() == (True, None)
    return dict(world.record().get("handover") or [])


def test_a_stopped_project_is_not_handed_on(world, older):  # noqa: F811
    """Adversarial where: the `serve.json` of a stopped project stays and names
    the process that served it, so the project counts as served and the next
    service starts it again."""
    alpha, beta = world.project("alpha"), world.project("beta")
    stopped, served = serve(world, alpha, older), serve(world, beta, older)
    assert world.run(alpha, "--serve", "--stop", script=older.script).returncode == 0
    assert not proves(stopped["port"], stopped["secret"])
    assert end_service(world) == {str(beta.resolve()): served["port"]}


def test_a_copied_folder_is_not_handed_on_with_the_port_of_its_source(world, older):  # noqa: F811
    """Adversarial where: a copy of a served project stands at the path of a
    recorded one and its `serve.json` names the source's port, so the next
    service gives that port to the first of the two, and an open tab of the source
    can show and answer the copy."""
    source, copied = (servicevaults.Reviews(world.project(name).parent) for name in ("alpha", "beta"))
    info = {}
    for number, reviews in enumerate((source, copied), 1):
        reviews.request(number, ["specs/a.md"])
        info[reviews] = serve(world, reviews.vault, older)
    assert world.run(copied.vault, "--serve", "--stop", script=older.script).returncode == 0
    os.rename(copied.vault.parent, copied.vault.parent.with_name("beta-was"))
    shutil.copytree(source.vault.parent, copied.vault.parent)
    assert end_service(world) == {str(source.vault.resolve()): info[source]["port"]}


def test_a_recorded_share_that_does_not_answer_holds_up_no_takeover(world, older, monkeypatch):  # noqa: F811
    """Adversarial where: the `serve.json` of every recorded project is read, one
    after the other, and each on a share that does not answer takes about 21 s
    under the lock that every send waits for."""
    alpha = world.project("alpha")
    served = serve(world, alpha, older)
    target = reviewserve.ports_path()
    ports = reviewserve.read_ports(target)
    read_info = reviewserve.read_info

    def read(vault, *args, **kwargs):
        # No host is asked: a path of the invented share answers late, and with nothing.
        if "stub-share" in str(vault):
            time.sleep(21)
            return None
        return read_info(vault, *args, **kwargs)

    monkeypatch.setattr(reviewserve, "read_info", read)
    for number in range(1, 4):
        ports[f"//stub-share-{number}/share/project/.compass"] = served["port"] + number
    reviewserve.write_ports(target, ports)
    began = time.monotonic()
    handed = end_service(world)
    seconds = time.monotonic() - began
    assert handed == {str(alpha.resolve()): served["port"]}
    assert seconds < 15, f"the end of the service took {seconds:.0f} s"
    assert world.month_log().count("not handed to the next review service") == 3


def test_a_project_on_a_share_that_answers_is_handed_on(world, older, monkeypatch):  # noqa: F811
    """Adversarial where: every folder that is not on a disk of this machine is
    left out, so a project served from a share that answers loses its page."""
    alpha, beta = world.project("alpha"), world.project("beta")
    ports = {str(vault.resolve()): serve(world, vault, older)["port"] for vault in (alpha, beta)}
    is_local_path = reviewserve.is_local_path
    monkeypatch.setattr(reviewserve, "is_local_path",
                        lambda path: "beta" not in str(path) and is_local_path(path))
    assert end_service(world) == ports


@WINDOWS_ONLY
def test_a_project_whose_file_is_held_for_a_moment_is_handed_on(world, older, monkeypatch):  # noqa: F811
    """Adversarial where: another program holds one `serve.json` while the served
    projects are looked up, and that project is not served again on its port."""
    alpha, beta = world.project("alpha"), world.project("beta")
    ports = {str(vault.resolve()): serve(world, vault, older)["port"] for vault in (alpha, beta)}
    post_call, held = reviewserve.post_call, threading.Event()

    def hold():
        with held_alone(reviewserve.info_path(alpha)):
            held.set()
            time.sleep(0.3)

    holder = threading.Thread(target=hold)

    def post(info, name, *args):
        answer = post_call(info, name, *args)
        if name == "handover":
            holder.start()
            assert held.wait(5)
        return answer

    monkeypatch.setattr(reviewserve, "post_call", post)
    handed = end_service(world)
    holder.join()
    assert handed == ports
