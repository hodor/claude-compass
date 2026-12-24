"""The client of the machine's review service under late answers, interleaved
starts, taken ports and half-made starts.

Every test runs the binary that the plugin carries, from a scratch Compass home,
on scratch ports, with invented vaults. A service is made to answer late by
suspending the process this file started.

Adversarial themes: two services that claim one project; a second machine
service beside one that is only slow; sends that queue behind a silent binary or
a failed start; a path the client and the service spell differently; a start
that fails and leaves its process running; a stop that is reported and never
done.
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
from tests.test_review_serve import free_start_port, http_request, token_for  # noqa: E402
from tests.test_review_serve_projects import proves, read_image, wait_until  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    HOME_PORT_VARIABLE,
    PAGE_REL,
    RECORD_REL,
    attach_again,
    check_served,
    export_release,
    finished_pid,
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


# -- one project, an older or slow service -------------------------------------

def serving_ports(*infos):
    """`{port: pid}` of those of `infos` whose process runs and proves its
    secret on its port."""
    return {one["port"]: one["pid"] for one in infos
            if reviewpost.is_alive(one["pid"]) and proves(one["port"], one["secret"])}


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="TASK-786 refuses, with 409, an attach of a project whose serve.json names another live "
                          "service that proves its secret, read again just before serve.json is written; a release "
                          "client writes no serve-python.json for the client to find its service by")
def test_a_release_client_that_sends_during_an_attach_leaves_one_service_for_the_project(
        world, monkeypatch, tmp_path_factory):
    """Adversarial where: the client of a release that writes no
    `serve-python.json` binds during an attach, and the machine service then
    writes `serve.json` over it."""
    old_compass = export_release(tmp_path_factory.mktemp("release"))
    world.start(world.project("alpha"))
    vault = world.reviewed("beta")
    post, sent = reviewserve.post_call, []

    def interleaved(info, name, *args):
        if name == "attach" and not sent:
            sent.append((world.send(vault, script=old_compass), reviewserve.read_info(vault)))
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", interleaved)

    newer = world.start(vault)

    assert sent and is_python(sent[0][1]["pid"]), sent
    review_id, older = sent[0]
    bar = f"/r/{review_id}/{token_for(older['secret'], review_id)}"
    older_serves = reviewpost.is_alive(older["pid"]) and http_request(older["port"], "GET", bar)[0] == 200
    # The older release proves no nonce, and the machine service draws no bar: each is asked its own way.
    machine_serves = (newer["pid"] != older["pid"] and reviewpost.is_alive(newer["pid"])
                      and proves(newer["port"], newer["secret"]))
    assert not (older_serves and machine_serves), (
        f"the older client's service on port {older['port']} and the machine service on port {newer['port']} "
        "both serve the project")


def test_a_python_service_that_answers_late_keeps_its_project_alone(world):
    """Adversarial where: a project's live Python service that misses the ping
    time should not get the machine service beside it."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    older = reviewserve.start_detached(vault, reviewserve.default_port())
    world.pids.add(older["pid"])

    thaw = freeze(older["pid"])
    try:
        newer = world.start(vault)
    finally:
        thaw()

    wait_until(lambda: proves(older["port"], older["secret"]), 10)
    serving = serving_ports(older, newer)
    assert len(serving) == 1, f"the project is served on {serving} (port: pid)"


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="TASK-786 serves the release of a project whose serve.json another process took; "
                          "an attach the service has read still writes serve.json after the client gave up")
def test_an_attach_read_before_the_client_gave_up_leaves_serve_json_with_the_python_service(world, monkeypatch):
    """Adversarial where: the service holds the attach, waiting for the
    project's own port, when the client gives up; the client's reset cannot
    call it back."""
    machine = world.start(world.project("alpha"))
    vault = world.project("beta")
    port = free_start_port(1)
    holder = reviewserve.open_listener(port)
    reviewserve.write_info(vault, {"port": port, "pid": finished_pid(), "secret": "s" * 43})
    monkeypatch.setattr(reviewmachine, "ATTACH_SECONDS", 2)
    post, frozen, timers = reviewserve.post_call, [], []

    def stalled(info, name, *args):
        if name == "attach" and not timers:
            timers.append(threading.Timer(0.7, lambda: frozen.append(freeze(machine["pid"]))))
            timers[0].start()
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", stalled)
    try:
        used = world.start(vault)
    finally:
        for timer in timers:
            timer.join(10)
        for thaw in frozen:
            thaw()
        holder.close()
    if not (frozen and is_python(used["pid"])):
        pytest.fail(f"the send did not give up on a suspended service: {used}")

    wait_until(lambda: reviewserve.read_info(vault) != used, 8)
    assert reviewserve.read_info(vault) == used, (used["pid"], reviewserve.read_info(vault)["pid"])


# -- a failed start and the sends behind it ------------------------------------

