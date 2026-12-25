"""One review service process serves many projects, each on its own port.

The service is the Rust binary. The tests start it with `servicectl.py` and
speak to it over HTTP and through its files only.

    python servicectl.py attach <vault> [--watch-release-seconds S] [--idle-release-seconds S]
        Starts a service when the machine record names none that proves the
        machine secret, then attaches <vault>. Exits 0 once the vault is
        attached, non-zero when it is not. The two flags go to a service this
        call starts. The service keeps none of the call's input or output.

    <COMPASS_HOME>/review-service.json
        {"pid", "port", "secret", "protocol",
         "stamp": {"commit", "time", ...}, "started"}
    POST /attach on the main port, {"vault": <absolute .compass folder>}, proved
        with `reviewpost.prove_call(<machine secret>, "attach", <main port>,
        challenge, body)`: 200 attaches, 403 refuses the call.
    GET /ping?nonce= on every port, answered as the Python service answers it.
    <vault>/tmp/review/serve.json   {"port", "pid", "secret"}
    POST /stop on a project's port, proved with the project's secret.

A test marked as expected to fail needs a route, a watch or a timer that the
task its mark names serves.

Adversarial themes: a handler that still reads the first project's secret or
port; a second listener for one project; a port record written outside its
lock or keyed differently from the Python writers; an answer the Python command
line cannot read; a released project that still answers; a watch or an idle
timer that belongs to the process instead of the project; a service that holds
a project's folder.

Every project is a copy of one template, so all of them hold the same review id.
"""

import contextlib
import hashlib
import http.client
import io
import json
import os
import re
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from commands import review as review_command  # noqa: E402
from tests import servicebin  # noqa: E402
from tests.test_review_notes import make_message, make_note, make_notes_body  # noqa: E402
from tests.test_review_serve import (  # noqa: E402
    DECK_PAGE,
    ask_challenge,
    build_call,
    free_start_port,
    hold,
    http_request,
    kill_pid,
    port_open,
    post_call,
    token_for,
    wait_port_closed,
)

SERVICECTL = Path(__file__).with_name("servicectl.py")
CTL_SECONDS = 60
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
OWNER_RANGE = range(8760, 8970)
# The ports from the first one a test gives the service, as `reviewserve.PORT_TRIES` counts them.
PORT_TRIES = 200
ASSETS = servicebin.SERVICE / "assets"
MACHINE_RECORD = "review-service.json"
PORT_RECORD = "review-ports.json"
PORT_LOCK = "review-ports.lock"
PAGE = 1
RECORD_REL = "specs/SPEC-001-x.md"
PAGE_REL = "specs/SPEC-001-x.html"
COUNTS = [2, 20]
# The two times of the service, set short.
WATCH_SECONDS = 3
IDLE_SECONDS = 5
SHORT = ("--watch-release-seconds", str(WATCH_SECONDS), "--idle-release-seconds", str(IDLE_SECONDS))
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32",
                                  reason="only Windows refuses to rename a folder that is watched or is in use")


def mark_served_by(task, needs):
    """The mark of a contract `task` serves: expected to fail until it does."""
    return pytest.mark.xfail(strict=True, reason=f"{task} serves {needs}")


# -- the service's process ----------------------------------------------------

def read_image(pid):
    """The path of the program process `pid` runs, or "" when it cannot be told."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                      ctypes.POINTER(wintypes.DWORD)]
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        if not handle:
            return ""
        try:
            text = ctypes.create_unicode_buffer(32768)
            size = wintypes.DWORD(len(text))
            return text.value if kernel.QueryFullProcessImageNameW(handle, 0, text, ctypes.byref(size)) else ""
        finally:
            kernel.CloseHandle(handle)
    if os.path.isdir("/proc"):
        try:
            return os.readlink(f"/proc/{pid}/exe")
        except OSError:
            return ""
    done = subprocess.run(["ps", "-o", "comm=", "-p", str(pid)], capture_output=True, text=True, timeout=10)
    return done.stdout.strip()


def is_service(pid):
    return (isinstance(pid, int) and pid > 0 and pid != os.getpid() and reviewpost.is_alive(pid)
            and Path(read_image(pid)).name.startswith("compass-review-service"))


def wait_until(check, seconds):
    """Whether `check()` turns true within `seconds`."""
    deadline = time.monotonic() + seconds
    while not check():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def stop_process(pid):
    """End the service `pid`; a process of any other program is left alone."""
    if is_service(pid):
        kill_pid(pid)
        wait_until(lambda: not reviewpost.is_alive(pid), 10)


# -- ports and proofs ---------------------------------------------------------

def is_taken(port):
    """Whether some socket holds `port` of 127.0.0.1, told without connecting."""
    with socket.socket() as sock:
        if sys.platform != "win32":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        else:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        try:
            sock.bind(("127.0.0.1", port))
        except OSError:
            return True
    return False


def list_listening_ports(pid):
    """The IPv4 TCP ports process `pid` listens on."""
    def run(*command):
        return subprocess.run(command, capture_output=True, text=True, errors="replace", timeout=30,
                              creationflags=NO_WINDOW)

    if sys.platform == "win32":
        done = run("netstat", "-ano", "-p", "TCP")
        done.check_returncode()
        rows = [line.split() for line in done.stdout.splitlines()]
        # A listening socket is the one with no peer; the name of its state follows the system's language.
        return {int(row[1].rpartition(":")[2]) for row in rows
                if len(row) >= 5 and row[0] == "TCP" and row[2] == "0.0.0.0:0" and row[-1] == str(pid)}
    if shutil.which("ss"):
        done = run("ss", "-4", "-ltnp")
        done.check_returncode()
        return {int(line.split()[3].rpartition(":")[2]) for line in done.stdout.splitlines()
                if f"pid={pid}," in line}
    # `lsof` exits 1 when nothing matches.
    done = run("lsof", "-a", "-p", str(pid), "-i4TCP", "-sTCP:LISTEN", "-P", "-n", "-Fn")
    if done.returncode != 1:
        done.check_returncode()
    return {int(line.rpartition(":")[2]) for line in done.stdout.splitlines() if line.startswith("n")}


def list_open_ports(ports):
    """Those of `ports` that take a connection."""
    with ThreadPoolExecutor(32) as pool:
        return [port for port, is_open in zip(ports, pool.map(port_open, ports)) if is_open]


def proves(port, secret):
    """Whether the service on `port` answers `/ping` with the proof of `secret`."""
    nonce = secrets.token_hex(16)
    try:
        code, _, body = http_request(port, "GET", f"/ping?nonce={nonce}")
    except (OSError, http.client.HTTPException):
        return False
    return code == 200 and json.loads(body).get("proof") == reviewserve.ping_proof(secret, nonce)


def read_status(port, method, path, **options):
    return http_request(port, method, path, **options)[0]


def is_same_folder(one, other):
    return os.path.normcase(os.path.realpath(one)) == os.path.normcase(os.path.realpath(other))


# -- projects ----------------------------------------------------------------

@pytest.fixture(scope="module")
def template(tmp_path_factory):
    """A committed project with one open review of a record and its page, with no
    open question so Finish is taken, and a note of the human's on the page;
    `(folder, review id)`."""
    base = tmp_path_factory.mktemp("tpl")
    folder = base / "p"
    specs = folder / ".compass" / "specs"
    specs.mkdir(parents=True)
    (folder / ".compass" / "specs" / "SPEC-001-x.md").write_text("---\ntitle: x\n---\n\n# X\n", encoding="utf-8")
    page = re.sub(rb"<fieldset.*?</fieldset>", b"", DECK_PAGE.read_bytes(), flags=re.DOTALL)
    (specs / "SPEC-001-x.html").write_bytes(page)
    (folder / ".gitignore").write_text(".compass/tmp/\n.compass/.obsidian/\n", encoding="utf-8")
    (base / "gitconfig").write_text("", encoding="utf-8")
    env = {"CLAUDE_PROJECT_DIR": str(folder), "GIT_CEILING_DIRECTORIES": str(base),
           "GIT_CONFIG_GLOBAL": str(base / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1",
           "COMPASS_OBSIDIAN_CONFIG": str(base / "obsidian.json")}

    def no_browser(*args, **kwargs):
        raise webbrowser.Error("no browser in the test suite")

    out = io.StringIO()
    with mock.patch.dict(os.environ, env), mock.patch.object(webbrowser, "get", no_browser):
        for words in (["init", "-q"], ["config", "user.name", "Tester"],
                      ["config", "user.email", "tester@example.invalid"], ["config", "core.autocrlf", "false"],
                      ["add", "-A"], ["commit", "-q", "-m", "first"]):
            subprocess.run(["git", *words], cwd=folder, check=True, capture_output=True, timeout=60)
        with contextlib.redirect_stdout(out):
            code = review_command.run([str(folder / ".compass" / RECORD_REL),
                                       str(folder / ".compass" / PAGE_REL), "--no-wait"])
    assert code == 0, out.getvalue()
    rid = out.getvalue().split()[1]
    review = reviewlib.review_dir(folder / ".compass")
    assert (review / f"{rid}.request.json").exists(), out.getvalue()
    assert not (review / "serve.json").exists(), "the template started a service"
    note = make_note("n1", messages=[make_message("human", "words of n1", 1)])
    (review / f"{rid}.notes.{PAGE}.json").write_text(
        json.dumps(make_notes_body(rid, PAGE, PAGE_REL, [note])), encoding="utf-8")
    return folder, rid


class Project:
    def __init__(self, folder, rid):
        self.folder = folder
        self.vault = folder / ".compass"
        self.rid = rid

    @property
    def serve_json(self):
        return reviewlib.review_dir(self.vault) / "serve.json"

    @property
    def info(self):
        return json.loads(self.serve_json.read_text(encoding="utf-8"))

    def write_info(self, port, secret):
        reviewserve.write_info(self.vault, {"port": port, "pid": 0, "secret": secret})

    @property
    def port(self):
        return self.info["port"]

    @property
    def secret(self):
        return self.info["secret"]

    @property
    def token(self):
        return token_for(self.secret, self.rid)

    def answers(self):
        return proves(self.port, self.secret)

    def bar(self, tail="", token=None):
        return f"/r/{self.rid}/{token or self.token}{tail}"

    def page(self, tail="", token=None):
        return f"/r/{self.rid}/{PAGE}/{token or self.token}{tail}"

    def live(self):
        return self.bar("/live?page=abcdefgh1234")

    @property
    def notes(self):
        return reviewlib.review_dir(self.vault) / f"{self.rid}.notes.{PAGE}.json"

    def note_ids(self):
        return [note["id"] for note in json.loads(self.notes.read_text(encoding="utf-8"))["notes"]]

    def request_file(self, rid=None):
        return reviewlib.review_dir(self.vault) / f"{rid or self.rid}.request.json"

    def reply(self, text):
        """Put an answer of Compass's under the note, straight into the file."""
        body = json.loads(self.notes.read_text(encoding="utf-8"))
        body["notes"][0]["messages"].append(make_message("compass", text, 2))
        self.notes.write_text(json.dumps(body), encoding="utf-8")


