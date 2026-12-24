"""A project between the machine's review service and another service of its own:
one of an older release, which proves its secret with one fixed value, one that
is slow, and one that writes `serve.json` while the machine's service attaches
the project.

The older release is `plugin/cli` and `plugin/obsidian` of a release commit,
exported from git, or a small program that gives its fixed proof. The tests of
the service's own rules run the build of the sources as they are, on a scratch
Compass home and scratch ports, with invented vaults.

Adversarial themes: a second service beside the one a project has; a proof any
program can repeat, taken where it says nothing; a `serve.json` replaced though
nobody could read it or though it changed; a wait nobody ends at a handover.
"""

import http.server
import json
import os
import shutil
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from tests import servicectl  # noqa: E402
from tests.test_review_serve import free_start_port, http_request, token_for  # noqa: E402
from tests.test_review_serve_projects import proves, wait_until  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    check_served,
    export_release,
    finished_pid,
    is_python,
    is_rust_service,
    world,
    write_record,
)
from tests.test_reviewmachine_replace import SECRET, attach_status, is_served, read_address  # noqa: E402
from tests.test_reviewmachine_replace_post import (  # noqa: E402
    ask_handover,
    list_handed_on,
    name_vaults,
    write_machine,
)

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")


# -- helpers -------------------------------------------------------------------

class PingProgram:
    """A program on a port of its own that answers `/ping` after `delay`
    seconds, with the fixed proof of `SECRET`, or with `takes_nonce` the proof
    over the nonce, and records what is posted to it."""

    def __init__(self, takes_nonce=False, delay=0.0):
        self.posts = []
        program = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                time.sleep(delay)
                nonce = parse_qs(urlsplit(self.path).query).get("nonce", [""])[0]
                proof = (reviewserve.ping_proof(SECRET, nonce) if takes_nonce
                         else reviewserve.compute_fixed_proof(SECRET))
                data = json.dumps({"service": "compass-review", "proof": proof}).encode("ascii")
                try:
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                except OSError:
                    pass

            def do_POST(self):
                program.posts.append(self.path)
                self.send_error(404)

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", free_start_port(1)), Handler)
        self.server.daemon_threads = True
        self.info = {"port": self.server.server_address[1], "pid": os.getpid(), "secret": SECRET}
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def programs():
    """`programs(...)`: a `PingProgram` that ends with the test."""
    made = []

    def make(**options):
        made.append(PingProgram(**options))
        return made[-1]

    yield make
    for program in made:
        program.close()


@pytest.fixture
def held_port():
    """A port another program holds; `held_port.close()` lets it go."""
    listener = reviewserve.open_listener(free_start_port(1))
    yield listener
    listener.close()


def port_of(listener):
    return listener.getsockname()[1]


@pytest.fixture(scope="module")
def old_compass(tmp_path_factory):
    return export_release(tmp_path_factory.mktemp("release"))


def start_older(world, old_compass, vault):  # noqa: F811
    """The `serve.json` of the service the older release starts for a send of
    `vault`."""
    world.send(vault, script=old_compass)
    older = reviewserve.read_info(vault)
    assert is_python(older["pid"]) and not proves(older["port"], older["secret"]), older
    return older


def shows_review(info, review_id):
    """Whether the service `info` names draws the bar of the review."""
    path = f"/r/{review_id}/{token_for(info['secret'], review_id)}"
    return http_request(info["port"], "GET", path)[0] == 200


def name_ended(vault, port):
    """A `serve.json` of `vault` that names `port` and a process that ended."""
    reviewserve.write_info(vault, {"port": port, "pid": finished_pid(), "secret": SECRET})


def start_busy_service(world):  # noqa: F811
    """A service that serves a project: one that serves none ends after an
    attach it refused."""
    info = servicectl.start_service(world.home, [])
    assert attach_status(info, world.project("kept")) == 200
    return info


def start_successor(world, vault, port):  # noqa: F811
    """A service that a service before it handed `vault` on to, with `port`."""
    name_ended(vault, port)
    write_machine(world, finished_pid(), 40000, handover=[[str(vault.resolve()), port]])
    return servicectl.start_service(world.home, [])


