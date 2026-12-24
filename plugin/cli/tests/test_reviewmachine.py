"""The machine's one review service, as a client finds, starts and attaches to
it with `reviewmachine.start(vault)` and `compass review`.

Every test runs the binary that the plugin carries, from a scratch Compass home,
on a scratch main port named by `COMPASS_REVIEW_HOME_PORT`, with invented
vaults.

Adversarial themes: a client that trusts a record without a proof; two clients
that each start a service; a start lock let go before the pid record is written;
an attach lost to a service that is ending; a client that waits on a dead port
or leaves a silent binary running; a send that fails where no build fits or the
attach is refused; two services for one project; a test run that reaches the
machine's own ports.
"""

import hashlib
import http.server
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tarfile
import threading
import time
import types
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import proctree  # noqa: E402
import reviewmachine  # noqa: E402
import reviewpost  # noqa: E402
import reviewprojects  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_serve import (  # noqa: E402
    DECK_PAGE,
    free_start_port,
    http_request,
    kill_pid,
    port_open,
    token_for,
)
from tests.test_review_serve_projects import (  # noqa: E402
    is_taken,
    mark_served_by,
    proves,
    read_image,
    wait_until,
)

REPO = Path(__file__).resolve().parents[3]
CLI = REPO / "plugin" / "cli"
COMPASS = CLI / "compass"
BENCH = REPO / "bench" / "review-machine"
# The release whose clients know no machine service.
RELEASE = "356a413f7d"
MACHINE_RECORD = "review-service.json"
START_LOCK = "review-service.lock"
HOME_PORT_VARIABLE = "COMPASS_REVIEW_HOME_PORT"
SWITCH = "COMPASS_REVIEW_SERVICE"
OWNER_PORTS = range(8760, 8970)
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
RECORD_REL = "specs/SPEC-001-x.md"
PAGE_REL = "specs/SPEC-001-x.html"
CLIENT_SECONDS = 90


# -- processes ----------------------------------------------------------------

def list_processes():
    if sys.platform == "win32":
        return list(proctree.process_table() or {})
    done = subprocess.run(["ps", "-eo", "pid="], capture_output=True, text=True, timeout=30)
    return [int(line) for line in done.stdout.split()]


def is_inside(path, folder):
    try:
        return bool(path) and Path(path).resolve().is_relative_to(Path(folder).resolve())
    except (OSError, ValueError):
        return False


def is_rust_service(pid):
    return (isinstance(pid, int) and pid > 0 and reviewpost.is_alive(pid)
            and Path(read_image(pid)).name.startswith("compass-review-service"))


def is_python(pid):
    return (isinstance(pid, int) and pid > 0 and pid != os.getpid() and reviewpost.is_alive(pid)
            and Path(read_image(pid)).name.lower().startswith("python"))


def list_services(folder):
    """The pids of the review service processes whose binary lies in `folder`."""
    return [pid for pid in list_processes()
            if is_inside(read_image(pid), folder) and Path(read_image(pid)).name.startswith("compass-review-service")]


def end(pid):
    kill_pid(pid)
    wait_until(lambda: not reviewpost.is_alive(pid), 10)


def is_lock_held(path):
    handle = os.open(path, os.O_CREAT | os.O_RDWR)
    try:
        try:
            reviewserve.take_file_lock(handle)
        except OSError:
            return True
        reviewserve.free_file_lock(handle)
        return False
    finally:
        os.close(handle)


# -- projects and clients -----------------------------------------------------

