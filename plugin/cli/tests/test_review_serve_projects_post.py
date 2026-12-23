"""The review service binary with many projects, at the branches its code has.

The service is driven as in `test_review_serve_projects.py`, whose `World`
starts it on scratch projects and a scratch Compass home.

Adversarial themes: a known project's attach that answers 200 and leaves the
command line with no service to reach; a port record the Rust writer keeps
otherwise than the Python writers; a process left with no project; an attach
that waits on its thread while the loop stops, releases or reads more; a
path, a body or a header at the edge of what the code takes.
"""

import json
import shutil
import socket
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

import reviewpost
import reviewserve
from tests.test_review_serve import ask_challenge, build_call, post_call, wait_port_closed
from tests.test_review_serve_projects import (
    PORT_LOCK,
    PORT_RECORD,
    Project,
    is_service,
    proves,
    read_status,
    template,  # noqa: F401  (fixture)
    wait_until,
    world,  # noqa: F401  (fixture)
)

# The largest bodies the service takes.
ATTACH_BODY = 64 * 1024
STOP_BODY = 4096


def encode_vault(vault):
    return json.dumps({"vault": str(vault)}).encode("utf-8")


def make_request(port, method, path, headers, body=b""):
    """The bytes of one request, its header lines as `(name, value)` pairs in the
    order given."""
    head = [f"{method} {path} HTTP/1.1"] + [f"{name}: {value}" for name, value in headers]
    if body:
        head.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(head) + "\r\n\r\n").encode("utf-8") + body


def make_attach_request(world, vault):
    """The bytes of a proved `POST /attach` of `vault` on the main port."""
    record = world.read_record()
    port = record["port"]
    body, proof = build_call(port, record["secret"], "attach", encode_vault(vault), ask_challenge(port))
    headers = [("Host", f"127.0.0.1:{port}"), ("Origin", f"http://127.0.0.1:{port}"), *proof.items()]
    return make_request(port, "POST", "/attach", headers, body)


def read_until_closed(sock, needle=None, count=1, seconds=10.0):
    """What `sock` receives until `needle` came `count` times, it closed, or the
    time passed."""
    received = b""
    deadline = time.monotonic() + seconds
    while needle is None or received.count(needle) < count:
        left = deadline - time.monotonic()
        if left <= 0:
            break
        sock.settimeout(left)
        try:
            chunk = sock.recv(65536)
        except (TimeoutError, ConnectionError):
            break
        if not chunk:
            break
        received += chunk
    return received


def send_raw(port, data):
    """The status of the first answer to the bytes `data`, or None."""
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(data)
        answer = read_until_closed(sock, b"\r\n\r\n")
    return int(answer.split()[1]) if answer.startswith(b"HTTP/1.1 ") else None


# -- what an attach leaves behind ---------------------------------------------

def test_an_attach_of_a_known_project_leaves_a_serve_json_that_reaches_it(world):
    """Adversarial where: a known project whose `serve.json` was written over by
    another whole one (another port, secret or both) is answered 200 and the
    file is left, so the command line reaches no service and `servicectl.py
    attach` fails for as long as the process runs."""
    project = world.start(world.project())
    port, secret = project.port, project.secret
    rows = {
        "another port": (world.first_port + 30, secret),
        "another secret": (port, "o" * 43),
        "both": (world.first_port + 31, "o" * 43),
    }
    failed = {}
    for name, (other_port, other_secret) in rows.items():
        project.write_info(other_port, other_secret)
        status = world.attach_call(project.vault)
        reached = reviewserve.probe_service(reviewserve.read_info(project.vault))
        if status == 200 and not reached:
            failed[name] = "200, and no service proves the secret of serve.json"
        done = world.ctl("attach", str(project.vault))
        if done.returncode:
            failed[name + ", servicectl"] = done.stderr.strip()
        project.write_info(port, secret)
    assert failed == {}


def test_the_port_record_drops_a_deleted_project_as_the_python_writer_does(world):
    """Adversarial where: the service keeps the entry of a project whose
    `.compass` is deleted, so the record only grows and the port of a project
    that is gone stays reserved; `reviewserve.reserve_port` drops both."""
    world.start(world.project())
    gone = world.attach(world.project(bare=True))
    gone_port, gone_key = gone.port, str(gone.vault.resolve())
    assert world.stop(gone) == 200
    assert wait_port_closed(gone_port, 5)
    shutil.rmtree(gone.vault)
    assert reviewserve.is_known_gone(gone_key)
    # A project whose whole drive or parent is away is not known to be gone.
    away_key = str(world.base / "away" / "p" / ".compass")
    held = world.read_ports()
    held[away_key] = world.first_port + 30
    (world.home / PORT_RECORD).write_text(json.dumps(held), encoding="utf-8")

    newcomer = world.attach(world.project(bare=True))

    after = world.read_ports()
    assert away_key in after, "the entry of a project that is only away was dropped"
    assert (gone_key in after, newcomer.port) == (False, gone_port), (sorted(after), newcomer.port)


