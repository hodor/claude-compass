"""The list of every project's reviews that the machine's review service gives,
and the click that opens one.

Page token: the hex HMAC-SHA256, under the `secret` of `review-service.json`,
of the bytes `home\\0compass-review`.

Routes on the main port, `<t>` being the page token:

    GET /home/<t>/list      200, `application/json`, the list as it is now.
    GET /home/<t>/events    200, `text/event-stream`, the connection of a main
                            page. Each event is one `data: <list JSON>` line
                            holding the whole list: one at once, and one after a
                            change, within 3 s of it.
    GET /go/<t>/<key>/<id>  A review on the web surface: 303, `Location` being
                            `http://127.0.0.1:<project port>/r/<id>/<review token>#first-question`.
                            On the Obsidian and VS Code surfaces: 204, and the
                            service opens the editor.

Status codes: a wrong page token or a foreign Host gets 403 and has no effect;
a project key or a review id that the list does not know gets 404, with no
`Location`. Every answer of these routes carries
`Content-Security-Policy: default-src 'self'; frame-ancestors 'none'` and
`X-Frame-Options: DENY`, and no `Access-Control-*` header.

The list:

    {"projects": [{"key", "path", "name", "state",
                   "waiting": [{"id", "question", "sent"}],
                   "ended": [{"id", "question", "answered_at"}],
                   "tasks": [{"date", "text"}],
                   "answered": <int>}]}

`key` is an opaque string of ASCII letters, digits, `-` and `_`. `path`, `name`
and `state` (`present`, `gone`, ...) are those of `reviewprojects`; a hidden
project is left out. `waiting` is `reviewlib.list_waiting_reviews` of the
project and of its linked worktrees, newest request first, `question` being its
title and `sent` the request file's modification time in epoch seconds. `ended`
holds the reviews that `reviewlib.has_ended` calls over and whose newest answer
is at most 28 days old, newest answer first, at most 10; `answered_at` is that
answer's time in epoch seconds. A page to read is not among them. `tasks` holds
the top-level `- [x]` lines, outside fenced code, under a `## YYYY-MM-DD`
heading of `archive/done.md` at most 28 days old, newest day first and the later
line of a day first, at most 10; `text` is the line after the box. `answered`
counts the reviews that have every document answered, are not over and are not
in `waiting`.

Command line: `compass review --status --all --json` prints the list as one JSON
object and exits 0; without `--json` it prints it as text, naming each project
and each waiting question, and exits 0. It runs from any folder.
`--status --all` with a review id exits 1.

Opening: with `COMPASS_NO_LAUNCH` naming a file, each editor the service would
open adds one line to that file: the `obsidian://` link for Obsidian, a line
holding the project folder for VS Code.

Adversarial themes: a list built from an index or a marker that disagrees with
the files; a window or a cap that is off by one, or that reads the send time of
an id where the answer time is meant; a cache that outlives a change; a watch
that holds a project's folder; a route that answers without its page token; a
review token or a secret in an answer.
"""

import contextlib
import datetime
import hmac
import http.client
import json
import os
import re
import shutil
import statistics
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewprojects  # noqa: E402
import reviewserve  # noqa: E402
from tests import servicebin, servicevaults  # noqa: E402
from tests.test_review_serve import free_start_port, token_for  # noqa: E402
from tests.test_review_serve_projects import HeldRequest, proves, stop_process, try_rename  # noqa: E402

SERVICECTL = Path(__file__).with_name("servicectl.py")
COMPASS = Path(__file__).resolve().parents[1] / "compass"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
BENCH = Path(os.environ.get("COMPASS_BENCH_PROJECTS") or "bench-projects")
DAY = 24 * 3600
HOUR = 3600
CSP = "default-src 'self'; frame-ancestors 'none'"
OBSIDIAN_ID = "0a1b2c3d4e5f6a7b"


