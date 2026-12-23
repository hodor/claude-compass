"""One review service process serves many projects, each on its own port.

The interface these tests hold the service to.

    service = reviewserve.Service(<first vault>, port=P)
    service.start()
    service.attach(<another vault>)
        Adds a project inside the running process, on a listener of its own.
        `<vault>/tmp/review/serve.json` (`{"port", "pid", "secret"}`) then names
        the project's port and secret. The port is the one `serve.json` already
        names when it is free, else a free one; the secret is kept.

Every route of a project is served on that project's port, with its own Host,
Origin, token and `/ping` proof. `POST /stop` on a port releases that project
alone. A project's folders are watched from the time a page of it connects (its
event stream or its bar's live request) until 60 s after the last page leaves.
A project with no page and no open review for 3,600 s is released.

Time: the service's waits of 60 s and 3,600 s are timers of its loop, measured
with `time.monotonic` or `time.time` looked up on the `time` module, so a test
moves the clock forward and sends one request to wake the loop.

Adversarial themes: a handler that still reads the first project's vault,
secret or port; a map keyed by review id alone, shared by projects whose ids
collide; a watch or an idle timer that belongs to the process instead of the
project; a watch that a later request starts again; a background process whose
working folder or interpreter lies inside a project.

Every project is a copy of one template, so all of them hold the same review id.
"""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import webbrowser
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from commands import review as review_command  # noqa: E402
from tests.test_review_notes import COMPASS, make_message, make_note, make_notes_body  # noqa: E402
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

OWNER_RANGE = range(8760, 8970)
PAGE = 1
RECORD_REL = "specs/SPEC-001-x.md"
PAGE_REL = "specs/SPEC-001-x.html"
COUNTS = [2, 20]
WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32",
                                  reason="only Windows refuses to rename a folder that is watched or is in use")


# -- the clock ---------------------------------------------------------------

class Clock:
    """`time.monotonic` and `time.time` run at their own pace, shifted forward
    by what the test has added."""

    def __init__(self, monkeypatch):
        self.offset = 0.0
        real_monotonic, real_time = time.monotonic, time.time
        monkeypatch.setattr(time, "monotonic", lambda: real_monotonic() + self.offset)
        monkeypatch.setattr(time, "time", lambda: real_time() + self.offset)

    def now(self):
        return time.monotonic()

    def reach(self, since, seconds):
        """Move forward until `seconds` have passed since `since`."""
        self.offset += max(0.0, seconds - (time.monotonic() - since))


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def wake(port):
    """Requests that wake the loop, so its due timers run."""
    for _ in range(2):
        http_request(port, "GET", "/ping")
        time.sleep(0.2)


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
    def info(self):
        return json.loads((reviewlib.review_dir(self.vault) / "serve.json").read_text(encoding="utf-8"))

    @property
    def port(self):
        return self.info["port"]

    @property
    def secret(self):
        return self.info["secret"]

    @property
    def token(self):
        return token_for(self.secret, self.rid)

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


class World:
    """Scratch projects and the one service that serves them."""

    def __init__(self, base, template):
        self.base = base
        self.template = template
        self.made = 0
        self.services = []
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
        return Project(folder, rid)

    def start(self, first, **options):
        service = reviewserve.Service(first.vault, port=free_start_port(1), **options)
        service.start()
        self.services.append(service)
        return service

    def serve(self, count, **options):
        """`(service, projects)`: one process serving `count` projects."""
        projects = [self.project() for _ in range(count)]
        service = self.start(projects[0], **options)
        for project in projects[1:]:
            service.attach(project.vault)
        return service, projects

    def hold(self, port, path):
        held = HeldRequest(port, path)
        self.holds.append(held)
        return held

    def close(self):
        for held in self.holds:
            held.leave()
        for service in self.services:
            service.stop()


@pytest.fixture
def world(tmp_path_factory, template, monkeypatch):
    open_listener = getattr(reviewserve, "open_listener", None)

    def never_the_owner_range(port):
        if port in OWNER_RANGE:
            raise OSError("a test never listens on the review ports of the machine")
        return open_listener(port)

    if open_listener is not None:
        monkeypatch.setattr(reviewserve, "open_listener", never_the_owner_range)
    world = World(tmp_path_factory.mktemp("w"), template)
    yield world
    world.close()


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