def test_a_copied_project_folder_gets_a_secret_of_its_own(world):
    """Adversarial where: the secret in a copied `serve.json` is taken for the
    copy while its source is served, so two projects share one secret and a
    call proved for one is taken on the other's port."""
    source = world.start(world.project())
    folder = world.base / "copy-of-p00"
    shutil.copytree(source.folder, folder)
    copy = Project(folder, source.rid)
    world.projects.append(copy)
    world.attach(copy)
    assert copy.port != source.port
    shared = copy.secret == source.secret
    status = post_call(copy.port, source.secret, "stop", {})[0]
    assert (shared, status) == (False, 403), "the source's secret releases the copy"


def test_a_project_folder_removed_while_attached_is_released_or_written_again(world):
    """Adversarial where: a project whose files went away while it is served
    ends the process, cannot be stopped, has its folder made again by a refused
    attach, or comes back with another port or secret."""
    keeper = world.start(world.project())
    project = world.attach(world.project(bare=True))
    port, secret = project.port, project.secret

    shutil.rmtree(project.vault / "tmp")
    assert world.attach_call(project.vault) == 200
    assert (project.port, project.secret) == (port, secret), "a removed serve.json came back otherwise"
    assert project.answers()

    shutil.rmtree(project.vault)
    assert world.attach_call(project.vault) != 200
    assert not project.vault.exists(), "a refused attach made the folder again"
    assert proves(port, secret) and keeper.answers()
    assert post_call(port, secret, "stop", {})[0] == 200
    assert wait_port_closed(port, 5)

    pid = world.read_record()["pid"]
    last_port, last_secret = keeper.port, keeper.secret
    shutil.rmtree(keeper.vault)
    assert post_call(last_port, last_secret, "stop", {})[0] == 200
    assert wait_until(lambda: not reviewpost.is_alive(pid), 10), "the deleted project keeps the process"


# -- the process with no project ----------------------------------------------

def test_a_service_whose_only_attach_failed_does_not_stay(world):
    """Adversarial where: the process ends only on a release, so a service
    started for a vault that cannot be attached serves no project and runs
    until the machine stops."""
    done = world.ctl("attach", str(world.base / "nothing" / ".compass"))
    assert done.returncode != 0, done.stdout
    pid = world.read_record()["pid"]
    assert wait_until(lambda: not is_service(pid), 10), "a service with no project is still running"


def test_an_attach_half_sent_when_the_last_project_stops_is_answered(world):
    """Adversarial where: the release of the last project closes the connections
    of the main port with a request half read, so the caller gets neither an
    attach nor a refusal."""
    first = world.start(world.project())
    target = world.project()
    data = make_attach_request(world, target.vault)
    with socket.create_connection(("127.0.0.1", world.read_record()["port"]), timeout=10) as sock:
        sock.sendall(data[:-10])
        time.sleep(0.3)
        assert world.stop(first) == 200
        time.sleep(0.3)
        try:
            sock.sendall(data[-10:])
        except ConnectionError:
            pass
        answer = read_until_closed(sock, b"\r\n\r\n", seconds=5)
    assert answer.startswith(b"HTTP/1.1 "), f"the attach got no answer: {answer!r}"


@pytest.mark.parametrize("queued", ["another project", "the released project again"])
def test_a_stop_of_the_last_project_does_not_end_the_process_over_a_waiting_attach(world, queued):
    """Adversarial where: the process ends on its last release while an attach
    waits on the attaching thread, or the released project's queued attach is
    answered 200 from the table it has left."""
    first = world.start(world.project())
    pid = world.read_record()["pid"]
    other = world.project()
    with ThreadPoolExecutor(2) as pool:
        with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
            waiting = [pool.submit(world.attach_call, other.vault)]
            time.sleep(0.5)
            if queued == "the released project again":
                waiting.append(pool.submit(world.attach_call, first.vault))
                time.sleep(0.5)
            assert world.stop(first) == 200
            time.sleep(1.5)
            assert not waiting[0].done() and is_service(pid), "the process ended over a waiting attach"
        assert [call.result(20) for call in waiting] == [200] * len(waiting)
    assert is_service(pid) and other.answers()
    if queued == "the released project again":
        assert first.answers(), "answered 200 for a project that is not served"


