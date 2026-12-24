"""A newer copy of Compass takes the machine's review service over while pages,
waits, sends, stops and other clients are at work, and when a part of the
takeover fails; and the list of projects that the service after it reads.

Every install is this checkout in a scratch folder with a binary of a chosen
code stamp, on a scratch Compass home and scratch ports, with invented vaults.
Where a client has to die or fail at one step, it runs as a process of its own
with that step replaced. Where no process adds to a rule, a fake service and a
written machine record stand for one.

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
from tests import servicectl  # noqa: E402
from tests.test_review_notes import make_note  # noqa: E402
from tests.test_review_serve import http_request  # noqa: E402
from tests.test_review_serve_projects import is_taken, proves, wait_until  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    CLIENT_SECONDS,
    MACHINE_RECORD,
    NO_WINDOW,
    FakeService,
    end,
    finished_pid,
    is_lock_held,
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


def open_live(info, rid):
    """The socket of a live request of the review's page, held open."""
    port = info["port"]
    path = f"/r/{rid}/{reviewserve.token_for(info['secret'], rid)}/live?page=abcdefgh1234"
    client = socket.create_connection(("127.0.0.1", port), timeout=10)
    client.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
    client.settimeout(0.5)
    try:
        answered = client.recv(100)
    except TimeoutError:
        return client
    client.close()
    pytest.fail(f"the live request was not held open: {answered!r}")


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

def test_a_handover_loses_no_note_and_answers_the_wait_once(world, copies):
    """Adversarial where: a note or an answer written while the service is being
    replaced is lost or doubled, the running `--wait` misses the answer or ends
    without it, or a page cannot open its requests again on the same address."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    vault, other = world.reviewed("alpha"), world.project("beta")
    rid = world.send(vault, script=old.script)
    info = reviewserve.read_info(vault)
    request_path, request = reviewlib.find_request(vault, rid)
    waited, replaced = [], []
    waiter = threading.Thread(target=lambda: waited.append(world.run(vault, "--wait", rid, script=old.script)),
                              daemon=True)
    waiter.start()
    live, stream = open_live(info, rid), open_stream(info, rid)
    replacer = threading.Thread(target=lambda: replaced.append(serve(world, other, new)), daemon=True)
    replacer.start()

    notes = []

    def write_note():
        note = make_note(f"n{len(notes) + 1}")
        reviewlib.save_page_notes(request_path, 1, [note], {}, {})
        notes.append(note["id"])

    deadline = time.monotonic() + CLIENT_SECONDS
    while reviewpost.is_alive(info["pid"]) and time.monotonic() < deadline:
        write_note()
        time.sleep(0.05)
    write_note()
    reviewlib.answer_document(request_path, request, 0, "approved")
    replacer.join(CLIENT_SECONDS)
    waiter.join(CLIENT_SECONDS)

    assert replaced and image_sha(replaced[0]["pid"]) == new.sha, replaced
    assert is_closed_by_service(live), "the old service's live request was left open"
    assert is_closed_by_service(stream), "the old service's event stream was left open"
    assert wait_until(lambda: is_served(info), 10), "the new service does not serve the project"
    open_live(info, rid).close()
    open_stream(info, rid).close()
    stored = json.loads(reviewlib.notes_path(request_path, 1).read_text(encoding="utf-8"))
    assert [note["id"] for note in stored["notes"]] == notes
    assert waited and waited[0].returncode == 0, waited
    lines = [line for line in waited[0].stdout.split("\n") if line.startswith("note ")]
    assert len(lines) == len(set(lines)) == len(notes), (len(notes), lines)


@pytest.mark.xfail(strict=True, raises=AssertionError,
                   reason="the review service has no route for what a page sends")
def test_what_a_page_sends_after_a_handover_is_stored_and_answers_the_wait(world, copies):
    """Adversarial where: the service that takes over serves the page and
    refuses, or loses, the notes and the send the page posts to it."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    vault, other = world.reviewed("alpha"), world.project("beta")
    rid = world.send(vault, script=old.script)
    info = reviewserve.read_info(vault)
    serve(world, other, new)
    assert wait_until(lambda: is_served(info), 10), "the new service does not serve the project"

    note = make_note("n1")
    assert post_message(info, rid, {"type": "notes", "rev": 1, "notes": [note]}), "the note was not acknowledged"
    send = {"type": "send", "n": 1, "at": "2026-01-02T10:00:00+00:00", "notes": ["n1"]}
    assert post_message(info, rid, send), "the send was not acknowledged"
    done = world.run(vault, "--wait", rid, script=new.script)

    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert len([line for line in done.stdout.split("\n") if line.startswith("note ")]) == 1, done.stdout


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
def test_a_folder_that_answers_late_is_served_again_without_a_command(world, current):
    """Adversarial where: a project whose folder does not answer while the new
    service attaches the list is given up for good, or it holds up the other
    projects."""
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
        time.sleep(3)
    finally:
        if folder.is_symlink():
            os.rmdir(folder)
        kept.rename(folder)

    assert wait_until(lambda: is_served(mine), 60), f"port {mine['port']} is not served after the folder answered"
    assert read_address(slow) == (mine["port"], mine["secret"])


