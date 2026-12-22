"""The list of projects on this machine, `projects.json` in the Compass home.

`add` records the project of a vault, `read` gives every listed project with
its state, `hide` marks one hidden and `relocate` moves one to its new folder.

The file holds one object:

    projects   {key: {path, name, first_seen, last_seen, hidden}}
    imported   which of the Claude Code transcripts and Obsidian's vault list
               have filled it
    moved      the keys of the folders `relocate` moved entries away from

A key is the project folder with case and separators made the same. The file
is written under its own lock and replaced whole. A file that holds no such
object is kept beside the new one as `.unreadable`.

A linked git worktree is listed as its main checkout, and the entry names each
worktree that holds a vault, so the reviews filed there belong to the project.
A folder under `.claude/worktrees/` with no `.git` is a leftover worktree,
listed only while a review in its vault waits.

A folder is checked on a thread of its own, so a drive or share that does not
answer holds the checks for `CHECK_SECONDS` at most. The transcripts and
Obsidian's list are read on threads too, for `IMPORT_SECONDS` at most; a source
that fails or runs longer is read again by the next read.
"""

import collections
import contextlib
import datetime
import json
import os
import threading
import time
from pathlib import Path

import reviewlib
import reviewserve
import sessionslib
import vaultlib
from review_surfaces import obsidian

LIST_NAME = "projects.json"
LOCK_NAME = "projects.lock"
# The longest a write of the list waits for the writes before it.
LOCK_SECONDS = 10
# The longest a read waits to write what it found.
READ_LOCK_SECONDS = 1.0
# The longest a read waits for the checks of the project folders.
CHECK_SECONDS = 2.0
# The longest a read waits for the transcripts and Obsidian's vault list.
IMPORT_SECONDS = 30

PRESENT = "present"
UNREACHABLE = "not reachable now"
GONE = "gone"
HIDDEN = "hidden"

# What a check of one folder finds. `home` is the folder's place in the main
# checkout when the folder is in a linked worktree, and the other fields then
# describe that place.
Look = collections.namedtuple("Look", "state home has_vault leftover worktrees")


def list_path():
    return sessionslib.compass_home() / LIST_NAME


def key_of(folder):
    return os.path.normcase(os.path.abspath(os.fspath(folder)))


def add(vault):
    """Record that the project of the `.compass` folder `vault` is seen now,
    under its main checkout when it is a linked worktree. A hidden project
    stays hidden."""
    folder = Path(vault).resolve().parent
    main = _main_of(folder)
    if (main / ".compass").is_dir():
        folder = main
    now = _now()

    def change(body):
        key = key_of(folder)
        entry = body["projects"].setdefault(key, _new_entry(folder, now))
        entry.update(path=str(folder), name=_name_of(folder), last_seen=now)
        if key in body["moved"]:
            body["moved"].remove(key)

    _update(change)


def hide(folder):
    """Mark the project at `folder` hidden. Its entry stays in the list."""
    folder = os.path.abspath(os.fspath(folder))
    now = _now()

    def change(body):
        body["projects"].setdefault(key_of(folder), _new_entry(folder, now))["hidden"] = True

    _update(change)


def relocate(old, new):
    """Move the entry of the project folder `old` to the folder `new`.
    ValueError when `new` holds no `.compass` or `old` is not listed."""
    new = Path(new).resolve()
    if not (new / ".compass").is_dir():
        raise ValueError(f"{new} holds no .compass folder")
    old_key, new_key = key_of(old), key_of(new)

    def change(body):
        projects = body["projects"]
        entry = projects.pop(old_key, None)
        if entry is None:
            raise ValueError(f"{old} is not in the project list")
        entry.update(path=str(new), name=_name_of(new))
        if new_key in projects:
            _join(entry, projects[new_key])
        projects[new_key] = entry
        if new_key in body["moved"]:
            body["moved"].remove(new_key)
        if old_key != new_key and old_key not in body["moved"]:
            body["moved"].append(old_key)

    _update(change)