# -- the attach that waits ----------------------------------------------------

def test_an_attach_is_answered_after_the_lock_wait_when_python_keeps_the_lock(world):
    """Adversarial where: a port record that cannot be locked fails the attach or
    holds it for as long as the holder lives, or is written without the lock."""
    world.start(world.project())
    project = world.project()
    with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
        before = (world.home / PORT_RECORD).read_bytes()
        began = time.monotonic()
        assert world.attach_call(project.vault) == 200
        waited = time.monotonic() - began
        assert (world.home / PORT_RECORD).read_bytes() == before, "written while Python held the lock"
    assert 4 < waited < 12, waited
    assert project.answers()


def test_a_connection_that_waits_for_its_attach_keeps_its_order_and_may_leave(world):
    """Adversarial where: a request sent behind a waiting attach is answered
    first or lost, a client that shut its sending side gets no answer, or one
    that left ends the process or the attaching thread."""
    first = world.start(world.project())
    main = world.read_record()["port"]
    piped, halved, left = world.project(), world.project(), world.project()
    ping = make_request(main, "GET", "/ping", [("Host", f"127.0.0.1:{main}")])
    socks = [socket.create_connection(("127.0.0.1", main), timeout=10) for _ in range(3)]
    try:
        requests = [make_attach_request(world, project.vault) for project in (left, piped, halved)]
        with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
            socks[2].sendall(requests[0])
            time.sleep(0.3)
            socks[0].sendall(requests[1])
            socks[1].sendall(requests[2])
            time.sleep(0.3)
            socks[2].close()
            socks[0].sendall(ping)
            socks[1].shutdown(socket.SHUT_WR)
            assert read_until_closed(socks[0], seconds=0.7) == b"", "answered before the attach"
            assert first.answers()
        answers = read_until_closed(socks[0], b'"compass-review"')
        halved_answer = read_until_closed(socks[1], b'"attached"')
    finally:
        for sock in socks:
            sock.close()
    attached, ping_at = answers.find(b'{"attached": true}'), answers.find(b'"compass-review"')
    assert 0 <= attached < ping_at, answers
    assert b'{"attached": true}' in halved_answer, halved_answer
    for project in (left, piped, halved):
        assert wait_until(lambda: project.serve_json.exists() and project.answers(), 5), project.folder.name


def test_requests_never_finished_hold_up_no_attach(world):
    """Adversarial where: the loop waits for the rest of one request, so a client
    that sends part of a head or a length with no body blocks every attach and
    stop."""
    first = world.start(world.project())
    main = world.read_record()["port"]
    partial = (b"P", b"POST /attach HTTP/1.1\r\nHost: x", f"POST /attach HTTP/1.1\r\nHost: 127.0.0.1:{main}\r\n"
               "Content-Length: 500\r\n\r\n{".encode("ascii"))
    socks = []
    try:
        for port in (main, first.port):
            for data in partial * 5:
                sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                sock.sendall(data)
                socks.append(sock)
        began = time.monotonic()
        project = world.attach(world.project())
        assert world.stop(project) == 200 and first.answers()
        assert time.monotonic() - began < 5
    finally:
        for sock in socks:
            sock.close()


def test_attaches_sent_together_give_each_project_one_port_of_its_own(world):
    """Adversarial where: attaches that arrive together share a port, bind two for
    one project, lose an entry of the port record or are left unanswered."""
    first = world.start(world.project())
    projects = [world.project() for _ in range(20)]
    go = threading.Barrier(40)

    def attach(project):
        go.wait(20)
        return world.attach_call(project.vault)

    with ThreadPoolExecutor(40) as pool:
        codes = list(pool.map(attach, projects * 2))
    assert codes == [200] * 40
    everyone = [first, *projects]
    ports = [project.port for project in everyone]
    assert len(set(ports)) == len(ports) and len({project.secret for project in everyone}) == len(ports)
    assert all(project.answers() for project in everyone)
    assert [world.read_recorded_port(project.vault) for project in everyone] == ports
    assert world.find_listeners() == {*ports, world.read_record()["port"]}


