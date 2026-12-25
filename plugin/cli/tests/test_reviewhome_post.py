"""The list of every project's reviews and its click, met with real folders
that move, lock, hang and link while the service runs.

The routes and the shape of the list are those `test_reviewhome` describes.

Adversarial themes: a reading that failed for a moment kept as the state of the
files; one review listed under two entries; a slow or held file that stalls
what other projects ask for; a title that breaks the event stream or the text
of the command line; a process that ends under a page, or outlives its last.
"""

import contextlib
import http.client
import json
import os
import random
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewpost  # noqa: E402
import reviewprojects  # noqa: E402
import reviewserve  # noqa: E402
from tests import servicebin, servicevaults  # noqa: E402
from tests.test_review_machine_faults import block, fault_build  # noqa: E402,F401  (fixtures)
from tests.test_review_serve import free_start_port, token_for  # noqa: E402
from tests.test_review_serve_projects import proves, wait_until  # noqa: E402
from tests.test_reviewhome import (  # noqa: E402
    BENCH,
    COMPASS,
    HOUR,
    NO_WINDOW,
    SERVICECTL,
    add_answered,
    ask,
    built,  # noqa: F401  (fixture)
    day,
    find_project,
    iso,
    machine,  # noqa: F401  (fixture)
    read_expected,
    read_rows,
    waiting_ids,
    write_done,
)
from tests.test_service_build import read_linux_counters, read_windows_counters  # noqa: E402

WINDOWS_ONLY = pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to open a file held by another")


@contextlib.contextmanager
def held_alone(path):
    """`path`, a file or a folder, opened with no share, so every other open of
    it is refused."""
    import ctypes
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                                   wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    # GENERIC_READ, OPEN_EXISTING, FILE_FLAG_BACKUP_SEMANTICS, which opens a folder.
    handle = kernel.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x02000000, None)
    assert handle not in (None, ctypes.c_void_p(-1).value), ctypes.get_last_error()
    try:
        yield
    finally:
        kernel.CloseHandle(handle)


@contextlib.contextmanager
def refused_listing(folder):
    """`folder` with the right to list it taken from every user."""
    def change(*words):
        subprocess.run(["icacls", str(folder), *words], check=True, capture_output=True, creationflags=NO_WINDOW)

    change("/deny", "*S-1-1-0:(RD)")
    try:
        yield
    finally:
        change("/remove:d", "*S-1-1-0")