def connect_page(world, project, kind="events"):
    """A connected page of `project`: its event stream or its bar's live
    request, held by the service."""
    if kind == "events":
        held = world.hold(project.port, project.page("/events"))
        assert held.read_until(b"\r\n\r\n"), "the event stream did not open"
        assert held.received.startswith(b"HTTP/1.1 200") or b" 200 " in held.received.split(b"\r\n")[0], held.received
    else:
        held = world.hold(project.port, project.live())
    time.sleep(0.5)
    return held


def status(port, method, path, **options):
    return http_request(port, method, path, **options)[0]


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


# -- every route belongs to its project ---------------------------------------

@pytest.mark.parametrize("count", COUNTS)
def test_each_project_gets_a_port_and_a_secret_of_its_own(world, count):
    """Adversarial where: an attached project is given the first project's port
    or secret, its `serve.json` is not written or names another process, or one
    `/ping` proof answers for every project."""
    _, projects = world.serve(count)
    infos = [project.info for project in projects]
    assert len({info["port"] for info in infos}) == count
    assert len({info["secret"] for info in infos}) == count
    assert not [info["port"] for info in infos if info["port"] in OWNER_RANGE]
    assert {info["pid"] for info in infos} == {os.getpid()}
    nonce = "n0" * 16
    for project in projects:
        answer = json.loads(http_request(project.port, "GET", f"/ping?nonce={nonce}")[2])
        assert answer["proof"] == reviewserve.ping_proof(project.secret, nonce), project.folder.name


@pytest.mark.parametrize("count", COUNTS)
def test_every_route_of_a_port_reads_and_writes_that_projects_files(world, count):
    """Adversarial where: a handler, or a helper under it, still reads the first
    project's vault after the port picked the project, so a page, record, file,
    note, record save or Finish of one project reaches another's folder."""
    _, projects = world.serve(count)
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
            assert status(port, "GET", asset.decode("ascii")) == 200, (number, asset)

    others = {project: (project.vault / RECORD_REL).read_bytes() for project in projects}
    notes = {project: project.notes.read_bytes() for project in projects}
    target = projects[-1]
    note = make_note("n9")
    assert status(target.port, "POST", target.page("/message"),
                  body={"type": "notes", "rev": 1, "notes": [note]}) == 200
    base = hashlib.sha256(others[target]).hexdigest()
    assert status(target.port, "POST", target.bar("/record"),
                  body={"document": 0, "text": "# saved on the last project\n", "base": base}) == 200
    assert (target.vault / RECORD_REL).read_bytes() == b"# saved on the last project\n"
    assert "n9" in target.note_ids()
    assert status(target.port, "POST", target.bar("/done"), body={}) == 200
    assert reviewlib.has_ended(target.request_file())
    for project in projects[:-1]:
        assert (project.vault / RECORD_REL).read_bytes() == others[project], project.folder.name
        assert project.notes.read_bytes() == notes[project], project.folder.name
        assert not reviewlib.has_ended(project.request_file()), project.folder.name


@pytest.mark.parametrize("count", COUNTS)
def test_a_page_or_token_of_one_project_is_refused_by_another(world, count):
    """Adversarial where: the token is checked against a shared secret, or the
    Host and Origin checks use the first project's port or accept any port the
    process listens on, so a page of A reads or writes B."""
    _, projects = world.serve(count)
    for number, mine in enumerate(projects):
        other = projects[(number + 1) % count]
        port = other.port
        note = {"type": "notes", "rev": 1, "notes": [make_note("n7")]}
        before = other.notes.read_bytes()
        refused = {
            "bar with A's token": status(port, "GET", other.bar(token=mine.token)),
            "page with A's token": status(port, "GET", other.page(token=mine.token)),
            "stream with A's token": status(port, "GET", other.page("/events", token=mine.token)),
            "live with A's token": status(port, "GET", other.bar("/live?page=abcdefgh1234", token=mine.token)),
            "post with A's token": status(port, "POST", other.page("/message", token=mine.token), body=note),
            "post from a page of A": status(port, "POST", other.page("/message"), body=note,
                                            origin=f"http://127.0.0.1:{mine.port}"),
            "post from localhost of A": status(port, "POST", other.page("/message"), body=note,
                                               origin=f"http://localhost:{mine.port}"),
            "post from a sandboxed page": status(port, "POST", other.page("/message"), body=note, origin="null"),
            "Host of A": status(port, "GET", other.bar(), host=f"127.0.0.1:{mine.port}"),
            "/command proved with A's secret": post_call(
                port, mine.secret, "command", {"args": ["--reply", other.rid, "n1", "intruder"]})[0],
            "/stop proved with A's secret": post_call(port, mine.secret, "stop", {})[0],
        }
        assert refused == dict.fromkeys(refused, 403), (number, refused)
        assert other.notes.read_bytes() == before, number
        assert status(port, "GET", other.bar(), host=f"localhost:{port}") == 200, number
        assert status(port, "GET", other.page()) == 200, number