class HeldRequest:
    """One request a page keeps open, on a socket the test closes itself."""

    def __init__(self, port, path):
        self.sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.sock.sendall(f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii"))
        self.received = b""
        self.closed_by_service = False

    def read_until(self, needle, seconds=5.0):
        deadline = time.monotonic() + seconds
        while needle not in self.received and not self.closed_by_service:
            left = deadline - time.monotonic()
            if left <= 0:
                break
            self.sock.settimeout(left)
            try:
                chunk = self.sock.recv(65536)
            except socket.timeout:
                break
            except ConnectionError:
                chunk = b""
            if chunk:
                self.received += chunk
            else:
                self.closed_by_service = True
        return needle in self.received

    def ends(self, seconds=5.0):
        self.read_until(b"\0never\0", seconds)
        return self.closed_by_service

    def leave(self):
        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        self.sock.close()


class World:
    """Scratch projects, a scratch Compass home and the one service of that home."""

    def __init__(self, base, template):
        self.base = base
        self.template = template
        self.home = base / "home"
        self.home.mkdir()
        # Below the ports the system gives a client, so a test's own connections hold none above it.
        self.first_port = free_start_port(1)
        while self.first_port > 49000:
            self.first_port = free_start_port(1)
        self.made = 0
        self.projects = []
        self.pids = set()
        self.holds = []

    def project(self, bare=False):
        """A copy of the template, or with `bare` a project with no review."""
        folder = self.base / f"p{self.made:02d}"
        self.made += 1
        source, rid = self.template
        if bare:
            (folder / ".compass").mkdir(parents=True)
        else:
            shutil.copytree(source, folder)
        project = Project(folder, rid)
        self.projects.append(project)
        return project

    def read_record(self):
        record = json.loads((self.home / MACHINE_RECORD).read_text(encoding="utf-8"))
        self.pids.add(record.get("pid"))
        return record

    def read_ports(self):
        return json.loads((self.home / PORT_RECORD).read_text(encoding="utf-8-sig"))

    def read_recorded_port(self, vault):
        """The port the port record keeps under the key the Python writers use."""
        return self.read_ports().get(str(Path(vault).resolve()))

    def ctl(self, *args, cwd=None):
        if not SERVICECTL.is_file():
            pytest.fail(f"{SERVICECTL} is missing: nothing starts the service", pytrace=False)
        servicebin.build_host_binary()
        try:
            return subprocess.run([sys.executable, str(SERVICECTL), *args], capture_output=True, text=True,
                                  timeout=CTL_SECONDS, cwd=str(cwd or self.base), creationflags=NO_WINDOW)
        finally:
            with contextlib.suppress(OSError, ValueError, AttributeError):
                self.read_record()

    def place_assets(self):
        """Puts the committed asset folder where a running service looks for it."""
        record = ASSETS / "assets.json"
        if record.is_file():
            service = self.home / "service"
            shutil.copytree(ASSETS, service / "assets" / json.loads(record.read_bytes())["digest"], dirs_exist_ok=True)
            shutil.copy2(record, service / "assets.json")

    def start(self, project, *flags, cwd=None):
        self.place_assets()
        done = self.ctl("attach", str(project.vault), *flags, cwd=cwd)
        assert done.returncode == 0, (done.returncode, done.stdout, done.stderr)
        self.read_record()
        return project

    def attach_body(self, body, **options):
        """A proved `POST /attach` of the bytes `body` on the main port."""
        record = self.read_record()
        port = record["port"]
        data, headers = build_call(port, record["secret"], "attach", body, ask_challenge(port))
        return http_request(port, "POST", "/attach", body=data, headers=headers, **options)

    def attach_call(self, vault):
        return self.attach_body(json.dumps({"vault": str(vault)}).encode("utf-8"))[0]

    def attach(self, project):
        assert self.attach_call(project.vault) == 200, project.folder.name
        return project

    def serve(self, count, *flags):
        """`count` projects in one process."""
        projects = [self.project() for _ in range(count)]
        self.start(projects[0], *flags)
        for project in projects[1:]:
            self.attach(project)
        return projects

    def find_listeners(self):
        """The ports the service listens on: its main one, and those from the first port
        up over more than the projects of a test."""
        record = self.read_record()
        ports = {record["port"], *range(self.first_port, self.first_port + 40)}
        return ports & list_listening_ports(record["pid"])

    def stop(self, project):
        return post_call(project.port, project.secret, "stop", {})[0]

    def hold(self, port, path):
        held = HeldRequest(port, path)
        self.holds.append(held)
        return held

    def close(self):
        for held in self.holds:
            held.leave()
        with contextlib.suppress(OSError, ValueError, AttributeError):
            self.read_record()
        for project in self.projects:
            with contextlib.suppress(OSError, ValueError, KeyError, TypeError):
                self.pids.add(project.info["pid"])
        for pid in self.pids:
            stop_process(pid)


@pytest.fixture
def world(tmp_path_factory, template, monkeypatch):
    world = World(tmp_path_factory.mktemp("w"), template)
    monkeypatch.setenv("COMPASS_HOME", str(world.home))
    monkeypatch.setenv("COMPASS_REVIEW_PORT", str(world.first_port))
    yield world
    world.close()


def connect_page(world, project, kind="events"):
    """A connected page of `project`: its event stream or its bar's live
    request, held by the service."""
    if kind == "events":
        held = world.hold(project.port, project.page("/events"))
        assert held.read_until(b"\r\n\r\n"), "the event stream did not open"
        assert b" 200 " in held.received.split(b"\r\n")[0], held.received
    else:
        held = world.hold(project.port, project.live())
        held.read_until(b"\r\n", 0.3)
        assert not held.received or b" 200 " in held.received.split(b"\r\n")[0], held.received
    time.sleep(0.5)
    return held


# -- renaming ----------------------------------------------------------------

def try_rename(folder):
    """Whether `folder` can be renamed now; it keeps its name either way."""
    moved = folder.with_name(folder.name + "-moved")
    try:
        os.rename(folder, moved)
    except PermissionError:
        return False
    deadline = time.monotonic() + 5
    while True:
        try:
            os.rename(moved, folder)
            return True
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.05)


def renames_within(folder, seconds=3.0):
    deadline = time.monotonic() + seconds
    while True:
        if try_rename(folder):
            return True
        if time.monotonic() > deadline:
            return False
        time.sleep(0.1)


# -- ports, secrets and records -----------------------------------------------

@pytest.mark.parametrize("count", COUNTS)
def test_each_project_gets_a_port_and_a_secret_of_its_own(world, count):
    """Adversarial where: an attached project is given the first project's port
    or secret or the machine secret, its `serve.json` is not written or names
    another process, one `/ping` proof answers for every project, or the port
    record misses a project or keys it unlike the Python writers."""
    projects = world.serve(count)
    record = world.read_record()
    infos = [project.info for project in projects]
    ports = [info["port"] for info in infos]
    assert len(set(ports)) == count and record["port"] not in ports, (record["port"], ports)
    scratch = range(world.first_port, world.first_port + PORT_TRIES)
    assert [port for port in ports if port not in scratch or port in OWNER_RANGE] == []
    assert len({info["secret"] for info in infos} | {record["secret"]}) == count + 1
    assert {info["pid"] for info in infos} == {record["pid"]}
    assert is_service(record["pid"]), record["pid"]
    for project in projects:
        assert project.answers(), project.folder.name
        assert world.read_recorded_port(project.vault) == project.port, (project.folder.name, world.read_ports())


@pytest.mark.parametrize("count", COUNTS)
def test_the_command_line_proves_each_projects_service(world, monkeypatch, count):
    """Adversarial where: `serve.json` or the `/ping` answer is JSON the command
    line's own reader does not take (it reads `"proof": "` and `"challenge": "`
    with their spaces), so every `--reply` silently finds no service."""
    projects = world.serve(count)
    for number, project in enumerate(projects):
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project.folder))
        assert reviewpost.read_service() == (project.port, project.secret), project.folder.name
        assert reviewpost.ask_challenge(project.port, project.secret), project.folder.name
        other = projects[(number + 1) % count]
        assert reviewpost.ask_challenge(project.port, other.secret) is None, project.folder.name
        assert reviewserve.find_running(project.vault) == project.info, project.folder.name


def test_the_machine_record_names_the_running_service(world):
    """Adversarial where: the record lacks a field a client reads, names another
    process or port, carries a protocol number or commit other than the
    binary's, or leaves its temporary file behind."""
    before = time.time()
    world.start(world.project())
    after = time.time()
    record = world.read_record()
    said = subprocess.run(servicebin.build_command(servicebin.build_host_binary()) + ["--version"],
                          capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW).stdout
    protocol = int(re.search(r"^protocol (\d+)$", said, re.MULTILINE).group(1))
    commit = re.search(r"^commit (\S+)", said, re.MULTILINE).group(1)
    assert is_service(record["pid"]), record
    assert proves(record["port"], record["secret"]), record["port"]
    assert record["port"] not in OWNER_RANGE
    assert len(record["secret"]) >= reviewserve.SECRET_MIN
    assert record["protocol"] == protocol
    assert record["stamp"]["commit"] == commit and "time" in record["stamp"], record["stamp"]
    assert before - 2 <= record["started"] <= after + 2, (before, record["started"], after)
    assert [path.name for path in world.home.glob("*.tmp")] == []


def test_attach_opens_only_to_a_holder_of_the_machine_secret(world):
    """Adversarial where: `/attach` skips one part of the proof (the secret, the
    call's name, the port, the body, the one-time challenge) or one of the Host
    and Origin checks, or a project's port takes it, so an agent's page makes the
    service serve a folder of its choice."""
    first = world.start(world.project())
    target = world.project()
    record = world.read_record()
    main, secret = record["port"], record["secret"]
    body = json.dumps({"vault": str(target.vault)}).encode("utf-8")
    other_body = json.dumps({"vault": str(first.vault)}).encode("utf-8")

    def call(key=secret, name="attach", signed=body, port=main, challenge=None, **options):
        _, headers = build_call(port, key, name, signed, challenge or ask_challenge(main))
        return http_request(main, "POST", "/attach", body=body, headers=headers, **options)[0]

    refused = {
        "no proof": read_status(main, "POST", "/attach", body=body),
        "a project's secret": call(key=first.secret),
        "the proof of another call": call(name="stop"),
        "the proof of another body": call(signed=other_body),
        "the proof for another port": call(port=first.port),
        "a challenge never issued": call(challenge="a" * 32),
        "the Origin of a project's page": call(origin=f"http://127.0.0.1:{first.port}"),
        "the Origin of a sandboxed page": call(origin="null"),
        "no Origin": call(origin=None),
        "the Host of a project's port": call(host=f"127.0.0.1:{first.port}"),
        "a foreign Host": call(host=f"evil.example:{main}"),
    }
    assert refused == dict.fromkeys(refused, 403), refused
    data, headers = build_call(first.port, secret, "attach", body, ask_challenge(first.port))
    assert read_status(first.port, "POST", "/attach", body=data, headers=headers) != 200, "a project's port attaches"
    assert read_status(main, "GET", "/attach") != 200
    assert not target.serve_json.exists(), "a refused call attached the project"
    assert world.read_recorded_port(target.vault) is None

    data, headers = build_call(main, secret, "attach", body, ask_challenge(main))
    named = {"host": f"localhost:{main}", "origin": f"http://localhost:{main}"}
    assert http_request(main, "POST", "/attach", body=data, headers=headers, **named)[0] == 200
    assert target.answers()
    assert http_request(main, "POST", "/attach", body=data, headers=headers, **named)[0] == 403, "replayed"