def test_a_stop_and_an_attach_of_one_project_at_once_leave_it_whole(world):
    """Adversarial where: a release between the attaching thread's look at the
    table and the loop's answer leaves a project in the table with no listener,
    or a listener with no project, so it can never be attached again."""
    keeper = world.start(world.project())
    project = world.project()
    world.attach(project)

    def stop(port, secret, go):
        data, headers = build_call(port, secret, "stop", {}, ask_challenge(port))
        go.wait(10)
        try:
            return read_status(port, "POST", "/stop", body=data, headers=headers)
        except OSError:
            return None

    def attach(go):
        data = make_attach_request(world, project.vault)
        main = world.read_record()["port"]
        go.wait(10)
        return send_raw(main, data)

    with ThreadPoolExecutor(2) as pool:
        for turn in range(30):
            go = threading.Barrier(2)
            stopped = pool.submit(stop, project.port, project.secret, go)
            attached = pool.submit(attach, go)
            assert (stopped.result(20), attached.result(20)) == (200, 200), turn
            assert world.attach_call(project.vault) == 200, turn
            assert project.answers() and keeper.answers(), turn
    assert world.find_listeners() == {world.read_record()["port"], keeper.port, project.port}


# -- the edges of a request ---------------------------------------------------

def test_only_the_two_names_of_the_port_pass_as_host_and_origin(world):
    """Adversarial where: the Host or Origin check takes another spelling of the
    address (a trailing dot, a padded port, a path, a second line) or refuses a
    letter case `reviewserve.check_host_and_origin` takes."""
    project = world.start(world.project())
    port, secret = project.port, project.secret
    hosts = {
        "lower": ([f"localhost:{port}"], 200),
        "mixed case": ([f"LocalHost:{port}"], 200),
        "a trailing dot": ([f"localhost.:{port}"], 403),
        "an address with a trailing dot": ([f"127.0.0.1.:{port}"], 403),
        "a padded port": ([f"127.0.0.1:0{port}"], 403),
        "no port": (["127.0.0.1"], 403),
        "a short address": ([f"127.1:{port}"], 403),
        "IPv6": ([f"[::1]:{port}"], 403),
        "a user part": ([f"a@127.0.0.1:{port}"], 403),
        "a list": ([f"127.0.0.1:{port}, evil.example"], 403),
        "the same line twice": ([f"127.0.0.1:{port}"] * 2, 403),
    }
    got = {name: send_raw(port, make_request(port, "GET", "/ping", [("Host", value) for value in values]))
           for name, (values, _) in hosts.items()}
    assert got == {name: status for name, (_, status) in hosts.items()}

    own = f"http://127.0.0.1:{port}"
    origins = {
        "a trailing slash": ([own + "/"], 403),
        "https": ([f"https://127.0.0.1:{port}"], 403),
        "no scheme": ([f"127.0.0.1:{port}"], 403),
        "a trailing dot": ([f"http://localhost.:{port}"], 403),
        "the same line twice": ([own, own], 403),
        "a foreign second line": ([own, "http://evil.example"], 403),
        "upper case": ([f"HTTP://LOCALHOST:{port}"], 200),
    }
    got = {}
    for name, (values, _) in origins.items():
        body, proof = build_call(port, secret, "stop", b"{}", ask_challenge(port))
        headers = [("Host", f"127.0.0.1:{port}"), *[("Origin", value) for value in values], *proof.items()]
        got[name] = send_raw(port, make_request(port, "POST", "/stop", headers, body))
    assert got == {name: status for name, (_, status) in origins.items()}


def test_a_challenge_is_taken_only_as_its_own_port_handed_it_out(world):
    """Adversarial where: the service spends a challenge another port handed out,
    or one with a changed digit (a later deadline), a changed case or a
    changed length."""
    first, second = world.serve(2)
    port, secret = second.port, second.secret
    real, spare = ask_challenge(port), ask_challenge(port)

    def flip(text, at):
        return text[:at] + ("1" if text[at] != "1" else "2") + text[at + 1:]

    rows = {
        "handed out by another project's port": ask_challenge(first.port),
        "handed out by the main port": ask_challenge(world.read_record()["port"]),
        "a later deadline": flip(real, 36),
        "a changed random part": flip(real, 0),
        "a changed signature": flip(real, len(real) - 1),
        "the signature of another": real[:48] + spare[48:],
        "upper case": real.upper(),
        "one digit short": real[:-1],
        "one digit long": real + "0",
    }
    got = {}
    for name, challenge in rows.items():
        data, headers = build_call(port, secret, "stop", {}, challenge)
        got[name] = read_status(port, "POST", "/stop", body=data, headers=headers)
    assert got == dict.fromkeys(rows, 403)
    data, headers = build_call(port, secret, "stop", {}, real)
    assert read_status(port, "POST", "/stop", body=data, headers=headers) == 200


