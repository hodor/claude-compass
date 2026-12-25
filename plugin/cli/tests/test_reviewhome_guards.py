"""What the routes of the main page leave as it was: the end of a process that
nobody uses, the projects a newer service takes over from an older one, and the
other projects when the list's own code fails.

The tests run the build of the sources as they are, or one of the stamped builds
of `test_reviewmachine_replace`, on a scratch Compass home and scratch ports, with
invented projects.

Adversarial themes: a request without the page token that keeps a process or ends
one; a list that takes a project from an open tab; a fault of the list that ends
the service of every project; a review that two projects lead to, shown twice or
not at all; a control letter that reaches the terminal.
"""

import contextlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewmachine  # noqa: E402
import reviewprojects  # noqa: E402
import reviewserve  # noqa: E402
from commands import review  # noqa: E402
from tests import servicectl, servicevaults  # noqa: E402
from tests.test_review_machine_faults import fault_build  # noqa: E402,F401  (fixture)
from tests.test_review_serve import free_start_port  # noqa: E402
from tests.test_review_serve_projects import proves, wait_until  # noqa: E402
from tests.test_reviewhome import (  # noqa: E402
    HOUR,
    NO_WINDOW,
    ask,
    built,  # noqa: F401  (fixture)
    find_project,
    iso,
    machine,  # noqa: F401  (fixture)
    waiting_ids,
)
from tests.test_reviewhome_post import WINDOWS_ONLY, add_worktree, count_rows, held_alone, link_folder  # noqa: E402
from tests.test_reviewmachine import REPO, world  # noqa: E402,F401  (fixture)
from tests.test_reviewmachine_replace import (  # noqa: E402,F401  (`copies` is a fixture)
    copies,
    image_sha,
    is_closed_by_service,
    is_served,
    list_taken,
    open_page,
    read_address,
    serve,
    stamped,
)

servicebin = servicectl.servicebin
# The routes of the list with a token that is not the page's.
WRONG_LIST, WRONG_EVENTS = ("/".join(["", "home", "wrong", route]) for route in ("list", "events"))
# The git object of each shipped service that answers `POST /handover` with 404.
NO_HANDOVER = {
    "aarch64-apple-darwin/compass-review-service": "030b9d0157416c2f",
    "aarch64-unknown-linux-musl/compass-review-service": "927dbfad5b521e6a",
    "x86_64-apple-darwin/compass-review-service": "84873f8172cefd07",
    "x86_64-pc-windows-msvc/compass-review-service.exe": "0b9b51339bc4fc72",
    "x86_64-unknown-linux-musl/compass-review-service": "9917f37be41d42af",
}