@pytest.mark.parametrize("count", COUNTS)
def test_the_reply_command_writes_the_notes_of_the_project_it_runs_in_only(world, monkeypatch, count):
    """Adversarial where: `/command` acts on the first project whatever port
    took it, or signs its answer with the first project's secret, so the real
    client takes the answer for no answer."""
    _, projects = world.serve(count)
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


@pytest.mark.parametrize("count", COUNTS)
def test_what_the_service_tells_a_page_comes_from_its_own_project(world, count):
    """Adversarial where: the open streams, page sessions, saved revision
    numbers or bar viewers are kept under the review id alone, so projects whose
    ids match share a reply, a revision count or a tab."""
    _, projects = world.serve(count)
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
        assert status(project.port, "GET", project.page()) == 200
        note = make_note(f"rev{rev}")
        assert status(project.port, "POST", project.page("/message"),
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


# -- attaching ----------------------------------------------------------------

def test_an_attached_project_keeps_the_address_it_had(world):
    """Adversarial where: `attach` makes a new secret or takes a new port for a
    project whose `serve.json` names both, shares a port another program holds,
    or binds a second listener when the project is attached again."""
    service, _ = world.serve(1)
    keeps, held_out = world.project(), world.project()
    port, taken = free_start_port(1), free_start_port(1)
    secret = "s" * 43
    for project, number in ((keeps, port), (held_out, taken)):
        reviewserve.write_info(project.vault, {"port": number, "pid": 0, "secret": secret})
    service.attach(keeps.vault)
    assert (keeps.port, keeps.secret, keeps.info["pid"]) == (port, secret, os.getpid())
    assert status(port, "GET", keeps.bar()) == 200

    service.attach(keeps.vault)
    assert (keeps.port, keeps.secret) == (port, secret), "a second attach moved the project"
    assert status(port, "GET", keeps.page()) == 200

    other = hold(taken, reuse=True)
    try:
        service.attach(held_out.vault)
        assert held_out.port != taken and held_out.port not in OWNER_RANGE
        assert held_out.secret == secret
        assert status(held_out.port, "GET", held_out.bar()) == 200
    finally:
        other.close()

    assert post_call(port, secret, "stop", {})[0] == 200
    assert wait_port_closed(port, 5), "the second attach left a listener behind"


def test_a_project_that_cannot_be_attached_leaves_the_others_serving(world):
    """Adversarial where: a fault while a project is added stops the loop, or
    leaves a half-made project that breaks the next one."""
    service, (first,) = world.serve(1)
    broken = world.project(bare=True)
    (broken.vault / "tmp").mkdir()
    (broken.vault / "tmp" / "review").write_text("a file where the review folder goes", encoding="utf-8")
    assert callable(service.attach)
    try:
        service.attach(broken.vault)
    except Exception:  # noqa: BLE001 - the fault may be raised or logged
        pass
    assert status(first.port, "GET", first.bar()) == 200
    good = world.project()
    service.attach(good.vault)
    assert status(good.port, "GET", good.bar()) == 200
    assert good.port != first.port


# -- /stop ----------------------------------------------------------------------

@pytest.mark.parametrize("count", COUNTS)
@pytest.mark.parametrize("which", ["the first project", "an attached project"])
def test_stop_releases_one_project_and_the_process_goes_on(world, count, which):
    """Adversarial where: `/stop` ends the loop, releases the first project
    whatever port was asked, keeps the stopped project's stream and watch open,
    or leaves its port unusable for a later attach."""
    service, projects = world.serve(count)
    stopped = projects[0] if which == "the first project" else projects[-1]
    rest = [project for project in projects if project is not stopped]
    port, secret = stopped.port, stopped.secret
    gone = connect_page(world, stopped)
    stays = connect_page(world, rest[0])
    assert post_call(port, secret, "stop", {})[0] == 200
    assert wait_port_closed(port, 5), "the stopped project's port is still open"
    assert gone.ends(), "the stopped project's page stream is still open"
    time.sleep(0.5)
    assert not service.stopped and service.thread.is_alive()
    for project in rest:
        assert status(project.port, "GET", project.bar()) == 200, project.folder.name
    rest[0].reply("after-the-stop-end")
    assert stays.read_until(b"after-the-stop-end"), "another project's stream went quiet"
    if sys.platform == "win32":
        assert renames_within(stopped.folder), "the stopped project's folder is still held"
    service.attach(stopped.vault)
    assert (stopped.port, stopped.secret) == (port, secret)
    assert status(port, "GET", stopped.bar()) == 200


# -- release after an hour with nothing to do -----------------------------------

@pytest.mark.parametrize("count", COUNTS)
def test_a_project_with_no_page_and_no_review_is_released_after_an_hour(world, clock, count):
    """Adversarial where: the release comes early, never comes for an attached
    project, takes a project that has an open review, or ends the process."""
    busy = world.project()
    idle = [world.project(bare=True) for _ in range(count - 1)]
    service = world.start(busy)
    since = clock.now()
    for project in idle:
        service.attach(project.vault)
    ports = [project.port for project in idle]
    time.sleep(1.0)
    settled = clock.now()

    clock.reach(since, 3590)
    wake(busy.port)
    time.sleep(0.5)
    assert [port for port in ports if not port_open(port)] == [], "released before the hour"

    clock.reach(settled, 3610)
    wake(busy.port)
    assert [port for port in ports if not wait_port_closed(port, 5)] == [], "not released after the hour"
    assert status(busy.port, "GET", busy.bar()) == 200
    assert not service.stopped and service.thread.is_alive()
    service.attach(idle[0].vault)
    assert status(idle[0].port, "GET", "/ping") == 200


def test_the_first_project_idle_for_an_hour_does_not_end_a_busy_one(world, clock):
    """Adversarial where: the idle timer that stops the whole service still
    looks at the first project alone."""
    idle, busy = world.project(bare=True), world.project()
    service = world.start(idle)
    service.attach(busy.vault)
    port = idle.port
    time.sleep(1.0)
    since = clock.now()
    clock.reach(since, 3610)
    wake(busy.port)
    time.sleep(1.0)
    assert not service.stopped and service.thread.is_alive(), "the whole service stopped"
    assert status(busy.port, "GET", busy.bar()) == 200
    assert wait_port_closed(port, 5), "the idle first project was not released"


@pytest.mark.parametrize("ends_with", ["a Finish", "a page leaving"])
def test_the_hour_starts_when_the_last_reason_to_stay_ends(world, clock, ends_with):
    """Adversarial where: the hour is counted from the attach, so a project is
    released the moment its review is finished or its last page leaves, or a
    connected page does not keep its project."""
    keeper, project = world.project(), world.project()
    service = world.start(keeper)
    service.attach(project.vault)
    port = project.port
    if ends_with == "a page leaving":
        page = connect_page(world, project, "live")
        assert status(port, "POST", project.bar("/done"), body={}) == 200
        page.leave()
        page = connect_page(world, project, "live")
        clock.reach(clock.now(), 7200)
        wake(keeper.port)
        time.sleep(0.5)
        assert port_open(port), "released with a page connected"
        since = clock.now()
        page.leave()
    else:
        clock.reach(clock.now(), 3000)
        wake(keeper.port)
        assert port_open(port), "released with an open review"
        since = clock.now()
        assert status(port, "POST", project.bar("/done"), body={}) == 200
    time.sleep(1.0)
    settled = clock.now()

    clock.reach(since, 3590)
    wake(keeper.port)
    time.sleep(0.5)
    assert port_open(port), "released before an hour with nothing to do"
    clock.reach(settled, 3610)
    wake(keeper.port)
    assert wait_port_closed(port, 5), "not released after an hour with nothing to do"


# -- folders -------------------------------------------------------------------

def one_or_attached(world, shape, **options):
    """`(service, project)`: the only project of a service, or one attached to a
    service that has another."""
    options.setdefault("idle_seconds", None)
    if shape == "the only project":
        service, (project,) = world.serve(1, **options)
    else:
        service, projects = world.serve(2, **options)
        project = projects[-1]
    return service, project


SHAPES = ["the only project", "an attached project"]


@WINDOWS_ONLY
@pytest.mark.parametrize("count", [1, 2, 20])
def test_a_project_no_page_ever_opened_can_be_renamed(world, monkeypatch, count):
    """Adversarial where: a start or an attach watches the review folder at
    once, or a reply command starts the watch."""
    _, projects = world.serve(count, idle_seconds=None)
    for project in projects:
        assert renames_within(project.folder), ("held with no page", project.folder.name)
    for project in {projects[0], projects[-1]}:
        monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project.folder))
        assert reviewpost.send(["--reply", project.rid, "n1", "answer"]) == 0
        assert renames_within(project.folder), ("held after /command", project.folder.name)


