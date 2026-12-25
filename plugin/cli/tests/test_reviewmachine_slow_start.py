"""A send whose machine service is slow: the service starts, answers or attaches
late, and its process runs.

The tests run the service on a scratch Compass home and scratch ports, with
invented projects. A slow service is one whose process is suspended for a while.

Adversarial themes: a program that a virus scan holds at its first start; a
service that a loaded machine keeps from answering; a file that another program
holds for a moment; a project served twice; a wait nobody is told of.
"""

import os
import sys
import threading
import time

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_reviewhome_post import WINDOWS_ONLY, held_alone  # noqa: E402
from tests.test_reviewmachine import check_served, is_python, list_services, world  # noqa: E402,F401  (fixture)
from tests.test_reviewmachine_post import freeze, is_binary  # noqa: E402

WAITING = "waiting for the review service"


@pytest.fixture
def hold():
    """`hold(pid, seconds)`: suspends the process `pid` for that long."""
    timers = []

    def start(pid, seconds):
        timers.append(threading.Timer(seconds, freeze(pid)))
        timers[-1].start()

    yield start
    for timer in timers:
        timer.join(60)


@pytest.fixture
def python_starts(monkeypatch):
    """The projects whose Python service a client started."""
    started, start_detached = [], reviewserve.start_detached

    def start(vault, port):
        started.append(vault)
        return start_detached(vault, port)

    monkeypatch.setattr(reviewserve, "start_detached", start)
    return started


def check_alone(world, vault, info, python_starts):  # noqa: F811
    """The machine's one service serves `vault`, and no Python service was asked
    for."""
    assert python_starts == [], world.month_log()
    check_served(world, vault, info)
    assert list_services(world.base) == [info["pid"]]
    assert reviewmachine.read_python_info(vault) is None


@pytest.mark.parametrize("held", ["before its record", "after its record"])
def test_a_first_start_that_is_held_is_waited_for(world, monkeypatch, hold, python_starts, capsys, held):  # noqa: F811
    """Adversarial where: a scan holds the new program, or the machine is loaded,
    for longer than a start takes: the client kills the program that runs and
    gives the project a Python service."""
    spawn, starts = reviewserve.spawn_service, []

    def slow(argv, *args, **kwargs):
        child = spawn(argv, *args, **kwargs)
        if is_binary(argv):
            starts.append(child.pid)
            if held == "after its record":
                deadline = time.monotonic() + 20
                while not (world.home / reviewmachine.RECORD_NAME).exists() and time.monotonic() < deadline:
                    time.sleep(0.005)
            hold(child.pid, 25)
        return child

    monkeypatch.setattr(reviewserve, "spawn_service", slow)
    vault = world.project("alpha")
    info = world.start(vault)

    check_alone(world, vault, info, python_starts)
    assert starts == [info["pid"]]
    assert capsys.readouterr().err.count(WAITING) == 1


def test_a_running_service_that_is_held_is_waited_for(world, hold, python_starts, capsys):  # noqa: F811
    """Adversarial where: the service runs and a loaded machine keeps it from
    answering, and the next project gets a Python service beside it."""
    first = world.start(world.project("alpha"))
    capsys.readouterr()
    vault = world.project("beta")
    hold(first["pid"], 18)
    info = world.start(vault)

    check_alone(world, vault, info, python_starts)
    assert info["pid"] == first["pid"]
    assert capsys.readouterr().err.count(WAITING) == 1


def test_a_service_held_after_its_attach_is_waited_for(world, monkeypatch, hold, python_starts):  # noqa: F811
    """Adversarial where: the service has answered the attach and is slow to
    prove the project's secret, and a Python service starts for a project it
    serves."""
    first = world.start(world.project("alpha"))
    vault = world.project("beta")
    post, held = reviewserve.post_call, []

    def slow_after(info, name, *args):
        answer = post(info, name, *args)
        if name == "attach" and not held:
            held.append(name)
            hold(first["pid"], 14)
        return answer

    monkeypatch.setattr(reviewserve, "post_call", slow_after)
    info = world.start(vault)

    check_alone(world, vault, info, python_starts)
    assert info["pid"] == first["pid"]


def test_an_attach_dropped_by_a_service_that_runs_is_sent_again(world, monkeypatch, python_starts):  # noqa: F811
    """Adversarial where: one lost connection to a service that runs gives the
    project a Python service."""
    first = world.start(world.project("alpha"))
    vault = world.project("beta")
    post, dropped = reviewserve.post_call, []

    def drop_one(info, name, *args):
        if name == "attach" and not dropped:
            dropped.append(name)
            return None
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", drop_one)
    info = world.start(vault)

    check_alone(world, vault, info, python_starts)
    assert info["pid"] == first["pid"]


def test_the_next_service_has_its_own_time_to_take_the_attach(monkeypatch):
    """Adversarial where: a service refuses while it ends, the next one takes long
    to start, and its first refusal counts as the last of `BUSY_SECONDS`."""
    monkeypatch.setattr(reviewmachine, "BUSY_SECONDS", 1)
    asked = []

    def attach(vault, on_silent):
        asked.append(vault)
        if len(asked) == 1:
            raise reviewmachine._Again("503", 11)
        if len(asked) == 2:
            time.sleep(1.5)
            raise reviewmachine._Again("503", 12)
        return {"pid": 12}

    monkeypatch.setattr(reviewmachine, "_attach_once", attach)
    assert reviewmachine._attach("alpha", None) == {"pid": 12}