def ask(port, path, method="GET", host=None, headers=None):
    """`(status, headers with lower-case names, body text)` of one request."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        connection.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        connection.putheader("Host", host or f"127.0.0.1:{port}")
        for name, value in (headers or {}).items():
            connection.putheader(name, value)
        connection.endheaders()
        reply = connection.getresponse()
        given = {name.lower(): value for name, value in reply.getheaders()}
        return reply.status, given, reply.read().decode("utf-8")
    finally:
        connection.close()


class Stream:
    """A main page: the event stream held open."""

    def __init__(self, port, path):
        self.held = HeldRequest(port, path)
        opened = self.held.read_until(b"\r\n\r\n", 10)
        head = self.held.received.split(b"\r\n\r\n")[0]
        assert opened and b" 200 " in head.split(b"\r\n")[0], f"no event stream: {head!r}"
        assert b"text/event-stream" in head.lower(), head

    def lists(self):
        body = self.held.received.partition(b"\r\n\r\n")[2]
        return [json.loads(data) for data in re.findall(rb"^data: ?(.*?)\r?\n", body, re.MULTILINE)]

    def wait_for(self, check, seconds):
        """Whether an event whose list satisfies `check` arrives within `seconds`."""
        deadline = time.monotonic() + seconds
        while True:
            events = self.lists()
            if events and check(events[-1]):
                return True
            if time.monotonic() > deadline or self.held.closed_by_service:
                return False
            self.held.read_until(b"\0never\0", 0.1)


# -- review files -------------------------------------------------------------

def iso(moment):
    return datetime.datetime.fromtimestamp(moment, datetime.timezone.utc).isoformat()


def day(days_ago):
    return (datetime.date.today() - datetime.timedelta(days=days_ago)).isoformat()


def add_answered(reviews, number, ago, *, closed=True, taken=True, sent_ago=None, **fields):
    """A one-document review answered `ago` seconds ago. Each review here has a
    document of its own: a newer review of the same document ends an answered one."""
    now = time.time()
    rid = reviews.request(number, [f"specs/{number}.md"], sent=now - (ago + HOUR if sent_ago is None else sent_ago), **fields)
    reviews.answer(rid, at=iso(now - ago), written=now - ago, taken=taken)
    if closed:
        marker = reviews.put(f"{rid}.closed")
        os.utime(marker, (now - ago, now - ago))
    return rid


def write_mixed(reviews):
    """One review of each kind the list tells apart; `{kind: id}`."""
    now = time.time()
    ids = {"waiting": reviews.request(1, ["specs/a.md"], sent=now - 3 * DAY, revisable=True)}
    ids["partly"] = reviews.request(2, ["specs/a.md", "specs/b.md"], sent=now - 2 * HOUR, revisable=True)
    reviews.answer(ids["partly"], suffix="verdict.0", index=0, at=iso(now - HOUR))
    ids["closed"] = add_answered(reviews, 3, 2 * DAY, revisable=True)
    ids["one-shot"] = add_answered(reviews, 4, DAY, closed=False)
    ids["aged"] = add_answered(reviews, 5, 30 * HOUR, closed=False, revisable=True)
    ids["working"] = add_answered(reviews, 6, HOUR, closed=False, revisable=True)
    ids["untaken"] = add_answered(reviews, 7, 2 * HOUR, closed=False, revisable=True, taken=False)
    page = reviews.page("q.html")
    ids["asking"] = reviews.request(8, [page], sent=now - 4 * HOUR, revisable=True)
    reviews.answer(ids["asking"], at=iso(now - HOUR))
    ids["read-only"] = reviews.request(9, ["specs/9.md"], sent=now - DAY, read_only=True)
    reviews.put(f"{ids['read-only']}.closed")
    reviews.put(f"{reviews.name(10)}.request.json", '{"id": "' + reviews.name(10) + '", "surface": "we')
    return ids


def write_done(vault, text):
    path = vault / "archive" / "done.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))


def read_expected(vaults):
    """What `reviewlib` reads in the review folders `vaults` of one project."""
    waiting, ended, answered = [], [], 0
    for vault in vaults:
        here = reviewlib.list_waiting_reviews(vault)
        waiting += [(row["id"], row["title"]) for row in here]
        waits = {row["id"] for row in here}
        for path in reviewlib.review_dir(vault).glob("*.request.json"):
            request = reviewlib.read_json(path)
            if request is None or reviewlib.is_read_only(request):
                continue
            if reviewlib.has_ended(path):
                at = reviewlib.last_answered_at(path, request)
                if at is not None and time.time() - at <= 28 * DAY:
                    ended.append((at, request["id"], reviewlib.read_review_title(request, request["id"])))
            elif reviewlib.is_answered(path, request) and request["id"] not in waits:
                answered += 1
    ended.sort(reverse=True)
    return waiting, [(rid, title) for _, rid, title in ended[:10]], answered


def read_rows(entry, group):
    return [(row["id"], row["question"]) for row in entry[group]]


def find_project(listed, folder):
    wanted = os.path.normcase(str(Path(folder).resolve()))
    found = [entry for entry in listed["projects"] if os.path.normcase(entry["path"]) == wanted]
    return found[0] if found else None


def waiting_ids(listed, folder):
    entry = find_project(listed, folder)
    return set() if entry is None else {row["id"] for row in entry["waiting"]}


# -- the machine's service ----------------------------------------------------

class Machine:
    """A scratch Compass home, scratch projects and the one service of the home."""

    def __init__(self, base):
        self.base = base
        self.home = base / "home"
        self.home.mkdir()
        self.launches = base / "launches.txt"
        self.launches.write_text("", encoding="utf-8")
        self.streams = []
        self.folders = []
        self.pid = None

    def project(self, name, listed=True):
        """A project folder `name` with an empty review folder, in `projects.json`."""
        reviews = servicevaults.Reviews(self.base / name)
        self.folders.append(self.base / name)
        if listed:
            reviewprojects.add(reviews.vault)
        return reviews

    def run(self, argv, cwd=None):
        return subprocess.run([sys.executable, *map(str, argv)], capture_output=True, encoding="utf-8",
                              errors="replace", timeout=90, cwd=str(cwd or self.base), creationflags=NO_WINDOW)

    def start(self, reviews):
        """Start the service and attach the project of `reviews` to it."""
        done = self.run([SERVICECTL, "attach", reviews.vault])
        assert done.returncode == 0, (done.stdout, done.stderr)
        self.pid = self.record["pid"]

    @property
    def record(self):
        return json.loads((self.home / "review-service.json").read_text(encoding="utf-8"))

    @property
    def port(self):
        return self.record["port"]

    @property
    def token(self):
        return hmac.new(self.record["secret"].encode(), b"home\0compass-review", "sha256").hexdigest()

    def get_list(self):
        status, _, body = ask(self.port, f"/home/{self.token}/list")
        assert status == 200, f"GET /home/<token>/list answered {status}"
        return json.loads(body)

    def open_stream(self):
        stream = Stream(self.port, f"/home/{self.token}/events")
        self.streams.append(stream)
        return stream

    def go_path(self, folder, rid, token=None):
        entry = find_project(self.get_list(), folder)
        assert entry is not None, f"{folder} is not listed"
        return f"/go/{token or self.token}/{entry['key']}/{rid}"

    def command(self, *args):
        return self.run([COMPASS, "review", *args])

    def read_launches(self):
        return self.launches.read_text(encoding="utf-8").splitlines()

    def close(self):
        for stream in self.streams:
            stream.held.leave()
        pids = {self.pid}
        for folder in self.folders:
            with contextlib.suppress(OSError, ValueError, KeyError):
                info = json.loads((folder / ".compass" / "tmp" / "review" / "serve.json").read_text(encoding="utf-8"))
                pids.add(info["pid"])
        for pid in pids:
            stop_process(pid)


@pytest.fixture(scope="module")
def built():
    servicebin.build_host_binary()


@pytest.fixture
def machine(built, tmp_path, monkeypatch):
    machine = Machine(tmp_path)
    first = free_start_port(1)
    while first > 49000:
        first = free_start_port(1)
    monkeypatch.setenv("COMPASS_HOME", str(machine.home))
    monkeypatch.setenv("COMPASS_REVIEW_PORT", str(first))
    monkeypatch.setenv("COMPASS_REVIEW_HOME_PORT", str(free_start_port(1)))
    monkeypatch.setenv("COMPASS_REVIEW_SERVICE", "rust")
    monkeypatch.setenv("COMPASS_NO_LAUNCH", str(machine.launches))
    monkeypatch.setenv("COMPASS_OBSIDIAN_CONFIG", str(tmp_path / "obsidian.json"))
    claude = tmp_path / "claude"
    claude.mkdir()
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(claude))
    yield machine
    machine.close()


def serve_three(machine):
    """Three listed projects, the first attached: `[(reviews, {kind: id})]`."""
    projects = []
    for name in ("alpha", "beta two", "gamma"):
        reviews = machine.project(name)
        projects.append((reviews, write_mixed(reviews)))
    machine.start(projects[0][0])
    return projects


# -- the list -----------------------------------------------------------------

def test_list_matches_the_files_of_three_projects(machine):
    """Adversarial where: the list counts a partly answered review as answered,
    drops an answered page that still asks, takes only `.closed` for ended,
    counts a page to read, or lets a half-written request hide its folder."""
    projects = serve_three(machine)
    listed = machine.get_list()
    assert len(listed["projects"]) == 3
    for reviews, ids in projects:
        folder = reviews.vault.parent
        waiting, ended, answered = read_expected([reviews.vault])
        assert {rid for rid, _ in waiting} == {ids["waiting"], ids["partly"], ids["asking"]}
        assert [rid for rid, _ in ended] == [ids["one-shot"], ids["aged"], ids["closed"]]
        assert answered == 2
        entry = find_project(listed, folder)
        assert (entry["name"], entry["state"]) == (folder.name, "present")
        assert re.fullmatch(r"[A-Za-z0-9_-]+", entry["key"]), entry["key"]
        assert read_rows(entry, "waiting") == waiting
        assert read_rows(entry, "ended") == ended
        assert entry["answered"] == answered
        assert entry["tasks"] == []
        for row in entry["waiting"]:
            path = reviews.review / f"{row['id']}.request.json"
            assert abs(row["sent"] - path.stat().st_mtime) <= 1.5, row
        for row in entry["ended"]:
            path = reviews.review / f"{row['id']}.request.json"
            at = reviewlib.last_answered_at(path, reviewlib.read_json(path))
            assert abs(row["answered_at"] - at) <= 1.5, row
    assert len({entry["key"] for entry in listed["projects"]}) == 3


def test_ended_reviews_keep_four_weeks_and_the_newest_ten(machine):
    """Adversarial where: the window is read off the id or the send time, not
    the answer; the edge of 28 days is off; the cap keeps eleven, or keeps the
    newest sent in place of the newest answered."""
    window = machine.project("window")
    inside = add_answered(window, 1, 27 * DAY, revisable=True)
    add_answered(window, 2, 29 * DAY, revisable=True)
    late = add_answered(window, 3, 2 * DAY, sent_ago=100 * DAY, revisable=True)
    crowd = machine.project("crowd")
    # The later a review was sent, the earlier it was answered.
    made = {days: add_answered(crowd, days, days * DAY, sent_ago=(40 - days) * DAY) for days in range(1, 12)}
    machine.start(window)
    listed = machine.get_list()
    assert [row["id"] for row in find_project(listed, window.vault.parent)["ended"]] == [late, inside]
    assert [row["id"] for row in find_project(listed, crowd.vault.parent)["ended"]] == [made[n] for n in range(1, 11)]


def test_finished_tasks_come_from_the_done_log_in_the_same_window(machine):
    """Adversarial where: open boxes, child boxes or fenced examples are listed
    as tasks, the 28 day edge is off, the cap is off by one, the oldest lines
    are kept, or one bad byte drops the project."""
    window = machine.project("window")
    write_done(window.vault, "\n".join([
        "---", 'title: "Done Log"', "---", "", "# Done Log", "",
        f"## {day(29)}", "", "### Old", "", "- [x] past the window", "",
        f"## {day(27)}", "", "### Shipped", "", "- [x] inside the window", "- [ ] still open",
        "- a plain bullet", "  - [x] a child line", "```", "- [x] inside a fence", "```", "",
        f"## {day(1)}", "", "- [X] the first of yesterday", "- [x] the second of yesterday", ""]))
    crowd = machine.project("crowd")
    write_done(crowd.vault, f"## {day(3)}\n\n" + "".join(f"- [x] old {n}\n" for n in range(5))
               + f"\n## {day(2)}\n\n" + "".join(f"- [x] new {n}\n" for n in range(7)))
    bad = machine.project("bad bytes")
    waiting = bad.request(1, ["specs/a.md"])
    write_done(bad.vault, f"## {day(1)}\n\n".encode() + b"- [x] caf\xe9\n")
    machine.start(window)
    listed = machine.get_list()
    assert find_project(listed, window.vault.parent)["tasks"] == [
        {"date": day(1), "text": "the second of yesterday"},
        {"date": day(1), "text": "the first of yesterday"},
        {"date": day(27), "text": "inside the window"}]
    assert [row["text"] for row in find_project(listed, crowd.vault.parent)["tasks"]] == (
        [f"new {n}" for n in range(6, -1, -1)] + [f"old {n}" for n in (4, 3, 2)])
    assert waiting_ids(listed, bad.vault.parent) == {waiting}


def test_list_follows_projects_json(machine):
    """Adversarial where: a hidden project is still listed, a gone one
    disappears, a project never listed is shown, or an entry with no review
    folder breaks the list."""
    seed = machine.project("seed")
    seed.request(1, ["specs/a.md"])
    hidden = machine.project("hidden")
    hidden.request(2, ["specs/a.md"])
    reviewprojects.hide(hidden.vault.parent)
    gone = machine.project("gone")
    gone.request(3, ["specs/a.md"])
    moved = gone.vault.parent.with_name("gone elsewhere")
    os.rename(gone.vault.parent, moved)
    bare = machine.project("bare")
    shutil.move(str(bare.review), str(bare.vault / "moved-review"))
    unlisted = machine.project("unlisted", listed=False)
    unlisted.request(4, ["specs/a.md"])
    machine.start(seed)
    listed = machine.get_list()
    states = {entry["name"]: entry["state"] for entry in listed["projects"]}
    assert states == {"seed": "present", "gone": "gone", "bare": "present"}
    for folder in (gone.vault.parent, bare.vault.parent):
        entry = find_project(listed, folder)
        assert (entry["waiting"], entry["ended"], entry["tasks"], entry["answered"]) == ([], [], [], 0)


def test_a_worktree_review_is_listed_and_opened_under_its_main_checkout(machine):
    """Adversarial where: only the main checkout's review folder is read, so a
    review filed in a worktree's vault never shows, or its click finds nothing."""
    main = machine.project("main")
    own = main.request(1, ["specs/a.md"])
    tree = main.vault.parent / ".claude" / "worktrees" / "wt"
    record = main.vault.parent / ".git" / "worktrees" / "wt"
    record.mkdir(parents=True)
    linked = servicevaults.Reviews(tree)
    (tree / ".git").write_text(f"gitdir: {record}\n", encoding="utf-8")
    (record / "gitdir").write_text(f"{tree / '.git'}\n", encoding="utf-8")
    (record / "commondir").write_text("../..\n", encoding="utf-8")
    there = linked.request(2, ["specs/a.md"])
    machine.folders.append(tree)
    machine.start(main)
    listed = machine.get_list()
    assert len(listed["projects"]) == 1, listed
    assert waiting_ids(listed, main.vault.parent) == {own, there}
    status, headers, _ = ask(machine.port, machine.go_path(main.vault.parent, there))
    assert status == 303
    info = reviewserve.read_info(linked.vault)
    assert info is not None, "the worktree's vault was not attached"
    assert headers["location"].endswith(f":{info['port']}/r/{there}/{token_for(info['secret'], there)}#first-question")


