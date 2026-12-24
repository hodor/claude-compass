"""A newer copy of Compass takes the machine's review service over while pages,
waits, sends, stops and other clients are at work, and when a part of the
takeover fails.

Every install is this checkout in a scratch folder with a binary of a chosen
code stamp, on a scratch Compass home and scratch ports, with invented vaults.
Where a client has to die or fail at one step, it runs as a process of its own
with that step replaced.

Adversarial themes: a message acknowledged by the old service and lost by the
new one; two services after a race or a killed client; a project that a slow
folder, a failed start or a binary that cannot run takes away for good; a stop
that reports success and is undone by the successor; a dead process kept alive
by an old proof or by an unread exit status.
"""

import hashlib
import hmac
import http.client
import http.server
import json
import os
import random
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewmachine  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_notes import make_note  # noqa: E402
from tests.test_review_serve import http_request  # noqa: E402
from tests.test_review_serve_projects import is_taken, proves, wait_until  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    CLIENT_SECONDS,
    MACHINE_RECORD,
    NO_WINDOW,
    FakeService,
    finished_pid,
    list_services,
    world,
)
from tests.test_reviewmachine_replace import (  # noqa: E402,F401
    SECRET,
    attach_status,
    change_record,
    copies,
    current,
    free_start_port,
    hand_over,
    image_sha,
    is_closed_by_service,
    is_served,
    main_info,
    read_address,
    serve,
    stamped,
)


# -- helpers -------------------------------------------------------------------

def run_broken_client(world, vault, copy, patch):
    """A client of `copy` that sends for `vault` with `patch`, statements over
    `reviewmachine`, applied first; the finished process."""
    code = ("import os, sys; sys.path.insert(0, sys.argv[1]); import reviewmachine\n"
            f"{patch}\n"
            "reviewmachine.start(sys.argv[2])\n")
    return subprocess.run([sys.executable, "-c", code, str(copy.script.parent), str(vault)], cwd=vault.parent,
                          env=world.env(vault.parent), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=CLIENT_SECONDS, creationflags=NO_WINDOW)