def read():
    """The listed projects as `{path, name, first_seen, last_seen, state,
    worktrees}`, ordered by name; `worktrees` are the linked worktrees of the
    project that hold a `.compass`. The projects of the port record are listed
    with them, and those of the transcripts and of Obsidian's vault list until
    each has been read once. A list that cannot be written still reads."""
    try:
        held = _load(list_path())
    except (OSError, ValueError):
        held = _empty()
    imported, done = _import([name for name in SOURCES if name not in held["imported"]])
    found = {}
    for folder in (*imported, *_from_port_record()):
        found.setdefault(key_of(folder), folder)
    folders = {**found, **{key: entry["path"] for key, entry in held["projects"].items()}}
    deadline = time.monotonic() + CHECK_SECONDS
    looks = _inspect(folders, deadline)
    now = _now()

    def change(body):
        _merge(body, found, looks, done, now)

    try:
        body = _update(change, READ_LOCK_SECONDS)
    except OSError:
        body = held
        change(body)
    # A worktree's check describes its place in the main checkout.
    for look in list(looks.values()):
        if look.home is not None:
            looks.setdefault(key_of(look.home), look)
    # Entries another process wrote while the folders were being checked.
    looks.update(_inspect({key: entry["path"] for key, entry in body["projects"].items()
                           if key not in looks and key not in folders},
                          time.monotonic() + CHECK_SECONDS))
    listed = []
    for key, entry in body["projects"].items():
        look = looks.get(key)
        if look is not None and look.leftover:
            continue
        if entry.get("hidden"):
            state = HIDDEN
        else:
            state = UNREACHABLE if look is None else look.state
        listed.append({"path": entry["path"], "name": _name_of(entry["path"]),
                       "first_seen": entry.get("first_seen", ""), "last_seen": entry.get("last_seen", ""),
                       "state": state, "worktrees": [] if look is None else list(look.worktrees)})
    listed.sort(key=lambda entry: (entry["name"].casefold(), entry["path"]))
    return listed


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _name_of(folder):
    return Path(folder).name or str(folder)


def _new_entry(folder, now):
    return {"path": str(folder), "name": _name_of(folder), "first_seen": now, "last_seen": now, "hidden": False}


def _join(entry, other):
    """Give `entry` the history of `other`, an entry of the same project."""
    entry["first_seen"] = min(filter(None, (entry.get("first_seen"), other.get("first_seen"))), default="")
    entry["last_seen"] = max(entry.get("last_seen", ""), other.get("last_seen", ""))
    entry["hidden"] = bool(entry.get("hidden") or other.get("hidden"))


def _in_worktrees(folder):
    return [part.lower() for part in Path(folder).parts[-3:-1]] == [".claude", "worktrees"]


def _checkout_of(folder):
    """The nearest folder at or above `folder` that holds a `.git`, or None."""
    return next((root for root in (folder, *folder.parents) if os.path.exists(root / ".git")), None)


def _main_of(folder):
    """`folder` as it lies in the main checkout: its counterpart there when its
    checkout is a linked worktree, else `folder` itself."""
    root = _checkout_of(folder)
    if root is None:
        return folder
    return sessionslib.main_checkout(root) / folder.relative_to(root)


def _worktrees_of(folder):
    """The counterparts of the project folder `folder` in the linked worktrees
    of its checkout that hold a `.compass`."""
    root = _checkout_of(folder)
    if root is None:
        return ()
    try:
        records = list((root / ".git" / "worktrees").iterdir())
    except OSError:
        return ()
    found = []
    for record in records:
        try:
            # The path of the worktree's `.git`, absolute or relative to the record.
            pointer = (record / "gitdir").read_text(encoding="utf-8").strip()
        except (OSError, UnicodeDecodeError):
            continue
        tree = Path(os.path.normpath(record / pointer)).parent / folder.relative_to(root)
        if os.path.isdir(tree / ".compass"):
            found.append(str(tree))
    return tuple(sorted(found))


def _merge(body, found, looks, done, now):
    """Put into the list `body` the folders `found` names and it lacks, and join
    the entry of a linked worktree to its main checkout's."""
    projects = body["projects"]
    for key, folder in found.items():
        look = looks.get(key)
        if key in body["moved"]:
            # A moved project's old folder is listed again once it holds a vault.
            if look is None or not look.has_vault:
                continue
            body["moved"].remove(key)
        # A worktree is listed once its check answers, which names its main checkout.
        if look is None and _in_worktrees(folder):
            continue
        if look is not None and look.home is not None:
            folder = look.home
        projects.setdefault(key_of(folder), _new_entry(folder, now))
    for key, look in looks.items():
        if look.home is None or key not in projects:
            continue
        entry = projects.pop(key)
        main = projects.setdefault(key_of(look.home),
                                   {**entry, "path": str(look.home), "name": _name_of(look.home)})
        _join(main, entry)
    body["imported"] = sorted({*body["imported"], *done})


def _empty():
    return {"imported": [], "projects": {}, "moved": []}