class World:
    """Invented projects, a scratch Compass home and scratch ports."""

    def __init__(self, base, monkeypatch):
        self.base = base
        self.home = base / "home"
        self.home.mkdir()
        self.launches = base / "launches.txt"
        self.pids = set()
        self.folders = []
        # Two free ports below the main port, for a main port that is taken.
        self.main_port = free_start_port(3) + 2
        first = free_start_port(12)
        while abs(first - self.main_port) < 250:
            first = free_start_port(12)
        self.first_port = first
        monkeypatch.setenv("COMPASS_HOME", str(self.home))
        monkeypatch.setenv(HOME_PORT_VARIABLE, str(self.main_port))
        monkeypatch.setenv("COMPASS_REVIEW_PORT", str(self.first_port))
        monkeypatch.setenv(SWITCH, "rust")
        monkeypatch.setenv("COMPASS_OBSIDIAN_CONFIG", str(base / "obsidian.json"))
        monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
        guarded = reviewserve.spawn_service

        def spawn(argv, *args, **kwargs):
            words = [str(word) for word in argv]
            if "serve" in words and "--port" in words:
                port = int(words[words.index("--port") + 1])
                assert port not in OWNER_PORTS, f"a start asked for the machine's own port {port}"
            return guarded(argv, *args, **kwargs)

        monkeypatch.setattr(reviewserve, "spawn_service", spawn)

    def project(self, name):
        """A project with an empty vault."""
        folder = self.base / name
        (folder / ".compass").mkdir(parents=True)
        self.folders.append(folder)
        return folder / ".compass"

    def reviewed(self, name):
        """A committed project that shows its reviews in the browser, with a
        record and its page to send; the `.compass` folder."""
        vault = self.project(name)
        folder = vault.parent
        (vault / "specs").mkdir()
        (vault / "meta").mkdir()
        (vault / "meta" / "plugin.yaml").write_text("review_editor: web\n", encoding="utf-8")
        (vault / RECORD_REL).write_text("---\ntitle: x\n---\n\n# X\n", encoding="utf-8")
        page = re.sub(rb"<fieldset.*?</fieldset>", b"", DECK_PAGE.read_bytes(), flags=re.DOTALL)
        (vault / PAGE_REL).write_bytes(page)
        (folder / ".gitignore").write_text(".compass/tmp/\n.compass/.obsidian/\n", encoding="utf-8")
        for words in (["init", "-q"], ["config", "user.name", "Tester"],
                      ["config", "user.email", "tester@example.invalid"], ["config", "core.autocrlf", "false"],
                      ["add", "-A"], ["commit", "-q", "-m", "first"]):
            subprocess.run(["git", *words], cwd=folder, env=self.env(folder), check=True, capture_output=True,
                           timeout=60, creationflags=NO_WINDOW)
        return vault

    def env(self, folder, switch="rust"):
        (self.base / "gitconfig").touch()
        env = {**os.environ, "CLAUDE_PROJECT_DIR": str(folder), "GIT_CEILING_DIRECTORIES": str(self.base),
               "GIT_CONFIG_GLOBAL": str(self.base / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
               "COMPASS_NO_LAUNCH": str(self.launches)}
        if sys.platform != "win32":
            env["BROWSER"] = sys.executable
        env.pop(SWITCH, None)
        if switch is not None:
            env[SWITCH] = switch
        return env

    def run(self, vault, *words, script=COMPASS, switch="rust", seconds=CLIENT_SECONDS):
        """`compass review <words>` in the project of `vault`."""
        try:
            return subprocess.run([sys.executable, str(script), "review", *words], cwd=vault.parent,
                                  env=self.env(vault.parent, switch), capture_output=True, text=True,
                                  encoding="utf-8", errors="replace", timeout=seconds, creationflags=NO_WINDOW)
        except subprocess.TimeoutExpired:
            pytest.fail(f"compass review {' '.join(words)} did not end within {seconds} s")
        finally:
            self.note(vault)

    def send(self, vault, **options):
        """Send the record and page of `vault`; the review's id."""
        done = self.run(vault, str(vault / RECORD_REL), str(vault / PAGE_REL), "--no-wait", **options)
        assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
        found = re.search(r"^requested (\S+)", done.stdout, re.M)
        assert found, done.stdout
        return found.group(1)

    def note(self, vault):
        """Keep the process `serve.json` names, to end it after the test."""
        info = reviewserve.read_info(vault)
        if info is not None and is_python(info["pid"]) and port_open(info["port"]):
            self.pids.add(info["pid"])

    def start(self, vault):
        info = reviewmachine.start(vault)
        self.note(vault)
        return info

    def record(self):
        return json.loads((self.home / MACHINE_RECORD).read_text(encoding="utf-8"))

    def listed(self):
        """The keys of the projects in `projects.json`."""
        return set(json.loads((self.home / "projects.json").read_text(encoding="utf-8-sig"))["projects"])

    def month_log(self):
        files = sorted(self.home.glob("review-service-*.log"))
        assert all(re.fullmatch(r"review-service-\d{4}-\d{2}\.log", file.name) for file in files), files
        return "".join(file.read_text(encoding="utf-8", errors="replace") for file in files)

    def close(self):
        for folder in self.folders:
            self.note(folder / ".compass")
        for pid in self.pids:
            if is_python(pid):
                end(pid)
        for pid in list_services(self.base):
            end(pid)


@pytest.fixture
def world(tmp_path_factory, monkeypatch):
    world = World(tmp_path_factory.mktemp("machine"), monkeypatch)
    yield world
    world.close()


def check_served(world, vault, info):
    """`info` is the `serve.json` of `vault` and names a machine service that
    proves the project's secret."""
    assert info == reviewserve.read_info(vault), (info, reviewserve.read_info(vault))
    assert is_rust_service(info["pid"]), (info["pid"], read_image(info["pid"]))
    assert proves(info["port"], info["secret"])


def export_release(folder):
    """`plugin/cli` and `plugin/obsidian` of the release `RELEASE` in `folder`;
    the path of its `compass`."""
    done = subprocess.run(["git", "-C", str(REPO), "archive", "--format=tar", RELEASE, "plugin/cli",
                           "plugin/obsidian"], capture_output=True, timeout=120, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    folder.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(done.stdout)) as archive:
        archive.extractall(folder, filter="data")
    return folder / "plugin" / "cli" / "compass"


def install_current(folder, with_build):
    """This checkout's `plugin/cli` and `plugin/obsidian` in `folder`, over any
    files there, with the review service build of this system when
    `with_build`; `reviewserve.py` is written last. The path of its
    `compass`."""
    skip = shutil.ignore_patterns("tests", "__pycache__", "reviewserve.py")
    shutil.copytree(CLI, folder / "plugin" / "cli", ignore=skip, dirs_exist_ok=True)
    shutil.copytree(REPO / "plugin" / "obsidian", folder / "plugin" / "obsidian", dirs_exist_ok=True)
    if with_build:
        target, reason = reviewmachine.find_target()
        assert target, reason
        bin_folder = folder / "plugin" / "service" / "bin"
        shutil.copytree(reviewmachine.SERVICE_BIN / target, bin_folder / target, dirs_exist_ok=True)
        shutil.copy2(reviewmachine.SERVICE_BIN / "manifest.json", bin_folder / "manifest.json")
    shutil.copy2(CLI / "reviewserve.py", folder / "plugin" / "cli" / "reviewserve.py")
    return folder / "plugin" / "cli" / "compass"


class FakeService:
    """A program on a port of its own that a machine record names. `proof_with`
    is the secret its `/ping` proves, None for none. A `POST /attach` is
    answered `status`, or with `status` None its connection is closed with no
    answer. With `ends` the program proves nothing from the first attach on, as
    a service that is ending."""

    def __init__(self, proof_with, status=503, ends=True):
        self.proof_with = proof_with
        self.posts = []
        self.times = []
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def reply(self, status, body):
                data = json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                nonce = parse_qs(urlsplit(self.path).query).get("nonce", [""])[0]
                body = {"service": "compass-review"}
                if fake.proof_with is not None and nonce:
                    body.update(proof=reviewserve.ping_proof(fake.proof_with, nonce), challenge="c" * 32)
                self.reply(200, body)

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", 0)))
                fake.posts.append(self.path)
                fake.times.append(time.monotonic())
                if ends:
                    fake.proof_with = None
                if status is None:
                    self.close_connection = True
                else:
                    self.reply(status, {})

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def finished_pid():
    done = subprocess.Popen([sys.executable, "-c", "pass"], creationflags=NO_WINDOW)
    done.wait(30)
    return done.pid


def write_record(home, **fields):
    record = {"pid": os.getpid(), "port": 0, "secret": "s" * 43, "protocol": 1,
              "stamp": {"commit": "0" * 40, "time": 1798000000}, "started": time.time(), **fields}
    (home / MACHINE_RECORD).write_text(json.dumps(record), encoding="utf-8")


# -- start and attach ---------------------------------------------------------

def test_two_projects_share_one_service_run_from_the_code_home(world):
    """Adversarial where: a second project should attach to the running service,
    not start another, run a binary of the install, or return something other
    than its own `serve.json`."""
    first, second = world.project("alpha"), world.project("beta")

    one = world.start(first)
    check_served(world, first, one)
    two = world.start(second)
    check_served(world, second, two)

    assert (two["pid"], two["port"] != one["port"], two["secret"] != one["secret"]) == (one["pid"], True, True)
    assert list_services(world.base) == [one["pid"]]
    record = world.record()
    assert (record["pid"], record["port"]) == (one["pid"], world.main_port)
    assert proves(world.main_port, record["secret"])
    copy = Path(read_image(one["pid"])).parent
    assert is_inside(copy, world.home / "service"), copy
    assert (copy / "pids" / str(one["pid"])).is_file()
    assert {reviewprojects.key_of(v.parent.resolve()) for v in (first, second)} <= world.listed()


@pytest.mark.parametrize("case", ["dead_pid", "nothing_listens", "another_secret", "no_proof", "half_written",
                                  "no_secret"])
def test_a_record_that_proves_nothing_is_replaced(world, case):
    """Adversarial where: a machine record left by a dead or foreign program
    should lead to a new service, with no attach sent to the program it
    names."""
    fake = None
    if case in ("another_secret", "no_proof"):
        fake = FakeService("z" * 43 if case == "another_secret" else None)
        write_record(world.home, port=fake.port)
    elif case == "dead_pid":
        write_record(world.home, pid=finished_pid(), port=free_start_port(1))
    elif case == "nothing_listens":
        write_record(world.home, port=free_start_port(1))
    elif case == "half_written":
        (world.home / MACHINE_RECORD).write_text('{"pid": 4', encoding="utf-8")
    else:
        (world.home / MACHINE_RECORD).write_text(json.dumps({"pid": os.getpid(), "port": world.main_port}),
                                                 encoding="utf-8")
    vault = world.project("alpha")
    try:
        info = world.start(vault)
        check_served(world, vault, info)
        assert world.record()["pid"] == info["pid"]
        assert fake is None or fake.posts == []
    finally:
        if fake is not None:
            fake.close()


def test_a_killed_service_is_replaced_by_the_next_send_within_two_seconds(world):
    """Adversarial where: the record of a killed service should be told from its
    dead pid, not by waiting on its closed port, and the project keeps its
    address."""
    vault = world.project("alpha")
    one = world.start(vault)
    check_served(world, vault, one)
    end(one["pid"])

    begun = time.monotonic()
    two = world.start(vault)
    took = time.monotonic() - begun

    check_served(world, vault, two)
    assert two["pid"] != one["pid"]
    assert (two["port"], two["secret"]) == (one["port"], one["secret"])
    assert took < 2.0, f"{took:.2f} s"


@pytest.mark.parametrize("taken", [1, 2])
def test_a_taken_main_port_gives_the_next_free_port_below(world, taken):
    """Adversarial where: a main port held by another program should move the
    service down by one free port, and a later client should ask the port in the
    record, not the one in its environment."""
    holders = []
    for port in range(world.main_port, world.main_port - taken, -1):
        sock = socket.socket()
        if sys.platform == "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        sock.bind(("127.0.0.1", port))
        sock.listen(8)
        holders.append(sock)
    try:
        first, second = world.project("alpha"), world.project("beta")
        one = world.start(first)
        check_served(world, first, one)
        assert world.record()["port"] == world.main_port - taken
        two = world.start(second)
        assert two["pid"] == one["pid"]
        assert list_services(world.base) == [one["pid"]]
    finally:
        for sock in holders:
            sock.close()


def test_a_start_does_nothing_while_another_holds_the_start_lock(world):
    """Adversarial where: a client should wait for `review-service.lock` before
    it makes the code home, starts a process or writes a record."""
    vault = world.project("alpha")
    found = []
    client = threading.Thread(target=lambda: found.append(world.start(vault)), daemon=True)
    with reviewserve.hold_file_lock(world.home / START_LOCK, 5):
        client.start()
        client.join(2.0)
        assert client.is_alive(), found
        assert not (world.home / "service").exists()
        assert not (world.home / MACHINE_RECORD).exists()
    client.join(60)
    assert not client.is_alive() and found
    check_served(world, vault, found[0])


def test_the_start_lock_is_held_from_the_copy_to_the_pid_record(world, monkeypatch):
    """Adversarial where: the start lock let go before `<copy>/pids/<pid>` is
    written lets a client of another version remove the copy that was just
    started."""
    lock = world.home / START_LOCK
    services = os.path.normcase(str(world.home / "service"))
    seen, active = [], [True]

    def watch(event, args):
        if not active or event not in ("open", "os.rename"):
            return
        target = args[1] if event == "os.rename" else args[0]
        if not isinstance(target, (str, bytes, os.PathLike)):
            return
        path = os.path.normcase(os.path.abspath(os.fsdecode(target)))
        if not path.startswith(services + os.sep):
            return
        if event == "open" and not args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT):
            return
        parts = Path(path).parts
        if parts[-2] == "pids":
            seen.append(("pid record", is_lock_held(lock)))
        elif any(part.startswith(".new-") for part in parts):
            seen.append(("copy", is_lock_held(lock)))

    spawn = reviewserve.spawn_service

    def spawning(argv, *args, **kwargs):
        seen.append(("process", is_lock_held(lock)))
        return spawn(argv, *args, **kwargs)

    monkeypatch.setattr(reviewserve, "spawn_service", spawning)
    sys.addaudithook(watch)
    try:
        vault = world.project("alpha")
        info = world.start(vault)
    finally:
        active.clear()

    check_served(world, vault, info)
    assert {kind for kind, _ in seen} == {"copy", "process", "pid record"}, seen
    assert all(held for _, held in seen), seen
    assert not is_lock_held(lock)


