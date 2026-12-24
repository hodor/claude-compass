"""The inbox: the bugs of every project on a machine whose developer switch is
on, in the Compass home and in no repository.

    bugs/<fingerprint>/<project>.json   one project's copy of its bug record
    bugs/<fingerprint>/state.json       what the Compass side knows of the bug
    bug-locks/                          the locks of the writers
    bug-sweeps/<project>.json           what the last sweep of a project met

`<project>` is a hash of the path of the project's main checkout, or of a linked
worktree whose main checkout has no vault. A copy holds the fields of the
project's record with every text cleaned, and

    project, path   the name and the path of that checkout
    counted         {"<vault>/<fingerprint>": [[first_seen, count], ...]}
    count           the sum of the counts in `counted`

`counted` tells which reports are in the copy, so a repeated or late copy adds
none twice. `<vault>` is a hash that names the folder the record lies in: the
main checkout, or a linked worktree whose own vault holds records. The list
has one entry for each time the record began anew, the present one last. When
a record takes over older names, their copies are joined to its copy, and the
bug's state follows.

While the main checkout's vault is away, a linked worktree is a project of its
own with its own copies. When the vault is back, these copies are joined to the
main checkout's.

A report made in a folder with no vault has no record elsewhere. Its file is
named by another hash of the working folder's path and holds no `counted`.

The copy after a report is made by `copy_record`, and `sweep` makes the copies
that are missing or old. Each caller checks the developer switch, save `sweep`,
which checks it itself. A sweep leaves out a project whose records and copies
have the sizes and times that its last complete sweep met. `reviewprojects` and `reviewserve` are loaded by the
functions that write, so a reader of the inbox stays small.
"""

import contextlib
import functools
import hashlib
import itertools
import json
import os
import re
import time
from pathlib import Path

import bugs
import bugswitch

STATE_NAME = "state.json"
STATES = ("Reported", "Being fixed", "Fixed (not released)", "Released", "Not fixing")
# How long these wait for locks and files in use: a sweep in each project, a
# report made with no vault, and a crash with no vault.
SWEEP_SECONDS = 5
REPORT_SECONDS = 30
CRASH_REPORT_SECONDS = 7
# How long a sweep waits for the folders of the hidden projects.
CHECK_SECONDS = 2
# Goes up when a copy is made in another way, so that every copy is made again.
COPY_FORM = 1

_FINGERPRINT = re.compile(r"[0-9a-f]{8}")
_REPORT_NAME = re.compile(r"[0-9a-f]{16}\.json")
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", re.ASCII)
_PLACEHOLDER = re.compile("|".join(map(re.escape, (
    bugs.PLUGIN_PLACEHOLDER, bugs.PATH_PLACEHOLDER, bugs.EMAIL_PLACEHOLDER, bugs.SECRET_PLACEHOLDER))))
_CRASH = re.compile(r"[A-Za-z_][\w.]{0,99} at [\w.-]{1,99} in (?:\w{1,99}|<\w{1,99}>)", re.ASCII)


def _home():
    return bugswitch.switch_path().parent.parent


def inbox_dir():
    return _home() / "bugs"


def _hash_folder(folder, kind=""):
    key = os.path.normcase(os.path.realpath(folder)) + "\0" + kind
    return hashlib.sha256(key.encode("utf-8", "surrogatepass")).hexdigest()[:16]


def _pauses_until(stop):
    while time.monotonic() < stop:
        yield 0.01


def _hold(name, stop):
    import reviewserve
    return reviewserve.hold_file_lock(_home() / "bug-locks" / f"{name}.lock", max(0, stop - time.monotonic()))


def hold_states(seconds):
    """The lock every writer of a `state.json` holds."""
    return _hold("states", time.monotonic() + seconds)


@functools.lru_cache(4096)
def _clean_text(text):
    return bugs._clean(text)


def _clean_all(value):
    if isinstance(value, str):
        return _clean_text(value)
    if isinstance(value, list):
        return [_clean_all(one) for one in value]
    if isinstance(value, dict):
        return {_clean_all(key): _clean_all(one) for key, one in value.items()}
    return value