def _load(target):
    """The list in `target`, an empty one when there is no file, with every other
    key of the file kept. OSError when it cannot be read, ValueError when it
    holds no list of projects."""
    body = reviewserve.read_ports(target)
    projects, moved, imported = body.get("projects", {}), body.get("moved", []), body.get("imported", [])
    if not (isinstance(projects, dict) and isinstance(moved, list) and isinstance(imported, list)
            and all(isinstance(entry, dict) and isinstance(entry.get("path"), str)
                    and isinstance(entry.get("first_seen", ""), str) and isinstance(entry.get("last_seen", ""), str)
                    for entry in projects.values())):
        raise ValueError(f"{target.name} holds no list of projects")
    return {**body, "imported": imported, "projects": projects, "moved": moved}


def _update(change, seconds=LOCK_SECONDS):
    """Run `change` on the list under its lock, write the list when `change`
    altered it, and return it. OSError when it cannot be read or written."""
    target = list_path()
    with reviewserve.hold_file_lock(target.with_name(LOCK_NAME), seconds):
        try:
            body = _load(target)
        except ValueError:
            aside = target.with_name(f"{target.name}.{time.time_ns()}.unreadable")
            reviewserve.retry_while_open(lambda: os.replace(target, aside))
            body = _empty()
        before = json.dumps(body, sort_keys=True)
        change(body)
        if json.dumps(body, sort_keys=True) != before:
            reviewserve.write_ports(target, body)
        return body


def _from_transcripts():
    """The project folders the Claude Code transcripts name."""
    return [vault.parent for _, vault in sessionslib.vault_projects()]


def _from_obsidian():
    """The project folders of Obsidian's vault list: an Obsidian vault that is a
    Compass vault, or the folder that holds one. OSError or ValueError when the
    list is there and cannot be read."""
    try:
        text = obsidian.obsidian_config_path().read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    body = json.loads(text)
    vaults = body.get("vaults") if isinstance(body, dict) else None
    if not isinstance(vaults, dict):
        return []
    folders = []
    for entry in vaults.values():
        path = entry.get("path") if isinstance(entry, dict) else None
        if not isinstance(path, str) or not path:
            continue
        try:
            opened = Path(path).resolve()
            vault = vaultlib.find_vault_root(opened, honor_env=False)
        except (OSError, ValueError):
            continue
        if key_of(opened) in (key_of(vault), key_of(vault.parent)):
            folders.append(vault.parent)
    return folders


SOURCES = {"transcripts": _from_transcripts, "obsidian": _from_obsidian}


def _import(names):
    """The project folders of the sources `names`, and the names of the sources
    that gave theirs within `IMPORT_SECONDS`."""
    gave = {}

    def collect(name):
        with contextlib.suppress(OSError, ValueError):
            gave[name] = SOURCES[name]()

    _run([threading.Thread(target=collect, args=(name,), daemon=True) for name in names],
         time.monotonic() + IMPORT_SECONDS)
    gave = dict(gave)
    return [folder for folders in gave.values() for folder in folders], list(gave)


def _from_port_record():
    """The project folders that keep a review port."""
    try:
        body = reviewserve.read_ports(reviewserve.ports_path())
    except (OSError, ValueError):
        return []
    return [Path(vault).parent for vault in body if Path(vault).name.lower() == ".compass"]


def _run(workers, deadline):
    """Start the threads `workers` and wait for them until `deadline`."""
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(max(0, deadline - time.monotonic()))


def _inspect(folders, deadline):
    """The `Look` of each folder of `{key: folder}`, each checked on a thread of
    its own. A folder whose check runs past `deadline` is left out."""
    looks = {}

    def check(key, folder):
        looks[key] = _look(folder)

    _run([threading.Thread(target=check, args=item, daemon=True) for item in folders.items()], deadline)
    return dict(looks)


def _look(folder):
    """What the disk says about the project folder `folder`."""
    folder = Path(os.path.abspath(folder))
    try:
        try:
            os.stat(folder)
        except FileNotFoundError:
            state = GONE if os.path.isdir(folder.parent) else UNREACHABLE
            leftover = _in_worktrees(folder) and os.path.isdir(folder.parents[2])
            return Look(state, None, False, leftover, ())
        main = _main_of(folder)
        if key_of(main) != key_of(folder) and os.path.isdir(main / ".compass"):
            return Look(PRESENT, main, True, False, _worktrees_of(main))
        vault = folder / ".compass"
        leftover = (_in_worktrees(folder) and not os.path.exists(folder / ".git")
                    and not reviewlib.list_waiting_reviews(vault))
        return Look(PRESENT, None, os.path.isdir(vault), leftover, _worktrees_of(folder))
    except (OSError, ValueError):
        return Look(UNREACHABLE, None, False, False, ())