CLIENT = """
import json, os, sys, time
sys.path.insert(0, sys.argv[1])
import reviewmachine
open(sys.argv[3] + ".ready", "w").close()
while not os.path.exists(sys.argv[4]):
    time.sleep(0.01)
print(json.dumps(reviewmachine.start(sys.argv[2])))
"""


def test_ten_clients_that_start_at_once_leave_one_service(world):
    """Adversarial where: ten processes that start together should make one
    service, and none of their projects should be lost from `projects.json`."""
    vaults = [world.project(f"p{n}") for n in range(10)]
    go = world.base / "go"
    clients = [subprocess.Popen([sys.executable, "-c", CLIENT, str(CLI), str(vault), str(world.base / f"c{n}"),
                                 str(go)], env=world.env(vault.parent), stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, text=True, creationflags=NO_WINDOW)
               for n, vault in enumerate(vaults)]
    try:
        assert wait_until(lambda: len(list(world.base.glob("c*.ready"))) == 10
                          or any(c.poll() is not None for c in clients), 60)
        go.touch()
        results = [(client.communicate(timeout=CLIENT_SECONDS), client.returncode) for client in clients]
    finally:
        for client in clients:
            if client.poll() is None:
                client.kill()
                client.wait(30)

    assert [code for _, code in results] == [0] * 10, [err[-400:] for (_, err), code in results if code][:2]
    infos = [json.loads(out.splitlines()[-1]) for (out, _), _ in results]
    pids = {info["pid"] for info in infos}
    assert len(pids) == 1, pids
    assert list_services(world.base) == list(pids)
    assert len({info["port"] for info in infos}) == 10
    assert all(proves(info["port"], info["secret"]) for info in infos)
    assert {reviewprojects.key_of(v.parent.resolve()) for v in vaults} <= world.listed()