@pytest.mark.parametrize("count", COUNTS)
def test_a_projects_port_answers_only_its_own_host_origin_and_secret(world, count):
    """Adversarial where: the Host or Origin check uses another port or takes any
    port of the process, or `/stop` takes a proof made with another project's
    secret, the machine secret or for another port."""
    projects = world.serve(count)
    record = world.read_record()
    for number, mine in enumerate(projects):
        other = projects[(number + 1) % count]
        port, secret = other.port, other.secret
        foreign = build_call(mine.port, secret, "stop", {}, ask_challenge(port))
        refused = {
            "ping with the Host of A": read_status(port, "GET", "/ping", host=f"127.0.0.1:{mine.port}"),
            "ping with the main port's Host": read_status(port, "GET", "/ping", host=f"127.0.0.1:{record['port']}"),
            "ping with no Host": read_status(port, "GET", "/ping", host=None),
            "stop proved with A's secret": post_call(port, mine.secret, "stop", {})[0],
            "stop proved with the machine secret": post_call(port, record["secret"], "stop", {})[0],
            "stop proved for A's port": read_status(port, "POST", "/stop", body=foreign[0], headers=foreign[1]),
            "stop from a page of A": post_call(port, secret, "stop", {}, origin=f"http://127.0.0.1:{mine.port}")[0],
            "stop from localhost of A": post_call(port, secret, "stop", {},
                                                  origin=f"http://localhost:{mine.port}")[0],
            "stop from a sandboxed page": post_call(port, secret, "stop", {}, origin="null")[0],
            "stop with no Origin": post_call(port, secret, "stop", {}, origin=None)[0],
            "stop with the Host of A": post_call(port, secret, "stop", {}, host=f"127.0.0.1:{mine.port}")[0],
        }
        assert refused == dict.fromkeys(refused, 403), (number, refused)
        assert read_status(port, "GET", "/ping", host=f"localhost:{port}") == 200, number
        assert proves(port, secret) and not proves(port, mine.secret), number


def test_every_answer_of_a_projects_port_carries_the_guard_headers(world):
    """Adversarial where: the headers are added to the answers of one path only,
    so a refusal, an unknown route or a request that cannot be read goes out
    without them."""
    project = world.start(world.project())
    port, secret = project.port, project.secret
    wanted = {"referrer-policy": "no-referrer", "x-content-type-options": "nosniff", "cache-control": "no-store"}

    def guards(headers):
        return {name: headers.get(name) for name in wanted}

    answers = {
        "ping": http_request(port, "GET", "/ping?nonce=" + "a" * 32),
        "a foreign Host": http_request(port, "GET", "/ping", host="evil.example"),
        "an unknown path": http_request(port, "GET", "/nothing"),
        "a refused stop": http_request(port, "POST", "/stop", body={}),
    }
    for name, answer in answers.items():
        assert guards(answer[1]) == wanted, name
    with socket.create_connection(("127.0.0.1", port), timeout=10) as sock:
        sock.sendall(b"GET /ping HTTP/1.1\r\nno colon here\r\n\r\n")
        raw = b""
        while b"\r\n\r\n" not in raw:
            chunk = sock.recv(65536)
            if not chunk:
                break
            raw += chunk
    lines = raw.partition(b"\r\n\r\n")[0].decode("latin-1").split("\r\n")
    assert " 400 " in lines[0], lines
    assert guards({k.lower(): v.strip() for k, _, v in (line.partition(":") for line in lines[1:])}) == wanted
    assert guards(post_call(port, secret, "stop", {})[1]) == wanted


def test_an_attached_project_keeps_the_address_it_had(world):
    """Adversarial where: `attach` makes a new secret or takes a new port for a
    project whose `serve.json` names both, leaves the old process id there, or
    shares a port another program holds and so never answers on it."""
    world.start(world.project())
    keeps, held_out = world.project(), world.project()
    port, held_port = free_start_port(1), free_start_port(1)
    secret = "s" * 43
    keeps.write_info(port, secret)
    held_out.write_info(held_port, secret)
    world.attach(keeps)
    assert (keeps.port, keeps.secret, keeps.info["pid"]) == (port, secret, world.read_record()["pid"])
    assert keeps.answers()

    other = hold(held_port, reuse=True)
    try:
        world.attach(held_out)
        assert held_out.port != held_port and held_out.port not in OWNER_RANGE
        assert held_out.secret == secret
        assert held_out.answers()
        assert world.read_recorded_port(held_out.vault) == held_out.port
    finally:
        other.close()


def test_only_the_services_listening_sockets_are_counted(world):
    """Adversarial where: the system gives an outgoing connection a port the scan
    covers, or another program listens on one."""
    project = world.start(world.project())
    listeners = world.find_listeners()
    assert listeners == {project.port, world.read_record()["port"]}
    scanned = iter(range(world.first_port, world.first_port + 40))

    def bind_next(sock):
        for port in scanned:
            with contextlib.suppress(OSError):
                sock.bind(("127.0.0.1", port))
                return port
        pytest.fail("no scanned port is free")

    with socket.socket() as client, socket.socket() as server:
        outgoing, foreign = bind_next(client), bind_next(server)
        client.connect(("127.0.0.1", project.port))
        server.listen()
        assert is_taken(outgoing) and is_taken(foreign)
        assert world.find_listeners() == listeners


def test_a_second_attach_moves_nothing_and_adds_no_listener(world):
    """Adversarial where: a project is known by the spelling of its path, or two
    attaches of it that arrive together each bind a port."""
    project = world.start(world.project())
    port, secret = project.port, project.secret
    listeners = world.find_listeners()
    served = project.serve_json.read_bytes()
    recorded = world.read_ports()
    vault = str(project.vault)
    spellings = {
        "as before": vault,
        "a trailing separator": vault + os.sep,
        "through a parent": str(project.vault / ".." / ".compass"),
        "forward slashes": project.vault.as_posix(),
    }
    if sys.platform == "win32":
        spellings["another letter case"] = vault.upper()
    for name, spelled in spellings.items():
        assert world.attach_call(spelled) == 200, name
        assert world.find_listeners() == listeners, name
        assert project.serve_json.read_bytes() == served, name
        assert world.read_ports() == recorded, name

    again = world.project()
    with ThreadPoolExecutor(8) as pool:
        codes = list(pool.map(world.attach_call, [again.vault] * 8))
    assert codes == [200] * 8
    assert world.find_listeners() == listeners | {again.port}
    assert again.answers()

    assert post_call(port, secret, "stop", {})[0] == 200
    assert wait_port_closed(port, 5), "a second attach left a listener behind"


def test_the_port_record_decides_a_port_serve_json_does_not(world):
    """Adversarial where: the port record is not read, outranks `serve.json`, is
    not read with a byte order mark, loses the entry of another project, or a
    port it keeps for another project or one out of range is taken."""
    world.start(world.project())
    others = [world.project(bare=True) for _ in range(6)]
    keys = [str(other.vault.resolve()) for other in others]
    kept = {key: world.first_port + number for number, key in enumerate(keys)}

    def attach_with(project, entries, mark=""):
        (world.home / PORT_RECORD).write_text(mark + json.dumps(entries), encoding="utf-8")
        world.attach(project)
        held = world.read_ports()
        mine = str(project.vault.resolve())
        assert held.get(mine) == project.port, (held, project.port)
        for key, value in entries.items():
            if key != mine:
                assert held.get(key) == value, ("an entry of another project was lost", key, held)
        assert project.answers()
        return project.port

    def key_of(project):
        return str(project.vault.resolve())

    project, port = world.project(), free_start_port(1)
    assert attach_with(project, {key_of(project): port}) == port, "no serve.json: the recorded port"

    project, port, other_port = world.project(), free_start_port(1), free_start_port(1)
    project.write_info(port, "s" * 43)
    assert attach_with(project, {key_of(project): other_port}) == port, "serve.json comes first"

    project = world.project()
    given = attach_with(project, kept)
    assert given not in kept.values() and given >= world.first_port, "a port kept for another project"

    project, port = world.project(), free_start_port(1)
    assert attach_with(project, {key_of(project): port, keys[0]: 9}, mark="\ufeff") == port, "a byte order mark"

    project, port = world.project(), free_start_port(1)
    assert attach_with(project, {key_of(project): port, keys[1]: "not a port"}) == port, "one bad entry"

    scratch = range(world.first_port, world.first_port + PORT_TRIES)
    for bad in ("x", 70000, 0, -1):
        project = world.project()
        assert attach_with(project, {key_of(project): bad}) in scratch, bad


def test_a_record_or_serve_json_it_cannot_read_gives_a_port_the_command_line_reads(world):
    """Adversarial where: a half-written or wrongly typed file ends the attach or
    the process, a port over 65535 wraps into another one, a short secret is
    kept although the command line refuses it, or a port record that holds no
    object is written over and lost."""
    first = world.start(world.project())
    good = "s" * 43
    scratch = range(world.first_port, world.first_port + PORT_TRIES)
    for name, text in {
        "a half-written serve.json": '{"port": 4',
        "an empty serve.json": "",
        "a serve.json that is a list": "[1, 2]",
        "a short secret": json.dumps({"port": 0, "pid": 0, "secret": "short"}),
        "port 0": json.dumps({"port": 0, "pid": 0, "secret": good}),
        "a port over 65535": json.dumps({"port": 65536 + 4464, "pid": 0, "secret": good}),
        "a port that is text": json.dumps({"port": "x", "pid": 0, "secret": good}),
    }.items():
        project = world.project()
        project.serve_json.write_text(text, encoding="utf-8")
        assert world.attach_call(project.vault) == 200, name
        info = reviewserve.read_info(project.vault)
        assert info is not None and info["port"] in scratch, (name, project.serve_json.read_text(encoding="utf-8"))
        assert project.answers(), name

    damaged = b'["kept", "by hand"]'
    (world.home / PORT_RECORD).write_bytes(damaged)
    project = world.attach(world.project())
    assert world.read_recorded_port(project.vault) == project.port
    saved = [path for path in world.home.iterdir() if path.is_file() and path.read_bytes() == damaged]
    assert saved, "the record that held no object is gone"
    assert first.answers()