def test_a_queued_send_with_a_build_is_not_failed_by_a_send_that_has_none(world, monkeypatch):
    """Adversarial where: each project has its own install of Compass, so the
    failure of one with no build says nothing about the send that waits for
    it."""
    without, with_build = world.project("alpha"), world.project("beta")
    real, served = reviewmachine.code_home, []
    queued = threading.Thread(target=lambda: served.append(reviewmachine.start(with_build)), daemon=True)

    def code_home():
        if threading.current_thread() is queued:
            return real()
        queued.start()
        time.sleep(1.0)
        return None

    monkeypatch.setattr(reviewmachine, "code_home", code_home)

    first = world.start(without)
    queued.join(90)
    world.note(with_build)

    assert is_python(first["pid"]) and served, (first, served)
    assert not is_python(served[0]["pid"]), world.month_log()


# -- a stop that is not answered -----------------------------------------------

def test_a_stop_the_service_answers_late_is_done_or_reported_as_not_done(world, monkeypatch, capsys):
    """Adversarial where: `--serve --stop` resets a call the service has not
    read, then reports that no service runs, while the service serves on."""
    vault = world.project("alpha")
    info = reviewserve.start_detached(vault, reviewserve.default_port())
    world.pids.add(info["pid"])
    post, frozen = reviewserve.post_call, []

    def stalled(target, name, *args):
        frozen.append(freeze(info["pid"]))
        return post(target, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", stalled)
    try:
        code = reviewserve.stop_running(vault)
    finally:
        for thaw in frozen:
            thaw()

    wait_until(lambda: not proves(info["port"], info["secret"]), 10)
    said = capsys.readouterr()
    assert not (code == 0 and proves(info["port"], info["secret"])), (
        f"exit {code}, said {said.out.strip()!r}, and pid {info['pid']} still serves port {info['port']}")


# -- a release that is not confirmed --------------------------------------------

def test_an_unconfirmed_release_is_not_reported_and_the_next_send_repairs_it(world, monkeypatch):
    """Adversarial where: a `/stop` with no answer is taken for a release, so
    `serve.json` and the log say the machine service let the project go while it
    serves on, and no later send asks again."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    post, older, lost = reviewserve.post_call, [], [True]

    def interleaved(info, name, *args):
        if name == "attach" and not older:
            older.append(reviewserve.start_detached(vault, reviewserve.default_port()))
            world.pids.add(older[0]["pid"])
        if name == "stop" and lost:
            return None
        return post(info, name, *args)

    monkeypatch.setattr(reviewserve, "post_call", interleaved)

    first = world.start(vault)

    assert first == reviewserve.read_info(vault) and first["pid"] == world.record()["pid"], first
    assert "released" not in world.month_log(), world.month_log()

    lost.clear()
    second = world.start(vault)

    assert second == older[0] == reviewserve.read_info(vault), (second, older)
    assert wait_until(lambda: not proves(first["port"], first["secret"]), 10), "the machine service serves on"


# -- after a confirmed attach --------------------------------------------------

def test_a_service_slow_right_after_its_attach_is_not_doubled(world, monkeypatch):
    """Adversarial where: one unanswered ping after a 200 sends the project to a
    Python service beside the machine service."""
    machine = world.start(world.project("alpha"))
    vault = world.project("beta")
    post, timers = reviewserve.post_call, []

    def slow_after(info, name, *args):
        answer = post(info, name, *args)
        if name == "attach" and not timers:
            timers.append(threading.Timer(5, freeze(machine["pid"])))
            timers[0].start()
        return answer

    monkeypatch.setattr(reviewserve, "post_call", slow_after)
    try:
        info = world.start(vault)
    finally:
        for timer in timers:
            timer.join(10)

    assert info["pid"] == machine["pid"], (info, world.month_log())
    assert reviewmachine.read_python_info(vault) is None


def test_a_python_service_that_binds_after_the_attach_is_the_only_one_left(world, monkeypatch):
    """Adversarial where: a Python service writes `serve.json` between the
    attach and the client's read of it, so the client never learns that the
    machine service holds the project too."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    post, attached, older = reviewserve.post_call, [], []

    def interleaved(info, name, *args):
        answer = post(info, name, *args)
        if name == "attach" and not older:
            attached.append(reviewserve.read_info(vault))
            reviewserve.write_info(vault, {**attached[0], "pid": finished_pid(), "port": free_start_port(1)})
            older.append(reviewserve.start_detached(vault, reviewserve.default_port()))
            world.pids.add(older[0]["pid"])
        return answer

    monkeypatch.setattr(reviewserve, "post_call", interleaved)

    newer = world.start(vault)

    assert newer == older[0] == reviewserve.read_info(vault), (newer, older)
    assert wait_until(lambda: not proves(attached[0]["port"], attached[0]["secret"]), 10), "both serve"


def test_a_stop_ends_a_python_service_that_serve_json_does_not_name(world, capsys):
    """Adversarial where: `serve.json` names a service that has ended while the
    project's Python service serves on, and `--stop` reports that none runs."""
    vault = world.project("alpha")
    info = reviewserve.start_detached(vault, reviewserve.default_port())
    world.pids.add(info["pid"])
    reviewserve.write_info(vault, {**info, "pid": finished_pid(), "port": free_start_port(1)})

    code = reviewserve.stop_running(vault)

    said = capsys.readouterr().out
    assert (code, "no review service" in said) == (0, False), said
    assert wait_until(lambda: not proves(info["port"], info["secret"]), 10), "the Python service serves on"


# -- the service a send hands back ----------------------------------------------

def test_a_send_whose_machine_service_hangs_after_the_attach_gets_a_service_that_answers(world, monkeypatch):
    """Adversarial where: a service that stops answering between its 200 and the
    client's next ping is handed to the send, which then opens a dead page."""
    machine = world.start(world.project("alpha"))
    vault = world.project("beta")
    post, frozen = reviewserve.post_call, []

    def hang_after(info, name, *args):
        answer = post(info, name, *args)
        if name == "attach" and not frozen:
            frozen.append(freeze(machine["pid"]))
        return answer

    monkeypatch.setattr(reviewserve, "post_call", hang_after)
    try:
        used = world.start(vault)
        answers = proves(used["port"], used["secret"])
    finally:
        for thaw in frozen:
            thaw()

    assert answers, f"the send was given pid {used['pid']} on port {used['port']}, which does not answer"


def test_a_hung_python_service_does_not_take_the_project_from_a_working_one(world):
    """Adversarial where: the machine service serves a project whose own Python
    service hangs, and a send releases the working copy in favour of the hung
    one."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    older = reviewserve.start_detached(vault, reviewserve.default_port())
    world.pids.add(older["pid"])
    attach_again(world, vault)
    assert wait_until(lambda: reviewserve.read_info(vault)["pid"] == world.record()["pid"], 10)
    working = reviewserve.read_info(vault)

    thaw = freeze(older["pid"])
    try:
        used = world.start(vault)
        answers = proves(used["port"], used["secret"])
    finally:
        thaw()

    assert answers, (f"the send was given pid {used['pid']} on port {used['port']}, which does not answer; "
                     f"the machine service's copy was on port {working['port']}")


def test_a_send_that_stays_with_a_silent_service_says_it_is_saved_and_how_to_stop_it(world):
    """Adversarial where: a send to a hung service of the project's own ends
    with exit 0 and no word, so the person waits on a page that never answers."""
    vault = world.reviewed("alpha")
    older = reviewserve.start_detached(vault, reviewserve.default_port())
    world.pids.add(older["pid"])

    thaw = freeze(older["pid"])
    try:
        done = world.run(vault, str(vault / RECORD_REL), str(vault / PAGE_REL), "--no-wait")
    finally:
        thaw()

    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    lines = [line for line in done.stderr.split("\n") if "does not answer" in line]
    assert len(lines) == 1, done.stderr
    assert all(words in lines[0] for words in ("saved", "compass review --serve --stop", str(older["pid"]))), lines


def test_a_silent_service_that_keeps_the_project_after_an_attach_is_reported(world, monkeypatch):
    """Adversarial where: a Python service that writes `serve.json` over every
    attach and then hangs keeps the send, which names it to nobody."""
    world.start(world.project("alpha"))
    vault = world.project("beta")
    monkeypatch.setattr(reviewmachine, "SILENT_SECONDS", 2)
    post, older, frozen, said = reviewserve.post_call, [], [], []

    def overwritten(info, name, *args):
        if name != "attach":
            return post(info, name, *args)
        if not older:
            older.append(reviewserve.start_detached(vault, reviewserve.default_port()))
            world.pids.add(older[0]["pid"])
        answer = post(info, name, *args)
        if not frozen:
            frozen.append(freeze(older[0]["pid"]))
        reviewserve.write_info(vault, older[0])
        return answer

    monkeypatch.setattr(reviewserve, "post_call", overwritten)
    try:
        used = reviewmachine.start(vault, said.append)
    finally:
        for thaw in frozen:
            thaw()

    assert used == older[0], (used, older, world.month_log())
    assert said == [older[0]], (said, world.month_log())


def test_a_service_silent_after_a_late_attach_gets_only_the_time_the_attach_left(world, monkeypatch):
    """Adversarial where: the wait for a silent service starts over after an
    attach that used up its limit, so the send takes both."""
    machine = world.start(world.project("alpha"))
    vault = world.project("beta")
    monkeypatch.setattr(reviewmachine, "ATTACH_SECONDS", 6)
    post, detached = reviewserve.post_call, reviewserve.start_detached
    frozen, moments = [], {}

    def late(info, name, *args):
        if name != "attach" or frozen:
            return post(info, name, *args)
        time.sleep(reviewmachine.ATTACH_SECONDS)
        answer = post(info, name, *args)
        frozen.append(freeze(machine["pid"]))
        moments["silent"] = time.monotonic()
        return answer

    def fallback(*args):
        moments["fallback"] = time.monotonic()
        return detached(*args)

    monkeypatch.setattr(reviewserve, "post_call", late)
    monkeypatch.setattr(reviewserve, "start_detached", fallback)
    try:
        used = world.start(vault)
        answers = proves(used["port"], used["secret"])
    finally:
        for thaw in frozen:
            thaw()

    assert answers and used["pid"] != machine["pid"], used
    waited = moments["fallback"] - moments["silent"]
    assert waited < 2.0, f"{waited:.1f} s of waiting after an attach that left none"
