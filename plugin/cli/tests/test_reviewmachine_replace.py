"""A newer copy of Compass takes the place of the machine's review service, and
the rules that keep a project with one service.

The contract these tests call, beside `reviewmachine.start`:

- `build.py --host --stamp COMMIT:TIME[:EDITED]` compiles the binary of this
  system with that code stamp in place of the checkout's: COMMIT is 40 hex
  digits, TIME and EDITED are whole seconds since the epoch, and without
  `:EDITED` the sources count as committed. It exits 0 and prints the binary's
  whole path as `--host` does, `--version` of that binary shows the three
  values, and the tree's `service/bin/` stays as it is. A later build may
  overwrite the printed path, so a test copies the binary at once.
- A client knows its own copy from its `service/bin/manifest.json` entry
  (`protocol`, `stamp: {commit, time, edited}`, `edited` "" for committed
  sources) and the running service from the same two fields of the machine
  record. The later of two stamps of one commit time is the one with the later
  `edited`, and "" is before every edit.
- `POST /handover` on the main port, body `{}`, proved with the machine secret
  as `/attach` is (the proof names `handover`): 200, and 403 for any proof,
  Origin or challenge that `/attach` would refuse.
- `compass review --serve --restart` and `--serve --stop --all` exit 0.

The stamped binaries are built once for each hash of the sources and kept under
`service/target/test-stamps/`. The tests of the service's own rules run the
build of the sources as they are. Every copy of Compass is an install in a
scratch folder with one of these binaries, on a scratch Compass home and
scratch ports, with invented vaults.

Adversarial themes: a stamp compared by the wrong field; two copies that
replace each other in turn; a replace that loses a project, its port or a
project's later owner; a handover any local program can call; a kill that
reaches another process; an attach that writes over another live service, or
for a client that has left.
"""

import hashlib
import json
import os
import shutil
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
from tests.test_review_serve import free_start_port, http_request, token_for  # noqa: E402
from tests.test_review_serve_projects import is_taken, proves, read_image, wait_until  # noqa: E402
from tests.test_reviewmachine import (  # noqa: E402,F401
    CLIENT_SECONDS,
    MACHINE_RECORD,
    NO_WINDOW,
    REPO,
    FakeService,
    end,
    finished_pid,
    install_current,
    is_python,
    list_services,
    world,
)

servicebin = servicectl.servicebin
SECRET = "s" * 43
EXE = "compass-review-service" + (".exe" if sys.platform == "win32" else "")

# `(commit, time, edited)`. The later commit's hash sorts before the earlier
# one's, and no time is that of a real build.
STAMPS = {
    "base": ("c" * 40, 1_600_000_000, None),
    "edited": ("c" * 40, 1_600_000_000, 1_600_000_500),
    "later": ("1" * 40, 1_650_000_000, None),
    "older_edited": ("f" * 40, 1_550_000_000, 1_900_000_000),
}
STAMPED = servicebin.SERVICE / "target" / "test-stamps"
_stamped = {}


# -- binaries and copies of Compass -------------------------------------------

def read_version(binary):
    """`(protocol, stamp)` as `--version` of `binary` prints them."""
    done = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=30,
                          creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr
    fields = dict(line.split(" ", 1) for line in done.stdout.strip().split("\n")[1:])
    commit, at = fields["commit"].split()
    edited = fields.get("edited")
    return int(fields["protocol"]), {"commit": commit, "time": int(at), "edited": int(edited) if edited else ""}


def build_with_stamp(name):
    commit, at, edited = STAMPS[name]
    wanted = {"commit": commit, "time": at, "edited": edited or ""}
    kept = STAMPED / f"{servicebin.compute_source_hash()[:16]}-{name}" / EXE
    if not kept.is_file():
        spec = f"{commit}:{at}" + (f":{edited}" if edited else "")
        done = subprocess.run([sys.executable, str(servicebin.BUILD_PY), "--host", "--stamp", spec], cwd=str(REPO),
                              capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=servicebin.BUILD_SECONDS)
        if done.returncode:
            pytest.fail(f"build.py --host --stamp {spec} exited {done.returncode}: {done.stderr[-2000:]}",
                        pytrace=False)
        found = servicebin.find_printed_binaries(done.stdout)
        if not found or read_version(found[-1])[1] != wanted:
            pytest.fail(f"build.py --host --stamp {spec} gave no binary with that stamp:\n{done.stdout}",
                        pytrace=False)
        kept.parent.mkdir(parents=True, exist_ok=True)
        staged = kept.with_name(f"{kept.name}.{os.getpid()}.tmp")
        shutil.copy2(found[-1], staged)
        os.replace(staged, kept)
    assert read_version(kept)[1] == wanted, kept
    return kept