def test_a_body_is_taken_up_to_its_limit_and_no_further(world):
    """Adversarial where: the limit of `/attach` or `/stop` is off by one, or a
    body over it is acted on."""
    first = world.start(world.project())
    at, over = world.project(), world.project()
    got = {}
    for name, project, size in (("attach at the limit", at, ATTACH_BODY), ("attach over", over, ATTACH_BODY + 1)):
        got[name] = world.attach_body(encode_vault(project.vault).ljust(size))[0]
    for name, size in (("stop over", STOP_BODY + 1), ("stop at the limit", STOP_BODY)):
        got[name] = post_call(at.port, at.secret, "stop", b"{}".ljust(size))[0]
    assert got == {"attach at the limit": 200, "attach over": 403, "stop over": 403, "stop at the limit": 200}
    assert not over.serve_json.exists() and first.answers()


def test_a_vault_no_file_system_takes_is_refused_and_the_next_attach_works(world):
    """Adversarial where: a path the system calls cannot take (a `NUL`, a lone
    surrogate, a great length, no drive) or a deeply nested body ends the
    attaching thread or the loop, or is resolved against the Compass home."""
    first = world.start(world.project())
    pid = world.read_record()["pid"]
    (world.home / "inside").mkdir()
    base = str(world.base)
    rows = {
        "empty": encode_vault(""),
        "a dot": encode_vault("."),
        "relative to the Compass home": encode_vault("inside"),
        "a NUL": json.dumps({"vault": base + "\0x"}).encode("ascii"),
        "a lone surrogate": json.dumps({"vault": base + "\\\ud800"}).encode("ascii"),
        "a very long path": encode_vault(base + "/a" * 20000),
        "a file": encode_vault(first.serve_json),
        "deeply nested lists": b'{"vault": ' + b"[" * 30000 + b"]" * 30000 + b"}",
        "not UTF-8": b'{"vault": "\xff"}',
    }
    got = {name: world.attach_body(body)[0] for name, body in rows.items()}
    assert [name for name, status in got.items() if status not in (400, 404, 500)] == [], got
    assert not (world.home / "inside" / "tmp").exists()
    later = world.attach(world.project())
    assert later.answers() and first.answers() and world.read_record()["pid"] == pid


def test_a_vault_named_outside_ascii_is_one_project_however_the_body_spells_it(world):
    """Adversarial where: an escaped pair of surrogates and the same character
    written as UTF-8 name two folders, or the service writes a port record key
    the Python writers would not look up."""
    world.start(world.project())
    failed = []
    for name in ("projeto ção", "日本語", "smile \U0001F600", "a'b & {c}, [d] %41+#"):
        vault = world.base / name / ".compass"
        vault.mkdir(parents=True)
        project = Project(vault.parent, "")
        world.projects.append(project)
        for escaped in (True, False):
            body = json.dumps({"vault": str(vault)}, ensure_ascii=escaped).encode("utf-8")
            status = world.attach_body(body)[0]
            if status != 200:
                failed.append((name, escaped, status))
        if not (project.answers() and world.read_recorded_port(vault) == project.port):
            failed.append((name, "not reached or not recorded"))
    assert failed == []
    assert len(world.find_listeners()) == 2 + 4


def test_a_write_of_the_port_record_keeps_every_other_entry_as_python_reads_it(world):
    """Adversarial where: the service rewrites the record from its own reading of
    it (differential against `json.loads`): a key or a value holding quotes,
    braces, colons, escapes or characters outside ASCII is cut, changed or
    dropped, or a number Python reads makes the whole record unreadable."""
    world.start(world.project())
    away = str(world.base / "away")
    values = {
        "plain": 4000,
        "ção 😀": 4001,
        'a "quoted" \\ name': 4002,
        "braces {}[],: ": 4003,
        "tab\tline\nsep\u2028": 4004,
        "lone \udcff": 4005,
        "a value that holds text": 'x": 9, "y\\',
        "a nested value": {"a": [1, {"b": "}],"}], "c": {}},
        "a great number": 10 ** 30,
        "a float": -1.5e300,
        "not a number": float("nan"),
        "no bound": float("-inf"),
        "nothing": None,
        "true": True,
    }
    held = {f"{away}/{name}/.compass": value for name, value in values.items()}
    for mark, separators, ascii_only in (("", (",", ":"), True), ("\ufeff", (" ,\r\n\t", " :\n "), False)):
        entries = {key: value for key, value in held.items() if ascii_only or "lone" not in key}
        text = mark + json.dumps(entries, separators=separators, ensure_ascii=ascii_only)
        (world.home / PORT_RECORD).write_bytes(text.encode("utf-8"))
        project = world.attach(world.project())
        after = world.read_ports()
        assert after.pop(str(project.vault.resolve()), None) == project.port
        assert json.dumps(after, sort_keys=True) == json.dumps(entries, sort_keys=True)
    assert list(world.home.glob("*.unreadable")) == []


