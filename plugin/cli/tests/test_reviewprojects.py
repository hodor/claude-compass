"""Tests for the list of projects on the machine (`reviewprojects`).

The contract, `projects.json` in `COMPASS_HOME`:

    reviewprojects.add(vault)              the project of the `.compass` folder
    reviewprojects.read()                  the entries, a list or a dict of them
    reviewprojects.hide(folder)            the project folder
    reviewprojects.relocate(old, new)      project folders

Each entry holds `path`, `name`, `first_seen`, `last_seen` and `state`, one of
"present", "not reachable now", "gone" and "hidden".

Every test reads scratch transcripts, a scratch Obsidian vault list, a scratch
Compass home and a scratch user home, so no project of this machine is listed.

Adversarial themes: writers that drop each other's entries, a first read skipped
because the file exists, one folder listed twice, a folder on a slow disk that
holds the whole read, a worktree listed beside its checkout, a moved entry that
the port record brings back, and a hidden project that a read shows again.
"""

import importlib
import json
import os
import string
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from commands import self_update  # noqa: E402

PRESENT, UNREACHABLE, GONE, HIDDEN = "present", "not reachable now", "gone", "hidden"


def projects_module():
    return importlib.import_module("reviewprojects")


@pytest.fixture
def machine(tmp_path, monkeypatch):
    """A scratch machine: the folder under which its projects live."""
    for name, value in {
        "COMPASS_HOME": tmp_path / "home",
        "CLAUDE_CONFIG_DIR": tmp_path / "claude",
        "COMPASS_OBSIDIAN_CONFIG": tmp_path / "obsidian.json",
        "HOME": tmp_path / "user",
        "USERPROFILE": tmp_path / "user",
        "APPDATA": tmp_path / "user" / "appdata",
        "GIT_CONFIG_GLOBAL": tmp_path / "gitconfig",
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CEILING_DIRECTORIES": tmp_path,
    }.items():
        monkeypatch.setenv(name, str(value))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    (tmp_path / "gitconfig").write_text("", encoding="utf-8")
    (tmp_path / "user").mkdir()
    root = tmp_path / "work"
    root.mkdir()
    return root


def project(base, name):
    root = base / name
    (root / ".compass").mkdir(parents=True)
    return root


def key(path):
    return os.path.normcase(os.path.abspath(str(path)))


def folder_of(entry):
    path = Path(entry["path"])
    return path.parent if path.name.lower() == ".compass" else path


def entries(module=None):
    held = (module or projects_module()).read()
    return list(held.values()) if isinstance(held, dict) else list(held)


def folders(found=None):
    """The listed project folders, one item per entry."""
    return sorted(key(folder_of(e)) for e in (entries() if found is None else found))


def entry_for(folder, found=None):
    matches = [e for e in (entries() if found is None else found) if key(folder_of(e)) == key(folder)]
    assert len(matches) == 1, f"{folder} has {len(matches)} entries"
    return matches[0]


def record_port(root, port):
    reviewserve.reserve_port(root / ".compass", port)


def write_port_record(held):
    target = reviewserve.ports_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    reviewserve.write_ports(target, held)


def list_file():
    return Path(os.environ["COMPASS_HOME"]) / "projects.json"