def stamped(name):
    """The binary with the stamp `STAMPS[name]`; a build that failed fails every
    later caller with the same reason."""
    if name not in _stamped:
        try:
            _stamped[name] = (build_with_stamp(name), None)
        except pytest.fail.Exception as failure:
            _stamped[name] = (None, str(failure.msg))
    binary, failure = _stamped[name]
    if failure:
        pytest.fail(failure, pytrace=False)
    return binary


class Copy:
    """An install of this checkout in `folder` that carries `binary`."""

    def __init__(self, folder, binary, extra=b"", change=None):
        self.script = install_current(folder, with_build=False)
        self.bin = folder / "plugin" / "service" / "bin"
        self.put(binary, extra, change)

    def put(self, binary, extra=b"", change=None):
        """Write `binary`, followed by `extra`, and its manifest; `change` edits
        the manifest's entry."""
        target, reason = reviewmachine.find_target()
        assert target, reason
        name = reviewmachine.find_build_file(target)
        data = binary.read_bytes() + extra
        (self.bin / name).parent.mkdir(parents=True, exist_ok=True)
        (self.bin / name).write_bytes(data)
        (self.bin / name).chmod(0o755)
        protocol, stamp = read_version(binary)
        self.sha = hashlib.sha256(data).hexdigest()
        entry = {"file": name, "size": len(data), "sha256": self.sha, "protocol": protocol, "stamp": stamp}
        if change:
            change(entry)
        (self.bin / "manifest.json").write_text(json.dumps({target: entry}), encoding="utf-8")

    def set_newest_files(self):
        later = time.time() + 10 * 365 * 24 * 3600
        for path in self.bin.rglob("*"):
            os.utime(path, (later, later))


@pytest.fixture(scope="module")
def copies(tmp_path_factory):
    """`copies(label, binary, ...)`: one unchanging install for each label."""
    base = tmp_path_factory.mktemp("copies")
    held = {}

    def get(label, binary, **options):
        if label not in held:
            held[label] = Copy(base / label, binary, **options)
        return held[label]

    return get


@pytest.fixture
def current(copies):
    """An install with the build of the sources as they are."""
    return copies("current", servicebin.build_host_binary())


# -- services, projects and calls ---------------------------------------------

def serve(world, vault, copy, *words):
    """`compass review --serve <words>` of `copy` in the project of `vault`,
    which exits 0; the project's `serve.json`."""
    done = world.run(vault, "--serve", *words, script=copy.script)
    assert done.returncode == 0, (words, done.returncode, done.stdout, done.stderr)
    return reviewserve.read_info(vault)


def image_sha(pid):
    """The name of the code home copy the process `pid` runs from."""
    return Path(read_image(pid)).parent.name


def is_served(info):
    return info is not None and proves(info["port"], info["secret"])


def read_address(vault):
    info = reviewserve.read_info(vault)
    return info and (info["port"], info["secret"])


def main_info(world):
    record = world.record()
    return {"pid": record["pid"], "port": record["port"], "secret": record["secret"]}


def change_record(world, change):
    record = world.record()
    change(record)
    (world.home / MACHINE_RECORD).write_text(json.dumps(record), encoding="utf-8")


def attach_status(info, vault, seconds=20):
    """The status a proved `POST /attach` of `vault` is answered with, or
    None."""
    challenge = reviewserve.ask_service_challenge(info)
    answer = challenge and reviewserve.post_call(info, "attach", {"vault": str(vault)}, challenge, seconds)
    return answer[0] if answer else None