# -- connections the service ends ---------------------------------------------

def make_ping(port, method="GET"):
    return make_request(port, method, "/ping", [("Host", f"127.0.0.1:{port}")])


def is_closed(sock, seconds=0.5):
    """Whether the service closed `sock`, on which no answer is unread."""
    sock.settimeout(seconds)
    try:
        return sock.recv(65536) == b""
    except TimeoutError:
        return False
    except ConnectionError:
        return True


def test_a_release_that_leaves_projects_answers_503_to_a_request_not_yet_whole(world):
    """Adversarial where: a release that is not the last drops a half-read
    request with no answer, sends a body to a `HEAD`, answers an idle
    connection, or ends a request of a project that stays."""
    kept, released = world.serve(2)
    ports = {"half": released.port, "head": released.port, "idle": released.port, "other": kept.port}
    socks = {name: socket.create_connection(("127.0.0.1", port), timeout=10) for name, port in ports.items()}
    try:
        socks["half"].sendall(make_ping(released.port)[:-4])
        socks["head"].sendall(make_ping(released.port, "HEAD")[:-4])
        socks["other"].sendall(make_ping(kept.port)[:-4])
        time.sleep(0.3)
        assert world.stop(released) == 200
        half = read_until_closed(socks["half"], seconds=5)
        head = read_until_closed(socks["head"], seconds=5)
        assert is_closed(socks["idle"], 5), "an idle connection of the released project stayed open"
        socks["other"].sendall(make_ping(kept.port)[-4:])
        other = read_until_closed(socks["other"], b'"compass-review"', seconds=5)
    finally:
        for sock in socks.values():
            sock.close()
    assert half.startswith(b"HTTP/1.1 503 ") and half.endswith(b"\r\n\r\nthe project was released"), half
    assert head.startswith(b"HTTP/1.1 503 ") and head.endswith(b"\r\n\r\n"), head
    assert other.startswith(b"HTTP/1.1 200 "), other
    assert kept.answers()


def test_a_connection_is_closed_30_s_into_a_request_that_is_not_whole(world):
    """Adversarial where: a connection that sends nothing, part of a request, or
    part of a second one is held for ever, is closed early, or an answered
    connection that sends nothing more is closed with them."""
    project = world.start(world.project())
    port, main = project.port, world.read_record()["port"]
    rows = {"silent": port, "silent on the main port": main, "part of a request": port,
            "part of a second request": port, "idle after an answer": port}
    socks = {}
    try:
        began = time.monotonic()
        for name, to in rows.items():
            socks[name] = socket.create_connection(("127.0.0.1", to), timeout=10)
        socks["part of a request"].sendall(make_ping(port)[:-4])
        for name in ("part of a second request", "idle after an answer"):
            socks[name].sendall(make_ping(port))
            assert b"compass-review" in read_until_closed(socks[name], b'"compass-review"'), name
        socks["part of a second request"].sendall(make_ping(port)[:-4])

        time.sleep(max(0, began + 26 - time.monotonic()))
        early = [name for name, sock in socks.items() if is_closed(sock, 0.1)]
        assert early == [], "closed before the time"
        time.sleep(max(0, began + 34 - time.monotonic()))
        closed = [name for name, sock in socks.items() if is_closed(sock, 0.1)]
        assert closed == [name for name in rows if name != "idle after an answer"]
        socks["idle after an answer"].sendall(make_ping(port))
        again = read_until_closed(socks["idle after an answer"], b'"compass-review"', seconds=5)
        assert again.startswith(b"HTTP/1.1 200 "), again
    finally:
        for sock in socks.values():
            sock.close()