@pytest.fixture
def run_service(machine):  # noqa: F811
    """`run_service(binary, *flags)`: a service of `machine`'s home that no client
    started, so no project is attached to it."""
    children = []

    def run(binary, *flags):
        child = subprocess.Popen([*servicebin.build_command(binary), "serve", "--home", str(machine.home), "--port",
                                  str(free_start_port(1)), *flags], cwd=machine.home, stdin=subprocess.DEVNULL,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        children.append(child)
        assert wait_until(lambda: (machine.home / "review-service.json").is_file(), 20)
        assert wait_until(lambda: proves(machine.port, machine.record["secret"]), 20)
        return child

    yield run
    for child in children:
        child.kill()
        child.wait(10)


# -- the end of a process with no project -------------------------------------

def test_a_refused_request_does_not_count_as_the_use_of_a_service(machine, run_service):  # noqa: F811
    """Adversarial where: a request with a wrong token counts as the one that a
    new process waits for, so the process ends before its client's attach."""
    alpha = machine.project("alpha")
    child = run_service(servicebin.build_host_binary(), "--watch-release-seconds", "1", "--idle-release-seconds", "1")
    for path in (WRONG_LIST, WRONG_EVENTS, "/go/wrong/x/y"):
        assert ask(machine.port, path)[0] == 403
    time.sleep(3)
    assert child.poll() is None, "a refused request ended the process"
    machine.start(alpha)
    assert machine.pid == child.pid, "the attach reached another process"


def test_refused_requests_do_not_keep_a_service_that_never_had_an_attach(machine, run_service):  # noqa: F811
    """Adversarial where: a process that was asked for the list alone stays as
    long as any program sends requests with a wrong token."""
    alpha = machine.project("alpha")
    rid = alpha.request(1, ["specs/a.md"])
    child = run_service(servicebin.build_host_binary(), "--watch-release-seconds", "1", "--idle-release-seconds", "2")
    port = machine.port
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == {rid}
    began, refused = time.monotonic(), 0
    while child.poll() is None and time.monotonic() - began < 12:
        with contextlib.suppress(OSError):
            refused += ask(port, WRONG_LIST)[0] == 403
        time.sleep(0.1)
    assert child.poll() is not None, "refused requests keep the process"
    assert refused > 5 and time.monotonic() - began >= 1.5, "the process did not stay for its release time"


# -- the takeover -------------------------------------------------------------

@pytest.fixture(scope="module")
def without_handover(tmp_path_factory):
    """The shipped binary of this system that knows no handover."""
    name = reviewmachine.find_build_file(reviewmachine.find_target()[0])
    done = subprocess.run(["git", "-C", str(REPO), "cat-file", "blob", NO_HANDOVER[name]],
                          capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr
    binary = tmp_path_factory.mktemp("older") / os.path.basename(name)
    binary.write_bytes(done.stdout)
    binary.chmod(0o755)
    return binary


@pytest.fixture(scope="module")
def current_binary(tmp_path_factory):
    """The build of the sources as they are, copied before a stamped build is
    written to its path."""
    return shutil.copy2(servicebin._build(), tmp_path_factory.mktemp("current"))


@pytest.mark.parametrize("tab", ["open tab", "nobody"])
@pytest.mark.parametrize("older", ["hands over", "knows no handover"])
def test_a_list_that_replaces_the_service_keeps_its_projects(
        world, copies, without_handover, current_binary, older, tab):  # noqa: F811
    """Adversarial where: `--status --all` of a newer copy ends the older service,
    and its projects are not served again on their ports, so an open tab finds
    nobody; the older service names its projects, or is stopped with none named."""
    if older == "hands over":
        old, new = copies("base", stamped("base")), copies("later", stamped("later"))
    else:
        old, new = copies("no handover", without_handover), copies("current", Path(current_binary))
    vault = world.project("alpha")
    servicevaults.Reviews(vault.parent).request(1, ["specs/a.md"])
    before = serve(world, vault, old)
    page = open_page(before) if tab == "open tab" else None

    done = world.run(vault, "--status", "--all", script=new.script)

    assert done.returncode == 0 and "alpha" in done.stdout, (done.stdout, done.stderr)
    assert page is None or is_closed_by_service(page), "the tab is not told to connect again"
    address = (before["port"], before["secret"])
    # The tab connects again 1 s after its connection ended.
    assert wait_until(lambda: proves(*address), 1), f"not served on {address[0]}: {list_taken(world)}"
    time.sleep(3)
    after = reviewserve.read_info(vault)
    assert is_served(after) and read_address(vault) == address
    assert after["pid"] != before["pid"] and image_sha(after["pid"]) == new.sha
    if page:
        open_page(after).close()


# -- a fault of the list itself -----------------------------------------------

def test_a_panic_of_the_list_leaves_the_service_running(machine, fault_build, run_service):  # noqa: F811
    """Adversarial where: a panic of the list's own code on the main loop ends the
    process and with it every project, or leaves the page and the request open
    with no answer, or the routes answer nothing from then on."""
    alpha = machine.project("alpha")
    rid = alpha.request(1, ["specs/a.md"])
    child = run_service(fault_build)
    machine.start(alpha)
    assert machine.pid == child.pid
    info = reviewserve.read_info(alpha.vault)
    page = machine.open_stream()
    assert page.wait_for(lambda got: waiting_ids(got, alpha.vault.parent) == {rid}, 3)
    faulty = machine.project("fault-panic-main-page")
    assert page.held.ends(5), "the page is held by routes that lost it"
    with contextlib.suppress(OSError):
        assert ask(machine.port, f"/home/{machine.token}/list")[0] != 200
    assert child.poll() is None, "the process ended"
    assert proves(info["port"], info["secret"]), "another project is not served"
    reviewprojects.hide(faulty.vault.parent)
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == {rid}
    again = machine.open_stream()
    assert again.wait_for(lambda got: waiting_ids(got, alpha.vault.parent) == {rid}, 3)


# -- a file that is held ------------------------------------------------------

def answer_both(reviews, number, at):
    """A review of two documents sent and answered at `at`, one answer for each."""
    rid = reviews.request(number, ["specs/a.md", "specs/b.md"], sent=at, revisable=True)
    for index in range(2):
        reviews.answer(rid, suffix=f"verdict.{index}", index=index, at=iso(at), written=at)
    return rid


@WINDOWS_ONLY
@pytest.mark.parametrize("closed", [False, True], ids=["answered", "over"])
def test_an_answered_review_does_not_wait_while_its_answer_is_held(machine, closed):  # noqa: F811
    """Adversarial where: no page keeps what was read, another program holds the
    answer when the folder is read again, and the review is listed as waiting."""
    alpha = machine.project("alpha")
    old = time.time() - (HOUR if not closed else 40 * 24 * HOUR)
    rid = answer_both(alpha, 1, old)
    machine.start(alpha)

    def read():
        listed = machine.get_list()
        return waiting_ids(listed, alpha.vault.parent), find_project(listed, alpha.vault.parent)["answered"]

    count = 0 if closed else 1
    assert read() == (set(), count)
    with held_alone(alpha.review / f"{rid}.verdict.1.json"):
        added = alpha.request(2, ["specs/c.md"])
        assert read() == ({added}, count), "the held answer counts as none"
    assert read() == ({added}, count)


def test_an_old_answer_written_in_place_is_seen(machine):  # noqa: F811
    """Adversarial where: another program writes into an answer of an hour ago,
    which leaves the folder's time as it was, and neither a request nor, 30 s
    later, the page sees that the review waits again."""
    alpha, beta = machine.project("alpha"), machine.project("beta")
    old = time.time() - HOUR
    ids = {reviews: answer_both(reviews, 1, old) for reviews in (alpha, beta)}
    machine.start(alpha)
    page = machine.open_stream()
    assert page.wait_for(lambda got: len(got["projects"]) == 2, 3)
    time.sleep(3)

    def spoil(reviews):
        with open(reviews.review / f"{ids[reviews]}.verdict.1.json", "r+", encoding="utf-8") as file:
            file.truncate(0)

    spoil(alpha)
    assert waiting_ids(machine.get_list(), alpha.vault.parent) == {ids[alpha]}, "the request got an older answer"
    spoil(beta)
    assert page.wait_for(lambda got: waiting_ids(got, beta.vault.parent) == {ids[beta]}, 34), "the page never sees it"


# -- one review, once ---------------------------------------------------------

def test_a_worktree_that_shares_its_vault_leaves_the_other_project_listed(machine):  # noqa: F811
    """Adversarial where: the worktree of one project has a `.compass` that is a
    link to another project's, and that project goes from the list or shows its
    review twice."""
    first, second = machine.project("alpha"), machine.project("beta")
    own, other = first.request(1, ["specs/a.md"]), second.request(2, ["specs/b.md"])
    tree = add_worktree(first.vault.parent, "wt")
    os.rename(tree.vault, tree.vault.with_name("own"))
    link_folder(tree.vault, second.vault)
    machine.start(first)
    listed = machine.get_list()
    assert waiting_ids(listed, first.vault.parent) == {own}
    assert waiting_ids(listed, second.vault.parent) == {other}
    assert len(count_rows(listed, other)) == 1


def test_a_project_is_listed_again_when_the_other_that_led_to_it_goes(machine):  # noqa: F811
    """Adversarial where: a review that counted for a project no longer listed
    counts for nobody."""
    main = machine.base / "main"
    main.mkdir()
    tree = add_worktree(main, "wt", where=machine.base / "apart")
    machine.folders.append(tree.vault.parent)
    rid = tree.request(1, ["specs/a.md"])
    reviewprojects.add(tree.vault)
    later = machine.project("main")
    machine.start(later)
    page = machine.open_stream()
    assert page.wait_for(lambda got: waiting_ids(got, later.vault.parent) == {rid}, 3)
    assert find_project(page.lists()[-1], tree.vault.parent) is None
    # Hidden in the file alone, as another program can write it.
    path = machine.home / "projects.json"
    body = json.loads(path.read_text(encoding="utf-8"))
    entry = next(entry for entry in body["projects"].values() if entry["name"] == "main")
    entry["hidden"] = True
    path.write_text(json.dumps(body), encoding="utf-8")
    assert page.wait_for(lambda got: waiting_ids(got, tree.vault.parent) == {rid}, 4), page.lists()[-1]


# -- the printed list ---------------------------------------------------------

@pytest.mark.parametrize("given, printed", [
    ("\x1b[2Jred \x1b[38;5;1mtask\x1b[0m", "red task"),
    ("a\x1b]0;name\x07b\x1b]8;;http://x\x1b\\c", "abc"),
    ("a\x9b2Jb\x9d0;name\x9cc", "abc"),
    ("a\x1bcb", "ab"),
    ("open \x1b]0;never ends", "open 0;never ends"),
    ("bell\x07 back\x08 del\x7f end\x1b", "bell  back  del  end "),
    ("garden \u00e9 \u7a2e [31m", "garden \u00e9 \u7a2e [31m"),
])
def test_a_printed_line_has_no_escape_sequence(given, printed):
    """Adversarial where: the letter ESC goes and the rest of its sequence stays,
    the one-letter form of a sequence passes, or plain text in brackets goes."""
    assert review._strip_controls(given) == printed