def test_a_connected_main_page_is_told_of_every_change_within_3_s(machine):
    """Adversarial where: the list is read once for the page, only attached
    projects are read again, or a change in `done.md` or `projects.json` is not
    seen until a new connection."""
    alpha = machine.project("alpha")
    alpha.request(1, ["specs/a.md"])
    beta = machine.project("beta")
    answering = beta.request(2, ["specs/a.md"], revisable=True)
    machine.start(alpha)
    page = machine.open_stream()
    assert page.wait_for(lambda listed: len(listed["projects"]) == 2, 3), page.lists()

    def saw(what, check):
        assert page.wait_for(check, 3), f"{what} is not in the stream after 3 s"

    time.sleep(2.5)
    added = alpha.request(3, ["specs/a.md"])
    saw("a new review of the attached project", lambda got: added in waiting_ids(got, alpha.vault.parent))
    other = beta.request(4, ["specs/a.md"])
    saw("a new review of a project not attached", lambda got: other in waiting_ids(got, beta.vault.parent))
    beta.answer(answering, at=iso(time.time()))
    saw("an answer", lambda got: waiting_ids(got, beta.vault.parent) == {other})
    write_done(beta.vault, f"## {day(0)}\n\n- [x] done just now\n")
    saw("a finished task", lambda got: [r["text"] for r in find_project(got, beta.vault.parent)["tasks"]]
        == ["done just now"])
    late = machine.project("late", listed=False)
    first = late.request(5, ["specs/a.md"])
    reviewprojects.add(late.vault)
    saw("a project listed since", lambda got: first in waiting_ids(got, late.vault.parent))