def test_an_attach_that_meets_an_ending_service_is_sent_again(world):
    """Adversarial where: a 503 from a service that is ending should not be
    handed to the caller as a failed send."""
    secret = "m" * 43
    fake = FakeService(secret)
    try:
        write_record(world.home, port=fake.port, secret=secret)
        vault = world.project("alpha")
        info = world.start(vault)
    finally:
        fake.close()

    assert fake.posts[:1] == ["/attach"], fake.posts
    check_served(world, vault, info)


def check_python_serves(world, vault, info):
    """`info` is the `serve.json` of `vault`, names a Python service that proves
    its secret, and the month's log holds a line."""
    assert info == reviewserve.read_info(vault) and is_python(info["pid"]), info
    assert proves(info["port"], info["secret"])
    assert world.month_log().strip()


@pytest.mark.parametrize("status", [403, 404, 500, None], ids=["403", "404", "500", "dropped"])
def test_a_refused_attach_starts_the_python_service(world, status):
    """Adversarial where: a refusal other than 503, or a dropped connection,
    should be sent once, logged, and answered by the Python service."""
    secret = "m" * 43
    fake = FakeService(secret, status=status, ends=False)
    try:
        write_record(world.home, port=fake.port, secret=secret)
        vault = world.project("alpha")
        info = world.start(vault)
    finally:
        fake.close()

    assert fake.posts == ["/attach"], fake.posts
    check_python_serves(world, vault, info)
    assert status is None or str(status) in world.month_log(), world.month_log()