def hand_over(world):
    """A proved `POST /handover` to the recorded service, which then ends."""
    info = main_info(world)
    challenge = reviewserve.ask_service_challenge(info)
    assert challenge, "the recorded service gives no challenge"
    answer = reviewserve.post_call(info, "handover", {}, challenge, 10)
    assert answer is not None and answer[0] == 200, f"POST /handover was answered {answer}"
    assert wait_until(lambda: not reviewpost.is_alive(info["pid"]), 5), "the service stayed after its handover"


def build_headers(info, challenge, secret=None, name="attach", body=b"{}"):
    """The headers that prove one `POST /<name>` of `body` to the port of
    `info`."""
    return {"Content-Type": "application/json", reviewpost.CHALLENGE_HEADER: challenge,
            reviewpost.PROOF_HEADER: reviewpost.prove_call(secret or info["secret"], name, info["port"], challenge,
                                                           body)}


def send_attach_and_stay(info, vault):
    """The socket of a proved `POST /attach` whose answer is not read."""
    body = json.dumps({"vault": str(vault)}).encode("utf-8")
    challenge = reviewserve.ask_service_challenge(info)
    assert challenge
    port = info["port"]
    lines = ["POST /attach HTTP/1.1", f"Host: 127.0.0.1:{port}", f"Origin: http://127.0.0.1:{port}",
             f"Content-Length: {len(body)}"]
    lines += [f"{name}: {value}" for name, value in build_headers(info, challenge, body=body).items()]
    client = socket.create_connection(("127.0.0.1", port), timeout=5)
    client.sendall("\r\n".join([*lines, "", ""]).encode("ascii") + body)
    return client


def open_page(info):
    """A live request a tab holds open on the project of `info`."""
    port = info["port"]
    path = f"/r/held/{token_for(info['secret'], 'held')}/live?page=abcdefgh1234"
    client = socket.create_connection(("127.0.0.1", port), timeout=5)
    client.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
    client.settimeout(0.5)
    try:
        answered = client.recv(100)
    except TimeoutError:
        return client
    client.close()
    pytest.fail(f"the live request was not held open: {answered!r}")


def is_closed_by_service(client):
    client.settimeout(5)
    try:
        while client.recv(4096):
            pass
    except TimeoutError:
        return False
    except ConnectionError:
        pass
    finally:
        client.close()
    return True


def list_taken(world, count=12):
    """The ports that are held among the first `count` a project can be
    given."""
    return {port for port in range(world.first_port, world.first_port + count) if is_taken(port)}


def start_elsewhere(world):
    """A service of another Compass home, which runs a binary of the same
    name."""
    home = world.base / "elsewhere"
    home.mkdir()
    return servicectl.start_service(home, [])


# -- which copy takes over ----------------------------------------------------

