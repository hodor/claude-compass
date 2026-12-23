"""The client of the machine's review service under late answers, interleaved
starts, taken ports and half-made starts.

Every test runs the binary that the plugin carries, from a scratch Compass home,
on scratch ports, with invented vaults. A service is made to answer late by
suspending the process this file started.

Adversarial themes: two services that claim one project; a second machine
service beside one that is only slow; sends that queue behind a silent binary; a
path the client and the service spell differently; a start that fails and leaves
its process running.
"""

import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewpost  # noqa: E402
import reviewprojects  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_serve import free_start_port  # noqa: E402
from tests.test_review_serve_projects import proves, read_image, wait_until  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    HOME_PORT_VARIABLE,
    check_served,
    is_inside,
    is_python,
    list_services,
    world,
)


def freeze(pid):
    """Suspend the process `pid`; the function returned resumes it once."""
    if sys.platform != "win32":
        os.kill(pid, signal.SIGSTOP)
        calls = [lambda: os.kill(pid, signal.SIGCONT)]
    else:
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        ntdll = ctypes.WinDLL("ntdll")
        ntdll.NtSuspendProcess.argtypes = ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x0800, False, pid)
        assert handle, ctypes.get_last_error()
        assert ntdll.NtSuspendProcess(handle) == 0

        def resume():
            ntdll.NtResumeProcess(handle)
            kernel.CloseHandle(handle)

        calls = [resume]

    def thaw():
        while calls:
            calls.pop()()

    return thaw


def is_binary(argv):
    return Path(str(argv[0])).name.startswith("compass-review-service")


# -- one service for one project ----------------------------------------------

def test_an_attach_that_times_out_leaves_the_project_with_the_service_the_send_used(world, monkeypatch):
    """Adversarial where: an attach the client gave up on is still in the
    service's socket, and the service serves it late, over the `serve.json` of
    the Python service the send went to."""
    machine = world.start(world.project("alpha"))
    vault = world.project("beta")
    monkeypatch.setattr(reviewmachine, "ATTACH_SECONDS", 2)
    post, frozen = reviewserve.post_call, []

    def stalled(info, name, *args):
        if name == "attach" and not frozen:
            frozen.append(freeze(machine["pid"]))
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", stalled)
    try:
        used = world.start(vault)
        assert frozen and is_python(used["pid"]), used
    finally:
        for thaw in frozen:
            thaw()

    wait_until(lambda: reviewserve.read_info(vault) != used, 5)
    assert reviewserve.read_info(vault) == used, (
        f"the send used pid {used['pid']} on port {used['port']}, which "
        f"{'still serves' if proves(used['port'], used['secret']) else 'no longer serves'}; "
        f"serve.json now names {reviewserve.read_info(vault)['pid']} on port {reviewserve.read_info(vault)['port']}")


@pytest.mark.parametrize("project", ["the_same_project", "another_project"])
def test_a_service_that_answers_one_ping_late_stays_the_only_one(world, project):
    """Adversarial where: a live service that misses the ping time gets a second
    service on the port below, and both serve from then on."""
    first_vault = world.project("alpha")
    first = world.start(first_vault)
    vault = first_vault if project == "the_same_project" else world.project("beta")

    thaw = freeze(first["pid"])
    try:
        world.start(vault)
    finally:
        thaw()

    services = list_services(world.base)
    assert len(services) == 1, f"{len(services)} machine services run: {services}; the first was {first['pid']}"