def test_an_attach_answered_503_for_20_seconds_starts_the_python_service(world):
    """Adversarial where: a 503 that lasts should be retried for 20 seconds, not
    given up at once or repeated without end, and then answered by the Python
    service."""
    secret = "m" * 43
    fake = FakeService(secret, ends=False)
    try:
        write_record(world.home, port=fake.port, secret=secret)
        vault = world.project("alpha")
        begun = time.monotonic()
        info = world.start(vault)
        took = time.monotonic() - begun
    finally:
        fake.close()

    assert len(fake.times) > 1 and fake.times[-1] - fake.times[0] >= 15, fake.times
    assert took < 45, f"{took:.1f} s"
    check_python_serves(world, vault, info)


# -- a project an older service holds -----------------------------------------

@pytest.mark.parametrize("by", ["start", "send"])
def test_a_project_a_live_older_service_holds_stays_with_it(world, by):
    """Adversarial where: a client under the Rust service should not attach a
    project whose live Python service proves its secret, which would leave two
    services for one project."""
    world.start(world.project("beta"))
    vault = world.reviewed("alpha")
    done = world.run(vault, "--serve", "--detach", switch=None)
    assert done.returncode == 0, (done.stdout, done.stderr)
    old = reviewserve.read_info(vault)
    assert old is not None and is_python(old["pid"]), old

    if by == "start":
        assert world.start(vault) == old
    else:
        review_id = world.send(vault)
        address = f"http://127.0.0.1:{old['port']}/r/{review_id}/{token_for(old['secret'], review_id)}"
        assert address in world.launches.read_text(encoding="utf-8")

    assert reviewserve.read_info(vault) == old
    assert proves(old["port"], old["secret"])