def link_folder(link, target):
    """Make `link` a link to the folder `target`: a junction on Windows, which
    needs no right of its own."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def add_worktree(folder, name, where=None):
    """The reviews of a linked worktree `name` of the project at `folder`, with
    the records git keeps of it."""
    tree = where or folder / ".claude" / "worktrees" / name
    record = folder / ".git" / "worktrees" / name
    record.mkdir(parents=True)
    linked = servicevaults.Reviews(tree)
    (tree / ".git").write_text(f"gitdir: {record}\n", encoding="utf-8")
    (record / "gitdir").write_text(f"{tree / '.git'}\n", encoding="utf-8")
    (record / "commondir").write_text("../..\n", encoding="utf-8")
    return linked


def start(machine, reviews, *flags):
    done = machine.run([SERVICECTL, "attach", reviews.vault, *flags])
    assert done.returncode == 0, (done.stdout, done.stderr)
    machine.pid = machine.record["pid"]


def stop_project(reviews):
    info = reviewserve.read_info(reviews.vault)
    reply = reviewserve.post_call(info, "stop", {}, reviewserve.ask_service_challenge(info), 10)
    assert reply and reply[0] == 200, reply


# -- what a failed reading leaves ---------------------------------------------

@WINDOWS_ONLY
@pytest.mark.parametrize("what", ["request", "page", "review folder", "done log", "worktree record"])
def test_a_file_held_for_a_moment_is_read_once_it_is_free(machine, what):
    """Adversarial where: a file that a virus scanner or a backup holds while the
    list is read is taken as holding nothing, and since its time and size stay
    the same it is never read again, so a waiting review is missed for good."""
    alpha = machine.project("alpha")
    machine.start(alpha)
    beta = machine.project("beta")
    old = time.time() - HOUR
    page = beta.page("q.html")
    rid = beta.request(1, [page], sent=old, revisable=True)
    if what == "page":
        beta.answer(rid, at=iso(old), written=old)
    write_done(beta.vault, f"## {day(0)}\n\n- [x] done\n")
    tree = add_worktree(beta.vault.parent, "wt")
    there = tree.request(2, ["specs/b.md"], sent=old)
    record = beta.vault.parent / ".git" / "worktrees" / "wt" / "gitdir"
    paths = {"request": beta.review / f"{rid}.request.json", "page": beta.vault / page,
             "done log": beta.vault / "archive" / "done.md", "worktree record": record}
    for path in (*paths.values(), record.parent.parent, beta.review, tree.review):
        os.utime(path, (old, old))
    folder = beta.vault.parent
    with refused_listing(beta.review) if what == "review folder" else held_alone(paths[what]):
        machine.get_list()
    listed = machine.get_list()
    assert waiting_ids(listed, folder) == {rid, there}, "a waiting review is missed after the file is free"
    assert [row["text"] for row in find_project(listed, folder)["tasks"]] == ["done"]


def test_rows_change_with_time_alone(machine):
    """Adversarial where: with no file changed the rows are kept past the moment
    an answered review ends by age, or an ended one leaves the 28 days."""
    alpha = machine.project("alpha")
    machine.start(alpha)
    aging = add_answered(alpha, 1, 24 * HOUR - 10, closed=False, revisable=True)
    leaving = add_answered(alpha, 2, 28 * 24 * HOUR - 10, revisable=True)
    os.utime(alpha.review, (time.time() - HOUR,) * 2)

    def read():
        entry = find_project(machine.get_list(), alpha.vault.parent)
        return entry["answered"], [row["id"] for row in entry["ended"]]

    assert read() == (1, [leaving])
    time.sleep(11)
    assert read() == (0, [aging])


def test_a_change_that_keeps_time_and_size_shows_while_the_time_is_young(machine):
    """Adversarial where: on a file system that counts time in steps of 2 s, a
    second write within the step leaves the time and the size as they were, and
    the rows of the first write are kept."""
    alpha = machine.project("alpha")
    page = alpha.page("q.html", text='<fieldset data-answer-id="q1"></fieldset>')
    now = time.time()
    rid = alpha.request(1, [page], sent=now - HOUR, revisable=True)
    alpha.answer(rid, at=iso(now - HOUR))
    machine.start(alpha)
    document = alpha.vault / page
    step = time.time_ns()
    size = document.stat().st_size
    os.utime(document, ns=(step, step))
    os.utime(alpha.review, (now - HOUR, now - HOUR))
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == {rid}
    document.write_text("x" * size, encoding="utf-8")
    os.utime(document, ns=(step, step))
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == set()


@pytest.mark.parametrize("what", ["request", "part answer", "answer of a closed review"])
def test_a_half_written_file_shows_once_it_is_whole(machine, what):
    """Adversarial where: a file met half written is finished in place, which
    leaves the time of its folder as it was, and the rows stay without it."""
    alpha = machine.project("alpha")
    machine.start(alpha)
    now = time.time()
    rid = alpha.request(1, ["specs/a.md", "specs/b.md"], sent=now - HOUR, revisable=True)
    path = alpha.review / f"{rid}.request.json"
    if what == "part answer":
        for index in range(2):
            alpha.answer(rid, suffix=f"verdict.{index}", index=index, at=iso(now - HOUR), written=now - HOUR)
        path = alpha.review / f"{rid}.verdict.1.json"
    elif what == "answer of a closed review":
        alpha.answer(rid, at=iso(now - HOUR), written=now - HOUR)
        path = alpha.review / f"{rid}.verdict.json"
        alpha.put(f"{rid}.closed")
    whole = path.read_bytes()
    path.write_bytes(whole[:len(whole) // 2])
    for held in (path, alpha.review):
        os.utime(held, (now - HOUR, now - HOUR))
    machine.get_list()
    path.write_bytes(whole)
    assert alpha.review.stat().st_mtime < now - HOUR + 5, "the folder tells of the change by itself"
    waiting, ended, answered = read_expected([alpha.vault])
    entry = find_project(machine.get_list(), alpha.vault.parent)
    assert (read_rows(entry, "waiting"), read_rows(entry, "ended"), entry["answered"]) == (waiting, ended, answered)
    assert len(waiting) + len(ended) + answered == 1


# -- one review, one row ------------------------------------------------------

def count_rows(listed, rid):
    return [entry["path"] for entry in listed["projects"] for row in entry["waiting"] if row["id"] == rid]


def test_a_project_listed_by_its_folder_and_by_a_link_shows_its_reviews_once(machine):
    """Adversarial where: a project moved to another place, with a link left at
    the old one, keeps both entries, and each lists the same reviews."""
    first = machine.project("old place/garden")
    rid = first.request(1, ["specs/a.md"])
    folder = first.vault.parent
    moved = machine.base / "new place"
    moved.mkdir()
    os.rename(folder, moved / "garden")
    link_folder(folder, moved / "garden")
    reviewprojects.add(moved / "garden" / ".compass")
    machine.folders.append(moved / "garden")
    seed = machine.project("seed")
    machine.start(seed)
    assert len(count_rows(machine.get_list(), rid)) == 1, count_rows(machine.get_list(), rid)


def test_a_worktree_listed_before_its_main_checkout_shows_its_reviews_once(machine):
    """Adversarial where: a worktree was listed on its own, since its main
    checkout held no `.compass` yet; both entries then list its reviews."""
    main = machine.base / "main"
    main.mkdir()
    tree = add_worktree(main, "wt", where=machine.base / "apart")
    machine.folders.append(tree.vault.parent)
    rid = tree.request(1, ["specs/a.md"])
    reviewprojects.add(tree.vault)
    later = machine.project("main")
    own = later.request(2, ["specs/a.md"])
    machine.start(later)
    listed = machine.get_list()
    assert len(count_rows(listed, own)) == 1
    assert len(count_rows(listed, rid)) == 1, count_rows(listed, rid)


# -- slow and held folders ----------------------------------------------------

def test_projects_that_hang_keep_no_other_from_the_list(machine, block):
    """Adversarial where: the threads that wait on some projects are all there
    are, so the projects behind them are answered as not reachable."""
    projects = [machine.project(f"p{n:02d}") for n in range(12)]
    ids = {reviews: {reviews.request(1, ["specs/a.md"])} for reviews in projects}
    machine.start(projects[-1])
    page = machine.open_stream()
    assert page.wait_for(lambda got: all(row["waiting"] for row in got["projects"]), 5)
    for reviews in projects[:9]:
        name = reviews.name(5)
        block(reviews.review / f"{name}.request.json", json.dumps({"id": name, "surface": "web", "file": "specs/z.md"}).encode())
    free = projects[9:]
    for reviews in free:
        ids[reviews].add(reviews.request(3, ["specs/c.md"]))
    asked = time.monotonic()
    listed = machine.get_list()
    took = time.monotonic() - asked
    print("took", took, [(e["name"], e["state"], len(e["waiting"])) for e in listed["projects"]])
    for reviews in free:
        assert waiting_ids(listed, reviews.vault.parent) == ids[reviews], (reviews.vault.parent.name, took)
    assert took < 4, f"{took:.1f} s"


def test_a_project_that_answers_again_shows_its_reviews(machine, block):
    """Adversarial where: a project once not reachable stays so, or its rows are
    the ones from before it hung."""
    alpha, beta = machine.project("alpha"), machine.project("beta")
    first = beta.request(1, ["specs/a.md"])
    machine.start(alpha)
    page = machine.open_stream()
    assert page.wait_for(lambda got: waiting_ids(got, beta.vault.parent) == {first}, 3)
    name = beta.name(5)
    held = block(beta.review / f"{name}.request.json", json.dumps({"id": name, "surface": "web", "file": "specs/z.md"}).encode())
    assert page.wait_for(lambda got: find_project(got, beta.vault.parent)["state"] != "present", 6)
    status = ask(machine.port, f"/go/{machine.token}/{find_project(page.lists()[-1], beta.vault.parent)['key']}/{first}")[0]
    assert status == 503
    held.release()
    assert page.wait_for(lambda got: waiting_ids(got, beta.vault.parent) == {first, name}, 5), page.lists()[-1]


@WINDOWS_ONLY
def test_a_request_is_not_answered_from_a_look_that_began_before_it(machine, block):
    """Adversarial where: a project of slow reads, each within its limit, is
    still being read for a page when its list is asked for, and the review sent
    since that reading began is left out."""
    alpha, beta = machine.project("alpha"), machine.project("beta")
    machine.start(alpha)
    names = [beta.name(5), beta.name(7)]
    slow = [block(beta.review / f"{name}.request.json",
                  json.dumps({"id": name, "surface": "web", "file": f"specs/{name}.md"}).encode()) for name in names]
    pending = 0x103

    def is_opened(held):
        # The end of the oplock's wait says that the service opens the file.
        return wait_until(lambda: held.overlapped.internal != pending, 4)

    # The page's round ends after 1 s, and the reading it began goes on.
    machine.open_stream()
    assert is_opened(slow[0])
    added = beta.request(6, ["specs/y.md"])
    time.sleep(0.7)
    slow[0].release()
    assert is_opened(slow[1])
    time.sleep(0.5)
    given = []
    asking = threading.Thread(target=lambda: given.append(machine.get_list()), daemon=True)
    asking.start()
    time.sleep(0.2)
    slow[1].release()
    asking.join(15)
    assert given and waiting_ids(given[0], beta.vault.parent) == {*names, added}


def test_a_panic_in_one_project_leaves_the_others_listed(machine, fault_build):
    """Adversarial where: a panic while a project is read ends the process, or
    leaves the request for the list or the page with no answer."""
    alpha, beta = machine.project("alpha"), machine.project("beta")
    rid = alpha.request(1, ["specs/a.md"])
    beta.request(2, ["specs/a.md"])
    beta.put("fault-panic-list.request.json", {"id": "fault-panic-list", "surface": "web", "file": "specs/z.md"})
    child = subprocess.Popen([*servicebin.build_command(fault_build), "serve", "--home", str(machine.home), "--port",
                              str(free_start_port(1))], cwd=machine.home, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
    try:
        assert wait_until(lambda: (machine.home / "review-service.json").is_file(), 20)
        machine.start(alpha)
        assert machine.pid == child.pid
        page = machine.open_stream()
        for _ in range(3):
            listed = machine.get_list()
            assert waiting_ids(listed, alpha.vault.parent) == {rid}
            assert find_project(listed, beta.vault.parent)["state"] not in ("present", "gone")
        added = alpha.request(3, ["specs/b.md"])
        assert page.wait_for(lambda got: added in waiting_ids(got, alpha.vault.parent), 3)
        assert child.poll() is None
    finally:
        child.kill()
        child.wait(10)


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="process counters are read on Windows and Linux")
def test_a_page_opened_first_keeps_the_service_under_10_mb(machine):
    """Adversarial where: the page is what has every project read, and each review
    file stays in memory as it was parsed for as long as the page is open."""
    manifest = BENCH / "manifest.json"
    if not manifest.is_file():
        pytest.skip(f"the bench projects are not on this machine: {manifest} is missing")
    folders = [Path(project["path"]) for project in json.loads(manifest.read_text(encoding="utf-8"))["projects"]]
    for folder in folders:
        reviewprojects.add(folder / ".compass")
    machine.start(machine.project("seed"))
    page = machine.open_stream()
    assert page.wait_for(lambda listed: all(entry["state"] == "present" for entry in listed["projects"]), 60)
    time.sleep(3)
    private, _ = (read_windows_counters if sys.platform == "win32" else read_linux_counters)(machine.pid)
    assert private <= 10_000_000, f"{private / 1e6:.1f} MB private with a page open"


@WINDOWS_ONLY
def test_a_held_project_list_stalls_no_project(machine):
    """Adversarial where: the loop that serves every project waits for a changed
    `projects.json`, so while another program holds it no page, save or ping of
    any project is answered."""
    alpha = machine.project("alpha")
    alpha.request(1, ["specs/a.md"])
    machine.start(alpha)
    page = machine.open_stream()
    assert page.wait_for(lambda got: len(got["projects"]) == 1, 3)
    info = reviewserve.read_info(alpha.vault)
    worst, slow = 0.0, 0.0
    began = time.monotonic()
    # A list that was just written is read at the next look.
    os.utime(machine.home / "projects.json")
    with held_alone(machine.home / "projects.json"):
        while time.monotonic() - began < 7:
            asked = time.monotonic()
            assert proves(info["port"], info["secret"])
            took = time.monotonic() - asked
            worst = max(worst, took)
            slow += took if took > 0.2 else 0
            time.sleep(0.02)
    print(f"worst {worst:.2f} s, stalled {slow:.2f} s of 7 s")
    assert worst < 0.5, f"a ping of a project waited {worst:.2f} s ({slow:.1f} s of 7 s stalled)"


def test_a_page_is_sent_no_list_it_already_has(machine):
    """Adversarial where: a change of `projects.json` that lists nothing new, as
    of a folder left by a removed worktree, sends every page the same list again."""
    alpha = machine.project("alpha")
    alpha.request(1, ["specs/a.md"])
    (alpha.vault.parent / ".git").mkdir()
    left = servicevaults.Reviews(alpha.vault.parent / ".claude" / "worktrees" / "left")
    machine.start(alpha)
    page = machine.open_stream()
    assert page.wait_for(lambda got: len(got["projects"]) == 1, 3)
    # Past the time in which the files just written are read once more.
    page.held.read_until(b"\0never\0", 5)
    before = page.lists()
    reviewprojects.add(left.vault)
    page.held.read_until(b"\0never\0", 5)
    assert before == [machine.get_list()]
    assert page.lists() == before, "the same list was sent again"


# -- titles -------------------------------------------------------------------

TITLES = ["<script>alert(1)</script>", "a\nb\r\ndata: {}\n\nevent: x", "line\u2028sep\u2029par\x85nel", "nul\0 bell\7 esc\x1b[2J\x1b]0;x\7",
          "quote \" back\\slash", "\ud83c\udf31 seeds \u7a2e", "lone \ud800 half", "\u202egnp.exe", "x" * 5000]


def print_list(machine, *flags):
    """What `--status --all` writes to a pipe, with the encoding left to Python."""
    env = {key: value for key, value in os.environ.items() if key not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    done = subprocess.run([sys.executable, str(COMPASS), "review", "--status", "--all", *flags], env=env,
                          capture_output=True, timeout=60, cwd=machine.base, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr[-600:]
    return done.stdout.decode("utf-8", "replace")


def test_titles_of_any_letters_keep_the_list_whole(machine):
    """Adversarial where: a title ends the event early, breaks the JSON or the
    lines of the text, or stops the command on a letter the pipe cannot hold."""
    alpha = machine.project("alpha")
    ids = {alpha.request(n + 1, [f"specs/{n}.md"], title=title) for n, title in enumerate(TITLES)}
    machine.start(alpha)
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == ids
    page = machine.open_stream()
    assert page.wait_for(lambda got: waiting_ids(got, alpha.vault.parent) == ids, 3)
    assert b"\nevent:" not in page.held.received
    assert waiting_ids(json.loads(print_list(machine, "--json")), alpha.vault.parent) == ids
    text = print_list(machine)
    assert text.count("\n") == len(TITLES) + 1, text[:3000]
    assert all(rid in text for rid in ids)


def test_the_printed_list_holds_no_control_letter(machine):
    """Adversarial where: a title or a task with an escape sequence clears the
    terminal, recolours it or renames its window when the list is printed."""
    alpha = machine.project("alpha")
    alpha.request(1, ["specs/a.md"], title="a\x1b[2J\x1b]0;x\7 title")
    write_done(alpha.vault, f"## {day(0)}\n\n- [x] a \x1b[31mred task\n")
    machine.start(alpha)
    held = sorted({letter for letter in print_list(machine) if ord(letter) < 32 and letter not in "\r\n\t"})
    assert held == [], "control letters reach the terminal"


# -- the click ----------------------------------------------------------------

def test_a_click_on_a_review_that_changed_since_the_list(machine):
    """Adversarial where: a review that ended or was withdrawn after the list was
    shown opens nothing, or is sent to an address the service never had."""
    alpha = machine.project("alpha")
    over, gone, half = (alpha.request(n, [f"specs/{n}.md"], revisable=True) for n in (1, 2, 3))
    machine.start(alpha)
    paths = {rid: machine.go_path(alpha.vault.parent, rid) for rid in (over, gone, half)}
    alpha.answer(over, at=iso(time.time()))
    alpha.put(f"{over}.closed")
    os.remove(alpha.review / f"{gone}.request.json")
    (alpha.review / f"{half}.request.json").write_text('{"id": "', encoding="utf-8")
    assert ask(machine.port, paths[over])[0] == 303
    assert ask(machine.port, paths[gone])[0] == 404
    assert ask(machine.port, paths[half])[0] == 404
    if sys.platform == "win32":
        again = alpha.request(4, ["specs/4.md"])
        assert ask(machine.port, machine.go_path(alpha.vault.parent, again.upper().replace("T", "t")))[0] == 404
    for name in (f"{over}%00", f"{over}%0d%0aX-A:%20b", "a" * 81, "%2e%2e", f"{over}/", f"{over}%20"):
        path = paths[over].rsplit("/", 1)[0] + "/" + name
        status, headers, _ = ask(machine.port, path)
        assert (status, "location" in headers, "x-a" in headers) == (404, False, False), name
    for method in ("POST", "HEAD", "OPTIONS", "PUT"):
        assert ask(machine.port, paths[over], method=method, headers={"Content-Length": "0"})[0] == 405, method


def test_a_click_on_a_project_another_service_holds_goes_there(machine):
    """Adversarial where: a project that its own Python service serves is taken
    from it, or the click is answered with no way to the review."""
    alpha, beta = machine.project("alpha"), machine.project("beta")
    rid = beta.request(1, ["specs/a.md"])
    machine.start(alpha)
    info = reviewserve.start_detached(beta.vault, int(os.environ["COMPASS_REVIEW_PORT"]) + 40)
    assert info is not None
    try:
        status, headers, _ = ask(machine.port, machine.go_path(beta.vault.parent, rid))
        assert (status, headers.get("location")) == (
            303, f"http://127.0.0.1:{info['port']}/r/{rid}/{token_for(info['secret'], rid)}#first-question")
        assert reviewserve.read_info(beta.vault)["pid"] == info["pid"]
    finally:
        reviewserve.stop_running(beta.vault)


@pytest.mark.parametrize("spelled", ["as it is", "slashes", "case", "end", "dots"])
def test_an_obsidian_vault_is_found_however_its_path_is_spelled(machine, spelled):
    """Adversarial where: Obsidian's list names the vault by another spelling, so
    the click finds none."""
    root = machine.base / "Notes Root"
    (root / ".obsidian").mkdir(parents=True)
    forms = {"as it is": str(root), "slashes": root.as_posix(), "case": str(root), "end": str(root) + os.sep,
             "dots": os.path.join(str(root), "..", root.name)}
    if sys.platform == "win32":
        forms["case"] = str(root).swapcase()
    (machine.base / "obsidian.json").write_text(json.dumps({"vaults": {"v1": {"path": forms[spelled]}}}), encoding="utf-8")
    alpha = machine.project("Notes Root/garden")
    rid = alpha.request(1, ["garden/.compass/specs/a.md"], surface="obsidian")
    machine.start(alpha)
    status, _, body = ask(machine.port, machine.go_path(alpha.vault.parent, rid))
    assert status == 204, body
    assert len(machine.read_launches()) == 1


# -- the lifetime -------------------------------------------------------------

def test_the_process_stays_for_a_page_and_ends_after_it(machine):
    """Adversarial where: the last project's release ends the process under an
    open page, a refused request keeps it, or it outlives its last page."""
    alpha = machine.project("alpha")
    alpha.request(1, ["specs/a.md"])
    start(machine, alpha, "--watch-release-seconds", "2", "--idle-release-seconds", "5")
    port, pid = machine.port, machine.pid
    page = machine.open_stream()
    assert page.wait_for(lambda got: len(got["projects"]) == 1, 3)
    stop_project(alpha)
    time.sleep(6)
    assert reviewpost.is_alive(pid) and not page.held.closed_by_service, "ended under an open page"
    added = alpha.request(2, ["specs/b.md"])
    assert page.wait_for(lambda got: added in waiting_ids(got, alpha.vault.parent), 3)
    page.held.leave()
    left = answered = time.monotonic()
    while reviewpost.is_alive(pid) and time.monotonic() - left < 12:
        with contextlib.suppress(OSError):
            if ask(port, "/home/wrong/list")[0] == 403:  # privacy: fixture
                answered = time.monotonic()
        time.sleep(0.2)
    assert not reviewpost.is_alive(pid), "a refused request keeps the process"
    assert answered - left >= 1.5, f"served for {answered - left:.1f} s after the last page"


def test_a_list_asked_while_the_service_stops_is_answered_or_closed(machine):
    """Adversarial where: a request that meets the end of the process hangs, or
    is answered with an empty list as if nothing waited."""
    alpha, beta = machine.project("alpha"), machine.project("beta")
    rid = beta.request(1, ["specs/a.md"])
    refused = 0
    for step in range(8):
        start(machine, alpha, "--watch-release-seconds", "1", "--idle-release-seconds", "1")
        port, path, pid = machine.port, f"/home/{machine.token}/list", machine.pid
        page = machine.open_stream()
        stop_project(alpha)
        assert ask(port, path)[0] == 200
        page.held.leave()
        began = time.monotonic()
        while reviewpost.is_alive(pid) and time.monotonic() - began < 25:
            # The process ends 1 s after the last answer, so these pauses meet its end.
            time.sleep(0.985 + step * 0.005)
            asked = time.monotonic()
            try:
                status, _, body = ask(port, path)
            except (OSError, http.client.HTTPException):
                refused += 1
            else:
                assert status in (200, 503)
                assert status == 503 or waiting_ids(json.loads(body), beta.vault.parent) == {rid}
            assert time.monotonic() - asked < 5
        assert not reviewpost.is_alive(pid)
    assert refused, "no request met the end of the process"


# -- the command line ---------------------------------------------------------

def test_status_all_waits_for_a_service_that_is_slow(machine):
    """Adversarial where: a service that is suspended for a few seconds is taken
    as absent, a second one is started beside it, or the command says nothing."""
    alpha = machine.project("alpha")
    rid = alpha.request(1, ["specs/a.md"])
    # Starts the service of this install, which the later commands keep.
    assert machine.command("--status", "--all").returncode == 0
    before = machine.record
    machine.pid = before["pid"]
    suspend, resume = find_suspend(machine.pid)
    suspend()
    timer = threading.Timer(4, resume)
    timer.start()
    try:
        done = machine.command("--status", "--all", "--json")
    finally:
        timer.join()
    assert done.returncode == 0, done.stderr
    assert waiting_ids(json.loads(done.stdout), alpha.vault.parent) == {rid}
    assert machine.record["pid"] == before["pid"]
    suspend()
    try:
        asked = time.monotonic()
        done = machine.command("--status", "--all")
        took = time.monotonic() - asked
    finally:
        resume()
    assert done.returncode == 1 and "does not answer" in done.stderr and took < 30, (done.returncode, done.stderr, took)
    assert "Traceback" not in done.stderr


def find_suspend(pid):
    if sys.platform != "win32":
        import signal

        return lambda: os.kill(pid, signal.SIGSTOP), lambda: os.kill(pid, signal.SIGCONT)
    import ctypes
    from ctypes import wintypes

    kernel, nt = ctypes.WinDLL("kernel32"), ctypes.WinDLL("ntdll")
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = wintypes.HANDLE(kernel.OpenProcess(0x0800, False, pid))
    return lambda: nt.NtSuspendProcess(handle), lambda: nt.NtResumeProcess(handle)


def test_status_all_starts_one_service_and_leaves_no_trace_of_failure(machine):
    """Adversarial where: with no service, two commands at once start two, or a
    list with no project fails."""
    env = dict(os.environ)
    runs = [subprocess.Popen([sys.executable, str(COMPASS), "review", "--status", "--all", "--json"], env=env, cwd=machine.base,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=NO_WINDOW) for _ in range(2)]
    outs = [run.communicate(timeout=60) for run in runs]
    machine.pid = machine.record["pid"]
    assert [run.returncode for run in runs] == [0, 0], outs
    assert [json.loads(out)["projects"] for out, _ in outs] == [[], []]
    assert not (machine.home / "review-service.failure").exists()


# -- a long walk --------------------------------------------------------------

class Walk:
    """Projects that change step by step, and what each step should list."""

    def __init__(self, machine, seed):
        self.machine, self.rng = machine, random.Random(seed)
        self.count = self.number = 0
        self.projects = []
        self.log = []
        self.aside = []

    def make(self):
        self.count += 1
        base = self.machine.base / f"w{self.count:02d}"
        if self.rng.random() < 0.4:
            self.fill(base)
            reviews = object.__new__(servicevaults.Reviews)
            reviews.vault, reviews.review = base / ".compass", base / ".compass" / "tmp" / "review"
        else:
            reviews = servicevaults.Reviews(base)
        reviewprojects.add(reviews.vault)
        self.projects.append(reviews)

    def fill(self, base):
        """A random vault in `base`, without the requests whose id is no text,
        which no list names and the count of answered reviews passes over."""
        vault = servicevaults.build_vault(base, self.rng.randrange(10_000))
        for path in (vault / "tmp" / "review").glob("*.request.json"):
            if isinstance((reviewlib.read_json(path) or {}).get("id"), int):
                os.replace(path, path.with_suffix(".odd"))

    def pick(self):
        there = [reviews for reviews in self.projects if reviews.review.is_dir()]
        return self.rng.choice(there) if there else None

    def files(self, reviews, pattern):
        return sorted(reviews.review.glob(pattern))

    def step(self):
        rng = self.rng
        kinds = ["make"] * (3 if len(self.projects) < 30 else 0) + ["send"] * 6 + ["answer"] * 4 + [
            "close", "withdraw", "notes", "page", "retitle", "part", "move", "back", "relocate", "relink", "tree", "tree",
            "linked tree", "leftover", "drop tree", "leave tree", "hide", "drop review folder", "newer"]
        kind = rng.choice(kinds)
        reviews = self.pick()
        self.log.append(kind)
        self.number += 1
        n = self.number
        if kind == "make" or reviews is None:
            return self.make()
        requests = self.files(reviews, "2026*.request.json")
        path = rng.choice(requests) if requests else None
        rid = path.name[:-len(".request.json")] if path else None
        folder = reviews.vault.parent
        old = time.time() - rng.choice([0, 30, 2 * HOUR, 30 * HOUR])
        if kind == "send":
            page = reviews.page(f"p{n}.html") if rng.random() < 0.5 else f"specs/{rng.randrange(6)}.md"
            reviews.request(n, [page, "specs/x.md"][:rng.randint(1, 2)], sent=old, revisable=rng.random() < 0.8)
        elif kind == "newer" and rid:
            body = reviewlib.read_json(path)
            if body and body.get("file"):
                reviews.request(n, [body["file"]], sent=old, revisable=True)
        elif kind == "answer" and rid:
            reviews.answer(rid, at=iso(old), written=old, taken=rng.random() < 0.7)
        elif kind == "part" and rid:
            reviews.answer(rid, suffix=f"verdict.{rng.randrange(3)}", index=rng.randrange(2), at=iso(old), written=old)
        elif kind == "close" and rid:
            reviews.put(f"{rid}.closed")
        elif kind == "withdraw" and rid:
            path.unlink()
        elif kind == "notes" and rid:
            reviews.notes(rid, {"q1": {"choice": rng.choice(["yes", ""])}})
        elif kind == "page":
            for page in sorted((reviews.vault / "specs").glob("p*.html"))[:2]:
                page.write_text(rng.choice(["<p>none</p>", '<fieldset data-answer-id="q1"></fieldset>']), encoding="utf-8")
        elif kind == "retitle" and rid:
            body = reviewlib.read_json(path)
            if body:
                body["title"] = f"Again {n}"
                draft = path.with_name(path.name + ".tmp")
                draft.write_text(json.dumps(body), encoding="utf-8")
                os.utime(draft, (old, old))
                os.replace(draft, path)
        elif kind == "move":
            aside = folder.with_name(f"{folder.name}-aside{n}")
            os.rename(folder, aside)
            self.aside.append((folder, aside))
        elif kind == "back" and self.aside:
            folder, aside = self.aside.pop(rng.randrange(len(self.aside)))
            os.rename(aside, folder)
        elif kind == "relocate" and self.aside:
            folder, aside = self.aside.pop(rng.randrange(len(self.aside)))
            reviewprojects.relocate(folder, aside)
            for held in self.projects:
                if held.vault == folder / ".compass":
                    held.vault, held.review = aside / ".compass", aside / ".compass" / "tmp" / "review"
        elif kind == "relink":
            # The vault moves elsewhere, and a link stands in its place, or is made to name an empty one.
            store = self.machine.base / f"store{n}"
            if os.path.realpath(reviews.vault) != str(reviews.vault):
                os.unlink(reviews.vault) if os.path.islink(reviews.vault) else os.rmdir(reviews.vault)
                self.fill(store / "x")
                link_folder(reviews.vault, store / "x" / ".compass")
            elif not (folder / ".git").exists():
                os.rename(reviews.vault, store)
                link_folder(reviews.vault, store)
        elif kind == "tree":
            tree = add_worktree(folder, f"wt{n}", where=None if rng.random() < 0.6 else self.machine.base / f"apart{n}")
            for k in range(rng.randint(0, 3)):
                self.number += 1
                tree.request(self.number, ["specs/t.md"], sent=old)
        elif kind == "linked tree":
            # A worktree whose vault is a link to the main checkout's.
            tree = add_worktree(folder, f"wt{n}")
            os.rename(tree.vault, tree.vault.with_name("own"))
            link_folder(tree.vault, reviews.vault)
        elif kind == "leftover":
            left = servicevaults.Reviews(folder / ".claude" / "worktrees" / f"left{n}")
            rid = left.request(n, ["specs/l.md"], sent=old)
            if rng.random() < 0.5:
                left.answer(rid, at=iso(old), written=old)
            reviewprojects.add(left.vault)
        elif kind in ("drop tree", "leave tree"):
            records = sorted((folder / ".git" / "worktrees").glob("*")) if (folder / ".git" / "worktrees").is_dir() else []
            if records:
                record = rng.choice(records)
                tree = Path((record / "gitdir").read_text(encoding="utf-8").strip()).parent
                if kind == "drop tree" and tree.is_dir():
                    os.rename(tree, self.machine.base / f"dropped{n}")
                if rng.random() < 0.6:
                    os.rename(record, self.machine.base / f"record{n}")
        elif kind == "hide" and rng.random() < 0.3:
            reviewprojects.hide(folder)
        elif kind == "drop review folder" and rng.random() < 0.4:
            os.rename(reviews.review, self.machine.base / f"reviews{n}")
            reviews.review.mkdir(parents=True)

    def expect(self):
        """`{path: (state, waiting, ended, answered)}` as the Python code reads it."""
        found = {}
        for entry in reviewprojects.read():
            if entry["state"] == reviewprojects.HIDDEN:
                continue
            vaults, places = [], set()
            for folder in ([entry["path"]] if entry["state"] == "present" else []) + entry["worktrees"]:
                place = os.path.normcase(os.path.realpath(Path(folder) / ".compass"))
                if os.path.isdir(place) and place not in places:
                    places.add(place)
                    vaults.append(Path(folder) / ".compass")
            waiting, ended, answered = read_expected(vaults)
            found[entry["path"]] = (entry["state"], sorted(waiting), sorted(ended), answered)
        return found


def read_given(listed):
    return {entry["path"]: (entry["state"], sorted(read_rows(entry, "waiting")), sorted(read_rows(entry, "ended")),
                            entry["answered"]) for entry in listed["projects"]}


def describe(at, walk, wrong):
    """What the list and the files say of each project they differ on."""
    lines = [f"step {at}, after {', '.join(walk.log[-6:])}"]
    for path, (want, got) in wrong.items():
        lines.append(f"{Path(path).name}: {'listed' if want and got else f'files {want}, list {got}'}")
        if want and got:
            lines += [f"  {part}: only in the files {[x for x in a if x not in b]}, only listed {[x for x in b if x not in a]}"
                      for part, a, b in (("waiting", want[1], got[1]), ("ended", want[2], got[2]))]
            lines.append(f"  state and count: files {want[0]} {want[3]}, list {got[0]} {got[3]}")
    return "\n".join(lines)


@pytest.mark.parametrize("seed", [788, 1788, 2788])
def test_a_long_walk_lists_what_the_files_say(machine, seed):
    """Adversarial where: some order of sends, answers, moves, links and
    worktrees leaves a row that the files do not hold, or leaves one out."""
    walk = Walk(machine, seed)
    walk.make()
    machine.start(walk.projects[0])
    page = None
    steps = int(os.environ.get("COMPASS_WALK_STEPS", "40"))
    for at in range(steps):
        for _ in range(walk.rng.randint(1, 3)):
            walk.step()
        if at % 20 == 5:
            page = machine.open_stream()
        elif at % 20 == 17 and page:
            page.held.leave()
            page = None
        if at % 7 == 3:
            time.sleep(2.2)
        want = walk.expect()
        got = read_given(machine.get_list())
        wrong = {path: (want.get(path), got.get(path)) for path in {*want, *got} if want.get(path) != got.get(path)}
        assert not wrong, describe(at, walk, wrong)
        if page and at % 5 == 0:
            assert page.wait_for(lambda listed: read_given(listed) == want, 3.5), (at, walk.log[-6:])
    print(len(walk.projects), "projects", sum(len(row[1]) for row in want.values()), "waiting")