# -- a stop in the moment of a handover -----------------------------------------

@pytest.mark.parametrize("words", [("--stop",), ("--stop", "--all")], ids=["project", "all"])
def test_a_stop_in_a_handover_ends_the_service_or_says_that_it_runs(world, current, words):
    """Adversarial where: the stop asks a service that is about to end, exits 0,
    and the successor serves the project again."""
    first, second, slow = (world.project(name) for name in ("alpha", "beta", "slow"))
    one = serve(world, first, current)
    serve(world, second, current)
    main = main_info(world)
    port = free_start_port(1)
    holder = reviewserve.open_listener(port)
    try:
        reviewserve.write_info(slow, {"port": port, "pid": finished_pid(), "secret": SECRET})
        caller = threading.Thread(target=attach_status, args=(main, slow), daemon=True)
        caller.start()
        time.sleep(0.5)
        ask_handover(main)

        done = world.run(first, "--serve", *words, script=current.script)

        caller.join(20)
        if "--all" in words:
            stopped = not wait_until(lambda: list_services(world.base) != [], 3)
        else:
            serve(world, second, current)
            stopped = not wait_until(lambda: proves(one["port"], one["secret"]), 4)
        assert stopped or done.returncode != 0, (done.returncode, done.stdout, done.stderr)
    finally:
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


# -- a binary that failed is held back ------------------------------------------

def read_failure_note(world):
    return json.loads((world.home / reviewmachine.FAILURE_NAME).read_text(encoding="utf-8"))


def write_failure_note(world, note):
    (world.home / reviewmachine.FAILURE_NAME).write_text(json.dumps(note), encoding="utf-8")