# -- where no build serves ----------------------------------------------------

@pytest.mark.parametrize("case", ["no_manifest", "another_digest", "exits_at_once", "no_copy", "no_record"])
def test_where_no_build_serves_the_python_service_answers(world, monkeypatch, case):
    """Adversarial where: a system with no fitting build, or a binary that never
    gives a record, should leave a working review bar from the Python service and
    a line in the month's log."""
    vault = world.reviewed("alpha")
    review_id = world.send(vault, switch=None)
    assert world.run(vault, "--serve", "--stop", switch=None).returncode == 0
    sleepers = []
    build = world.base / "bin"
    if case in ("no_manifest", "another_digest", "exits_at_once"):
        build.mkdir()
        if case != "no_manifest":
            target, _ = reviewmachine.find_target()
            name = reviewmachine.find_build_file(target)
            (build / name).parent.mkdir()
            if sys.platform == "win32":
                shutil.copyfile(Path(os.environ["SystemRoot"]) / "System32" / "whoami.exe", build / name)
            else:
                (build / name).write_text("#!/bin/sh\nexit 1\n", encoding="ascii")
            digest = hashlib.sha256((build / name).read_bytes()).hexdigest()
            if case == "another_digest":
                digest = "0" * 64
            (build / "manifest.json").write_text(json.dumps({target: {"file": name, "sha256": digest}}),
                                                 encoding="utf-8")
        monkeypatch.setattr(reviewmachine, "SERVICE_BIN", build)
    elif case == "no_copy":
        (world.home / "service").write_text("a file where the copies go", encoding="utf-8")
    else:
        spawn = reviewserve.spawn_service

        def silent(argv, *args, **kwargs):
            if Path(str(argv[0])).name.startswith("compass-review-service"):
                sleepers.append(spawn([sys.executable, "-c", "import time; time.sleep(90)"]))
                return sleepers[-1]
            return spawn(argv, *args, **kwargs)

        monkeypatch.setattr(reviewserve, "spawn_service", silent)
    reason = reviewmachine.find_binary()[1]
    try:
        begun = time.monotonic()
        info = world.start(vault)
        took = time.monotonic() - begun

        assert info == reviewserve.read_info(vault) and is_python(info["pid"]), info
        status = http_request(info["port"], "GET", f"/r/{review_id}/{token_for(info['secret'], review_id)}")[0]
        assert status == 200
        log = world.month_log()
        assert log.strip()
        if reason is not None:
            assert reason in log, (reason, log)
        if case == "no_record":
            assert len(sleepers) == 1, f"{len(sleepers)} binaries were started"
            assert 19 <= took < 45, f"{took:.1f} s"
            assert wait_until(lambda: sleepers[0].poll() is not None, 5), "the silent binary was left running"
    finally:
        for sleeper in sleepers:
            sleeper.kill()
            sleeper.wait(30)


def test_a_send_from_an_install_with_no_build_goes_to_the_python_service(world):
    """Adversarial where: an install that holds no `service/bin` should still
    send a review, to a Python service whose bar answers."""
    script = install_current(world.base / "install", with_build=False)
    vault = world.reviewed("alpha")

    review_id = world.send(vault, script=script)

    info = reviewserve.read_info(vault)
    assert info is not None and is_python(info["pid"]), info
    assert http_request(info["port"], "GET", f"/r/{review_id}/{token_for(info['secret'], review_id)}")[0] == 200
    assert "build" in world.month_log() or "service" in world.month_log()


# -- which service a command starts -------------------------------------------