def keep_unreadable(path):
    """Keep every other program from reading `path`; the function returned
    ends it."""
    if sys.platform != "win32":
        mode = path.stat().st_mode
        path.chmod(0)
        return lambda: path.chmod(mode)
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                                   wintypes.DWORD, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    # GENERIC_READ, shared with nobody, OPEN_EXISTING.
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0, None)
    assert handle not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    return lambda: kernel.CloseHandle(handle)


# -- the fixed proof of an older release ---------------------------------------

@pytest.mark.parametrize("reason", ["no build", "no answer", "refused with 409"])
def test_two_sends_at_once_stay_with_an_older_releases_service(world, old_compass, monkeypatch, reason):  # noqa: F811
    """Adversarial where: the machine's service cannot take the project, and a
    client that does not know the older release's proof starts a second service
    for it."""
    vault = world.reviewed("beta")
    if reason == "no build":
        monkeypatch.setattr(reviewmachine, "SERVICE_BIN", world.base / "nothing")
    else:
        world.start(world.project("alpha"))
    if reason == "no answer":
        post = reviewserve.post_call
        monkeypatch.setattr(reviewserve, "post_call",
                            lambda info, name, *args: None if name == "attach" else post(info, name, *args))
    older = start_older(world, old_compass, vault)

    with ThreadPoolExecutor(2) as clients:
        used = list(clients.map(reviewmachine.start, [vault, vault]))
    world.note(vault)

    assert used == [older, older], world.month_log()
    assert reviewserve.read_info(vault) == older and reviewpost.is_alive(older["pid"])


def test_a_fixed_proof_is_refused_unless_a_caller_asks_for_it(world, programs):  # noqa: F811
    """Adversarial where: a program that repeats the one unchanging answer of an
    ended service is taken for a running one by a caller that asks nothing
    else about it."""
    vault, program = world.project("alpha"), programs()
    reviewserve.write_info(vault, program.info)

    def is_never(info, answered):
        return False

    taken = {"wait_for_service, asked for it": reviewserve.wait_for_service(program.info, 1, is_never,
                                                                            takes_fixed=True),
             "wait_for_service": reviewserve.wait_for_service(program.info, 1, is_never),
             "ping_service": reviewserve.ping_service(program.info),
             "ask_service_challenge": reviewserve.ask_service_challenge(program.info),
             "probe_service": reviewserve.probe_service(program.info),
             "find_running": reviewserve.find_running(vault)}

    assert taken == {"wait_for_service, asked for it": (reviewserve.PROVED, ""),
                     "wait_for_service": (reviewserve.ABSENT, None),
                     "ping_service": (True, None),
                     "ask_service_challenge": None,
                     "probe_service": False,
                     "find_running": None}


def test_a_fixed_proof_on_the_machine_record_starts_a_service(world, programs):  # noqa: F811
    """Adversarial where: a program that repeats a fixed proof on the recorded
    main port is taken for the machine's service, so every send falls back to a
    service of its own project."""
    program = programs()
    write_record(world.home, port=program.info["port"], secret=SECRET)
    vault = world.project("alpha")

    info = world.start(vault)

    check_served(world, vault, info)
    assert (world.record()["pid"], program.posts) == (info["pid"], [])