def test_a_list_read_with_no_page_is_never_stale(machine):
    """Adversarial where: the list kept for an earlier page or request is
    answered again after the files changed with no page connected."""
    alpha = machine.project("alpha")
    first = alpha.request(1, ["specs/a.md"])
    machine.start(alpha)
    page = machine.open_stream()
    assert page.wait_for(lambda got: waiting_ids(got, alpha.vault.parent) == {first}, 3)
    page.held.leave()
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == {first}
    second = alpha.request(2, ["specs/a.md"])
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == {first, second}
    third = alpha.request(3, ["specs/a.md"])
    fresh = machine.open_stream()
    assert fresh.wait_for(lambda got: third in waiting_ids(got, alpha.vault.parent), 1), "the first event is stale"


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to rename a folder that is watched")
def test_a_main_page_starts_no_folder_watch(machine):
    """Adversarial where: the main page watches the projects it lists, or
    attaches them, so their folders cannot be renamed while it is open."""
    alpha = machine.project("alpha")
    rid = alpha.request(1, ["specs/a.md"])
    beta = machine.project("beta")
    beta.request(2, ["specs/a.md"])
    machine.start(alpha)
    page = machine.open_stream()
    added = beta.request(3, ["specs/a.md"])
    assert page.wait_for(lambda got: added in waiting_ids(got, beta.vault.parent), 3)
    for reviews in (alpha, beta):
        deadline = time.monotonic() + 3
        while not try_rename(reviews.vault.parent):
            assert time.monotonic() < deadline, f"{reviews.vault.parent.name} is held"
            time.sleep(0.2)
    assert not (beta.review / "serve.json").exists(), "listing attached a project"
    # A page of the project itself does watch, which the rename tells.
    info = reviewserve.read_info(alpha.vault)
    live = HeldRequest(info["port"], f"/r/{rid}/{token_for(info['secret'], rid)}/live?page=abcdefgh1234")
    try:
        time.sleep(1)
        assert not try_rename(alpha.vault.parent), "the rename cannot tell a watched folder"
    finally:
        live.leave()