@pytest.mark.parametrize("command", ["send", "editor"])
@pytest.mark.parametrize("switch", ["rust", None, "", "python"])
def test_the_switch_names_the_service_a_command_starts(world, command, switch):
    """Adversarial where: only `COMPASS_REVIEW_SERVICE=rust` should move a send
    or `--editor web` to the machine service; any other value keeps the Python
    one."""
    vault = world.reviewed("alpha")

    if command == "send":
        review_id = world.send(vault, switch=switch)
    else:
        done = world.run(vault, "--editor", "web", switch=switch)
        assert done.returncode == 0, (done.stdout, done.stderr)

    info = reviewserve.read_info(vault)
    assert info is not None
    if switch == "rust":
        check_served(world, vault, info)
    else:
        assert is_python(info["pid"]) and not (world.home / MACHINE_RECORD).exists(), info
    if command == "send":
        address = f"http://127.0.0.1:{info['port']}/r/{review_id}/{token_for(info['secret'], review_id)}"
        assert address in world.launches.read_text(encoding="utf-8")


@pytest.mark.parametrize("flags", [("--serve",), ("--serve", "--detach")])
def test_serve_attaches_one_project_and_stop_releases_only_it(world, flags):
    """Adversarial where: `--serve` should return once attached, and
    `--serve --stop` should end that project's port and leave the service and
    the other project alone."""
    first, second = world.project("alpha"), world.project("beta")
    for vault in (first, second):
        done = world.run(vault, *flags, seconds=45)
        assert done.returncode == 0, (done.stdout, done.stderr)
        info = reviewserve.read_info(vault)
        check_served(world, vault, info)
        assert f"http://127.0.0.1:{info['port']}" in done.stdout
    one, two = reviewserve.read_info(first), reviewserve.read_info(second)
    assert one["pid"] == two["pid"]

    stopped = world.run(first, "--serve", "--stop")

    assert stopped.returncode == 0, (stopped.stdout, stopped.stderr)
    assert wait_until(lambda: not is_taken(one["port"]), 10)
    assert proves(two["port"], two["secret"]) and reviewpost.is_alive(two["pid"])


def test_stop_with_no_service_starts_none(world):
    """Adversarial where: `--serve --stop` routed through the start would start a
    service in order to stop it."""
    vault = world.project("alpha")

    done = world.run(vault, "--serve", "--stop")

    assert done.returncode == 0, (done.stdout, done.stderr)
    assert not (world.home / MACHINE_RECORD).exists()
    assert reviewserve.read_info(vault) is None
    assert list_services(world.base) == []


# -- older Compass ------------------------------------------------------------

def test_an_old_python_service_on_new_code_attaches_its_project_and_exits(world):
    """Adversarial where: a running Python service of an older release, whose
    install is updated, should hand its project to the machine service at the
    same port and secret, and end."""
    install = world.base / "install"
    script = export_release(install)
    vault = world.project("alpha")
    done = world.run(vault, "--serve", "--detach", script=script)
    assert done.returncode == 0, (done.stdout, done.stderr)
    old = reviewserve.read_info(vault)
    assert old is not None and is_python(old["pid"]), old
    world.pids.add(old["pid"])

    install_current(install, with_build=True)

    def attached():
        info = reviewserve.read_info(vault)
        return info is not None and is_rust_service(info["pid"])

    assert wait_until(attached, 45), reviewserve.read_info(vault)
    info = reviewserve.read_info(vault)
    assert (info["port"], info["secret"]) == (old["port"], old["secret"])
    assert proves(info["port"], info["secret"])
    assert wait_until(lambda: not reviewpost.is_alive(old["pid"]), 20), "the old process stayed"


def attach_again(world, vault):
    """A proved `POST /attach` of `vault` to the machine service, when one
    answers."""
    record = world.record()
    info = {"pid": record["pid"], "port": record["port"], "secret": record["secret"]}
    challenge = reviewserve.ask_service_challenge(info)
    if challenge:
        reviewserve.post_call(info, "attach", {"vault": str(vault)}, challenge, 10)


@mark_served_by("TASK-786", "the release of a project whose `serve.json` another process took")
def test_a_serve_json_that_names_another_live_process_releases_the_project(world):
    """Adversarial where: a project whose `serve.json` another live service has
    taken should be released and left to it, while a `serve.json` naming a dead
    process releases nothing."""
    vault, other = world.project("alpha"), world.project("beta")
    one = world.start(vault)
    check_served(world, vault, one)
    world.start(other)

    reviewserve.write_info(vault, {"port": free_start_port(1), "pid": finished_pid(), "secret": "d" * 43})
    attach_again(world, vault)
    assert proves(one["port"], one["secret"]), "a dead process took the project"

    reviewserve.info_path(vault).unlink()
    taker = reviewserve.start_detached(vault, reviewserve.default_port())
    assert taker is not None and is_python(taker["pid"]), taker
    world.pids.add(taker["pid"])
    assert taker["port"] != one["port"]

    attach_again(world, vault)

    released = wait_until(lambda: not proves(one["port"], one["secret"]), 5)
    assert released, "the machine service still serves the project"
    assert reviewserve.read_info(vault) == taker
    assert reviewprojects.key_of(vault.parent.resolve()) in world.listed()