@WINDOWS_ONLY
def test_a_serve_json_held_after_the_attach_is_read_when_it_is_free(
        world, monkeypatch, python_starts):  # noqa: F811
    """Adversarial where: a scan holds the `serve.json` that the service has just
    written, the client reads none, and the project counts as not attached."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    post, holders, attaches = reviewserve.post_call, [], []

    def scanned(info, name, *args):
        attaches.append(name)
        answer = post(info, name, *args)
        if name == "attach" and not holders:
            held = threading.Event()

            def scan():
                with held_alone(reviewserve.info_path(vault)):
                    held.set()
                    time.sleep(0.4)

            holders.append(threading.Thread(target=scan))
            holders[0].start()
            assert held.wait(5)
        return answer

    monkeypatch.setattr(reviewserve, "post_call", scanned)
    info = world.start(vault)
    for holder in holders:
        holder.join(10)

    check_alone(world, vault, info, python_starts)
    assert attaches == ["attach"], "the file was not waited for, and the attach was sent again"


def test_a_fallback_from_a_silent_attach_says_that_nothing_was_answered(world, monkeypatch, capsys):  # noqa: F811
    """Adversarial where: an attach that got no answer in time is logged as a
    dropped connection, or the person is not told why the project has a service
    of its own."""
    first = world.start(world.project("alpha"))
    vault = world.project("beta")
    monkeypatch.setattr(reviewmachine, "ATTACH_SECONDS", 2)
    capsys.readouterr()
    post, frozen = reviewserve.post_call, []

    def stalled(info, name, *args):
        if name == "attach" and not frozen:
            frozen.append(freeze(first["pid"]))
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", stalled)
    try:
        used = world.start(vault)
    finally:
        for thaw in frozen:
            thaw()

    assert is_python(used["pid"])
    told = capsys.readouterr().err
    for text in (world.month_log(), told):
        assert "did not answer the attach within 2 s" in text, (told, world.month_log())


@pytest.mark.parametrize("command", ["list", "stop all", "stop a project handed on"])
def test_a_command_that_opens_no_project_gives_up_early(world, command, capsys):  # noqa: F811
    """Adversarial where: a list or a stop waits for a silent service as long as
    a send, which would have to start a second one."""
    first = world.start(world.project("alpha"))
    vault = world.project("beta")
    reviewmachine._write_record({**world.record(), "handover": [[str(vault.resolve()), 1]]})
    capsys.readouterr()
    thaw = freeze(first["pid"])
    try:
        began = time.monotonic()
        if command == "list":
            listed, why = reviewmachine.read_home_list()
            assert listed is None
        elif command == "stop all":
            is_running, why = reviewmachine.stop_all()
            assert is_running
        else:
            assert reviewmachine.stop_listed(vault) == 1
            why = capsys.readouterr().err
        took = time.monotonic() - began
    finally:
        thaw()

    assert f"process {first['pid']}, does not answer on port {world.main_port}" in why
    assert took < 20, f"{took:.1f} s"
    assert WAITING not in capsys.readouterr().err + why


def test_a_list_that_gives_up_does_not_end_the_wait_of_a_send(
        world, monkeypatch, hold, python_starts):  # noqa: F811
    """Adversarial where: a list gives up on a slow service and notes a failed
    start, and the send queued behind it takes that for its own and starts a
    Python service."""
    first = world.start(world.project("alpha"))
    vault = world.project("beta")
    asks, asked, found = reviewmachine._ask_recorded_service, threading.Event(), []

    def ask(*args):
        asked.set()
        return asks(*args)

    monkeypatch.setattr(reviewmachine, "_ask_recorded_service", ask)
    hold(first["pid"], 20)
    lister = threading.Thread(target=lambda: found.append(reviewmachine.read_home_list()), daemon=True)
    lister.start()
    assert asked.wait(10)
    info = world.start(vault)
    lister.join(30)

    assert found and found[0][0] is None, found
    check_alone(world, vault, info, python_starts)


def test_a_quick_start_says_nothing(world, capsys):  # noqa: F811
    """Adversarial where: the line about the wait is written for a start that
    takes no time, or after the start is over."""
    world.start(world.project("alpha"))
    capsys.readouterr()
    world.start(world.project("beta"))
    time.sleep(2.5)
    assert capsys.readouterr().err == ""


def test_the_sends_behind_a_start_wait_longer_than_the_start_may_take():
    """Adversarial where: a send queued behind a slow first start gives up before
    that start does, and starts a Python service beside it."""
    takeover = (reviewmachine.MACHINE_SECONDS + reviewserve.DETACH_SECONDS + reviewmachine.LOOK_SECONDS
                + 2 * reviewmachine.HANDOVER_SECONDS + reviewserve.DETACH_SECONDS)
    assert reviewmachine.LOCK_SECONDS >= takeover