def transcript(cwd, name, extra_lines=()):
    folder = Path(os.environ["CLAUDE_CONFIG_DIR"]) / "projects" / name
    folder.mkdir(parents=True)
    lines = [*extra_lines, json.dumps({"type": "user", "cwd": str(cwd)})]
    (folder / "session.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def obsidian_vaults(*paths):
    held = {f"id{i}": {"path": str(p), "ts": 1} for i, p in enumerate(paths)}
    Path(os.environ["COMPASS_OBSIDIAN_CONFIG"]).write_text(json.dumps({"vaults": held}), encoding="utf-8")


def test_an_added_project_is_listed_with_its_name_state_and_times(machine):
    """Adversarial where: the name is `.compass` instead of the vault's parent,
    a second add makes a second entry or resets the first time seen, or the
    last time seen never moves."""
    root = project(machine, "garden")
    projects_module().add(root / ".compass")
    first = entry_for(root)
    assert (first["name"].lower(), first["state"]) == ("garden", PRESENT)
    assert first["first_seen"] and first["last_seen"]
    assert "garden" in list_file().read_text(encoding="utf-8")

    time.sleep(1.1)
    projects_module().add(root / ".compass")
    second = entry_for(root)
    assert second["first_seen"] == first["first_seen"]
    assert second["last_seen"] > first["last_seen"]
    assert folders() == [key(root)]


WRITER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import reviewprojects
Path(sys.argv[3]).write_text("ready")
deadline = time.monotonic() + 60
while not Path(sys.argv[4]).exists() and time.monotonic() < deadline:
    time.sleep(0.002)
reviewprojects.add(Path(sys.argv[2]))
"""


def test_12_processes_that_write_at_once_leave_12_entries(machine, tmp_path):
    """Adversarial where: each process rewrites the list it read before the
    others wrote, or a replace refused because the file is open loses the
    entry."""
    roots = [project(machine, f"p{index:02}") for index in range(12)]
    go = tmp_path / "go"
    ready = [tmp_path / f"ready{index}" for index in range(12)]
    workers = [subprocess.Popen([sys.executable, "-c", WRITER, str(CLI), str(root / ".compass"), str(mark), str(go)],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
               for root, mark in zip(roots, ready)]
    try:
        deadline = time.monotonic() + 30
        while not all(mark.exists() for mark in ready) and all(w.poll() is None for w in workers):
            assert time.monotonic() < deadline, "the writers did not get ready"
            time.sleep(0.01)
        go.write_text("go", encoding="utf-8")
        for worker in workers:
            _, err = worker.communicate(timeout=60)
            assert worker.returncode == 0, err
    finally:
        for worker in workers:
            if worker.poll() is None:
                worker.kill()
    json.loads(list_file().read_text(encoding="utf-8"))
    assert folders() == sorted(key(root) for root in roots)


def test_a_list_that_cannot_be_read_is_kept_beside_the_new_one(machine):
    """Adversarial where: a damaged `projects.json` stops every later add, or is
    overwritten and its bytes are lost."""
    root = project(machine, "garden")
    damaged = '{"c:/half-written-entry-of-the-orchard": {"path": '
    list_file().parent.mkdir(parents=True, exist_ok=True)
    list_file().write_text(damaged, encoding="utf-8")
    projects_module().add(root / ".compass")
    assert folders() == [key(root)]
    kept = [p for p in list_file().parent.rglob("*")
            if p.is_file() and "half-written-entry-of-the-orchard" in p.read_text(encoding="utf-8", errors="replace")]
    assert kept, "the damaged list is gone"


def test_a_port_record_entry_added_after_the_first_read_appears_at_the_next_read(machine):
    """Adversarial where: the port record is read only when the list is first
    filled, so a project on an older Compass never appears."""
    root = project(machine, "older")
    assert entries() == []
    record_port(root, 45123)
    assert folders() == [key(root)]
    assert entry_for(root)["state"] == PRESENT
    assert folders() == [key(root)], "a second read lists the project twice"


def test_the_first_read_fills_the_list_from_the_transcripts_and_the_obsidian_vaults(machine):
    """Adversarial where: an add before the first read makes the list file, so
    the first read imports nothing; a project both sources name is listed twice;
    or an Obsidian vault with no Compass folder is listed."""
    added = project(machine, "added")
    worked = project(machine, "worked")
    opened = project(machine, "opened")
    notes = machine / "diary"
    (notes / ".obsidian").mkdir(parents=True)
    transcript(worked, "k-worked")
    obsidian_vaults(opened / ".compass", worked / ".compass", notes)

    projects_module().add(added / ".compass")
    assert folders() == sorted(key(p) for p in (added, worked, opened))
    assert [e["state"] for e in entries()] == [PRESENT] * 3


def test_a_damaged_source_leaves_the_other_source_listed(machine):
    """Adversarial where: an Obsidian list that does not parse, or one broken
    transcript line, fails the whole first read."""
    worked = project(machine, "worked")
    transcript(worked, "k-worked", extra_lines=["{half", "[1, 2]", '{"cwd": 7}'])
    Path(os.environ["COMPASS_OBSIDIAN_CONFIG"]).write_text("{not json", encoding="utf-8")
    assert folders() == [key(worked)]


@pytest.mark.skipif(sys.platform != "win32", reason="paths differ by case elsewhere")
def test_two_spellings_of_one_folder_are_one_entry(machine):
    """Adversarial where: the key keeps the case or the separators as given, so
    one folder is listed twice; or the key is the folder name, so two projects
    of one name become one."""
    root = project(machine, "Garden")
    vault = root / ".compass"
    module = projects_module()
    spellings = [str(vault), str(vault).upper(), str(vault).lower(), vault.as_posix(), vault.as_posix() + "/"]
    for spelling in spellings:
        module.add(Path(spelling))
    module.add(str(vault).replace("\\", "/"))
    write_port_record({str(vault).lower(): 45124})
    assert folders() == [key(root)]

    twin = project(machine / "other", "Garden")
    module.add(twin / ".compass")
    assert folders() == sorted([key(root), key(twin)])


def test_a_renamed_folder_reads_gone_and_its_entry_stays(machine):
    """Adversarial where: a moved project is dropped from the list, or once
    read as gone it stays gone after the folder is back."""
    root = project(machine, "garden")
    other = project(machine, "orchard")
    for each in (root, other):
        projects_module().add(each / ".compass")
    root.rename(machine / "allotment")
    for _ in range(2):
        assert entry_for(root)["state"] == GONE
        assert entry_for(other)["state"] == PRESENT
    assert "garden" in list_file().read_text(encoding="utf-8")
    (machine / "allotment").rename(root)
    assert entry_for(root)["state"] == PRESENT


@pytest.mark.skipif(sys.platform != "win32", reason="drive letters")
def test_a_folder_on_a_drive_that_is_missing_reads_not_reachable_now(machine):
    """Adversarial where: an unplugged drive reads as a deleted project."""
    letter = next(c for c in reversed(string.ascii_uppercase[3:]) if not os.path.exists(f"{c}:\\"))
    away = Path(f"{letter}:\\work\\meadow")
    write_port_record({str(away / ".compass"): 45125})
    assert entry_for(away)["state"] == UNREACHABLE


@pytest.mark.parametrize("delay, state", [(8.0, UNREACHABLE), (0.1, PRESENT)], ids=["past the limit", "within it"])
def test_a_path_check_past_the_limit_reads_not_reachable_and_the_read_returns(machine, monkeypatch, delay, state):
    """Adversarial where: the check runs on the reading thread, so one dead
    share holds the whole list; a read waits for the stuck worker before it
    returns; or a disk that answers slowly but in time is marked away."""
    slow, quick = project(machine, "slow"), project(machine, "quick")
    for each in (slow, quick):
        projects_module().add(each / ".compass")
    release = threading.Event()
    stuck = key(slow)

    def slowed(real):
        def call(path, *args, **kwargs):
            if isinstance(path, (str, bytes, os.PathLike)):
                seen = os.path.normcase(os.fsdecode(path))
                if seen == stuck or seen.startswith(stuck + os.sep):
                    release.wait(delay)
            return real(path, *args, **kwargs)
        return call

    for owner, names in ((os, ("stat", "lstat", "scandir", "listdir")),
                         (os.path, ("isdir", "isfile", "exists")),
                         (Path, ("stat", "is_dir", "is_file", "exists", "iterdir"))):
        for name in names:
            monkeypatch.setattr(owner, name, slowed(getattr(owner, name)))
    monkeypatch.delitem(sys.modules, "reviewprojects", raising=False)
    module = projects_module()  # binds the slowed calls, however it imports them
    try:
        started = time.monotonic()
        found = entries(module)
        took = time.monotonic() - started
    finally:
        release.set()
    if state == UNREACHABLE:
        assert took < 2.5, f"the read took {took:.1f} s"
    assert entry_for(slow, found)["state"] == state
    assert entry_for(quick, found)["state"] == PRESENT


def git(cwd, *args):
    done = subprocess.run(["git", "-c", "user.name=T", "-c", "user.email=t@example.invalid",
                           "-c", "core.autocrlf=false", *args], cwd=cwd, capture_output=True, text=True)
    assert done.returncode == 0, f"git {' '.join(args)}: {done.stderr}"


def checkout_with_worktree(base):
    main = project(base, "m")
    (main / ".compass" / "index.md").write_text("# Index\n", encoding="utf-8")
    git(main, "init", "-q")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "vault")
    tree = main / ".claude" / "worktrees" / "w"
    git(main, "worktree", "add", "-q", str(tree))
    assert (tree / ".git").is_file() and (tree / ".compass").is_dir()
    return main, tree


@pytest.mark.parametrize("arrives", ["add", "port record"])
def test_a_worktrees_vault_is_listed_as_its_main_checkout(machine, arrives):
    """Adversarial where: a worktree shows as a project of its own, by either of
    the two ways its vault reaches the list."""
    main, tree = checkout_with_worktree(machine)
    if arrives == "add":
        projects_module().add(tree / ".compass")
        projects_module().add(main / ".compass")
    else:
        record_port(tree, 45126)
    assert folders() == [key(main)]
    assert entry_for(main)["name"].lower() == "m"


def send_review(vault):
    document = vault / "specs" / "bed.md"
    document.parent.mkdir(parents=True, exist_ok=True)
    document.write_text("# Bed\n", encoding="utf-8")
    request, path = reviewlib.write_request(vault, "web", vault.parent, document, title="Which bed?", revisable=True)
    assert [w["id"] for w in reviewlib.list_waiting_reviews(vault)] == [request["id"]]
    return path


@pytest.mark.parametrize("review", ["none", "closed", "waiting"])
def test_a_leftover_worktree_folder_is_listed_only_while_a_review_waits(machine, review):
    """Adversarial where: a removed worktree's folder stays on the list for
    ever, its waiting review is dropped with it, or every folder with no `.git`
    is taken for a leftover."""
    main, plain = project(machine, "m"), project(machine, "plain")
    (main / ".git").mkdir()
    leftover = project(main / ".claude" / "worktrees", "old")
    if review != "none":
        path = send_review(leftover / ".compass")
        if review == "closed":
            reviewlib.closed_path(path).write_bytes(b"")
    for each, port in ((main, 45127), (plain, 45128), (leftover, 45129)):
        record_port(each, port)
    listed = folders()
    assert key(plain) in listed and key(main) in listed
    if review == "waiting":
        assert listed.count(key(main)) == 1
    else:
        assert listed == sorted([key(main), key(plain)])


def test_relocate_moves_the_entry_only_to_a_folder_that_holds_a_vault(machine):
    """Adversarial where: the entry moves to any folder named; the moved entry
    starts again as new; or the port record, which still names the old folder,
    brings the old entry back at the next read."""
    old = project(machine, "garden")
    projects_module().add(old / ".compass")
    record_port(old, 45130)
    first_seen = entry_for(old)["first_seen"]
    new = machine / "allotment"
    old.rename(new)

    bare = machine / "bare"
    bare.mkdir()
    try:
        projects_module().relocate(old, bare)
    except (OSError, ValueError):
        pass
    assert folders() == [key(old)], "the entry moved to a folder with no .compass"

    time.sleep(1.1)
    projects_module().relocate(old, new)
    assert folders() == [key(new)]
    moved = entry_for(new)
    assert (moved["state"], moved["first_seen"]) == (PRESENT, first_seen)
    assert folders() == [key(new)], "the old folder came back from the port record"


def test_a_hidden_project_stays_in_the_list_as_hidden(machine):
    """Adversarial where: hiding deletes the entry, so the next read imports the
    project again as present; or the port record merge clears the mark."""
    shown, hidden = project(machine, "shown"), project(machine, "secretgarden")
    for each, port in ((shown, 45131), (hidden, 45132)):
        projects_module().add(each / ".compass")
        record_port(each, port)
    transcript(hidden, "k-hidden")
    projects_module().hide(hidden)
    assert "secretgarden" in list_file().read_text(encoding="utf-8")
    for _ in range(2):
        assert entry_for(hidden)["state"] == HIDDEN
        assert entry_for(shown)["state"] == PRESENT


def run_session_start(folder):
    """The SessionStart hook, `compass self-update --hook`, as a session in
    `folder` runs it, inside the hour in which the update check is skipped."""
    sentinel = folder / ".compass" / self_update.SENTINEL
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text("", encoding="utf-8")
    env = {**os.environ, "CLAUDE_PROJECT_DIR": str(folder)}
    return subprocess.run([sys.executable, str(CLI / "compass"), "self-update", "--hook"], cwd=folder, env=env,
                          input="{}", capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("session", ["in the checkout", "in a worktree", "the list cannot be written"])
def test_the_session_start_hook_adds_its_project(machine, session):
    """Adversarial where: the project is added only when an update runs, a
    worktree session lists the worktree, or a list that cannot be written makes
    the session start fail."""
    main, tree = checkout_with_worktree(machine)
    if session == "the list cannot be written":
        list_file().mkdir(parents=True)
    start = tree if session == "in a worktree" else main
    for _ in range(2):
        done = run_session_start(start)
        assert done.returncode == 0, done.stderr
        assert "Traceback" not in done.stderr, done.stderr
    if session != "the list cannot be written":
        held = json.loads(list_file().read_text(encoding="utf-8"))
        assert held, "the hook wrote no entry"
        assert folders() == [key(main)]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__, "-q"]))


def test_a_project_another_process_adds_during_a_slow_read_is_checked_in_full(machine, monkeypatch):
    """Adversarial where: the check of entries another process wrote while
    the folders were being checked reuses the first check's deadline, which
    a slow folder has already spent, so a healthy local project added in
    that time reads not reachable now."""
    module = projects_module()
    first, later = project(machine, "first"), project(machine, "later")
    module.add(first / ".compass")
    monkeypatch.setattr(module, "CHECK_SECONDS", 0.3)
    real_update = module._update
    reads = []

    def update_while_another_process_adds(change, *args, **kwargs):
        if not reads:
            reads.append(1)
            time.sleep(0.4)  # the first check spent its whole time
            module.add(later / ".compass")
        return real_update(change, *args, **kwargs)

    monkeypatch.setattr(module, "_update", update_while_another_process_adds)
    found = entries(module)
    assert entry_for(later, found)["state"] == PRESENT