def test_a_project_that_cannot_be_attached_leaves_the_others_serving(world):
    """Adversarial where: a fault while a project is added ends the process,
    reports success, leaves a half-made listener, or makes the folder of a
    project that is not there."""
    first = world.start(world.project())
    pid = world.read_record()["pid"]
    file_for_folder = world.project(bare=True)
    (file_for_folder.vault / "tmp").mkdir()
    (file_for_folder.vault / "tmp" / "review").write_text("a file where the review folder goes", encoding="utf-8")
    folder_for_file = world.project(bare=True)
    folder_for_file.serve_json.mkdir(parents=True)
    missing = world.base / "gone" / ".compass"

    def body_of(vault):
        return json.dumps({"vault": str(vault)}).encode("utf-8")

    listeners = world.find_listeners()
    for name, body in {
        "a file where the review folder goes": body_of(file_for_folder.vault),
        "a folder where serve.json goes": body_of(folder_for_file.vault),
        "a vault that is not there": body_of(missing),
        "a vault that is a number": b'{"vault": 5}',
        "no vault": b"{}",
        "no JSON": b'{"vault": ',
    }.items():
        assert world.attach_body(body)[0] != 200, name
        assert first.answers(), name
        assert world.find_listeners() == listeners, name
    assert not missing.parent.exists(), "the attach made the folder of a project that is not there"
    done = world.ctl("attach", str(file_for_folder.vault))
    assert done.returncode != 0, ("servicectl reports an attach that failed as done", done.stdout)

    good = world.attach(world.project())
    assert good.answers() and good.port != first.port
    assert world.read_record()["pid"] == pid


# -- /stop --------------------------------------------------------------------

@pytest.mark.parametrize("count", COUNTS)
@pytest.mark.parametrize("which", ["the first project", "an attached project"])
def test_stop_releases_one_project_and_the_process_goes_on(world, count, which):
    """Adversarial where: `/stop` ends the process, releases the first project
    whatever port was asked, leaves the port unusable for a later attach, or a
    recorded stop request releases the project again."""
    projects = world.serve(count)
    pid = world.read_record()["pid"]
    stopped = projects[0] if which == "the first project" else projects[-1]
    rest = [project for project in projects if project is not stopped]
    port, secret = stopped.port, stopped.secret
    data, headers = build_call(port, secret, "stop", {}, ask_challenge(port))
    assert read_status(port, "POST", "/stop", body=data, headers=headers) == 200
    assert wait_port_closed(port, 5), "the stopped project's port is still open"
    assert is_service(pid), "the process ended with projects left"
    for project in rest:
        assert project.answers(), project.folder.name
    if sys.platform == "win32":
        assert renames_within(stopped.folder), "the stopped project's folder is still held"
    world.attach(stopped)
    assert (stopped.port, stopped.secret) == (port, secret)
    assert stopped.answers()
    assert read_status(port, "POST", "/stop", body=data, headers=headers) == 403, "a replayed stop"
    assert proves(port, secret), "the replayed stop released the project"


def read_answer(sock):
    """One answer from a kept connection, or what came before it closed."""
    received = b""
    sock.settimeout(5)
    while True:
        head, found, body = received.partition(b"\r\n\r\n")
        if found:
            length = re.search(rb"(?i)content-length: *(\d+)", head)
            if length and len(body) >= int(length.group(1)):
                return received
        try:
            chunk = sock.recv(65536)
        except (ConnectionError, TimeoutError):
            return received
        if not chunk:
            return received
        received += chunk


def test_a_stopped_project_answers_on_no_connection_left_open(world):
    """Adversarial where: `/stop` closes the listener and leaves the accepted
    connections, so a client that kept one still gets the released project's
    proof and a challenge."""
    stopped, rest = world.serve(2)
    port, secret = stopped.port, stopped.secret

    def request(nonce):
        return f"GET /ping?nonce={nonce} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode("ascii")

    with socket.create_connection(("127.0.0.1", port), timeout=5) as kept:
        kept.sendall(request("a" * 32))
        assert reviewserve.ping_proof(secret, "a" * 32).encode("ascii") in read_answer(kept)
        assert world.stop(stopped) == 200
        assert wait_port_closed(port, 5)
        try:
            kept.sendall(request("b" * 32))
            after = read_answer(kept)
        except ConnectionError:
            after = b""
    assert reviewserve.ping_proof(secret, "b" * 32).encode("ascii") not in after, after
    assert rest.answers()


@pytest.mark.parametrize("count", COUNTS)
def test_the_process_ends_when_its_last_project_is_stopped(world, count):
    """Adversarial where: the process stays after its last project, kept by the
    main port or by a connection a client left open, or ends before the last."""
    projects = world.serve(count)
    record = world.read_record()
    ports = [project.port for project in projects]
    idle = [socket.create_connection(("127.0.0.1", port), timeout=5) for port in (record["port"], ports[0])]
    try:
        for project in projects[:-1]:
            assert world.stop(project) == 200
        time.sleep(0.5)
        assert is_service(record["pid"]) and projects[-1].answers(), "the process ended with a project left"
        assert world.stop(projects[-1]) == 200
        assert wait_until(lambda: not reviewpost.is_alive(record["pid"]), 10), "the process is still running"
    finally:
        for sock in idle:
            sock.close()
    assert not port_open(record["port"])


# -- servicectl and the process -----------------------------------------------

def test_servicectl_starts_one_service_and_reuses_it(world):
    """Adversarial where: each `attach` starts a service of its own or changes
    more of the machine record than its list of attached projects, or none is
    started once the service has ended or was killed, or the project then loses
    its address."""
    first, second = world.project(), world.project()
    world.start(first)
    record = world.read_record()
    record.pop("handover")
    pid = world.read_record()["pid"]
    port, secret = first.port, first.secret
    world.start(second)
    after = world.read_record()
    listed = {(os.path.normcase(vault), port) for vault, port in after.pop("handover")}
    assert after == record
    assert listed == {(os.path.normcase(str(one.vault.resolve())), one.port) for one in (first, second)}
    assert second.info["pid"] == pid and first.answers() and second.answers()

    stop_process(pid)
    assert not reviewpost.is_alive(pid)
    world.start(first)
    assert world.read_record()["pid"] != pid
    assert (first.port, first.secret, first.info["pid"]) == (port, secret, world.read_record()["pid"])
    assert first.answers()


def test_a_record_that_names_no_service_is_started_over(world):
    """Adversarial where: a live process id in the machine record is taken for a
    running service, though that process is another program and nothing on the
    recorded port proves the machine secret."""
    other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], creationflags=NO_WINDOW)
    try:
        stale = {"pid": other.pid, "port": free_start_port(1), "secret": "s" * 43, "protocol": 1,
                 "stamp": {"commit": "none", "time": "0"}, "started": 0}
        (world.home / MACHINE_RECORD).write_text(json.dumps(stale), encoding="utf-8")
        project = world.start(world.project())
        assert world.read_record()["pid"] != other.pid
        assert project.answers()
        assert other.poll() is None, "the recorded process was stopped"
    finally:
        other.kill()
        other.wait(10)


def test_the_service_process_holds_no_folder_of_its_project(world):
    """Adversarial where: the service keeps the working folder of the command
    that started it, runs a program inside the project, or works somewhere other
    than the Compass home, so the project cannot be renamed while it runs."""
    project = world.project()
    world.start(project, cwd=project.folder)
    pid = world.read_record()["pid"]
    assert not Path(read_image(pid)).resolve().is_relative_to(project.folder.resolve())
    assert project.answers()
    if sys.platform == "win32":
        assert renames_within(project.folder, 5), "the running service holds the project folder"
        assert not try_rename(world.home), "the service's working folder is not in the Compass home"
    elif os.path.isdir("/proc"):
        assert is_same_folder(os.readlink(f"/proc/{pid}/cwd"), world.home)


@WINDOWS_ONLY
@pytest.mark.parametrize("count", [1, 2, 20])
def test_a_project_no_page_ever_opened_can_be_renamed(world, count):
    """Adversarial where: an attach watches the review folder at once or keeps a
    handle on it between two reads."""
    projects = world.serve(count)
    for project in projects:
        assert project.answers()
        assert renames_within(project.folder), ("held with no page", project.folder.name)


# -- the port record's lock and the Windows file rules -------------------------

def test_an_attach_waits_while_python_holds_the_port_record_lock(world):
    """Adversarial where: the service writes the port record without the lock the
    Python writers take, or waits for it on its loop, so every other project
    stops answering meanwhile."""
    first = world.start(world.project())
    project = world.project()
    with ThreadPoolExecutor(1) as pool:
        with reviewserve.hold_file_lock(world.home / PORT_LOCK, 5):
            attached = pool.submit(world.attach_call, project.vault)
            time.sleep(1.5)
            assert not attached.done(), "the attach did not wait for the lock"
            assert world.read_recorded_port(project.vault) is None, "written while Python held the lock"
            began = time.monotonic()
            assert first.answers()
            assert time.monotonic() - began < 1, "one attach held up another project"
        assert attached.result(20) == 200
    assert world.read_recorded_port(project.vault) == project.port


WRITER = """
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import reviewserve
vault, port, stop = sys.argv[2], int(sys.argv[3]), Path(sys.argv[4])
print("ready", flush=True)
while not stop.exists():
    reviewserve.reserve_port(vault, port)
"""