def test_a_client_replaces_the_service_only_when_its_copy_is_later(world, monkeypatch, copies):
    """Adversarial where: the client should replace on a higher protocol, or the
    same protocol and a later commit time or a later edit of one commit; a
    comparison by hash, binary, file time or edit time alone, or of a stamp it
    cannot read, replaces where it should not or keeps where it should not."""
    def binary(name):
        return copies(name, stamped(name))

    base, later, edited = binary("base"), binary("later"), binary("edited")
    rebuilt = copies("base_rebuilt", stamped("base"), extra=b"" if sys.platform == "darwin" else b"\0rebuilt")
    touched = copies("base_touched", stamped("base"))
    older = copies("older_edited", stamped("older_edited"))
    touched.set_newest_files()
    older.set_newest_files()
    no_stamp = copies("no_stamp", stamped("later"), change=lambda entry: entry.pop("stamp"))
    bad_time = copies("bad_time", stamped("later"), change=lambda entry: entry["stamp"].update(time="soon"))

    def protocol(step):
        return lambda record: record.update(protocol=record["protocol"] + step)

    def other_commit(record):
        record["stamp"]["commit"] = "2" * 40

    rows = [
        ("a later commit", base, later, None, "replaced"),
        ("an earlier commit whose files are the newest", later, touched, None, "kept"),
        ("an equal stamp in another binary", base, rebuilt, None, "kept"),
        ("the same commit time, another commit", base, rebuilt, other_commit, "kept"),
        ("edits of the service's commit", base, edited, None, "replaced"),
        ("the committed source of a service built with edits", edited, base, None, "kept"),
        ("an older commit with edits newer than the service's commit", later, older, None, "kept"),
        ("a later commit than a service built with edits", edited, later, None, "replaced"),
        ("a higher protocol and an earlier commit", later, base, protocol(-1), "replaced"),
        ("a lower protocol and a later commit", base, later, protocol(1), "kept"),
        ("a manifest with no stamp", base, no_stamp, None, "kept"),
        ("a stamp whose time is no number", base, bad_time, None, "kept"),
    ]
    wrong = {}
    for number, (case, running, client, change, expected) in enumerate(rows):
        world.home = world.base / f"home{number}"
        world.home.mkdir()
        monkeypatch.setenv("COMPASS_HOME", str(world.home))
        first, second = world.project(f"a{number}"), world.project(f"b{number}")
        old = serve(world, first, running)
        assert image_sha(old["pid"]) == running.sha, case
        if change:
            change_record(world, change)

        done = world.run(second, "--serve", script=client.script)

        new = reviewserve.read_info(second)
        services = list_services(world.base)
        if done.returncode == 0 and new and reviewpost.is_alive(old["pid"]) and new["pid"] == old["pid"] \
                and services == [old["pid"]]:
            got = "kept"
        elif (done.returncode == 0 and new and not reviewpost.is_alive(old["pid"]) and services == [new["pid"]]
              and image_sha(new["pid"]) == client.sha and read_address(first) == (old["port"], old["secret"])
              and is_served(reviewserve.read_info(first))):
            got = "replaced"
        else:
            got = (f"exit {done.returncode}, services {services}, old {old['pid']}, "
                   f"new {new and new['pid']}: {done.stderr.strip()[-200:]}")
        if got != expected:
            wrong[case] = got
        for pid in list_services(world.base):
            end(pid)

    assert wrong == {}


def test_ten_attaches_that_alternate_between_two_copies_replace_once(world, copies):
    """Adversarial where: two installed copies should not replace each other in
    turn; only the first attach of the later copy changes the service."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    first, second = world.project("alpha"), world.project("beta")
    pids, addresses = [], {}

    for number in range(10):
        vault, copy = (first, old) if number % 2 == 0 else (second, new)
        info = serve(world, vault, copy)
        pids.append(info["pid"])
        addresses.setdefault(vault, (info["port"], info["secret"]))

    assert sum(before != after for before, after in zip(pids, pids[1:])) == 1, pids
    assert list_services(world.base) == [pids[-1]] and image_sha(pids[-1]) == new.sha
    assert {vault: read_address(vault) for vault in addresses} == addresses
    assert all(is_served(reviewserve.read_info(vault)) for vault in addresses)


def test_newer_clients_that_start_at_once_leave_one_newer_service(world, copies):
    """Adversarial where: several newer clients that each find the old service
    should not hand over one another's new service or start two, and the
    project the old service held should come through."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    held = world.project("alpha")
    before = serve(world, held, old)
    vaults = [world.project(f"p{number}") for number in range(5)]
    clients = [subprocess.Popen([sys.executable, str(new.script), "review", "--serve"], cwd=vault.parent,
                                env=world.env(vault.parent), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, creationflags=NO_WINDOW) for vault in vaults]
    try:
        results = [(client.communicate(timeout=CLIENT_SECONDS), client.returncode) for client in clients]
    finally:
        for client in clients:
            if client.poll() is None:
                client.kill()
                client.wait(30)

    assert [code for _, code in results] == [0] * 5, [err[-400:] for (_, err), code in results if code][:2]
    infos = [reviewserve.read_info(vault) for vault in (held, *vaults)]
    services = list_services(world.base)
    assert len(services) == 1 and services[0] != before["pid"], (services, before["pid"])
    assert image_sha(services[0]) == new.sha
    assert {info["pid"] for info in infos} == set(services)
    assert read_address(held) == (before["port"], before["secret"])
    assert len({info["port"] for info in infos}) == 6 and all(is_served(info) for info in infos)