def test_a_binary_that_failed_is_tried_again_only_after_an_hour_or_by_restart(world, copies):
    """Adversarial where: the note of the failure is cleared when an older copy
    starts a service, so every send tries the binary again; an old note holds it
    back for good; or `--restart` obeys the hold."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    broken = copies("unrunnable", stamped("later"))
    make_unrunnable(broken)
    vault = world.project("alpha")
    serve(world, vault, old)
    serve(world, vault, broken)
    first = read_failure_note(world)

    hand_over(world)
    running = serve(world, vault, old)
    after = serve(world, vault, broken)

    assert after["pid"] == running["pid"] and read_failure_note(world)["id"] == first["id"]

    write_failure_note(world, {**first, "at": first["at"] - 3601})
    serve(world, vault, broken)

    assert read_failure_note(world)["id"] != first["id"], "no new try after an hour"
    assert reviewpost.is_alive(running["pid"])

    write_failure_note(world, {**first, "build": new.sha, "at": time.time()})
    held_back = serve(world, vault, new)

    assert held_back["pid"] == running["pid"], "the noted binary was tried within the hour"
    restarted = serve(world, vault, new, "--restart")
    assert restarted["pid"] != running["pid"] and image_sha(restarted["pid"]) == new.sha, restarted


# -- a machine record and a service written by hand -----------------------------

def write_machine(world, pid, port, **extra):
    """A machine record of a copy older than any build, with `extra` in it."""
    record = {"pid": pid, "port": port, "secret": SECRET, "protocol": 0,
              "stamp": {"commit": "0" * 40, "time": 1, "edited": ""}, **extra}
    (world.home / MACHINE_RECORD).write_text(json.dumps(record), encoding="utf-8")


def list_handed_on(world):
    """The vaults the machine record hands on, each as this system compares
    paths."""
    return {os.path.normcase(vault) for vault, _ in world.record().get("handover", [])}


def name_vaults(*vaults):
    return {os.path.normcase(str(vault.resolve())) for vault in vaults}


@pytest.fixture
def fakes():
    """`fakes(status)`: a fake service that proves `SECRET`."""
    made = []

    def make(status):
        made.append(FakeService(SECRET, status=status, ends=False))
        return made[-1]

    yield make
    for fake in made:
        fake.close()


@pytest.mark.parametrize("act", ["send", "restart"])
def test_the_start_lock_is_free_while_the_new_binary_is_tried(world, monkeypatch, fakes, act):
    """Adversarial where: the binary is run under the start lock, so a slow scan
    of it holds up the send of every other project."""
    write_machine(world, os.getpid(), fakes(503).port)
    held = []

    def check():
        held.append(is_lock_held(world.home / reviewmachine.LOCK_NAME))
        return "invented failure"

    monkeypatch.setattr(reviewmachine, "_check_copy", check)

    if act == "send":
        assert reviewmachine._reach_service()[0]["pid"] == os.getpid()
    else:
        assert reviewmachine.restart() == "invented failure"

    assert held == [False], held


@pytest.mark.parametrize("looks, ended", [([False, True], False), ([False, False], True)],
                         ids=["one look fails", "no look finds the binary"])
def test_one_failed_look_at_a_running_process_is_not_its_end(monkeypatch, looks, ended):
    """Adversarial where: a process image that cannot be read once makes a live
    service count as ended, and a second one is started."""
    seen = iter(looks)
    monkeypatch.setattr(reviewmachine, "_is_service_process", lambda pid: next(seen, looks[-1]))

    assert reviewmachine.wait_for_end(os.getpid(), True, 0.3) is ended


def test_the_record_is_read_when_the_first_read_meets_a_file_in_use(world, monkeypatch):
    """Adversarial where: a read that meets the record being replaced says there
    is no service, and a second one is started."""
    write_machine(world, os.getpid(), 40000)
    real, refused = Path.read_text, []

    def read_text(path, *args, **kwargs):
        if path.name == reviewmachine.RECORD_NAME and not refused:
            refused.append(path)
            raise PermissionError(13, "invented: the file is in use")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", read_text)

    record = reviewmachine._read_record()

    assert refused and record and record["pid"] == os.getpid(), record


@pytest.mark.parametrize("status", [403, 503])
def test_a_stop_refused_by_a_service_that_stays_says_it_did_not_answer(world, monkeypatch, capsys, fakes, status):
    """Adversarial where: the refusal of a service that changes hands is told as
    a wrong secret, or as a stop that was done."""
    vault = world.project("alpha")
    fake = fakes(status)
    reviewserve.write_info(vault, {"port": fake.port, "pid": os.getpid(), "secret": SECRET})
    monkeypatch.setattr(reviewmachine, "_is_service_process", lambda pid: True)
    monkeypatch.setattr(reviewserve, "STOP_SECONDS", 0.3)

    code = reviewserve.stop_running(vault)

    said = capsys.readouterr()
    assert code == 1 and "did not answer" in said.err, (code, said.out, said.err)
    assert "did not accept" not in said.err


# -- a stop of a project that is only listed ------------------------------------

def test_a_stop_with_no_service_takes_the_project_off_the_list(world):
    """Adversarial where: nothing answers for a listed project, the stop says
    that nothing runs, and the next start serves it; or the stop drops the other
    projects from the list."""
    vault, other = world.project("alpha"), world.project("beta")
    write_machine(world, finished_pid(), 40000,
                  handover=[[str(vault.resolve()), 40001], [str(other.resolve()), 40002]])

    assert reviewserve.stop_running(vault) == 0

    assert list_handed_on(world) == name_vaults(other)


def test_a_stop_of_a_listed_project_that_cannot_be_attached_says_it_waits(world, capsys, fakes):
    """Adversarial where: the service answers the attach 503 and the stop exits
    0, though the project is served later."""
    vault = world.project("alpha")
    write_machine(world, os.getpid(), fakes(503).port, handover=[[str(vault.resolve()), 40001]])

    code = reviewserve.stop_running(vault)

    said = capsys.readouterr().err
    assert code == 1 and "still waits for the review service" in said, (code, said)
    assert list_handed_on(world) == name_vaults(vault)


def test_a_stop_of_a_listed_project_that_another_service_holds_stops_that_one(world, monkeypatch, fakes):
    """Adversarial where: the attach is answered 409 and the stop reports on the
    machine's service while the service that holds the project runs on."""
    vault = world.project("alpha")
    write_machine(world, os.getpid(), fakes(409).port, handover=[[str(vault.resolve()), 40001]])
    holder = fakes(200)
    reviewserve.write_info(vault, {"port": holder.port, "pid": os.getpid(), "secret": SECRET})
    monkeypatch.setattr(reviewserve, "STOP_SECONDS", 0.3)

    assert reviewmachine.stop_listed(vault) == 0

    assert holder.posts == ["/stop"], holder.posts