def test_a_fixed_proof_on_the_port_of_an_ended_service_keeps_no_send(world, programs, monkeypatch):  # noqa: F811
    """Adversarial where: the send that could not attach is handed to a program
    that repeats the proof of a service whose process has ended."""
    vault, program = world.project("alpha"), programs()
    reviewserve.write_info(vault, {**program.info, "pid": finished_pid()})
    monkeypatch.setattr(reviewmachine, "SERVICE_BIN", world.base / "nothing")

    info = world.start(vault)

    assert info["port"] != program.info["port"] and is_python(info["pid"]) and is_served(info), info


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="a proof of the secret does not say which project the service serves")
def test_a_copied_project_folder_does_not_stay_with_the_service_of_its_source(world, old_compass):  # noqa: F811
    """Adversarial where: the `serve.json` in a copied folder names the older
    service of its source, which proves that file's secret and shows none of
    the copy's reviews."""
    world.start(world.project("alpha"))
    source = world.reviewed("beta")
    older = start_older(world, old_compass, source)
    copied = world.base / "copied"
    shutil.copytree(source.parent, copied)
    world.folders.append(copied)
    vault = copied / ".compass"

    review_id = world.send(vault)

    info = reviewserve.read_info(vault)
    assert info["port"] != older["port"], f"the send stayed with the service of {source.parent.name}"
    assert is_rust_service(info["pid"]) or shows_review(info, review_id), info


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="the stop command does not know the fixed proof of an older release")
def test_a_stop_of_a_project_with_an_older_releases_service_stops_it_or_names_it(world, old_compass):  # noqa: F811
    """Adversarial where: a send stays with the older service, and the stop then
    says that no service runs and exits 0 while that one serves on."""
    world.start(world.project("alpha"))
    vault = world.reviewed("beta")
    older = start_older(world, old_compass, vault)
    assert world.start(vault) == older

    done = world.run(vault, "--serve", "--stop")

    ended = wait_until(lambda: not reviewpost.is_alive(older["pid"]), 5)
    assert ended or (done.returncode != 0 and str(older["pid"]) in done.stderr), (done.returncode, done.stdout)


# -- another service of the project, seen by the machine's service -------------

@pytest.mark.parametrize("takes_nonce", [True, False], ids=["current proof", "fixed proof"])
def test_an_attach_waits_for_the_proof_of_a_slow_service(world, programs, takes_nonce):  # noqa: F811
    """Adversarial where: a live service that takes 4 s to prove the project's
    secret gets the machine's service beside it."""
    info = start_busy_service(world)
    vault, program = world.project("alpha"), programs(takes_nonce=takes_nonce, delay=4.0)
    reviewserve.write_info(vault, program.info)

    assert attach_status(info, vault) == 409
    assert reviewserve.read_info(vault) == program.info


# -- a serve.json that is held or changes --------------------------------------

@pytest.mark.skipif(sys.platform != "win32" and os.geteuid() == 0, reason="root reads every file")
def test_a_serve_json_that_cannot_be_read_is_left_and_the_attach_is_sent_again(world):  # noqa: F811
    """Adversarial where: an unreadable file counts as absent, so the project
    loses its port and its secret, and the pages that hold them."""
    main = start_busy_service(world)
    vault = world.project("alpha")
    port = free_start_port(1)
    name_ended(vault, port)
    path = reviewserve.info_path(vault)
    before = path.read_bytes()

    release = keep_unreadable(path)
    try:
        status = attach_status(main, vault)
    finally:
        release()
    after = path.read_bytes()

    assert (status, after) == (503, before)

    release = keep_unreadable(path)
    timer = threading.Timer(4, release)
    timer.start()
    info = world.start(vault)
    timer.join()

    assert (info["pid"], info["port"], info["secret"]) == (main["pid"], port, SECRET), world.month_log()
    assert is_served(info)


@windows_only
def test_a_serve_json_written_while_it_is_replaced_is_left(world):  # noqa: F811
    """Adversarial where: the replacement is tried again while the file is held
    open, and then writes over what another service put there meanwhile."""
    main = start_busy_service(world)
    vault = world.project("alpha")
    name_ended(vault, free_start_port(1))
    path = reviewserve.info_path(vault)
    newer = json.dumps({"port": free_start_port(1), "pid": finished_pid(), "secret": "n" * 43}).encode("ascii")

    with ThreadPoolExecutor(1) as clients:
        # An open file refuses the rename, and can still be read and written.
        with open(path, "r+b", buffering=0) as file:
            answer = clients.submit(attach_status, main, vault)
            begun = wait_until(lambda: list(path.parent.glob("serve.json.*.tmp")), 10)
            file.write(newer)
            file.truncate()
            # The rename is tried every 10 ms: a try that looked at the file
            # before the write ends while it is still refused.
            time.sleep(0.2)
        status = answer.result(30)

    assert begun, "the attach wrote nothing"
    assert (status, path.read_bytes()) == (503, newer)
    assert list(path.parent.glob("serve.json.*.tmp")) == []
    assert attach_status(main, vault) == 200 and read_address(vault)[1] == "n" * 43
    assert is_served(reviewserve.read_info(vault))


# -- a project handed on -------------------------------------------------------