# -- guards and the bench -----------------------------------------------------

@pytest.mark.parametrize("port, refused", [(8759, False), (8760, True), (8769, True), (8969, True), (8970, False)])
def test_the_suite_refuses_a_main_port_of_the_machine(tmp_path, no_owner_review_port, port, refused):
    """Adversarial where: a test that starts the binary on a main port from 8760
    to 8969 should be stopped before a process starts."""
    argv = [str(tmp_path / "no-such-binary"), "serve", "--home", str(tmp_path), "--port", str(port)]

    with pytest.raises((RuntimeError, OSError)) as raised:
        reviewserve.spawn_service(argv)

    assert isinstance(raised.value, RuntimeError) is refused, raised.value
    assert bool(no_owner_review_port) is refused
    no_owner_review_port.clear()


def test_with_no_main_port_named_the_service_is_asked_for_8769(world, monkeypatch):
    """Adversarial where: with `COMPASS_REVIEW_HOME_PORT` unset the main port
    should be 8769, or the next free one below it when another program holds
    it."""
    monkeypatch.delenv(HOME_PORT_VARIABLE)
    free = next(port for port in range(8769, 8759, -1) if not port_open(port))
    asked = []

    def record(argv, *args, **kwargs):
        words = [str(word) for word in argv]
        if "serve" in words:
            asked.append(int(words[words.index("--port") + 1]))
        ended = subprocess.Popen([sys.executable, "-c", "raise SystemExit(1)"], creationflags=NO_WINDOW)
        ended.wait(30)
        return ended

    monkeypatch.setattr(reviewserve, "spawn_service", record)

    reviewmachine.start(world.project("alpha"))

    assert asked and asked[0] in (8769, free), (asked, free)


def load_measure():
    if str(BENCH) not in sys.path:
        sys.path.append(str(BENCH))
    spec = importlib.util.spec_from_file_location("review_machine_measure_checks", BENCH / "measure.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ONLY = ("--only", "private_mb,idle_cpu_s")


@pytest.mark.parametrize("flags, private_mb, idle_cpu_s, code", [
    (ONLY, 10.0, 0.0, 0),
    (ONLY, 10.001, 0.0, 1),
    (ONLY, 9.0, 0.2, 1),
    ((), 9.0, 0.0, 1),
])
def test_the_bench_holds_the_machine_service_to_10_mb_on_the_figures_named(monkeypatch, flags, private_mb,
                                                                           idle_cpu_s, code):
    """Adversarial where: `--check` should fail the machine service above 10 MB,
    and `--only` should leave an unnamed figure over its budget out of it."""
    measure = load_measure()
    figures = {"private_mb": private_mb, "idle_cpu_s": idle_cpu_s, "home_list_warm_ms": 999.0}
    result = {"design": "machine", "projects": 21, "processes": 1, "idle_seconds": 600,
              "cycles_per_second": 1e9, "figures": figures, "rows": []}
    baseline = {"rows": [{"waiting": 1000, "private_mb": 20.0}]}
    monkeypatch.setattr(measure, "_kernel", lambda: None)
    monkeypatch.setattr(measure, "use_scratch", lambda: {})
    monkeypatch.setattr(measure, "read_baseline", lambda: baseline)
    monkeypatch.setattr(measure, "open_browser", lambda: types.SimpleNamespace(close=lambda: None))
    monkeypatch.setattr(measure, "measure", lambda *args, **kwargs: result)
    monkeypatch.setattr(measure, "describe_rows", lambda *args, **kwargs: "")
    monkeypatch.setitem(sys.modules, "make_projects", types.SimpleNamespace(build=lambda *a, **k: []))
    monkeypatch.setitem(sys.modules, "tabs", types.SimpleNamespace(run=lambda *a, **k: None))

    try:
        ended = measure.main(["--design", "machine", "--check", *flags])
    except SystemExit as exit_:
        pytest.fail(f"measure.py refused {flags}: {exit_}")

    assert ended == code