def test_a_stop_of_a_listed_project_attaches_it_and_stops_it(world, current):
    """Adversarial where: the running service has not attached a listed project
    yet, the stop finds no service of its own, and the project is served
    later."""
    vault = world.project("beta")
    serve(world, world.project("alpha"), current)
    port = free_start_port(1)
    reviewserve.write_info(vault, {"port": port, "pid": finished_pid(), "secret": SECRET})
    change_record(world, lambda record: record.setdefault("handover", []).append([str(vault.resolve()), port]))

    done = world.run(vault, "--serve", "--stop", script=current.script)

    assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
    assert not wait_until(lambda: proves(port, SECRET), 2), "the stopped project is served"
    assert wait_until(lambda: not (list_handed_on(world) & name_vaults(vault)), 2), world.record()


# -- the list the next service reads --------------------------------------------

@pytest.mark.parametrize("handovers", [1, 2], ids=["one handover", "a second before it was attached"])
def test_an_away_folder_is_served_again_and_a_moved_project_is_dropped(world, current, handovers):
    """Adversarial where: the folder above a project is away at the handover and
    the project is dropped for good, at once or at a second handover; or a
    project whose own folder was moved is kept and served when it returns."""
    away, moved = world.project("disk/alpha"), world.project("kept/beta")
    other = world.project("gamma")
    mine, gone = serve(world, away, current), serve(world, moved, current)
    serve(world, other, current)
    listed = name_vaults(away, other)
    moves = [(world.base / "disk", world.base / "disk.away"),
             (world.base / "kept" / "beta", world.base / "kept" / "beta.moved")]
    hand_over(world)
    for here, there in moves:
        here.rename(there)
    try:
        for _ in range(handovers - 1):
            serve(world, other, current)
            hand_over(world)
        serve(world, other, current)
        assert wait_until(lambda: list_handed_on(world) == listed, 8), (list_handed_on(world), listed)
    finally:
        for here, there in moves:
            there.rename(here)

    assert wait_until(lambda: is_served(mine), 20), f"port {mine['port']} is not served after the folder came back"
    assert read_address(away) == (mine["port"], mine["secret"])
    assert not proves(gone["port"], gone["secret"]), "the moved project came back"


def test_a_project_stopped_after_a_client_attached_it_stays_stopped(world, current):
    """Adversarial where: a client attaches a project that the service still
    waits to attach, the wait is not given up, and its next try serves the
    project again after the stop."""
    vault, other = world.project("disk/alpha"), world.project("beta")
    mine = serve(world, vault, current)
    serve(world, other, current)
    disk, there = world.base / "disk", world.base / "disk.away"
    hand_over(world)
    disk.rename(there)
    try:
        serve(world, other, current)
        # The tries come 1, 3 and 7 s after the start.
        time.sleep(3.5)
    finally:
        there.rename(disk)

    serve(world, vault, current)
    serve(world, vault, current, "--stop")

    assert not wait_until(lambda: proves(mine["port"], mine["secret"]), 6), "the stopped project is served again"
    assert not (list_handed_on(world) & name_vaults(vault)), world.record()


def test_a_killed_service_loses_no_project_and_brings_back_no_stopped_one(world, current):
    """Adversarial where: the record names the projects only at a handover, so a
    killed service takes them with it, or a stop is written too late and the
    next service serves the project again."""
    vaults = [world.project(name) for name in ("alpha", "beta", "gamma", "stopped")]
    infos = [serve(world, vault, current) for vault in vaults]
    time.sleep(0.5)
    serve(world, vaults[-1], current, "--stop")

    end(world.record()["pid"])
    serve(world, vaults[0], current)

    for vault, info in zip(vaults[:-1], infos[:-1]):
        assert wait_until(lambda: is_served(info), 5), f"{vault.parent.name} is not served on {info['port']}"
        assert read_address(vault) == (info["port"], info["secret"])
    assert not wait_until(lambda: proves(infos[-1]["port"], infos[-1]["secret"]), 2), "a stopped project came back"


def test_a_service_that_can_attach_none_of_its_list_ends_after_the_release_time(world):
    """Adversarial where: an inherited project that cannot be attached keeps a
    service with no project running, and listed, for ever."""
    write_machine(world, finished_pid(), 40000,
                  handover=[[str(world.base / "nowhere" / "project" / ".compass"), 40001]])

    info = servicectl.start_service(world.home, ["--idle-release-seconds", "1"])

    assert wait_until(lambda: not world.record().get("handover"), 8), world.record()
    assert wait_until(lambda: info["pid"] not in list_services(world.base), 8), "the service stays"