def test_a_port_held_for_5_s_is_kept_for_a_project_handed_on_and_not_waited_for_by_a_client(
        world, held_port):  # noqa: F811
    """Adversarial where: a project handed on loses its address to a port that
    is let go a little late, or a client waits as long for the port of a
    project of its own."""
    handed, sent, port = world.project("alpha"), world.project("beta"), port_of(held_port)
    main = start_successor(world, handed, port)
    other = reviewserve.open_listener(free_start_port(1))
    try:
        name_ended(sent, port_of(other))
        begun = time.monotonic()
        status = attach_status(main, sent)
        took = time.monotonic() - begun
    finally:
        other.close()
    time.sleep(max(0.0, begun + 5 - time.monotonic()))
    held_port.close()

    assert status == 200 and took < 4.5, (status, took)
    assert wait_until(lambda: (reviewserve.read_info(handed) or {}).get("pid") == main["pid"], 8)
    assert read_address(handed) == (port, SECRET) and is_served(reviewserve.read_info(handed))


@pytest.mark.parametrize("spelling", ["the same path", "a link"])
def test_a_client_behind_a_project_handed_on_is_told_to_ask_again_at_a_handover(world, held_port,  # noqa: F811
                                                                              spelling):
    """Adversarial where: the wait for the port of a project handed on holds up
    the next handover, and the client behind it is answered by nobody or takes
    the project with it."""
    vault, port = world.project("alpha"), port_of(held_port)
    main = start_successor(world, vault, port)
    before = reviewserve.info_path(vault).read_bytes()
    written = vault
    if spelling == "a link":
        link = world.base / "link"
        if sys.platform == "win32":
            import _winapi
            _winapi.CreateJunction(str(vault.parent), str(link))
        else:
            os.symlink(vault.parent, link, target_is_directory=True)
        written = link / ".compass"

    with ThreadPoolExecutor(1) as clients:
        answer = clients.submit(attach_status, main, written)
        time.sleep(1.0)
        assert not answer.done(), answer.result()
        begun = time.monotonic()
        ask_handover(main)
        status = answer.result(30)
        took = time.monotonic() - begun

    assert status == 503 and took < 1.5, (status, took)
    assert wait_until(lambda: not reviewpost.is_alive(main["pid"]), 2), "the handover waits for the port"
    assert list_handed_on(world) == name_vaults(vault), world.record()
    assert reviewserve.info_path(vault).read_bytes() == before


def test_a_client_that_gives_up_behind_a_project_handed_on_leaves_one_service(world, held_port,  # noqa: F811
                                                                            monkeypatch):
    """Adversarial where: the client's whole wait passes, it starts the
    project's own service, and the attach it waited behind takes the project
    all the same."""
    monkeypatch.setattr(reviewmachine, "ATTACH_SECONDS", 3)
    vault = world.project("alpha")
    main = start_successor(world, vault, port_of(held_port))

    used = world.start(vault)

    assert is_python(used["pid"]) and is_served(used), used
    assert name_vaults(vault) == list_handed_on(world), "the attach ended before the client gave up"
    assert wait_until(lambda: not list_handed_on(world), 20), world.record()
    assert reviewserve.read_info(vault) == used and is_served(used)
    assert wait_until(lambda: not reviewpost.is_alive(main["pid"]), 5), "a service with no project stays"


# -- the machine record --------------------------------------------------------

def test_the_start_time_of_a_service_stays_through_attaches_and_a_handover(world):  # noqa: F811
    """Adversarial where: each write of the record gives the time of the write,
    so a service looks as if it had just started."""
    main = servicectl.start_service(world.home, [])
    first = world.record()
    read = []
    for name in ("alpha", "beta", "gamma"):
        vault = world.project(name)
        assert attach_status(main, vault) == 200
        assert wait_until(lambda: name_vaults(vault) <= list_handed_on(world), 5), world.record()
        read.append(world.record()["started"])
    ask_handover(main)
    assert wait_until(lambda: not reviewpost.is_alive(main["pid"]), 6)

    last = world.record()
    assert (last["pid"], last["ending"]) == (main["pid"], True)
    assert {*read, last["started"]} == {first["started"]}
    assert 0 <= time.time() - first["started"] < 120