def _read_counted(copy):
    """`counted` of the copy `copy`, without what has another form."""
    counted = (copy or {}).get("counted")
    if not isinstance(counted, dict):
        return {}
    return {key: [run for run in runs if isinstance(run, list) and len(run) == 2
                  and isinstance(run[0], str) and type(run[1]) is int]
            for key, runs in counted.items() if isinstance(runs, list)}


def _first_seen(record):
    since = record.get("first_seen")
    return since if isinstance(since, str) else ""


def _renew(runs, record):
    """`runs` after the project's own record is read as `record`. Its first
    time moves back only when it takes over an older record. Another first time
    or a smaller count means that it began anew."""
    run = [_first_seen(record), record["count"]]
    is_same = runs and run[1] >= runs[-1][1] and (
        run[0] == runs[-1][0] or run[0] < runs[-1][0] and len(bugs.names_of(record)) > 1)
    return [*(runs[:-1] if is_same else runs), run]


def _stat_records(directory):
    """`{file name: [size, time]}` of the records in the folder `directory`."""
    try:
        with os.scandir(directory) as entries:
            found = [(entry.name, entry.stat()) for entry in entries if entry.name.endswith(".json")]
    except (FileNotFoundError, NotADirectoryError):
        return {}
    return {name: [one.st_size, one.st_mtime_ns] for name, one in sorted(found)}


def _join(counted, others):
    """Add to `counted` the reports of `others` that it lacks. Only the last run
    of a record grows."""
    for key, runs in others.items():
        own = counted.get(key, [])
        known = {since for since, _count in own}
        added = [run for run in runs if run[0] not in known]
        if own and runs and own[-1][0] == runs[-1][0]:
            own = [*own[:-1], max(own[-1], runs[-1])]
        counted[key] = own + added


def _list_by_project():
    """`{project: [fingerprint, ...]}` of the copies in the inbox."""
    found = {}
    with contextlib.suppress(OSError), os.scandir(inbox_dir()) as folders:
        for folder in folders:
            if not _FINGERPRINT.fullmatch(folder.name):
                continue
            with contextlib.suppress(OSError), os.scandir(folder.path) as files:
                for file in files:
                    if _REPORT_NAME.fullmatch(file.name):
                        found.setdefault(file.name[:-len(".json")], []).append(folder.name)
    return found