@WINDOWS_ONLY
@pytest.mark.parametrize("kind, after", [("events", 61), ("live", 70)])
@pytest.mark.parametrize("shape", SHAPES)
def test_the_watch_ends_sixty_seconds_after_the_last_page_leaves(world, clock, shape, kind, after):
    """Adversarial where: the watch ends when any page leaves, ends at once or
    well before 60 s, or never ends. A live request counts as a page for
    `LIVE_SECONDS` after it ends, hence its later upper bound."""
    _, project = one_or_attached(world, shape)
    port = project.port
    if kind == "events":
        first, second = connect_page(world, project), connect_page(world, project)
    else:
        first, second = connect_page(world, project, "events"), connect_page(world, project, "live")
    assert not try_rename(project.folder), "a connected page does not watch the folder"

    first.leave()
    time.sleep(0.5)
    clock.reach(clock.now(), 120)
    wake(port)
    assert not try_rename(project.folder), "the watch ended with a page still connected"

    since = clock.now()
    second.leave()
    time.sleep(0.5)
    noticed = clock.now()
    clock.reach(since, 55)
    wake(port)
    assert not try_rename(project.folder), "the watch ended before 60 s"
    clock.reach(noticed, after)
    wake(port)
    assert renames_within(project.folder), "the folder is still held 60 s after the last page"
    assert port_open(port), "the listener went with the watch"
    assert status(port, "GET", project.page()) == 200