# -- the click ----------------------------------------------------------------

def test_go_redirects_to_the_first_question_on_the_project_port(machine):
    """Adversarial where: the address has another project's port or secret, a
    project not yet attached is not attached, or the fragment is missing."""
    projects = serve_three(machine)
    for (reviews, ids), kind in zip(projects, ("waiting", "partly", "asking")):
        rid = ids[kind]
        status, headers, _ = ask(machine.port, machine.go_path(reviews.vault.parent, rid))
        assert status == 303, (kind, status)
        info = reviewserve.read_info(reviews.vault)
        assert info is not None and proves(info["port"], info["secret"]), f"{kind}: not attached"
        address = urllib.parse.urlsplit(headers["location"])
        assert (address.scheme, address.hostname, address.port) == ("http", "127.0.0.1", info["port"])
        assert address.path == f"/r/{rid}/{token_for(info['secret'], rid)}"
        assert address.fragment == "first-question"
    assert machine.read_launches() == []


def test_go_answers_404_for_what_the_list_does_not_hold(machine):
    """Adversarial where: an unknown id or key is redirected with a token made
    for it, an id is looked up in another project, or an id walks the disk."""
    alpha = machine.project("alpha")
    mine = alpha.request(1, ["specs/a.md"])
    beta = machine.project("beta")
    theirs = beta.request(2, ["specs/a.md"])
    machine.start(alpha)
    path = machine.go_path(alpha.vault.parent, mine)
    base = path.rsplit("/", 1)[0]
    rows = {"unknown id": f"{base}/{alpha.name(77)}", "id of another project": f"{base}/{theirs}",
            "unknown key": f"/go/{machine.token}/nosuchproject/{mine}",
            "dots in the id": f"{base}/..%2F..%2F{mine}", "no id": base}
    for name, asked in rows.items():
        status, headers, _ = ask(machine.port, asked)
        assert (status, headers.get("location")) == (404, None), name