class _Project:
    """The writer of one project's copies, for as long as it holds the
    project's lock. `vault` is the vault that keeps the project's bugs, `trees`
    the vaults of its linked worktrees."""

    def __init__(self, vault, trees, stop):
        self.folder = vault.parent
        self.stem = _hash_folder(self.folder)
        self.directory = bugs.records_dir(vault)
        self.stop = stop
        # Folders that are links to one another hold the same records.
        found = {os.path.realpath(self.directory): self.stem}
        self.trees = {}
        for tree in trees:
            directory, stem = bugs.records_dir(tree), _hash_folder(tree.parent)
            if found.setdefault(os.path.realpath(directory), stem) == stem != self.stem:
                self.trees[stem] = directory
        # The other vaults whose reports the copies of this project count.
        self.vaults = set()

    def sweep(self, list_by_project):
        """Copy the records that changed, or whose copies did, since the last
        complete sweep, join the copies that a linked worktree has under its
        own name, and return how many were refused. `list_by_project` gives
        what `_list_by_project` does."""
        seen_file = _home() / "bug-sweeps" / f"{self.stem}.json"
        records = {stem: _stat_records(directory)
                   for stem, directory in [(self.stem, self.directory), *self.trees.items()]}
        seen = self.read_seen(seen_file)
        self.vaults.update(seen["vaults"])
        strays = self.find_strays(list_by_project) if self.vaults or self.trees else []
        if not strays and seen == self.describe(records, seen["copies"]):
            return 0
        names, refused, is_whole = self.copy_all(records, seen, strays)
        seen = self.describe(records, names)
        if is_whole and not refused and None not in seen["copies"].values():
            with contextlib.suppress(OSError):
                seen_file.parent.mkdir(parents=True, exist_ok=True)
                bugs.put_file(seen_file, json.dumps(seen).encode("utf-8"))
        return refused

    def read_seen(self, path):
        """What the last complete sweep has seen, as `describe` gives it. One
        of another form has seen nothing."""
        seen = None
        with contextlib.suppress(OSError, ValueError, RecursionError):
            seen = json.loads(path.read_bytes())
        nothing = self.describe({}, ())
        if not isinstance(seen, dict) or seen.keys() != nothing.keys() or seen["form"] != COPY_FORM:
            return nothing
        whole = (isinstance(seen["copies"], dict) and isinstance(seen["records"], dict)
                 and isinstance(seen["vaults"], list) and all(isinstance(one, str) for one in seen["vaults"]))
        return seen if whole and all(isinstance(one, dict) for one in seen["records"].values()) else nothing

    def describe(self, records, names):
        """What a sweep that met `records` and made the copies of the bugs
        `names` has seen."""
        return {"form": COPY_FORM, "records": records, "vaults": sorted(self.vaults),
                "copies": {name: self.stat_copy(name) for name in names}}

    def find_strays(self, list_by_project):
        """`[(fingerprint, vault), ...]` of the copies that a linked worktree of
        this project has under its own name. A worktree that is gone is known
        by its reports in this project's copies, and a folder that is in its
        place now is another project."""
        listed = list_by_project()
        strays = []
        for stem in sorted(self.vaults | self.trees.keys()):
            for name in listed.get(stem, ()):
                if stem in self.trees or not self.has_folder(inbox_dir() / name / f"{stem}.json"):
                    strays.append((name, stem))
        return strays

    def has_folder(self, path):
        """Whether the folder that the copy `path` names is there, also when
        nobody can tell."""
        try:
            return os.path.exists(bugs._read(path, bugs._pauses())["path"])
        except (OSError, ValueError, KeyError, TypeError):
            return True

    def stat_copy(self, name):
        """`[size, time]` of the copy of the bug `name`, None when none is
        there."""
        try:
            found = os.stat(inbox_dir() / name / f"{self.stem}.json")
        except (OSError, ValueError):
            return None
        return [found.st_size, found.st_mtime_ns]

    def copy_all(self, met, seen, strays):
        """Copy each record of which `seen` holds another size or time than
        `met`, for its file, one of its older names or its copy, and join the
        copies `strays`. `(names of the bugs, how many were refused, whether
        every record was read)`. One that is refused holds up no other."""
        pauses = itertools.repeat(0.01, 100 * SWEEP_SECONDS)
        found, unreadable = bugs.read_records(self.directory)
        records = {record["fingerprint"]: record for record in found}
        newer = {older: name for name, record in records.items() for older in bugs.names_of(record)[1:]}
        reports = {name: [(self.stem, record)] for name, record in records.items()}
        in_trees = []
        for stem, directory in self.trees.items():
            found, others = bugs.read_records(directory)
            in_trees += [(stem, record) for record in found]
            unreadable += others
        places = self.find_places(pauses) if in_trees or strays else {}

        def find_place(stem, name):
            return newer.get(name) or places.get(f"{stem}/{name}", name)

        for stem, record in in_trees:
            reports.setdefault(find_place(stem, record["fingerprint"]), []).append((stem, record))
        sources = {}
        for name, stem in strays:
            place = find_place(stem, name)
            reports.setdefault(place, [])
            sources.setdefault(place, []).append((name, stem))
        refused = set()
        # A record that took over older names comes before the records that an
        # older Compass has begun under those names since.
        for name in sorted(reports, key=lambda one: (one in newer, one)):
            if not _FINGERPRINT.fullmatch(name):
                continue
            if newer.get(name) in refused:
                refused.add(name)
                continue
            files = [(stem, record["fingerprint"]) for stem, record in reports[name]]
            if name in records:
                files += [(self.stem, older) for older in bugs.names_of(records[name])]
            copy = self.stat_copy(name)
            if name not in sources and copy is not None and copy == seen["copies"].get(name) and all(
                    met[stem].get(f"{file}.json") == seen["records"].get(stem, {}).get(f"{file}.json")
                    for stem, file in files):
                continue
            try:
                self.copy(name, reports[name], records, pauses, sources.get(name, ()))
            except Exception:
                refused.add(name)
        # A file set aside stays as it is. Another one may only be in use.
        is_whole = all(name.endswith(".unreadable") for name in unreadable)
        return [name for name in reports if _FINGERPRINT.fullmatch(name)], len(refused), is_whole

    def find_places(self, pauses):
        """`{"<vault>/<fingerprint>": the bug whose copy counts its reports}`."""
        places = {}
        for path in inbox_dir().glob(f"*/{self.stem}.json"):
            with contextlib.suppress(ValueError):
                places.update(dict.fromkeys(_read_counted(bugs._read(path, pauses)), path.parent.name))
        return places

    def copy_one(self, name):
        pauses = _pauses_until(self.stop)
        record = bugs._read(self.directory / f"{name}.json", pauses)
        records = {name: record}
        for older in bugs.names_of(record)[1:]:
            if older not in bugs._joining(record):
                with contextlib.suppress(OSError, ValueError):
                    records[older] = bugs._read(self.directory / f"{older}.json", pauses)
        self.copy(name, [(self.stem, record)], records, pauses)

    def copy(self, name, reports, records, pauses, strays=()):
        """Bring the copy of the bug `name` up to date with `reports`, pairs of
        a vault's hash and its record, and with the copies `strays`, pairs of a
        fingerprint and a vault's hash. `records` are the project's records."""
        path = inbox_dir() / name / f"{self.stem}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        old = bugs._read_or_set_aside(path, pauses)
        if old is not None:
            old["fingerprint"] = name
        counted = _read_counted(old)
        main = records.get(name)
        names = [older for older in (bugs.names_of(main)[1:] if main else ()) if _FINGERPRINT.fullmatch(older)]
        joined, others = [], []
        for older, stem in [*((older, self.stem) for older in names), *strays]:
            source = inbox_dir() / older / f"{stem}.json"
            if source == path or not source.exists():
                continue
            other = bugs._read_or_set_aside(source, pauses)
            held = _read_counted(other)
            if stem == self.stem and not self.drop_known(held, older, main, records.get(older)):
                continue
            _join(counted, held)
            joined.append(source)
            others += [other] if other else []
        for stem, record in reports:
            key = f"{stem}/{record['fingerprint']}"
            counted[key] = _renew(counted.get(key, []), record)
        own = [record for _stem, record in reports if record["fingerprint"] == name]
        met = [record for _stem, record in reports] + others
        base = main or (own[0] if own else old or (met[0] if met else None))
        if base is None:
            return
        times = [one.get("last_seen") for one in (base, old or {}, *met)]
        place = old if old and isinstance(old.get("path"), str) else {
            "project": self.folder.name or str(self.folder), "path": str(self.folder)}
        # A text that the copy holds already is clean.
        copy = {
            **{_clean_all(key): value if (old or {}).get(key) == value else _clean_all(value)
               for key, value in base.items()},
            "fingerprint": name,
            "count": sum(count for runs in counted.values() for _since, count in runs),
            "last_seen": max((one for one in times if isinstance(one, str)), default=None),
            "counted": {key: runs for key, runs in counted.items() if runs},
            "project": place.get("project"),
            "path": place["path"],
        }
        self.vaults.update({key.split("/")[0] for key in copy["counted"]} - {self.stem})
        if copy != old:
            bugs._write(path, copy, pauses)
        for source in joined:
            self.move_state(source, path.parent, pauses)
            bugs._retry(lambda: source.unlink(missing_ok=True), pauses)

    def drop_known(self, held, older, main, record):
        """Take out of `held`, the reports in the copy under the name `older`,
        those that the record `main` counts in its own number: `took` in it, or
        else its first time, tells which. False when that copy holds only the
        reports of `record`, which an older Compass began under that name after
        `main` took it over."""
        key = f"{self.stem}/{older}"
        runs = held.get(key, [])
        is_begun = record is not None and len(_renew(runs, record)) == len(runs)
        if is_begun and list(held) == [key] and len(runs) == 1:
            return False
        took = bugs.read_took(main).get(older)
        if runs and (is_begun or (runs[-1][0] in took if took else runs[-1][0] >= _first_seen(main))):
            held[key] = runs[:-1]
        return True

    def move_state(self, source, folder, pauses):
        """Give the bug of `folder` the state of the bug whose copy `source` was
        joined to it, when it has none. A bug that other projects still report
        keeps its state too."""
        state, target = source.with_name(STATE_NAME), folder / STATE_NAME
        if target.exists() or not state.exists():
            return
        with hold_states(self.stop - time.monotonic()):
            if target.exists():
                return
            if any(path != source for path in _list_reports(source.parent)):
                bugs.put_file(target, bugs._retry(state.read_bytes, pauses), pauses)
            else:
                bugs._retry(lambda: os.replace(state, target), pauses)