# -- what a replace keeps -----------------------------------------------------

def test_after_an_update_the_next_command_replaces_the_service_and_keeps_each_address(world):
    """Adversarial where: an install updated in place should change nothing by
    itself; the next command's replace should bring every attached project back
    on its port, whatever its folder is called and with a tab open, and no
    project that was stopped."""
    copy = Copy(world.base / "install", stamped("base"))
    vaults = [world.project(name) for name in ("alpha", "projeto a\u00e7\u00e3o \U0001F331", "100% #1 & a=b")]
    stopped = world.project("stopped")
    before = [serve(world, vault, copy) for vault in vaults]
    gone = serve(world, stopped, copy)
    serve(world, stopped, copy, "--stop")
    assert wait_until(lambda: not is_taken(gone["port"]), 10)
    old_pid = before[0]["pid"]
    tab = open_page(before[0])

    copy.put(stamped("later"))
    assert not wait_until(lambda: not reviewpost.is_alive(old_pid), 2.0), "the service ended with no command"
    fourth = serve(world, world.project("delta"), copy)

    assert fourth["pid"] != old_pid and not reviewpost.is_alive(old_pid), (old_pid, fourth)
    assert list_services(world.base) == [fourth["pid"]]
    assert image_sha(fourth["pid"]) == copy.sha and world.record()["pid"] == fourth["pid"]
    assert is_closed_by_service(tab), "the open tab's request was left open"
    for vault, info in zip(vaults, before):
        assert wait_until(lambda: is_served(info), 5), f"{vault.parent.name} is not served on port {info['port']}"
        assert read_address(vault) == (info["port"], info["secret"])
    assert not is_taken(gone["port"]), "a stopped project came back"
    assert is_served(fourth)