@WINDOWS_ONLY
@pytest.mark.parametrize("shape", SHAPES)
def test_a_page_that_returns_keeps_the_watch_and_one_that_comes_later_restarts_it(world, clock, shape):
    """Adversarial where: the timer of a departed page is not cancelled when a
    page returns, or a watch that ended is never started again, so the next
    page hears nothing."""
    _, project = one_or_attached(world, shape)
    port = project.port
    connect_page(world, project).leave()
    time.sleep(0.5)
    clock.reach(clock.now(), 40)
    wake(port)
    page = connect_page(world, project)
    clock.reach(clock.now(), 40)
    wake(port)
    assert not try_rename(project.folder), "the first page's timer ended the second page's watch"

    page.leave()
    time.sleep(0.5)
    clock.reach(clock.now(), 61)
    wake(port)
    assert renames_within(project.folder)

    again = connect_page(world, project)
    assert not try_rename(project.folder), "the watch did not start again"
    project.reply("heard-after-restart-end")
    assert again.read_until(b"heard-after-restart-end"), "the restarted watch tells the page nothing"


@WINDOWS_ONLY
@pytest.mark.parametrize("shape", SHAPES)
def test_no_call_or_timer_starts_an_ended_watch_again(world, clock, monkeypatch, shape):
    """Adversarial where: a path that brings the index up to date (`/command`,
    `/waiting`, `/state`, `/arrive`, a due timer) adds the folder back to the
    watch, or, with the watch gone, answers from an index that no longer sees
    new files."""
    _, project = one_or_attached(world, shape)
    port = project.port
    page = connect_page(world, project)
    assert not try_rename(project.folder)
    page.leave()
    time.sleep(0.5)
    clock.reach(clock.now(), 61)
    wake(port)
    assert renames_within(project.folder), "the watch did not end"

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

    def timers():
        clock.reach(clock.now(), 7200)
        wake(port)

    for name, act in (("/waiting", waiting), ("/command", command), ("/state", state), ("/arrive", arrive),
                      ("two hours of timers", timers)):
        act()
        assert renames_within(project.folder), f"the folder is held again after {name}"