def test_every_route_wants_the_page_token_and_a_local_host(machine):
    """Adversarial where: a route skips the token or the Host check, a shortened
    token or a project's review token passes, or a refused click still attaches."""
    alpha = machine.project("alpha")
    alpha.request(1, ["specs/a.md"])
    beta = machine.project("beta")
    rid = beta.request(2, ["specs/a.md"])
    machine.start(alpha)
    good = machine.token
    go = machine.go_path(beta.vault.parent, rid)
    wrong = {"last character": good[:-1] + ("0" if good[-1] != "0" else "1"), "prefix": good[:32],
             "longer": good + "0", "machine secret": machine.record["secret"],
             "a project's review token": token_for(reviewserve.read_info(alpha.vault)["secret"], rid)}
    routes = {"list": "/home/{}/list", "events": "/home/{}/events",
              "go": go.replace(good, "{}")}
    for name, token in wrong.items():
        for route, path in routes.items():
            status, headers, body = ask(machine.port, path.format(token))
            assert (status, headers.get("location")) == (403, None), (name, route, status)
            assert rid not in body, (name, route)
    for host in ("evil.example", f"evil.example:{machine.port}", "127.0.0.1", f"127.0.0.1:{machine.port + 1}"):
        for route, path in routes.items():
            status, headers, _ = ask(machine.port, path.format(good), host=host)
            assert (status, headers.get("location")) == (403, None), (host, route, status)
    status, _, _ = ask(machine.port, "/attach", method="POST", host="evil.example",
                       headers={"Content-Length": "0"})
    assert status == 403
    assert not (beta.review / "serve.json").exists(), "a refused click attached the project"
    status, _, _ = ask(machine.port, routes["list"].format(good), host=f"localhost:{machine.port}")
    assert status == 200