def test_python_writers_and_the_service_lose_no_entry_of_the_port_record(world):
    """Adversarial where: the service's lock is not the one Python takes (another
    byte range, or a lock the two do not share), so writes of both at once drop
    entries."""
    world.start(world.project())
    projects = [world.project(bare=True) for _ in range(20)]
    writers = [world.project(bare=True) for _ in range(4)]
    stop = world.base / "stop-writers"
    cli = str(Path(__file__).resolve().parents[1])
    running = []
    try:
        for number, writer in enumerate(writers):
            running.append(subprocess.Popen(
                [sys.executable, "-c", WRITER, cli, str(writer.vault), str(number + 1), str(stop)],
                stdout=subprocess.PIPE, creationflags=NO_WINDOW))
        for process in running:
            assert process.stdout.readline().strip() == b"ready"
        for project in projects:
            world.attach(project)
    finally:
        stop.write_text("", encoding="utf-8")
        for process in running:
            try:
                process.wait(20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(10)
            process.stdout.close()
    assert [process.returncode for process in running] == [0] * len(writers)
    lost = [project.folder.name for project in projects if world.read_recorded_port(project.vault) != project.port]
    assert lost == [], lost
    assert [world.read_recorded_port(writer.vault) for writer in writers] == [1, 2, 3, 4]


def is_locked(path):
    try:
        with reviewserve.hold_file_lock(path, 0):
            return False
    except OSError:
        return True


@WINDOWS_ONLY
def test_the_service_holds_the_lock_while_it_retries_a_held_port_record(world):
    """Adversarial where: the service writes the port record outside the lock, so
    a Python writer does not wait for it, or gives up on the first refusal to
    replace a record a reader holds open."""
    world.start(world.project())
    project = world.project()
    lock = world.home / PORT_LOCK
    with ThreadPoolExecutor(1) as pool:
        with open(world.home / PORT_RECORD, "rb") as reader:
            before = reader.read()
            attached = pool.submit(world.attach_call, project.vault)
            seen = wait_until(lambda: is_locked(lock), 0.8)
            reader.seek(0)
            assert reader.read() == before, "the record was rewritten in place"
        assert attached.result(20) == 200
    assert seen, "Python could take the lock all the while the service was writing"
    assert world.read_recorded_port(project.vault) == project.port
    assert not is_locked(lock), "the service kept the lock"


@WINDOWS_ONLY
def test_a_replace_of_serve_json_succeeds_while_a_reader_holds_it_open(world):
    """Adversarial where: the first refusal to replace a `serve.json` another
    process reads ends the attach, or the file is rewritten in place under its
    reader."""
    world.start(world.project())
    project = world.project()
    project.write_info(free_start_port(1), "s" * 43)
    with ThreadPoolExecutor(1) as pool:
        with open(project.serve_json, "rb") as reader:
            before = reader.read()
            attached = pool.submit(world.attach_call, project.vault)
            time.sleep(0.4)
            reader.seek(0)
            assert reader.read() == before, "serve.json was rewritten in place"
        assert attached.result(20) == 200
    assert project.info["pid"] == world.read_record()["pid"]
    assert project.answers()
    assert list(project.serve_json.parent.glob("serve.json*.tmp")) == []


@WINDOWS_ONLY
def test_no_other_program_can_take_a_port_of_the_service(world):
    """Adversarial where: a listener binds without `SO_EXCLUSIVEADDRUSE`, so a
    socket that allows address reuse binds the same port and takes the
    connections meant for the review."""
    project = world.start(world.project())
    for name, port in (("the main port", world.read_record()["port"]), ("a project's port", project.port)):
        with socket.socket() as thief:
            thief.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with pytest.raises(OSError):
                thief.bind(("127.0.0.1", port))
                pytest.fail(f"another socket bound {name}")


# -- streams and release -------------------------------------------------------

def test_stop_ends_the_streams_of_its_project_alone(world):
    """Adversarial where: `/stop` keeps the stopped project's stream open or its
    folder watched, or ends the streams of other projects too."""
    stopped, rest = world.serve(2)
    gone, stays = connect_page(world, stopped), connect_page(world, rest)
    assert world.stop(stopped) == 200
    assert gone.ends(), "the stopped project's page stream is still open"
    assert not stays.ends(1.0), "another project's stream ended"
    if sys.platform == "win32":
        assert renames_within(stopped.folder), "the stopped project's folder is still held"


def test_a_stop_leaves_another_projects_stream_telling_its_page(world):
    """Adversarial where: `/stop` drops the watch or the stream table of the whole
    process, so another project's page stays open and hears nothing."""
    stopped, rest = world.serve(2)
    connect_page(world, stopped)
    stays = connect_page(world, rest)
    assert world.stop(stopped) == 200
    rest.reply("after-the-stop-end")
    assert stays.read_until(b"after-the-stop-end"), "another project's stream went quiet"


@pytest.mark.parametrize("count", COUNTS)
def test_a_project_with_no_page_and_no_review_is_released_after_its_time(world, count):
    """Adversarial where: the release comes early, never comes for an attached
    project, takes a project that has an open review, or ends the process."""
    busy = world.start(world.project(), *SHORT)
    idle = [world.project(bare=True) for _ in range(count - 1)]
    since = time.monotonic()
    for project in idle:
        world.attach(project)
    ports = [project.port for project in idle]
    settled = time.monotonic()
    time.sleep(max(0.0, since + IDLE_SECONDS - 2 - time.monotonic()))
    assert list_open_ports(ports) == ports, "released before its time"

    time.sleep(max(0.0, settled + IDLE_SECONDS + 2 - time.monotonic()))
    assert list_open_ports(ports) == [], "not released after its time"
    assert busy.answers()
    world.attach(idle[0])
    assert idle[0].answers()


def test_the_first_project_idle_for_its_time_does_not_end_a_busy_one(world):
    """Adversarial where: the idle timer that ends the whole process still looks
    at the first project alone."""
    idle = world.start(world.project(bare=True), *SHORT)
    busy = world.attach(world.project())
    port = idle.port
    time.sleep(IDLE_SECONDS + 2)
    assert busy.answers(), "the whole service stopped"
    assert not port_open(port), "the idle first project was not released"


def test_releasing_the_last_project_ends_the_process(world):
    """Adversarial where: the last release closes its listener and leaves the
    process running on the main port."""
    world.start(world.project(bare=True), *SHORT)
    pid = world.read_record()["pid"]
    assert is_service(pid)
    assert wait_until(lambda: not reviewpost.is_alive(pid), IDLE_SECONDS + 5), "the process is still running"


@pytest.mark.parametrize("ends_with", [
    "a page leaving",
    "a Finish",
])
def test_the_time_starts_when_the_last_reason_to_stay_ends(world, ends_with):
    """Adversarial where: the time is counted from the attach, so a project is
    released the moment its review is finished or its last page leaves, or a
    connected page does not keep its project."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    port = project.port
    if ends_with == "a page leaving":
        page = connect_page(world, project, "live")
        reviewlib.closed_path(project.request_file()).write_bytes(b"")
        time.sleep(IDLE_SECONDS + 2)
        assert port_open(port), "released with a page connected"
        since = time.monotonic()
        page.leave()
    else:
        time.sleep(IDLE_SECONDS + 2)
        assert port_open(port), "released with an open review"
        since = time.monotonic()
        assert read_status(port, "POST", project.bar("/done"), body={}) == 200
    time.sleep(max(0.0, since + IDLE_SECONDS - 2 - time.monotonic()))
    assert port_open(port), "released before its time with nothing to do"
    assert wait_port_closed(port, 6), "not released after its time with nothing to do"


# -- the folder watch ----------------------------------------------------------

SHAPES = ["the only project", "an attached project"]


def one_or_attached(world, shape):
    """The only project of a service, or one attached to a service that has another."""
    return world.serve(1 if shape == "the only project" else 2, *SHORT)[-1]


@WINDOWS_ONLY
@pytest.mark.parametrize("kind", ["events", "live"])
@pytest.mark.parametrize("shape", SHAPES)
def test_the_watch_ends_its_time_after_the_last_page_leaves(world, shape, kind):
    """Adversarial where: the watch ends when any page leaves, ends at once or
    before its time, or never ends."""
    project = one_or_attached(world, shape)
    first, second = connect_page(world, project), connect_page(world, project, kind)
    assert not try_rename(project.folder), "a connected page does not watch the folder"

    first.leave()
    time.sleep(WATCH_SECONDS + 1.5)
    assert not try_rename(project.folder), "the watch ended with a page still connected"

    second.leave()
    time.sleep(WATCH_SECONDS - 1.5)
    assert not try_rename(project.folder), "the watch ended before its time"
    assert renames_within(project.folder, 5), "the folder is still held after the last page's time"
    assert project.answers(), "the listener went with the watch"


@WINDOWS_ONLY
@pytest.mark.parametrize("shape", SHAPES)
def test_a_page_that_returns_keeps_the_watch_and_one_that_comes_later_restarts_it(world, shape):
    """Adversarial where: the timer of a departed page is not cancelled when a
    page returns, or a watch that ended is never started again."""
    project = one_or_attached(world, shape)
    connect_page(world, project).leave()
    time.sleep(1.0)
    page = connect_page(world, project)
    time.sleep(WATCH_SECONDS + 1.0)
    assert not try_rename(project.folder), "the first page's timer ended the second page's watch"

    page.leave()
    assert renames_within(project.folder, WATCH_SECONDS + 4)
    connect_page(world, project)
    assert not try_rename(project.folder), "the watch did not start again"


@WINDOWS_ONLY
def test_a_watch_started_again_tells_its_page_what_changed(world):
    """Adversarial where: the watch is started again and its changes are not
    taken, so the page hears nothing."""
    project = one_or_attached(world, "the only project")
    connect_page(world, project).leave()
    assert renames_within(project.folder, WATCH_SECONDS + 4)
    again = connect_page(world, project)
    project.reply("heard-after-restart-end")
    assert again.read_until(b"heard-after-restart-end"), "the restarted watch tells the page nothing"


def end_a_watch(world, shape):
    project = one_or_attached(world, shape)
    page = connect_page(world, project)
    assert not try_rename(project.folder), "a connected page does not watch the folder"
    page.leave()
    assert renames_within(project.folder, WATCH_SECONDS + 4), "the watch did not end"
    return project


@WINDOWS_ONLY
@pytest.mark.parametrize("shape", SHAPES)
def test_no_ping_or_timer_starts_an_ended_watch_again(world, shape):
    """Adversarial where: a request on the port or a later timer adds the folder
    back to the watch."""
    project = end_a_watch(world, shape)
    reviewlib.closed_path(project.request_file()).write_bytes(b"")
    assert project.answers()
    assert renames_within(project.folder), "the folder is held again after /ping"
    time.sleep(WATCH_SECONDS + 1)
    assert renames_within(project.folder), "the folder is held again after a timer"


@mark_served_by("TASK-804", "/command, /state and /arrive, after TASK-801's /waiting")
@WINDOWS_ONLY
@pytest.mark.parametrize("shape", SHAPES)
def test_no_call_starts_an_ended_watch_again(world, monkeypatch, shape):
    """Adversarial where: a path that brings the index up to date (`/command`,
    `/waiting`, `/state`, `/arrive`) adds the folder back to the watch, or, with
    the watch gone, answers from an index that no longer sees new files."""
    project = end_a_watch(world, shape)
    port = project.port
    later = reviewlib.new_id()
    request = json.loads(project.request_file().read_text(encoding="utf-8"))
    request["id"] = later
    project.request_file(later).write_text(json.dumps(request), encoding="utf-8")

    def waiting():
        code, _, body = http_request(port, "GET", project.bar("/waiting?after=0"))
        assert code == 200 and later in [item[0] for item in json.loads(body)["items"]], \
            f"a review made while unwatched is not listed: {code} {body!r}"

    def command():
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project.folder))
        assert reviewpost.send(["--reply", project.rid, "n1", "answer while unwatched"]) == 0
        assert "answer while unwatched" in project.notes.read_text(encoding="utf-8")

    def state():
        assert post_call(port, project.secret, "state", {"review": later})[0] == 200

    def arrive():
        assert post_call(port, project.secret, "arrive", {"review": later})[0] == 200

    for name, act in (("/waiting", waiting), ("/command", command), ("/state", state), ("/arrive", arrive)):
        act()
        assert renames_within(project.folder), f"the folder is held again after {name}"


@WINDOWS_ONLY
def test_a_stream_the_service_ends_counts_as_a_page_leaving(world):
    """Adversarial where: only a client that closes its socket counts as gone,
    so a Finish, which ends the stream from the service's side, keeps the watch
    for good."""
    project = one_or_attached(world, "the only project")
    page = connect_page(world, project)
    assert read_status(project.port, "POST", project.bar("/done"), body={}) == 200
    assert page.ends(), "Finish did not end the stream"
    assert renames_within(project.folder, WATCH_SECONDS + 4)


@WINDOWS_ONLY
@pytest.mark.parametrize("count", COUNTS)
def test_one_projects_watch_ends_while_another_keeps_its_page(world, count):
    """Adversarial where: one timer or one page count covers the process, so no
    watch ends while any project has a page, or all end together."""
    projects = world.serve(count, *SHORT)
    pages = [connect_page(world, project) for project in projects]
    leaving, staying = projects[1::2], projects[0::2]
    for page in pages[1::2]:
        page.leave()
    time.sleep(WATCH_SECONDS + 2)
    for project in leaving:
        assert renames_within(project.folder), ("still held", project.folder.name)
    for project in staying:
        assert not try_rename(project.folder), ("its page is connected", project.folder.name)


# -- every route belongs to its project ----------------------------------------

@pytest.mark.parametrize("count", COUNTS)
def test_every_route_of_a_port_reads_and_writes_that_projects_files(world, count):
    """Adversarial where: a handler, or a helper under it, still reads the first
    project's vault after the port picked the project, so a page, record, file,
    note, record save or Finish of one project reaches another's folder."""
    projects = world.serve(count)
    for number, project in enumerate(projects):
        marker = f"marker-of-project-{number:02d}-end"
        page = project.vault / PAGE_REL
        page.write_bytes(page.read_bytes().replace(b"</body>", f"<p>{marker}</p></body>".encode("ascii")))
        (project.vault / RECORD_REL).write_bytes(f"# {marker}\n".encode("ascii"))
        (page.parent / "extra.css").write_text(f"/* {marker} */", encoding="utf-8")

    for number, project in enumerate(projects):
        marker = f"marker-of-project-{number:02d}-end".encode("ascii")
        port = project.port
        for name, path in (("page", project.page()), ("record", project.bar("/record?document=0")),
                           ("file beside the page", project.page("/files/extra.css"))):
            code, _, body = http_request(port, "GET", path)
            assert (code, marker in body) == (200, True), (number, name, code)
        code, _, body = http_request(port, "GET", project.bar())
        assert code == 200, (number, "bar", code)
        assets = re.findall(rb"/static/[0-9a-zA-Z]+\.(?:js|css)", body)
        assert assets, (number, "the bar names no script or style")
        for asset in assets:
            assert read_status(port, "GET", asset.decode("ascii")) == 200, (number, asset)

    others = {project: (project.vault / RECORD_REL).read_bytes() for project in projects}
    notes = {project: project.notes.read_bytes() for project in projects}
    target = projects[-1]
    note = make_note("n9")
    assert read_status(target.port, "POST", target.page("/message"),
                  body={"type": "notes", "rev": 1, "notes": [note]}) == 200
    base = hashlib.sha256(others[target]).hexdigest()
    assert read_status(target.port, "POST", target.bar("/record"),
                  body={"document": 0, "text": "# saved on the last project\n", "base": base}) == 200
    assert (target.vault / RECORD_REL).read_bytes() == b"# saved on the last project\n"
    assert "n9" in target.note_ids()
    assert read_status(target.port, "POST", target.bar("/done"), body={}) == 200
    assert reviewlib.has_ended(target.request_file())
    for project in projects[:-1]:
        assert (project.vault / RECORD_REL).read_bytes() == others[project], project.folder.name
        assert project.notes.read_bytes() == notes[project], project.folder.name
        assert not reviewlib.has_ended(project.request_file()), project.folder.name


@mark_served_by("TASK-804", "/command, after the bar, page, message and stream routes of TASK-800 to TASK-803")
@pytest.mark.parametrize("count", COUNTS)
def test_a_page_or_token_of_one_project_is_refused_by_another(world, count):
    """Adversarial where: the token is checked against a shared secret, or the
    Host and Origin checks of a route use another project's port."""
    projects = world.serve(count)
    for number, mine in enumerate(projects):
        other = projects[(number + 1) % count]
        port = other.port
        note = {"type": "notes", "rev": 1, "notes": [make_note("n7")]}
        before = other.notes.read_bytes()
        refused = {
            "bar with A's token": read_status(port, "GET", other.bar(token=mine.token)),
            "page with A's token": read_status(port, "GET", other.page(token=mine.token)),
            "stream with A's token": read_status(port, "GET", other.page("/events", token=mine.token)),
            "live with A's token": read_status(port, "GET", other.bar("/live?page=abcdefgh1234", token=mine.token)),
            "post with A's token": read_status(port, "POST", other.page("/message", token=mine.token), body=note),
            "post from a page of A": read_status(port, "POST", other.page("/message"), body=note,
                                            origin=f"http://127.0.0.1:{mine.port}"),
            "post from localhost of A": read_status(port, "POST", other.page("/message"), body=note,
                                               origin=f"http://localhost:{mine.port}"),
            "post from a sandboxed page": read_status(port, "POST", other.page("/message"), body=note, origin="null"),
            "Host of A": read_status(port, "GET", other.bar(), host=f"127.0.0.1:{mine.port}"),
            "/command proved with A's secret": post_call(
                port, mine.secret, "command", {"args": ["--reply", other.rid, "n1", "intruder"]})[0],
        }
        assert refused == dict.fromkeys(refused, 403), (number, refused)
        assert other.notes.read_bytes() == before, number
        assert read_status(port, "GET", other.bar(), host=f"localhost:{port}") == 200, number
        assert read_status(port, "GET", other.page()) == 200, number


@mark_served_by("TASK-804", "/command")
@pytest.mark.parametrize("count", COUNTS)
def test_the_reply_command_writes_the_notes_of_the_project_it_runs_in_only(world, monkeypatch, count):
    """Adversarial where: `/command` acts on the first project whatever port
    took it, signs its answer with the first project's secret, so the real
    client takes the answer for no answer, or starts a folder watch."""
    projects = world.serve(count)
    for number in (count - 1, 0):
        mine = projects[number]
        before = {project: project.notes.read_bytes() for project in projects}
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(mine.folder))
        code = reviewpost.send(["--reply", mine.rid, "n1", f"answer for project {number}"])
        assert code == 0, (number, code)
        assert f"answer for project {number}" in mine.notes.read_text(encoding="utf-8")
        for project in projects:
            if project is not mine:
                assert project.notes.read_bytes() == before[project], (number, project.folder.name)
        if sys.platform == "win32":
            assert renames_within(mine.folder), ("held after /command", number)