def test_a_replace_leaves_a_project_another_service_took(world, copies):
    """Adversarial where: the list the old service hands on names a project that
    a Python service has since taken; the new copy should not serve it beside
    that service."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    taken, kept = world.project("alpha"), world.project("beta")
    machine_taken, machine_kept = serve(world, taken, old), serve(world, kept, old)
    reviewserve.info_path(taken).unlink()
    taker = reviewserve.start_detached(taken, reviewserve.default_port())
    world.pids.add(taker["pid"])

    after = serve(world, kept, new)

    assert after["pid"] != machine_kept["pid"] and image_sha(after["pid"]) == new.sha, after
    assert read_address(kept) == (machine_kept["port"], machine_kept["secret"]) and is_served(after)
    assert wait_until(lambda: not proves(machine_taken["port"], machine_taken["secret"]), 5), "both serve"
    assert reviewserve.read_info(taken) == taker and is_served(taker)


def test_restart_replaces_the_service_with_the_callers_copy(world, copies):
    """Adversarial where: `--restart` should not compare stamps, so an older copy
    and an equal one take over too, and it should end the machine's service
    alone."""
    old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    first, second, python = world.project("alpha"), world.project("beta"), world.project("gamma")
    before = [serve(world, vault, new) for vault in (first, second)]
    assert world.run(python, "--serve", "--detach", switch=None).returncode == 0
    theirs = reviewserve.read_info(python)
    other = start_elsewhere(world)

    older = serve(world, first, old, "--restart")

    assert older["pid"] != before[0]["pid"] and not reviewpost.is_alive(before[0]["pid"])
    assert image_sha(older["pid"]) == old.sha

    again = serve(world, first, old, "--restart")

    assert again["pid"] != older["pid"] and not reviewpost.is_alive(older["pid"])
    assert sorted(list_services(world.base)) == sorted([again["pid"], other["pid"]])
    for vault, info in zip((first, second), before):
        assert wait_until(lambda: is_served(info), 5), f"{vault.parent.name} is not served on port {info['port']}"
        assert read_address(vault) == (info["port"], info["secret"])
    assert reviewserve.read_info(python) == theirs and is_served(theirs)
    assert reviewpost.is_alive(other["pid"])


def test_a_stop_reaches_its_target_only_and_replaces_nothing(world, current):
    """Adversarial where: `--stop` from a copy newer than the service should not
    replace it first, `--stop --all` should end the whole service from a project
    that was never attached, and neither should end another process."""
    first, second = world.project("alpha"), world.project("beta")
    python, outside = world.project("gamma"), world.project("delta")
    one, two = serve(world, first, current), serve(world, second, current)
    assert world.run(python, "--serve", "--detach", switch=None).returncode == 0
    theirs = reviewserve.read_info(python)
    other = start_elsewhere(world)
    change_record(world, lambda record: record.update(protocol=record["protocol"] - 1))

    serve(world, first, current, "--stop")

    assert wait_until(lambda: not is_taken(one["port"]), 10)
    assert reviewpost.is_alive(two["pid"]) and is_served(two)
    assert sorted(list_services(world.base)) == sorted([two["pid"], other["pid"]])

    serve(world, outside, current, "--stop", "--all")

    assert wait_until(lambda: not reviewpost.is_alive(two["pid"]), 10), "the service still runs"
    assert not is_taken(two["port"])
    assert reviewserve.read_info(python) == theirs and is_served(theirs)
    assert reviewserve.read_info(outside) is None
    assert list_services(world.base) == [other["pid"]]

    serve(world, outside, current, "--stop", "--all")

    assert list_services(world.base) == [other["pid"]], "a stop started a service"


# -- the handover -------------------------------------------------------------

def test_only_a_proved_handover_on_the_main_port_ends_the_service(world, current):
    """Adversarial where: any local program, a page of another origin or the
    holder of one project's secret should not be able to end the service of
    every project."""
    first, second = world.project("alpha"), world.project("beta")
    one, two = serve(world, first, current), serve(world, second, current)
    main = main_info(world)

    def challenge(info=main):
        return reviewserve.ask_service_challenge(info)

    def post(headers, port=main["port"], **options):
        return http_request(port, "POST", "/handover", body=b"{}", headers=headers, **options)[0]

    def proved(**fields):
        return build_headers(main, challenge(), name="handover", **fields)

    spent = challenge()
    assert reviewserve.post_call(main, "attach", {"vault": str(first)}, spent, 10)[0] == 200
    got = {
        "no proof": post({}),
        "a project's secret": post(proved(secret=one["secret"])),
        "the proof of another call": post(build_headers(main, challenge(), name="attach")),
        "a spent challenge": post(build_headers(main, spent, name="handover")),
        "a foreign origin": post(proved(), origin="http://127.0.0.1:1"),
        "no origin": post(proved(), origin=None),
    }
    on_project = post(build_headers(one, challenge(one), name="handover"), port=one["port"])

    assert got == dict.fromkeys(got, 403)
    assert on_project >= 400, on_project
    assert reviewpost.is_alive(main["pid"]) and is_served(one) and is_served(two)

    hand_over(world)

    assert not any(is_taken(port) for port in (main["port"], one["port"], two["port"]))


def test_the_next_start_after_a_handover_serves_every_listed_project(world, current):
    """Adversarial where: the old service should write its projects and ports
    down and end with a tab open, and the new copy should serve them all, also
    when one folder has gone since, which it should not make again."""
    vaults = [world.project(name) for name in ("alpha", "beta", "gamma")]
    asked, other, moved = [serve(world, vault, current) for vault in vaults]
    tab = open_page(other)

    hand_over(world)

    assert is_closed_by_service(tab)
    vaults[2].parent.rename(world.base / "moved")
    again = serve(world, vaults[0], current)
    assert again["pid"] != asked["pid"] and read_address(vaults[0]) == (asked["port"], asked["secret"])
    assert wait_until(lambda: is_served(other), 5), "a project the old service held is not served"
    assert read_address(vaults[1]) == (other["port"], other["secret"])
    assert not vaults[2].parent.exists()
    assert not is_taken(moved["port"])
    assert list_services(world.base) == [again["pid"]]


def test_a_handover_waits_for_the_attach_in_flight(world, current):
    """Adversarial where: a handover that arrives while an attach works should
    not drop that call or leave its project out of the list."""
    first, slow = world.project("alpha"), world.project("beta")
    serve(world, first, current)
    main = main_info(world)
    port = free_start_port(1)
    holder = reviewserve.open_listener(port)
    reviewserve.write_info(slow, {"port": port, "pid": finished_pid(), "secret": SECRET})
    answers = []
    caller = threading.Thread(target=lambda: answers.append(attach_status(main, slow)), daemon=True)
    try:
        caller.start()
        time.sleep(0.5)
        assert caller.is_alive(), answers
        hand_over(world)
        caller.join(20)

        assert answers == [200]
        attached = reviewserve.read_info(slow)
        assert attached["port"] != port
        serve(world, first, current)
        assert wait_until(lambda: is_served(attached), 5), "the project attached during the handover is not served"
    finally:
        holder.close()


def test_the_new_copy_waits_for_a_port_the_old_process_still_holds(world, current):
    """Adversarial where: a port that is let go 1 s after the new copy starts
    should still be the project's, not the next free one."""
    first, second = world.project("alpha"), world.project("beta")
    one, two = serve(world, first, current), serve(world, second, current)
    hand_over(world)
    holder = reviewserve.open_listener(two["port"])
    results = []
    client = threading.Thread(target=lambda: results.append(world.run(first, "--serve", script=current.script)),
                              daemon=True)
    try:
        client.start()
        assert wait_until(lambda: any(pid != one["pid"] for pid in list_services(world.base)), 30)
        time.sleep(1.0)
    finally:
        holder.close()
    client.join(60)

    assert results and results[0].returncode == 0, results
    assert wait_until(lambda: is_served(two), 5), f"port {two['port']} is not served: {read_address(second)}"
    assert read_address(second) == (two["port"], two["secret"])
    assert read_address(first) == (one["port"], one["secret"])