def _list_reports(folder):
    """The projects' files in the folder of one bug."""
    return [path for path in sorted(folder.iterdir()) if _REPORT_NAME.fullmatch(path.name) and path.is_file()]


def copy_record(vault, fingerprint, seconds):
    """Copy the record `fingerprint` of `vault`, the vault that keeps the
    project's bugs. Waits `seconds` at most for locks and files in use. OSError
    or ValueError when it cannot be copied."""
    project = _Project(Path(vault), (), time.monotonic() + seconds)
    with _hold(project.stem, project.stop):
        project.copy_one(fingerprint)


def sweep():
    """Bring the inbox up to date with the records of every listed project, and
    return how many projects and records were refused. A project that cannot be
    read or copied holds up no other."""
    if bugswitch.developer_vault() is None:
        return 0
    import reviewprojects
    refused, list_by_project = 0, functools.cache(_list_by_project)
    for entry in _drop_unreachable(reviewprojects.read()):
        try:
            vault = bugs.find_main_vault(Path(entry["path"]) / ".compass")
            trees = [Path(tree) / ".compass" for tree in entry["worktrees"]]
            # With no vault in the main checkout each worktree keeps its own bugs.
            for one, others in [(vault, trees)] if vault.is_dir() else [(tree, ()) for tree in trees]:
                if bugs.records_dir(one).is_dir() or others:
                    project = _Project(one, others, time.monotonic() + SWEEP_SECONDS)
                    with _hold(project.stem, project.stop):
                        refused += project.sweep(list_by_project)
        except Exception:
            refused += 1
    return refused