@mark_served_by("TASK-804", "/state and /arrive, after TASK-802's messages and TASK-803's stream")
@pytest.mark.parametrize("count", COUNTS)
def test_what_the_service_tells_a_page_comes_from_its_own_project(world, count):
    """Adversarial where: the open streams, page sessions, saved revision
    numbers or bar viewers are kept under the review id alone, so projects whose
    ids match share a reply, a revision count or a tab."""
    projects = world.serve(count)
    streams = [connect_page(world, project) for project in projects]
    for number in sorted({0, 1, count - 1}):
        projects[number].reply(f"reply-only-for-{number:02d}-end")
        marker = f"reply-only-for-{number:02d}-end".encode("ascii")
        assert streams[number].read_until(marker), ("the page of this project heard nothing", number)
        for other, stream in enumerate(streams):
            if other != number:
                assert not stream.read_until(marker, 0.05), ("heard another project's reply", number, other)

    first, second = projects[0], projects[1]
    for project, rev in ((first, 10), (second, 1)):
        assert read_status(project.port, "GET", project.page()) == 200
        note = make_note(f"rev{rev}")
        assert read_status(project.port, "POST", project.page("/message"),
                      body={"type": "notes", "rev": rev, "notes": [note]}) == 200
    assert "rev1" in second.note_ids(), "a low revision of one project was dropped for a higher one of another"

    world.hold(second.port, second.live())
    time.sleep(0.5)
    tabs = {}
    for project in (first, second):
        tabs[project] = json.loads(post_call(project.port, project.secret, "state", {"review": project.rid})[2])["tabs"]
    assert (tabs[first], tabs[second]) == (0, 1)
    arrived = json.loads(post_call(first.port, first.secret, "arrive", {"review": first.rid})[2])
    assert arrived == {"moved": 0, "here": 0}, arrived


# -- what a page is, what keeps a project, and what is watched ------------------

# The longest past its due time that a release is waited for.
SLACK = 3
READ_PAGE = "a page to read"
REVISABLE = "an answered revisable review"


def times(watch, idle):
    return "--watch-release-seconds", str(watch), "--idle-release-seconds", str(idle)


def sleep_until(moment):
    time.sleep(max(0.0, moment - time.monotonic()))


def read_cpu_seconds(pid):
    """The processor time process `pid` has used."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        handle = kernel.OpenProcess(0x1000, False, pid)
        assert handle, ctypes.get_last_error()
        try:
            spent = [wintypes.FILETIME() for _ in range(4)]
            assert kernel.GetProcessTimes(handle, *[ctypes.byref(item) for item in spent])
            return sum((item.dwHighDateTime << 32) + item.dwLowDateTime for item in spent[2:]) / 1e7
        finally:
            kernel.CloseHandle(handle)
    fields = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def is_held_open(held):
    """Whether the service took the request on `held` and has not refused it."""
    first = held.received.split(b"\r\n")[0]
    return not held.closed_by_service and (not held.received or b" 200 " in first)


def open_live(world, project, rid):
    """A bar's live request for the review `rid`, which need not exist."""
    held = world.hold(project.port, f"/r/{rid}/{token_for(project.secret, rid)}/live?page=abcdefgh1234")
    held.read_until(b"\r\n", 0.3)
    assert is_held_open(held), held.received
    time.sleep(0.2)
    return held


def open_events(world, project, rid):
    held = world.hold(project.port, f"/r/{rid}/{PAGE}/{token_for(project.secret, rid)}/events")
    assert held.read_until(b"\r\n\r\n") and b" 200 " in held.received.split(b"\r\n")[0], held.received
    time.sleep(0.5)
    return held


def reset(held):
    """Drop a page's connection with a TCP reset, as a killed browser does."""
    linger = struct.pack("HH" if sys.platform == "win32" else "ii", 1, 0)
    held.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
    held.sock.close()


def close_review(project, rid=None):
    reviewlib.closed_path(project.request_file(rid)).write_bytes(b"")


def move_documents(project, rid, sub):
    """Have the review `rid` list its two documents in `specs/<sub>/`, as copies
    of the template's; a `rid` other than the template's makes a second review."""
    text = project.request_file().read_text(encoding="utf-8")
    old = re.search(r"specs/(?:[a-z/]+/)?SPEC-001-x\.", text)
    assert old and text.count(old.group()) >= 2, text
    request = json.loads(text.replace(old.group(), f"specs/{sub}/SPEC-001-x."))
    request["id"] = rid
    folder = project.vault / "specs" / sub
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("SPEC-001-x.md", "SPEC-001-x.html"):
        shutil.copyfile(project.vault / "specs" / name, folder / name)
    project.request_file(rid).write_text(json.dumps(request), encoding="utf-8")
    located = reviewlib.locate(project.vault, request)
    assert located is not None, request
    assert all(is_same_folder(path.parent, folder) for _, path in located[1]), located[1]