def test_a_service_that_does_not_end_is_stopped_by_its_recorded_id_alone(world, current):
    """Adversarial where: a service that answers the handover and stays should be
    ended after 5 s by the process id in the record, not sooner, and not by the
    name its binary shares with another service."""
    first, second = world.project("alpha"), world.project("beta")
    old = serve(world, first, current)
    other = start_elsewhere(world)
    fake = FakeService(world.record()["secret"], status=200, ends=True)
    change_record(world, lambda record: record.update(port=fake.port, protocol=record["protocol"] - 1))
    try:
        begun = time.monotonic()
        new = serve(world, second, current)
        took = time.monotonic() - begun
    finally:
        fake.close()

    assert fake.posts[:1] == ["/handover"], fake.posts
    assert not reviewpost.is_alive(old["pid"]), "the old service still runs"
    assert reviewpost.is_alive(other["pid"]), "another service was stopped"
    assert new["pid"] not in (old["pid"], other["pid"]) and is_served(new)
    assert 4.5 <= took < 30, f"{took:.1f} s"


# -- one project, one service -------------------------------------------------

def test_an_attach_answers_409_only_when_another_live_service_proves_the_secret(world, current):
    """Adversarial where: the attach should read `serve.json` again before it
    writes it, and refuse only for a port it does not serve that proves this
    project's secret, writing nothing and keeping no port."""
    kept = world.project("kept")
    held = serve(world, kept, current)
    main = main_info(world)
    fakes, holders, got, traces = [], [], {}, {}

    def fake_service(proof_with):
        fakes.append(FakeService(proof_with, ends=False))
        return fakes[-1].port

    def hold():
        port = free_start_port(1)
        holders.append(reviewserve.open_listener(port))
        return port

    def name(vault, port, secret=SECRET):
        reviewserve.write_info(vault, {"port": port, "pid": os.getpid(), "secret": secret})

    def read_written(vault):
        ports = world.home / reviewserve.PORTS_NAME
        return (reviewserve.info_path(vault).read_bytes(), ports.read_bytes() if ports.is_file() else b"",
                list_taken(world))

    def refused(case, vault):
        before = read_written(vault)
        got[case] = attach_status(main, vault)
        traces[case] = [what for what, was, now in zip(("serve.json", "the port record", "the ports held"),
                                                       before, read_written(vault)) if was != now]

    def attached(case, vault):
        status = attach_status(main, vault)
        served = status == 200 and is_served(reviewserve.read_info(vault))
        got[case] = "served" if served else status

    try:
        live = world.project("live")
        assert world.run(live, "--serve", "--detach", switch=None).returncode == 0
        refused("a live Python service proves the secret", live)

        during = world.project("during")
        name(during, hold())
        caller = threading.Thread(target=attached, args=("a service takes it while the attach works", during),
                                  daemon=True)
        caller.start()
        time.sleep(0.5)
        assert caller.is_alive(), got
        name(during, fake_service(SECRET))
        written = reviewserve.info_path(during).read_bytes()
        caller.join(30)
        traces["a service takes it while the attach works"] = (
            [] if reviewserve.info_path(during).read_bytes() == written else ["serve.json"])

        for case, port in (("a port that proves another secret", fake_service("z" * 43)),
                           ("a port that answers with no proof", fake_service(None)),
                           ("a port that never answers", hold())):
            vault = world.project(case.replace(" ", "-"))
            name(vault, port)
            attached(case, vault)

        copied = world.project("copied")
        name(copied, held["port"], held["secret"])
        attached("a copied folder names a port this service serves", copied)
    finally:
        for fake in fakes:
            fake.close()
        for holder in holders:
            holder.close()

    expected = dict.fromkeys(got, "served")
    expected.update({"a live Python service proves the secret": 409,
                     "a service takes it while the attach works": 409})
    assert got == expected
    assert traces == dict.fromkeys(traces, []), traces
    assert is_served(held)