def _drop_unreachable(entries):
    """The projects whose folder answers. The state of a hidden project does
    not say whether it does, so its folder is checked here."""
    import reviewprojects
    hidden = {entry["path"]: entry["path"] for entry in entries if entry["state"] == reviewprojects.HIDDEN}
    looks = reviewprojects._inspect(hidden, time.monotonic() + CHECK_SECONDS)
    found = {path for path, look in looks.items() if look.state == reviewprojects.PRESENT}
    return [entry for entry in entries if entry["state"] == reviewprojects.PRESENT or entry["path"] in found]


def capture_direct(command, signature, detail, is_crash=False):
    """Record in the inbox alone a bug met in a working folder that has no
    vault, and return its fingerprint. OSError when it cannot be kept."""
    folder = Path(os.getcwd())
    command, signature, detail = bugs._clean(command), bugs._clean(signature), bugs._clean(detail)
    fp = bugs.fingerprint(command, signature)
    stem = _hash_folder(folder, "no vault")
    path = inbox_dir() / fp / f"{stem}.json"
    stop = time.monotonic() + (CRASH_REPORT_SECONDS if is_crash else REPORT_SECONDS)
    # The project that this copy of Compass is installed in.
    version = bugs._read_version(Path(__file__).resolve().parents[2] / ".compass")
    with _hold(stem, stop):
        pauses = _pauses_until(stop)
        path.parent.mkdir(parents=True, exist_ok=True)
        record = bugs.add_report(bugs._read_or_set_aside(path, pauses), fp, command, signature, detail, version,
                                 is_crash)
        bugs._write(path, {**record, "project": folder.name or str(folder), "path": str(folder)}, pauses)
    return fp