def test_answers_forbid_framing_and_cross_origin_reads(machine):
    """Adversarial where: a header is set on the list alone, a 303 or a 403
    lacks it, or an `Origin` is echoed back as allowed."""
    alpha = machine.project("alpha")
    rid = alpha.request(1, ["specs/a.md"])
    machine.start(alpha)
    go = machine.go_path(alpha.vault.parent, rid)
    listing = f"/home/{machine.token}/list"
    asked = {"list": (listing, None, 200), "click": (go, None, 303), "wrong token": ("/home/x/list", None, 403),
             "foreign host": (listing, "evil.example", 403)}
    for name, (path, host, want) in asked.items():
        status, headers, _ = ask(machine.port, path, host=host, headers={"Origin": "http://evil.example"})
        assert status == want, (name, status)
        assert headers.get("content-security-policy") == CSP, name
        assert headers.get("x-frame-options") == "DENY", name
        assert not [key for key in headers if key.startswith("access-control-")], name
    head = machine.open_stream().held.received.split(b"\r\n\r\n")[0].decode().lower()
    assert f"content-security-policy: {CSP}" in head and "x-frame-options: deny" in head
    assert "access-control-" not in head


def test_no_token_or_secret_leaves_except_in_the_location(machine):
    """Adversarial where: the list, the stream or the command line carries a
    review address ready made, or a secret of a project or of the machine."""
    projects = serve_three(machine)
    for reviews, ids in projects:
        assert ask(machine.port, machine.go_path(reviews.vault.parent, ids["waiting"]))[0] == 303
    stream = machine.open_stream()
    assert stream.wait_for(lambda got: len(got["projects"]) == 3, 3)
    printed = [machine.command("--status", "--all"), machine.command("--status", "--all", "--json")]
    assert [done.returncode for done in printed] == [0, 0], [done.stderr for done in printed]
    out = "".join([json.dumps(machine.get_list()), stream.held.received.decode(),
                   *(done.stdout + done.stderr for done in printed)])
    secrets_held = {"machine secret": machine.record["secret"]}
    for reviews, ids in projects:
        secret = reviewserve.read_info(reviews.vault)["secret"]
        secrets_held[f"{reviews.vault.parent.name} secret"] = secret
        for kind, rid in ids.items():
            secrets_held[f"{reviews.vault.parent.name} {kind} token"] = token_for(secret, rid)
    assert [name for name, value in secrets_held.items() if value in out] == []


def test_a_click_on_an_obsidian_review_records_one_launch_and_opens_nothing(machine):
    """Adversarial where: the link lacks `at=first-question`, its values are not
    percent-encoded, it is opened twice, or listing already opens it."""
    root = machine.base / "notes root"
    (root / ".obsidian").mkdir(parents=True)
    (machine.base / "obsidian.json").write_text(
        json.dumps({"vaults": {OBSIDIAN_ID: {"path": str(root)}}}), encoding="utf-8")
    alpha = machine.project("notes root/my & notes")
    rid = alpha.request(1, ["my & notes/.compass/specs/a.md"], surface="obsidian")
    machine.start(alpha)
    path = machine.go_path(alpha.vault.parent, rid)
    assert machine.read_launches() == []
    status, headers, body = ask(machine.port, path)
    assert (status, headers.get("location"), body) == (204, None, "")
    deadline = time.monotonic() + 3
    while not machine.read_launches() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)
    lines = machine.read_launches()
    assert len(lines) == 1, lines
    assert lines[0].startswith("obsidian://compass-review?") and " " not in lines[0], lines[0]
    query = urllib.parse.parse_qs(lines[0].partition("?")[2], strict_parsing=True)
    assert query == {"vault": [OBSIDIAN_ID], "at": ["first-question"],
                     "request": [f"my & notes/.compass/tmp/review/{rid}.request.json"]}