def end_by_age(project, rid, seconds, kind):
    """Make the review `rid` end by age `seconds` from now."""
    path = project.request_file(rid)
    request = json.loads(path.read_text(encoding="utf-8"))
    then = time.time() - reviewlib.REVISE_SECONDS + seconds
    if kind == READ_PAGE:
        request["read_only"] = True
        path.write_text(json.dumps(request), encoding="utf-8")
        os.utime(path, (then, then))
    else:
        request["revisable"] = True
        path.write_text(json.dumps(request), encoding="utf-8")
        verdict = {"id": request["id"], "verdict": "approved", "files": [],
                   "at": datetime.fromtimestamp(then, timezone.utc).isoformat()}
        reviewlib.verdict_path(path).write_text(json.dumps(verdict), encoding="utf-8")
        reviewlib.taken_path(path, None).write_bytes(b"")
    assert not reviewlib.has_ended(path), (kind, "ended already")
    assert reviewlib.has_ended(path, now=time.time() + seconds + 1), (kind, "does not end by age")


def remove_folder(folder):
    shutil.rmtree(folder)
    assert wait_until(lambda: not folder.exists(), 5), f"{folder} was not removed"


def restore_folder(backup, folder):
    """Make `folder` again. A removed folder that a handle is still on refuses
    until the handle is closed."""
    deadline = time.monotonic() + 5
    while True:
        try:
            shutil.copytree(backup, folder, dirs_exist_ok=True)
            return
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def held_within(folder, seconds):
    """Whether something comes to hold a handle inside `folder` within `seconds`."""
    deadline = time.monotonic() + seconds
    while try_rename(folder):
        if time.monotonic() > deadline:
            return False
        time.sleep(0.3)
    return True


def test_only_the_reviews_own_token_makes_a_page(world):
    """Adversarial where: the shape of the path alone makes a page, so a request
    with another review's or another project's token is held, watches the folder
    and keeps the project from being released."""
    other = world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    close_review(project)
    since = time.monotonic()
    port, rid = project.port, project.rid
    wrong = {
        "another project's secret": token_for(other.secret, rid),
        "another review's token": token_for(project.secret, reviewlib.new_id()),
        "a token of zeros": "0" * 64,
        "the token cut short": project.token[:-1],
    }
    answered = {}
    for name, token in wrong.items():
        for kind, path in (("events", project.page("/events", token=token)),
                           ("live", project.bar("/live?page=abcdefgh1234", token=token))):
            held = world.hold(port, path)
            held.read_until(b"\r\n", 2)
            answered[f"{name}, {kind}"] = held.received.split(b"\r\n")[0].split(b" ")[1:2]
    assert answered == dict.fromkeys(answered, [b"403"]), answered
    if sys.platform == "win32":
        assert renames_within(project.folder, 1), "a refused request watches the folder"
    assert wait_port_closed(port, max(0.0, since + IDLE_SECONDS - time.monotonic()) + SLACK), \
        "a refused request keeps the project"


@pytest.mark.parametrize("case", ["a live request for a closed review", "a live request for a review that is gone"])
def test_a_page_keeps_its_own_project_until_it_is_gone(world, case):
    """Adversarial where: a page counts for the release only while its review is
    open or has a request file, a connection dropped by a reset is never seen as
    gone, or one page count covers every project. A live request is the page that
    outlives its review: the stream of one that is over ends."""
    world.start(world.project(), *SHORT)
    closed = case.endswith("closed review")
    project = world.attach(world.project(bare=not closed))
    bare = world.attach(world.project(bare=True))
    port, bare_port = project.port, bare.port
    page = open_live(world, project, project.rid if closed else reviewlib.new_id())
    if closed:
        close_review(project)
    time.sleep(IDLE_SECONDS + 2)
    assert port_open(port), "released with a page connected"
    assert not port_open(bare_port), "one project's page keeps another"
    since = time.monotonic()
    reset(page)
    sleep_until(since + IDLE_SECONDS - 2)
    assert port_open(port), "released before its time after the page left"
    assert wait_port_closed(port, 2 + SLACK), "a page dropped by a reset still keeps its project"


@WINDOWS_ONLY
def test_a_stream_keeps_the_watch_of_its_own_project_until_it_is_reset(world):
    """Adversarial where: a stream does not count as a page, one that is dropped
    by a reset is never seen as gone, or one page count covers every project.
    The review stays open, so the stream does too and the project is kept: what
    the page alone keeps is the watch."""
    other = world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    connect_page(world, other).leave()
    page = connect_page(world, project)
    time.sleep(WATCH_SECONDS + 1.5)
    assert not page.ends(0.2), "the stream of an open review ended"
    assert not try_rename(project.folder), "the watch ended with a stream connected"
    assert renames_within(other.folder, 5), "one project's page keeps the watch of another"
    since = time.monotonic()
    reset(page)
    sleep_until(since + WATCH_SECONDS - 1.5)
    assert not try_rename(project.folder), "the watch ended before its time after the page left"
    assert renames_within(project.folder, 5), "a page dropped by a reset still keeps the watch"
    assert project.answers(), "a project with an open review was released"


def test_every_page_that_comes_and_goes_starts_the_release_time_anew(world):
    """Adversarial where: the release timer of an earlier departure runs on while
    another page comes and goes, so the project is released less than its time
    after the last page left, or a page that returns does not stop the timer."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project(bare=True))
    port, secret = project.port, project.secret
    rid = reviewlib.new_id()
    open_live(world, project, rid).leave()
    first_left = time.monotonic()
    time.sleep(3)
    open_live(world, project, rid).leave()
    last_left = time.monotonic()
    sleep_until(first_left + IDLE_SECONDS + 1.5)
    assert port_open(port), "the first page's timer released the project"
    page = open_live(world, project, rid)
    sleep_until(last_left + IDLE_SECONDS + 2)
    assert port_open(port), "released with a page that returned"
    since = time.monotonic()
    page.leave()
    sleep_until(since + IDLE_SECONDS - 2)
    assert port_open(port), "released before its time after the page left"
    assert wait_port_closed(port, 2 + SLACK), "not released after its time"
    world.attach(project)
    assert (project.port, project.secret) == (port, secret), "a released project lost its address"


def test_the_reviews_that_are_open_decide_which_project_is_released(world):
    """Adversarial where: the release looks for request files alone (a closed or
    answered review keeps its project), drops a half-written request or a page to
    read inside its window, never reads the files again after the attach, or
    reads them once more and never arms the timer again."""
    busy = world.start(world.project(), *SHORT)
    half, later_made = "a half-written request", "a review made after the attach"
    young, closed = "a page to read in its window", "a closed review"
    answered, past = "an answered review that is not revisable", "a page to read past its window"
    rows = {name: world.project(bare=name in (half, later_made))
            for name in (half, later_made, young, closed, answered, past)}
    rid = busy.rid
    rows[half].request_file(rid).parent.mkdir(parents=True)
    rows[half].request_file(rid).write_text('{"id": ', encoding="utf-8")
    end_by_age(rows[young], rid, 3600, READ_PAGE)
    close_review(rows[closed])
    end_by_age(rows[answered], rid, 3600, REVISABLE)
    request = json.loads(rows[answered].request_file().read_text(encoding="utf-8"))
    rows[answered].request_file().write_text(json.dumps({**request, "revisable": False}), encoding="utf-8")
    end_by_age(rows[past], rid, 3600, READ_PAGE)
    then = time.time() - reviewlib.REVISE_SECONDS - 60
    os.utime(rows[past].request_file(), (then, then))
    ended = {name: reviewlib.has_ended(rows[name].request_file(rid)) for name in (young, closed, answered, past)}
    assert ended == {young: False, closed: True, answered: True, past: True}

    for project in rows.values():
        world.attach(project)
    ports = {name: project.port for name, project in rows.items()}
    rows[later_made].request_file(rid).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(busy.request_file(), rows[later_made].request_file(rid))
    assert [name for name in (half, later_made) if reviewlib.has_ended(rows[name].request_file(rid))] == []

    # Two and a half release times, so a timer that is armed only once has run out.
    time.sleep(IDLE_SECONDS * 2.5)
    served = {name: port_open(port) for name, port in ports.items()}
    assert served == {name: name in (half, later_made, young) for name in ports}

    since = time.monotonic()
    for name in (half, later_made):
        close_review(rows[name], rid)
    for name in (half, later_made):
        assert wait_port_closed(ports[name], max(0.0, since + IDLE_SECONDS + SLACK - time.monotonic())), \
            f"not released after its last review ended: {name}"
    assert port_open(ports[young])


def test_the_release_time_starts_when_the_last_review_ends_by_age(world):
    """Adversarial where: no timer is set for a review's end by age, so the end
    is seen only when the release timer next fires; the timer is set for the
    first review alone; or the time counts from the attach or from the last page
    rather than from the last end."""
    world.start(world.project(), *SHORT)
    project = world.project()
    second = reviewlib.new_id()
    move_documents(project, second, "other")
    # The later end falls after one release time and well before two, so a
    # service that only reads the files when the release timer fires lets go at
    # two release times, short of the time counted from the end.
    first_end, last_end = 3, IDLE_SECONDS + 4
    end_by_age(project, second, first_end, READ_PAGE)
    end_by_age(project, project.rid, last_end, REVISABLE)
    ends_at = time.monotonic() + last_end
    world.attach(project)
    port = project.port
    open_live(world, project, project.rid).leave()

    sleep_until(ends_at + IDLE_SECONDS - 1.5)
    assert port_open(port), "released less than its time after the last review ended"
    assert wait_port_closed(port, 1.5 + SLACK), "a review that ended by age still counts as open"
    if sys.platform == "win32":
        assert renames_within(project.folder), "the folder of a released project is held"


@WINDOWS_ONLY
def test_no_release_or_age_timer_starts_an_ended_watch_again(world):
    """Adversarial where: the timer that reads the open reviews again, or the one
    for a review's end by age, opens the watch of a project whose watch ended."""
    world.start(world.project(), *times(2, 3))
    project = world.attach(world.project())
    second = reviewlib.new_id()
    move_documents(project, second, "other")
    end_by_age(project, second, 7, READ_PAGE)
    ages = time.monotonic() + 7
    page = connect_page(world, project)
    assert not try_rename(project.folder), "a connected page does not watch the folder"
    page.leave()
    assert renames_within(project.folder, 2 + 4), "the watch did not end"
    while time.monotonic() < ages + 4:
        assert renames_within(project.folder, 1), "a timer holds the folder again"
        time.sleep(1.0)
    assert project.answers()


@contextlib.contextmanager
def refused_to_be_listed(folder):
    """Has `folder` refuse to be listed until the block ends; the files in it can
    be opened by their names."""
    def change(deny):
        if sys.platform != "win32":
            return folder.chmod(0o300 if deny else 0o700)
        rule = ["/deny", "*S-1-1-0:(RD)"] if deny else ["/remove:d", "*S-1-1-0"]
        subprocess.run(["icacls", str(folder), *rule], check=True, capture_output=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)

    change(True)
    try:
        try:
            os.listdir(folder)
        except PermissionError:
            pass
        else:
            pytest.skip("this user may list every folder")
        yield
    finally:
        change(False)