def test_an_attach_whose_client_closed_keeps_no_project(world, current):
    """Adversarial where: a client that closed its connection in the ordinary way
    while the attach worked should leave `serve.json` as it was, or absent, and
    no listener or table entry behind."""
    kept = world.project("kept")
    held = serve(world, kept, current)
    main = main_info(world)
    holders, got = [], {}
    existing, fresh = world.project("existing"), world.project("fresh")

    def hold():
        port = free_start_port(1)
        holders.append(reviewserve.open_listener(port))
        return port

    def read(vault):
        path = reviewserve.info_path(vault)
        return path.read_bytes() if path.is_file() else None

    reviewserve.write_info(existing, {"port": hold(), "pid": finished_pid(), "secret": SECRET})
    reviewserve.reserve_port(fresh, hold())
    try:
        for case, vault in (("a project with a serve.json", existing), ("a project with none", fresh)):
            before = read(vault)
            client = send_attach_and_stay(main, vault)
            time.sleep(0.5)
            assert read(vault) == before, f"{case}: the attach ended before the client left"
            client.close()
            wrote = wait_until(lambda: read(vault) != before, 4.0)
            got[case] = "serve.json written" if wrote else "left alone"

        assert got == dict.fromkeys(got, "left alone")
        assert list_taken(world) == {held["port"]}
        assert attach_status(main, fresh) == 200 and is_served(reviewserve.read_info(fresh))
    finally:
        for holder in holders:
            holder.close()


def test_the_release_timer_releases_a_project_another_service_took(world):
    """Adversarial where: a project with an open review is not released by age of
    idleness, so only a look at `serve.json` when the timer fires ends the second
    service of a project that another live service took; a dead process takes
    nothing."""
    info = servicectl.start_service(world.home, ["--idle-release-seconds", "1"])
    dead, kept, taken = [world.project(name) for name in ("alpha", "beta", "gamma")]
    for vault in (dead, kept, taken):
        review = reviewlib.review_dir(vault)
        review.mkdir(parents=True)
        (review / "open.request.json").write_text("{", encoding="utf-8")
        assert attach_status(info, vault) == 200
    served = {vault: reviewserve.read_info(vault) for vault in (dead, kept, taken)}
    reviewserve.write_info(dead, {**served[dead], "pid": finished_pid(), "port": free_start_port(1)})
    reviewserve.info_path(taken).unlink()
    taker = reviewserve.start_detached(taken, reviewserve.default_port())
    world.pids.add(taker["pid"])

    old = served[taken]
    assert wait_until(lambda: not proves(old["port"], old["secret"]), 8), "the machine service serves it on"
    assert reviewserve.read_info(taken) == taker and is_served(taker)
    assert not wait_until(lambda: not (is_served(served[dead]) and is_served(served[kept])), 2.5)