@WINDOWS_ONLY
def test_a_stream_the_service_ends_counts_as_a_page_leaving(world, clock):
    """Adversarial where: only a client that closes its socket counts as gone,
    so a Finish, which ends the stream from the service's side, keeps the watch
    for good."""
    _, project = one_or_attached(world, "the only project")
    port = project.port
    page = connect_page(world, project)
    assert status(port, "POST", project.bar("/done"), body={}) == 200
    assert page.ends(), "Finish did not end the stream"
    time.sleep(0.5)
    clock.reach(clock.now(), 61)
    wake(port)
    assert renames_within(project.folder)


@WINDOWS_ONLY
@pytest.mark.parametrize("count", COUNTS)
def test_one_projects_watch_ends_while_another_keeps_its_page(world, clock, count):
    """Adversarial where: one timer or one page count covers the process, so no
    watch ends while any project has a page, or all end together."""
    _, projects = world.serve(count, idle_seconds=None)
    pages = [connect_page(world, project) for project in projects]
    leaving, staying = projects[1::2], projects[0::2]
    for page in pages[1::2]:
        page.leave()
    time.sleep(0.5)
    clock.reach(clock.now(), 61)
    wake(staying[0].port)
    for project in leaving:
        assert renames_within(project.folder), ("still held", project.folder.name)
    for project in staying:
        assert not try_rename(project.folder), ("its page is connected", project.folder.name)


# -- the process the command line starts ----------------------------------------

@WINDOWS_ONLY
@pytest.mark.parametrize("start", ["detached from a virtual environment inside the project", "in the foreground"])
def test_the_service_process_holds_no_folder_of_its_project(world, monkeypatch, tmp_path_factory, start):
    """Adversarial where: the service keeps the project as its working folder,
    or the background process runs the project's virtual environment, so the
    project cannot be renamed while the service runs; or its working folder is
    somewhere other than the Compass home."""
    project = world.project()
    home = tmp_path_factory.mktemp("h") / "home"
    home.mkdir()
    monkeypatch.setenv("COMPASS_HOME", str(home))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project.folder))
    python = getattr(sys, "_base_executable", sys.executable)
    command = [str(COMPASS), "review", "--serve", "--port", str(free_start_port(1))]
    process = None
    try:
        if start.startswith("detached"):
            venv = project.folder / ".venv"
            subprocess.run([python, "-m", "venv", "--without-pip", str(venv)], check=True, timeout=120)
            done = subprocess.run([str(venv / "Scripts" / "python.exe"), *command, "--detach"],
                                  cwd=project.folder, capture_output=True, text=True, timeout=60)
            assert done.returncode == 0, (done.stdout, done.stderr)
        else:
            process = subprocess.Popen([python, *command], cwd=project.folder,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        serve = reviewlib.review_dir(project.vault) / "serve.json"
        deadline = time.monotonic() + 20
        while not (serve.exists() and port_open(project.port)):
            assert time.monotonic() < deadline, "the service did not start"
            time.sleep(0.1)
        time.sleep(1.0)
        assert renames_within(project.folder, 5), "the running service holds the project folder"
        assert not try_rename(home), "the service's working folder is not in the Compass home"
        assert status(project.port, "GET", project.bar()) == 200
    finally:
        serve = reviewlib.review_dir(project.vault) / "serve.json"
        if serve.exists():
            pid = json.loads(serve.read_text(encoding="utf-8")).get("pid")
            if isinstance(pid, int) and pid != os.getpid():
                kill_pid(pid)
        if process is not None:
            process.kill()
            process.wait(10)
        time.sleep(0.5)