def read_state(fingerprint):
    """`(state, whether a session was told)` of a bug. A `state.json` that is
    missing or of another form reads as `Reported` and not told."""
    path = inbox_dir() / fingerprint / STATE_NAME
    try:
        body = json.loads(bugs._retry(path.read_bytes, bugs._pauses()))
    except (OSError, ValueError, RecursionError):
        body = None
    if not isinstance(body, dict):
        return STATES[0], False
    state, told_at = body.get("state"), body.get("told_at")
    return (state if state in STATES else STATES[0],
            isinstance(told_at, str) and _TIME.fullmatch(told_at) is not None)


def _fits(text, cut):
    """Whether `text` is `cut` with some text in the place of each placeholder."""
    first, *middle = _PLACEHOLDER.split(cut)
    if not middle:
        return text == cut
    *middle, last = middle
    at, end = len(first), len(text) - len(last)
    if at > end or not text.startswith(first) or not text.endswith(last):
        return False
    for part in middle:
        at = text.find(part, at, end)
        if at < 0:
            return False
        at += len(part)
    return True


def _is_sentence(record):
    """Whether a record with no `crash` field holds a sentence that a person
    reported. `capture-bug` gives it as both detail and signature, and a later
    report of the same bug may renew one of the two: in other capitals or
    spaces, with a part replaced that was not replaced before, or with the
    words up to a `|` in the command. A detail with no text tells nothing and
    counts as a sentence."""
    detail, signature = record.get("detail"), record.get("signature")
    if not isinstance(detail, str) or not detail.strip() or not isinstance(signature, str):
        return True
    words, detail = bugs.normalize(signature), bugs.normalize(detail)
    ends = [0, *(found.end() for found in re.finditer(r"\|", detail))]
    return any(_fits(words, detail[end:].strip()) for end in ends)


def _find_crash(record):
    """The name a crash gave the bug of `record`, None when no crash did or the
    name has another form."""
    name = record.get("crash", record.get("signature"))
    if not isinstance(name, str) or not _CRASH.fullmatch(name):
        return None
    return name if "crash" in record or not _is_sentence(record) else None


def list_bugs(commands):
    """`(found, unreadable)`. `found` has for each bug its `fingerprint`, its
    `count` over all projects, `state`, `is_told`, its `command` when it is one
    of `commands`, and `crash`, the name a crash gave the bug when it has just
    the form of one; each of these two is else None. `unreadable` names the reports that
    cannot be read. OSError when the inbox cannot be read."""
    found, unreadable = [], []
    try:
        folders = sorted(folder for folder in inbox_dir().iterdir() if _FINGERPRINT.fullmatch(folder.name))
    except FileNotFoundError:
        return [], []
    for folder in folders:
        records = []
        for path in _list_reports(folder) if folder.is_dir() else []:
            try:
                records.append(bugs._read(path, bugs._pauses()))
            except FileNotFoundError:
                continue
            except (OSError, ValueError):
                unreadable.append(f"{folder.name}/{path.name}")
        if not records:
            continue
        state, is_told = read_state(folder.name)
        named = (record.get("command") for record in records)
        found.append({
            "fingerprint": folder.name,
            "count": sum(record["count"] for record in records),
            "state": state,
            "is_told": is_told,
            "command": next((one for one in named if isinstance(one, str) and one in commands), None),
            "crash": next(filter(None, map(_find_crash, records)), None),
        })
    return found, unreadable