def make_unrunnable(copy):
    """Replace the binary of `copy` with bytes no system runs, under a manifest
    that describes them."""
    target = reviewmachine.find_target()[0]
    manifest = json.loads((copy.bin / "manifest.json").read_text(encoding="utf-8"))
    entry = manifest[target]
    data = b"invented bytes that are no program\n"
    (copy.bin / entry["file"]).write_bytes(data)
    entry.update(size=len(data), sha256=hashlib.sha256(data).hexdigest())
    (copy.bin / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def ask_handover(info):
    """A proved `POST /handover`, without waiting for the service to end."""
    challenge = reviewserve.ask_service_challenge(info)
    assert challenge, "the recorded service gives no challenge"
    answer = reviewserve.post_call(info, "handover", {}, challenge, 10)
    assert answer is not None and answer[0] == 200, answer


def open_stream(info, rid):
    """The socket of the event stream of the review's page, once answered 200."""
    port = info["port"]
    path = f"/r/{rid}/1/{reviewserve.token_for(info['secret'], rid)}/events?page=abcdefgh1234"
    client = socket.create_connection(("127.0.0.1", port), timeout=10)
    client.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
    head = client.recv(4096)
    assert head.split(b"\r\n")[0].split()[1] == b"200", head
    return client


def post_message(info, rid, message):
    """Whether the service acknowledged the page's `message`."""
    path = f"/r/{rid}/1/{reviewserve.token_for(info['secret'], rid)}/message"
    try:
        status, _, body = http_request(info["port"], "POST", path, body=message)
        return status == 200 and json.loads(body).get("type") == "saved"
    except (OSError, ValueError, http.client.HTTPException):
        return False


# -- pages, waits and sends across a handover ----------------------------------

def test_a_handover_loses_no_acknowledged_message_and_answers_the_wait_once(world, copies):
    """Adversarial where: a note acknowledged while the service is being
    replaced is not on disk afterwards or is there twice, the running `--wait`
    misses the send or ends without it, or the page cannot open its stream
    again on the same address."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    vault, other = world.reviewed("alpha"), world.project("beta")
    rid = world.send(vault, script=old.script)
    info = reviewserve.read_info(vault)
    waited, replaced = [], []
    waiter = threading.Thread(target=lambda: waited.append(world.run(vault, "--wait", rid, script=old.script)),
                              daemon=True)
    waiter.start()
    stream = open_stream(info, rid)
    replacer = threading.Thread(target=lambda: replaced.append(serve(world, other, new)), daemon=True)
    replacer.start()

    notes, deadline = [], time.monotonic() + CLIENT_SECONDS
    after = 0
    while after < 3 and time.monotonic() < deadline:
        after += 0 if replacer.is_alive() else 1
        note = make_note(f"n{len(notes) + 1}")
        message = {"type": "notes", "rev": len(notes) + 1, "notes": [*notes, note]}
        while not post_message(info, rid, message) and time.monotonic() < deadline:
            time.sleep(0.05)
        notes.append(note)
        time.sleep(0.05)
    replacer.join(CLIENT_SECONDS)
    ids = [note["id"] for note in notes]
    assert replaced and image_sha(replaced[0]["pid"]) == new.sha, replaced
    assert is_closed_by_service(stream), "the old service's event stream was left open"
    open_stream(info, rid).close()

    request = reviewlib.review_dir(vault) / f"{rid}.request.json"
    stored = json.loads(reviewlib.notes_path(request, 1).read_text(encoding="utf-8"))
    assert [note["id"] for note in stored["notes"]] == ids

    send = {"type": "send", "n": 1, "at": "2026-01-02T10:00:00+00:00", "notes": ids}
    assert post_message(info, rid, send), "the send was not acknowledged"
    waiter.join(CLIENT_SECONDS)
    assert waited and waited[0].returncode == 0, waited
    lines = [line for line in waited[0].stdout.splitlines() if line.startswith("note ")]
    assert len(lines) == len(set(lines)), lines


def test_clients_of_three_copies_that_start_at_once_leave_the_newest_service(world, copies):
    """Adversarial where: clients of two newer copies and one of the older copy
    race for the takeover, so two services stay, the middle copy wins, or the
    older copy takes the service back."""
    old = copies("base", stamped("base"))
    middle, newest = copies("edited", stamped("edited")), copies("later", stamped("later"))
    held = world.project("alpha")
    before = serve(world, held, old)
    order = (middle, newest, old, middle, newest, old)
    vaults = [world.project(f"p{number}") for number in range(len(order))]
    clients = [subprocess.Popen([sys.executable, str(copy.script), "review", "--serve"], cwd=vault.parent,
                                env=world.env(vault.parent), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                creationflags=NO_WINDOW) for copy, vault in zip(order, vaults)]
    try:
        codes = [client.wait(CLIENT_SECONDS) for client in clients]
    finally:
        for client in clients:
            if client.poll() is None:
                client.kill()
                client.wait(30)

    assert codes == [0] * len(order), codes
    after = serve(world, world.project("late"), old)
    services = list_services(world.base)
    assert services == [after["pid"]] and image_sha(after["pid"]) == newest.sha, (services, after)
    infos = [reviewserve.read_info(vault) for vault in (held, *vaults)]
    assert {info["pid"] for info in infos} == set(services)
    assert all(wait_until(lambda: is_served(info), 5) for info in infos), infos
    assert read_address(held) == (before["port"], before["secret"])


# -- a takeover that fails ------------------------------------------------------

def test_a_newer_copy_whose_binary_cannot_run_leaves_the_older_service(world, copies):
    """Adversarial where: the client ends the older service before it knows that
    its own binary runs, at the first send, at a later one or at `--restart`."""
    old = copies("base", stamped("base"))
    broken = copies("unrunnable", stamped("later"))
    make_unrunnable(broken)
    first, second = world.project("alpha"), world.project("beta")
    held = serve(world, first, old)

    for step, vault in enumerate((second, second, world.project("gamma"))):
        done = world.run(vault, "--serve", script=broken.script)
        assert done.returncode == 0, (step, done.stdout, done.stderr)
        assert reviewpost.is_alive(held["pid"]), f"the older service ended at send {step + 1}"
        assert is_served(held) and is_served(reviewserve.read_info(vault)), step
        assert list_services(world.base) == [held["pid"]], step

    restart = world.run(first, "--serve", "--restart", script=broken.script)

    assert restart.returncode != 0 and restart.stderr.strip(), (restart.returncode, restart.stdout)
    assert reviewpost.is_alive(held["pid"]) and is_served(held)


def test_a_start_that_fails_after_the_handover_is_told_and_loses_no_project(world, copies):
    """Adversarial where: the old service has ended and the new one does not
    start, so the projects it held are dropped from the list the next start
    reads, or nobody is told."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    vaults = [world.project(name) for name in ("alpha", "beta", "gamma")]
    before = [serve(world, vault, old) for vault in vaults]
    patch = ("def boom():\n    raise reviewmachine._NoService('invented start failure')\n"
             "reviewmachine._start_service = boom")

    done = run_broken_client(world, world.project("delta"), new, patch)
    world.note(world.base / "delta" / ".compass")

    assert done.returncode == 0 and not reviewpost.is_alive(before[0]["pid"]), done.returncode
    assert "invented start failure" in world.month_log(), world.month_log()
    serve(world, vaults[0], new)
    for vault, info in zip(vaults, before):
        assert wait_until(lambda: is_served(info), 10), f"{vault.parent.name} is not served on {info['port']}"
        assert read_address(vault) == (info["port"], info["secret"])


@pytest.mark.parametrize("replaces", [False, True], ids=["no service before", "over an older service"])
def test_a_client_killed_before_the_new_service_wrote_its_record_leaves_one_service(world, copies, replaces):
    """Adversarial where: the client dies between the start and the record, so
    the next client finds no record of the running process and starts a second
    service."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    held, vault = world.project("alpha"), world.project("beta")
    before = serve(world, held, old) if replaces else None

    killed = run_broken_client(world, vault, new, "reviewmachine._wait_for_record = lambda child: os._exit(7)")
    assert killed.returncode == 7, killed.returncode
    info = serve(world, vault, new)

    assert wait_until(lambda: list_services(world.base) == [info["pid"]], 15), (list_services(world.base), info)
    assert world.record()["pid"] == info["pid"] and is_served(info)
    if before:
        assert wait_until(lambda: is_served(before), 10), "the project of the old service is not served"


@pytest.mark.parametrize("status", [503, None], ids=["answered 503", "not answered"])
def test_restart_starts_a_service_when_the_recorded_one_ends_without_taking_the_handover(world, current, status):
    """Adversarial where: a service that is just ending answers `/handover` 503
    or not at all while its process still runs, and `--restart` gives up with no
    service left."""
    vault = world.project("alpha")
    old = serve(world, vault, current)
    record = world.record()
    hand_over(world)
    ending = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(4)"], creationflags=NO_WINDOW)
    threading.Thread(target=ending.wait, daemon=True).start()
    fake = FakeService(record["secret"], status=status, ends=False)
    record.update(pid=ending.pid, port=fake.port)
    record.pop("handover", None)
    (world.home / MACHINE_RECORD).write_text(json.dumps(record), encoding="utf-8")
    try:
        done = world.run(vault, "--serve", "--restart", script=current.script)
    finally:
        fake.close()
        ending.wait(30)

    assert fake.posts[:1] == ["/handover"], fake.posts
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    info = reviewserve.read_info(vault)
    assert info["pid"] not in (old["pid"], ending.pid) and is_served(info), info
    assert list_services(world.base) == [info["pid"]]


@pytest.mark.skipif(sys.platform == "win32", reason="an ended process stays listed only on POSIX")
@pytest.mark.parametrize("words", [("--restart",), ("--stop", "--all")], ids=["restart", "stop all"])
def test_an_ended_service_whose_starter_has_not_read_its_exit_counts_as_ended(world, current, monkeypatch, words):
    """Adversarial where: the service is a child of a client that still waits
    for an answer, so once ended it is a zombie that a process check reports as
    running, and the command fails."""
    vault = world.project("alpha")
    monkeypatch.setattr(reviewmachine, "SERVICE_BIN", current.bin)
    old = world.start(vault)
    assert old["pid"] in list_services(world.base), old

    done = world.run(vault, "--serve", *words, script=current.script)

    if sys.platform.startswith("linux"):
        stat = Path(f"/proc/{old['pid']}/stat").read_text(encoding="utf-8")
        assert stat.rsplit(")", 1)[1].split()[0] == "Z", f"the service was reaped: {stat}"
    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    if words == ("--restart",):
        info = reviewserve.read_info(vault)
        assert info["pid"] != old["pid"] and is_served(info), info
    else:
        assert not is_taken(old["port"])


# -- a folder that does not answer at the handover ------------------------------

@pytest.mark.skipif(sys.platform != "win32", reason="the folder that does not answer is a link to a dead share")
@pytest.mark.parametrize("handovers", [1, 2], ids=["one handover", "a second before it was attached"])
def test_a_folder_that_answers_late_is_served_again_without_a_command(world, current, handovers):
    """Adversarial where: a project whose folder does not answer while the new
    service attaches the list is given up for good, or a second handover drops
    it from the list, or it holds up the other projects."""
    slow = world.project("alpha")
    others = [world.project(name) for name in ("beta", "gamma", "delta", "epsilon")]
    mine = serve(world, slow, current)
    theirs = [serve(world, vault, current) for vault in others]
    folder, kept = slow.parent, slow.parent.with_name("alpha.kept")
    hand_over(world)
    folder.rename(kept)
    try:
        os.symlink(rf"\\192.0.2.{random.randint(1, 250)}\share", folder, target_is_directory=True)
        serve(world, others[0], current)
        for info in theirs:
            assert wait_until(lambda: is_served(info), 6), f"port {info['port']} waits for the slow folder"
        if handovers == 2:
            hand_over(world)
            serve(world, others[0], current)
        time.sleep(3)
    finally:
        if folder.is_symlink():
            os.rmdir(folder)
        kept.rename(folder)

    assert wait_until(lambda: is_served(mine), 60), f"port {mine['port']} is not served after the folder answered"
    assert read_address(slow) == (mine["port"], mine["secret"])


# -- a stop in the moment of a handover -----------------------------------------

@pytest.mark.parametrize("moment, words", [
    ("ended", ("--stop",)),
    ("waiting", ("--stop",)),
    ("waiting", ("--stop", "--all")),
], ids=["project, after the old process ended", "project, while it waits", "all, while it waits"])
def test_a_stop_in_a_handover_ends_the_service_or_says_that_it_runs(world, current, moment, words):
    """Adversarial where: the stop finds no service to ask, or asks one that is
    about to end, exits 0, and the successor serves the project again."""
    first, second, slow = (world.project(name) for name in ("alpha", "beta", "slow"))
    one = serve(world, first, current)
    serve(world, second, current)
    holder = caller = None
    try:
        if moment == "ended":
            hand_over(world)
        else:
            main = main_info(world)
            port = free_start_port(1)
            holder = reviewserve.open_listener(port)
            reviewserve.write_info(slow, {"port": port, "pid": finished_pid(), "secret": SECRET})
            caller = threading.Thread(target=attach_status, args=(main, slow), daemon=True)
            caller.start()
            time.sleep(0.5)
            ask_handover(main)

        done = world.run(first, "--serve", *words, script=current.script)

        if caller:
            caller.join(20)
        if "--all" in words:
            stopped = not wait_until(lambda: list_services(world.base) != [], 3)
        else:
            serve(world, second, current)
            stopped = not wait_until(lambda: proves(one["port"], one["secret"]), 4)
        assert stopped or done.returncode != 0, (done.returncode, done.stdout, done.stderr)
    finally:
        if holder:
            holder.close()


# -- a proof without a nonce ----------------------------------------------------

@pytest.mark.parametrize("alive, expected", [(False, 200), (True, 409)], ids=["dead process", "running process"])
def test_a_proof_without_a_nonce_counts_only_for_a_running_recorded_process(world, current, alive, expected):
    """Adversarial where: any program that replays the one unchanging answer on
    the recorded port of an ended service makes every attach of the project
    answer 409."""
    serve(world, world.project("alpha"), current)
    vault = world.project("beta")
    proof = hmac.new(SECRET.encode("ascii"), b"ping\x00compass-review", hashlib.sha256).hexdigest()

    class Replay(http.server.BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            data = json.dumps({"service": "compass-review", "proof": proof}).encode("ascii")
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    program = http.server.ThreadingHTTPServer(("127.0.0.1", free_start_port(1)), Replay)
    threading.Thread(target=program.serve_forever, daemon=True).start()
    try:
        pid = os.getpid() if alive else finished_pid()
        reviewserve.write_info(vault, {"port": program.server_address[1], "pid": pid, "secret": SECRET})
        status = attach_status(main_info(world), vault)
    finally:
        program.shutdown()
        program.server_close()

    assert status == expected
    assert (reviewserve.read_info(vault)["port"] == program.server_address[1]) is alive