def test_a_review_folder_that_cannot_be_listed_when_the_release_is_due_keeps_its_project(world):
    """Adversarial where: a listing that failed is taken for a folder with no
    review, so a project with an open review is released at that moment."""
    world.start(world.project(), *times(2, 3))
    project = world.attach(world.project())
    port = project.port
    connect_page(world, project).leave()
    left = time.monotonic()
    sleep_until(left + 2)
    with refused_to_be_listed(reviewlib.review_dir(project.vault)):
        sleep_until(left + 4)
    assert not reviewlib.has_ended(project.request_file())
    assert not wait_port_closed(port, 1), "a project with an open review was released"


def test_a_stopped_projects_timers_do_not_act_on_its_next_attach(world):
    """Adversarial where: the release or watch timer armed before `/stop` is kept
    under the port, which the next attach takes again, so it releases the new
    project early or ends the watch of its new page."""
    watch, idle = 4, 6
    world.start(world.project(), *times(watch, idle))
    bare = world.attach(world.project(bare=True))
    port = bare.port
    attached = time.monotonic()
    time.sleep(idle - 2)
    assert world.stop(bare) == 200
    assert wait_port_closed(port, 5)
    world.attach(bare)
    again = time.monotonic()
    assert bare.port == port, "the test needs the same port"
    sleep_until(attached + idle + 1.5)
    assert port_open(port), "the timer of the stopped project released the new one"
    assert wait_port_closed(port, max(0.0, again + idle + SLACK - time.monotonic())), \
        "not released after its time"

    project = world.attach(world.project())
    connect_page(world, project).leave()
    left = time.monotonic()
    assert world.stop(project) == 200
    assert wait_port_closed(project.port, 5)
    world.attach(project)
    if sys.platform == "win32":
        assert renames_within(project.folder), "the watch outlived the stop"
    page = connect_page(world, project)
    sleep_until(left + watch + 1.5)
    assert not page.ends(0.2), "the new page's stream ended"
    if sys.platform == "win32":
        assert not try_rename(project.folder), "the stopped project's timer ended the new watch"


def test_a_page_stays_a_page_longer_than_a_request_may_take(world):
    """Adversarial where: the 30 s a connection has to send its request also run
    for a stream or a live request the service holds, so an open page is dropped
    and its watch and its project go with it. The stream is of an open review and
    the live request of a closed one, whose project only the page keeps."""
    world.start(world.project(), *SHORT)
    projects = {kind: world.attach(world.project()) for kind in ("events", "live")}
    pages = {kind: connect_page(world, project, kind) for kind, project in projects.items()}
    close_review(projects["live"])
    time.sleep(33)
    assert {name: page.ends(0.2) for name, page in pages.items()} == {"events": False, "live": False}
    for kind, project in projects.items():
        assert project.answers(), f"the project went under an open page: {kind}"
        if sys.platform == "win32":
            assert not try_rename(project.folder), f"the watch ended under an open page: {kind}"


def test_the_watch_time_is_sixty_seconds_when_no_flag_sets_it(world):
    """Adversarial where: the default of the watch time is zero or another number
    than 60 s, or the default of the release time is short."""
    project = world.start(world.project())
    bare = world.attach(world.project(bare=True))
    connect_page(world, project).leave()
    left = time.monotonic()
    sleep_until(left + 55)
    if sys.platform == "win32":
        assert not try_rename(project.folder), "the watch ended before 60 s"
        assert renames_within(project.folder, 11), "the watch did not end after 60 s"
    assert bare.answers(), "a project was released before its hour"


@WINDOWS_ONLY
def test_only_the_folders_of_open_pages_are_watched(world):
    """Adversarial where: the folder of every open review is watched, a page's
    folder is not watched at all, one page leaving ends the watch of a folder
    another page shares, or a page folder stays watched for the watch time after
    its last page left."""
    # A watch time far above the second a page folder is given to come free.
    world.start(world.project(), *times(20, 60))
    project = world.attach(world.project())
    other_rid = reviewlib.new_id()
    move_documents(project, project.rid, "deep/nest")
    move_documents(project, other_rid, "other/nest")
    deep, other = project.vault / "specs" / "deep", project.vault / "specs" / "other"
    assert try_rename(deep) and try_rename(other), "held with no page"

    first, twin = connect_page(world, project), connect_page(world, project)
    assert not try_rename(deep), "the folder of an open page is not watched"
    assert try_rename(other), "the folder of a review with no page is watched"

    second = open_events(world, project, other_rid)
    assert not try_rename(other), "the folder of a second open page is not watched"

    second.leave()
    assert renames_within(other, 1), "the folder of a departed page is still watched"
    first.leave()
    time.sleep(1)
    assert not try_rename(deep), "one of two pages leaving ended the watch of their folder"
    twin.leave()
    assert renames_within(deep, 1), "the page's folder is held after its last page left"
    assert not try_rename(project.vault / "tmp"), "the project's watch ended with the page folder's"


WATCHED = ["the review folder", "the folder of a page", "a page folder behind a junction"]


def watch_a_folder(world, case):
    """A project with one connected page: `(project, page, watched, guard)`,
    where `guard` cannot be renamed while a handle is held inside it."""
    project = world.attach(world.project())
    if case == "the review folder":
        guard = project.vault / "tmp"
        watched = reviewlib.review_dir(project.vault)
        page = connect_page(world, project, "live")
    else:
        move_documents(project, project.rid, "deep/nest")
        watched = project.vault / "specs" / "deep" / "nest"
        guard = watched.parent
        if case.endswith("junction"):
            import _winapi

            store = project.vault / "elsewhere" / "store"
            store.mkdir(parents=True)
            shutil.move(str(watched), str(store / "nest"))
            _winapi.CreateJunction(str(store / "nest"), str(watched))
            watched, guard = store / "nest", store
        page = connect_page(world, project)
    assert not try_rename(guard), f"{case} is not watched while its page is open"
    return project, page, watched, guard


@WINDOWS_ONLY
@pytest.mark.parametrize("case", WATCHED)
def test_a_removed_folder_is_watched_again_once_it_is_made_again(world, case):
    """Adversarial where: a lost watch is dropped for good or retried once only,
    keeps its handle so the folder cannot be made again, or is not retried for
    the folder of a page reached through a link."""
    world.start(world.project(), *times(WATCH_SECONDS, 60))
    project, page, watched, guard = watch_a_folder(world, case)
    backup = world.base / "backup"
    shutil.copytree(watched, backup)
    remove_folder(watched)
    time.sleep(3.5)
    restore_folder(backup, watched)
    assert held_within(guard, 2.5), "the folder made again is not watched"
    assert project.answers()
    page.leave()
    assert renames_within(guard, WATCH_SECONDS + 4), "the watch made again does not end"


@WINDOWS_ONLY
@pytest.mark.parametrize("case", WATCHED[:2])
def test_the_retry_of_a_removed_folder_ends_with_the_watch(world, case):
    """Adversarial where: the 1 s retry of a removed folder outlives the last
    page, so it watches a folder made after the watch ended."""
    world.start(world.project(), *times(2, 60))
    project, page, watched, guard = watch_a_folder(world, case)
    backup = world.base / "backup"
    shutil.copytree(watched, backup)
    remove_folder(watched)
    time.sleep(1.5)
    page.leave()
    time.sleep(2 + 1.5)
    restore_folder(backup, watched)
    time.sleep(2.5)
    assert renames_within(guard, 1), "a retry watched the folder after the watch ended"
    assert project.answers()


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="processor time is read on Windows and Linux")
def test_the_timers_and_the_watch_use_no_processor_time(world):
    """Adversarial where: a timer that has fired stays due, so the loop polls
    with no timeout, or the retry of a removed folder runs without its 1 s."""
    world.start(world.project(), *times(2, 60))
    project = world.attach(world.project())
    move_documents(project, project.rid, "deep/nest")
    second = reviewlib.new_id()
    move_documents(project, second, "other")
    end_by_age(project, second, 4, READ_PAGE)
    ages = time.monotonic() + 4
    pid = world.read_record()["pid"]

    def used(seconds):
        before = read_cpu_seconds(pid)
        time.sleep(seconds)
        return read_cpu_seconds(pid) - before

    spent = {}
    page = connect_page(world, project)
    spent["with a page connected"] = used(3)
    page.leave()
    sleep_until(ages + 2)
    spent["after the watch ended and a review ended by age"] = used(5)
    connect_page(world, project)
    shutil.rmtree(project.vault / "specs" / "deep")
    time.sleep(1.5)
    spent["while a watched folder is gone"] = used(4)
    assert {name: seconds for name, seconds in spent.items() if seconds > 0.25} == {}, spent
    assert project.answers()


def test_a_second_attach_of_an_idle_project_starts_its_release_time_anew(world):
    """Adversarial where: an attach of a project already served changes nothing
    about its release, so the command line that just attached loses it when the
    time of the first attach runs out."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project(bare=True))
    port = project.port
    first = time.monotonic()
    time.sleep(3)
    world.attach(project)
    again = time.monotonic()
    sleep_until(first + IDLE_SECONDS + 1.5)
    assert port_open(port), "released at the time of the first attach"
    assert wait_port_closed(port, max(0.0, again + IDLE_SECONDS + SLACK - time.monotonic())), \
        "not released after its time"


@pytest.mark.parametrize("how", ["closed", "answered and not revisable"])
def test_the_stream_of_a_review_that_is_over_is_refused(world, how):
    """Adversarial where: `/events` looks at the token alone, or at the request
    file alone, so the page of a review that is over is held, watches the folder
    and keeps the project."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    if how == "closed":
        close_review(project)
    else:
        end_by_age(project, project.rid, 3600, REVISABLE)
        request = json.loads(project.request_file().read_text(encoding="utf-8"))
        project.request_file().write_text(json.dumps({**request, "revisable": False}), encoding="utf-8")
    assert reviewlib.has_ended(project.request_file())
    since = time.monotonic()
    port = project.port
    held = world.hold(port, project.page("/events"))
    held.read_until(b"\r\n", 2)
    assert held.received.split(b"\r\n")[0].split(b" ")[1:2] == [b"410"], held.received
    if sys.platform == "win32":
        assert renames_within(project.folder, 1), "a refused stream watches the folder"
    assert wait_port_closed(port, max(0.0, since + IDLE_SECONDS - time.monotonic()) + SLACK), \
        "a refused stream keeps the project"


@WINDOWS_ONLY
def test_a_live_request_watches_the_review_folder_alone(world):
    """Adversarial where: a live request watches the folders of the documents
    its review lists, or no folder at all."""
    world.start(world.project(), *SHORT)
    project = world.attach(world.project())
    move_documents(project, project.rid, "deep/nest")
    connect_page(world, project, "live")
    assert not try_rename(project.vault / "tmp"), "the review folder is not watched"
    assert renames_within(project.vault / "specs" / "deep", 1), "a live request watches a page folder"