def test_an_older_client_that_starts_during_an_attach_leaves_one_service_for_the_project(world, monkeypatch):
    """Adversarial where: a Python service that binds after the client looked at
    `serve.json` and before the attach keeps serving beside the machine
    service."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    post, older = reviewserve.post_call, []

    def interleaved(info, name, *args):
        if name == "attach" and not older:
            older.append(reviewserve.start_detached(vault, reviewserve.default_port()))
            world.pids.add(older[0]["pid"])
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", interleaved)

    newer = world.start(vault)

    assert older and is_python(older[0]["pid"]), older
    serving = {one["port"]: one["pid"] for one in (older[0], newer)
               if reviewpost.is_alive(one["pid"]) and proves(one["port"], one["secret"])}
    assert len(serving) == 1, f"the project is served on {serving} (port: pid)"


# -- the wait of a send -------------------------------------------------------

def test_sends_queued_behind_a_silent_binary_each_wait_for_one_record_time(world, monkeypatch):
    """Adversarial where: each send that waited on the start lock starts the
    silent binary again, so the third waits three record times."""
    wait = 8
    monkeypatch.setattr(reviewserve, "DETACH_SECONDS", wait)
    spawn, sleepers = reviewserve.spawn_service, []

    def silent(argv, *args, **kwargs):
        if is_binary(argv):
            sleepers.append(spawn([sys.executable, "-c", "import time; time.sleep(90)"]))
            return sleepers[-1]
        return spawn(argv, *args, **kwargs)

    monkeypatch.setattr(reviewserve, "spawn_service", silent)
    vaults = [world.project(name) for name in ("alpha", "beta", "gamma")]
    took, served = {}, {}

    def send(vault):
        begun = time.monotonic()
        served[vault.parent.name] = reviewmachine.start(vault)
        took[vault.parent.name] = round(time.monotonic() - begun, 1)

    senders = [threading.Thread(target=send, args=(vault,), daemon=True) for vault in vaults]
    try:
        for sender in senders:
            sender.start()
        for sender in senders:
            sender.join(120)
        for vault in vaults:
            world.note(vault)
    finally:
        for sleeper in sleepers:
            sleeper.kill()
            sleeper.wait(30)

    assert sorted(served) == ["alpha", "beta", "gamma"] and all(served.values()), served
    assert max(took.values()) < 2 * wait, f"seconds per send, with a record time of {wait} s: {took}"


# -- paths --------------------------------------------------------------------

def test_a_vault_path_of_any_spelling_is_attached_to_the_machine_service(world, monkeypatch):
    """Adversarial where: a folder name outside ASCII, one outside the basic
    plane, one with the signs of an address, and a relative vault path should
    reach the service as the same folder, not fall back to the Python
    service."""
    names = {"accented": "projeto a\u00e7\u00e3o", "cjk": "\u65e5\u672c\u8a9e",
             "astral": "sprout \U0001F331", "address_signs": "100% #1 & a=b+c", "relative": "delta"}
    monkeypatch.chdir(world.base)
    machine, wrong = set(), {}
    for case, name in names.items():
        vault = world.project(name)
        info = world.start(Path(name) / ".compass" if case == "relative" else vault)
        if info != reviewserve.read_info(vault) or is_python(info["pid"]):
            wrong[case] = info
            continue
        check_served(world, vault, info)
        machine.add(info["pid"])
        assert reviewprojects.key_of(vault.parent.resolve()) in world.listed(), case

    assert (wrong, len(machine)) == ({}, 1), world.month_log() if wrong else machine


def test_a_relative_compass_home_holds_one_service_and_its_binary(world, monkeypatch):
    """Adversarial where: the service starts with the Compass home as its working
    folder, so a binary or home path left relative names another place."""
    monkeypatch.chdir(world.base)
    monkeypatch.setenv("COMPASS_HOME", world.home.name)
    first, second = world.project("alpha"), world.project("beta")

    one = world.start(first)
    check_served(world, first, one)
    two = world.start(second)

    assert (two["pid"], world.record()["pid"]) == (one["pid"], one["pid"])
    assert is_inside(read_image(one["pid"]), world.home / "service")
    assert not (world.home / world.home.name).exists()


# -- starts that fail ---------------------------------------------------------

def read_pid_records(home):
    return sorted(int(record.name) for record in home.glob("service/*/pids/*"))


@pytest.mark.parametrize("taken", [9, 10])
def test_the_main_port_search_covers_ten_ports(world, monkeypatch, taken):
    """Adversarial where: the tenth port from the main port is the last one
    tried; past it the Python service serves, and no try leaves a process or a
    process record."""
    main = 0
    while not main or abs(main - world.first_port) < 250:
        main = free_start_port(11) + 10
    monkeypatch.setenv(HOME_PORT_VARIABLE, str(main))
    held = [reviewserve.open_listener(port) for port in range(main, main - taken, -1)]
    vault = world.project("alpha")
    try:
        info = world.start(vault)
    finally:
        for listener in held:
            listener.close()

    if taken == 9:
        check_served(world, vault, info)
        assert world.record()["port"] == main - 9
        assert read_pid_records(world.home) == [info["pid"]]
    else:
        assert is_python(info["pid"]) and proves(info["port"], info["secret"]), info
        assert (list_services(world.base), read_pid_records(world.home)) == ([], [])
        assert str(main) in world.month_log(), world.month_log()


@pytest.mark.parametrize("fault", ["no_process_record", "interrupted"])
def test_a_start_that_fails_after_the_spawn_leaves_no_binary_running(world, monkeypatch, fault):
    """Adversarial where: an error between the spawn and the service's record,
    a folder that takes no process record or an interrupt, leaves the detached
    binary running with no client that knows it."""
    vault = world.project("alpha")
    spawn, children = reviewserve.spawn_service, []

    def kept(argv, *args, **kwargs):
        child = spawn(argv, *args, **kwargs)
        if is_binary(argv):
            children.append(child)
        return child

    monkeypatch.setattr(reviewserve, "spawn_service", kept)
    if fault == "no_process_record":
        (reviewmachine.code_home() / "pids").write_bytes(b"")
        info = world.start(vault)
        assert is_python(info["pid"]) and proves(info["port"], info["secret"]), info
    else:
        def interrupt(info):
            raise KeyboardInterrupt

        monkeypatch.setattr(reviewserve, "ask_service_challenge", interrupt)
        with pytest.raises(KeyboardInterrupt):
            reviewmachine.start(vault)

    assert len(children) == 1 and children[0].poll() is not None, children
    assert list_services(world.base) == []


def test_a_port_taken_without_listening_counts_as_taken(world):
    """Adversarial where: a main port that another program has bound and not yet
    listened on ends the binary, and the client should go one port down rather
    than give up on the machine service."""
    holder = socket.socket()
    if sys.platform == "win32":
        holder.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    holder.bind(("127.0.0.1", world.main_port))
    vault = world.project("alpha")
    try:
        info = world.start(vault)
    finally:
        holder.close()

    check_served(world, vault, info)
    assert world.record()["port"] == world.main_port - 1