def test_a_click_on_a_vscode_review_records_the_folder_and_runs_nothing(machine, monkeypatch):
    """Adversarial where: the service runs the editor although launches are off,
    opens a web address in its place, or names the document, not the folder."""
    tools = machine.base / "tools"
    tools.mkdir()
    ran = machine.base / "editor-ran"
    (tools / "code.cmd").write_text(f'@echo ran>"{ran}"\r\n', encoding="utf-8")
    (tools / "code").write_text(f"#!/bin/sh\necho ran > '{ran}'\n", encoding="utf-8")
    (tools / "code").chmod(0o755)
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    alpha = machine.project("alpha")
    rid = alpha.request(1, ["specs/a.md"], surface="vscode")
    machine.start(alpha)
    status, headers, _ = ask(machine.port, machine.go_path(alpha.vault.parent, rid))
    assert (status, headers.get("location")) == (204, None)
    deadline = time.monotonic() + 3
    while not machine.read_launches() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(1)
    lines = machine.read_launches()
    assert len(lines) == 1, lines
    assert os.path.normcase(str(alpha.vault.parent.resolve())) in os.path.normcase(lines[0]), lines[0]
    assert not ran.exists(), "the editor ran"


# -- the command line ---------------------------------------------------------

def test_status_all_prints_the_list_of_every_project(machine):
    """Adversarial where: the command lists only the project of its folder,
    reads the files itself in another shape, prints no text form, or takes a
    review id."""
    projects = serve_three(machine)
    done = machine.command("--status", "--all", "--json")
    assert done.returncode == 0, done.stderr
    printed = json.loads(done.stdout)
    assert printed == machine.get_list()
    assert len(printed["projects"]) == 3
    text = machine.command("--status", "--all")
    assert text.returncode == 0, text.stderr
    for reviews, _ in projects:
        assert reviews.vault.parent.name in text.stdout
        for row in reviewlib.list_waiting_reviews(reviews.vault):
            assert row["title"] in text.stdout, row
    refused = machine.command("--status", projects[0][1]["waiting"], "--all")
    assert refused.returncode == 1, refused.stdout
    assert "unknown flag" not in refused.stderr, refused.stderr


def test_status_all_misses_no_waiting_review_of_the_bench_projects(machine):
    """Adversarial where: with thousands of reviews the list is cut, paged or
    capped, or a warm list is slower than 50 ms."""
    manifest = BENCH / "manifest.json"
    if not manifest.is_file():
        pytest.skip(f"the bench projects are not on this machine: {manifest} is missing "
                    "(bench/review-machine/make_projects.py writes them)")
    folders = [Path(project["path"]) for project in json.loads(manifest.read_text(encoding="utf-8"))["projects"]]
    for folder in folders:
        reviewprojects.add(folder / ".compass")
    seed = machine.project("seed")
    seed.request(1, ["specs/a.md"])
    machine.start(seed)
    done = machine.command("--status", "--all", "--json")
    assert done.returncode == 0, done.stderr
    listed = json.loads(done.stdout)
    wanted, given = set(), set()
    for folder in [*folders, seed.vault.parent]:
        wanted |= {(folder.name, row["id"]) for row in reviewlib.list_waiting_reviews(folder / ".compass")}
        given |= {(folder.name, rid) for rid in waiting_ids(listed, folder)}
    assert len(wanted) > 1000, "the bench holds too few waiting reviews"
    assert (len(wanted - given), len(given - wanted)) == (0, 0), "(missed, not on disk)"
    machine.get_list()
    took = []
    for _ in range(9):
        start = time.perf_counter()
        assert ask(machine.port, f"/home/{machine.token}/list")[0] == 200
        took.append(time.perf_counter() - start)
    assert statistics.median(took) <= 0.05, f"a warm list takes {statistics.median(took) * 1000:.0f} ms"
