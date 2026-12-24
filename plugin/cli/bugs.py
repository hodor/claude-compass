"""Local capture of Compass bugs, deduplicated by fingerprint.

A bug is recorded as one JSON file per fingerprint, `<fingerprint>.json` under
`.compass/tmp/compass-bugs/`. The same bug seen many times (across writes or
sessions) collapses to one record with an occurrence count - that is the local
half of "do not duplicate". The remote half (one GitHub issue per fingerprint)
lives in the file-bugs command. `tmp/` is gitignored, so the queue is local.
A bug met in a linked worktree is recorded in the main checkout's vault, when
there is one, so it outlives the worktree.

A record is read, changed and moved into place under one lock per project, so
writers in several processes lose no report and a writer that ends part way
harms no record. When a bug is reported whose file holds no record, that file
is moved aside to a name that ends in `.unreadable` and the bug is recorded
anew.

`version` is the first Compass version seen with the bug and `last_version`
the latest; `first_seen` and `last_seen` are UTC to the second. A crash is
named by its error type, file and function, and `crash` holds that name: only
a crash sets the field. A record whose crash is named by its line joins the
record of that crash, which keeps the older name in `was` (several names are
separated by a space). `joining` gives, for each joined record whose file is
not removed yet, the number of its reports counted here and its `first_seen`,
which tells it from a later file of the same name. `took` gives for each older
name the `first_seen` of every record that was joined.

On a machine whose developer switch is on, `capture` also copies the record to
the inbox (`buginbox`). A copy that fails changes nothing for the caller.

A record never holds an absolute path: `scrub` rewrites a path inside the
plugin tree as `<plugin>/...` and every other path as `<path>`, so a record
and the issue built from it carry no home directory or project location. An
email address is recorded as `<email>` and a credential as `<secret>`.

This module loads on the command line's crash path, so the modules it needs
only to read or write a record are imported inside the functions that do it.
"""

import contextlib
import datetime
import hashlib
import itertools
import json
import os
import re
import sys
import time
import traceback as traceback_mod
from pathlib import Path


PLUGIN_PLACEHOLDER = "<plugin>"
PATH_PLACEHOLDER = "<path>"
EMAIL_PLACEHOLDER = "<email>"
SECRET_PLACEHOLDER = "<secret>"
# How long a writer waits for the project's other writers. A crash is recorded
# before its message is printed, often in a hook with a limit of 15 seconds, so
# the search for its older records ends `CRASH_SECONDS` after `capture` starts.
LOCK_SECONDS = 30
CRASH_LOCK_SECONDS = 5
CRASH_SECONDS = 7
# How long the copy of a record to the inbox waits for locks and files in use.
# The copy of a crash also ends `CRASH_END_SECONDS` after `capture` started.
COPY_SECONDS = 5
CRASH_COPY_SECONDS = 2
CRASH_END_SECONDS = 11
LOCK_NAME = "records.lock"

# One character each, from Unicode's private use area, that stand for a
# replaced address or credential while paths are replaced: a path that held
# one is still read as one path.
_EMAIL_MARK = "\ue000"
_SECRET_MARK = "\ue001"

# A word with one of these file extensions ends a path: what follows is text.
_FILE_END = (
    r"\.(?i:cfg|cmd|css|csv|exe|html?|ini|jsonl?|lock|log|md|png|ps1|pyc?|rs|sh|svg|tmp|toml|ts|txt|ya?ml)"
    r"(?:[ ,;)]|\.\s)")
# A folder name may hold spaces, since the separator after it shows its end.
_FOLDER_BODY = rf"""(?:(?!{_FILE_END})[^\\/:"'`<>|*?\x00-\x1f]|(?<=\w)')"""
# The last name of a path runs until white space, a quote or a bracket. A
# bracketed word belongs to it when it touches a name with no file extension;
# a number in brackets is a line number.
_PATH_BODY = r"""[^\s"'`<>|*?()\[\]{},;]"""
_LAST_NAME = (
    rf"{_PATH_BODY}*(?:(?<=\w)(?<!\.\w)(?<!\.\w\w)(?<!\.\w\w\w)(?<!\.\w\w\w\w)"
    rf"(?:\((?!\d+\)){_PATH_BODY}+\)|\[(?!\d+\]){_PATH_BODY}+\]){_PATH_BODY}*)*")
_PATH_TAIL = rf"(?:{_FOLDER_BODY}*[\\/])*{_LAST_NAME}"
# The folder below the root, whose name may be up to four words. Text such as
# `/tmp is full, see a/b` has the same form, so a common small word ends it.
_ROOT_WORD = rf"""(?:(?!{_FILE_END})[^\s\\/:"'`<>|*?()\[\]{{}},;])+"""
_SMALL_WORD = (
    r"(?:a|after|an|and|are|as|at|because|before|but|by|can|did|do|does|file|for|from|gave|gives|had|has|if|in|into"
    r"|is|it|no|not|of|on|or|see|so|that|the|then|this|to|under|using|was|were|when|while|with)")
_ROOT_FOLDER = rf"{_ROOT_WORD}(?: (?!{_SMALL_WORD}[ /])(?:{_ROOT_WORD}|\(\d+\))){{0,3}}/"
_SHARE = r"\\{2,}(?:[?.]\\+(?:UNC\\+)?)?[A-Za-z0-9_.$-]+[\\/]"
_HOME_MARK = r"~(?:[A-Za-z_][\w.-]*)?[\\/]"
# No letter or digit before, save that of a line break spelled out as `\n`.
_BREAK = r"(?<=\\[nrt])"
_EDGE = rf"(?:(?<![A-Za-z0-9])|{_BREAK})"
# How an absolute path starts: a drive, a share, a home mark, or a root folder
# with a separator after it.
_PATH_START = (
    rf"(?:{_EDGE}[A-Za-z]:[\\/]"
    rf"|(?<![A-Za-z0-9\\]){_SHARE}"
    rf"|(?:(?<![A-Za-z0-9_.])|{_BREAK}){_HOME_MARK}"
    rf"|(?:(?<![A-Za-z0-9_.:/<>~\\-])/{{1,2}}|(?<=(?i:file):)/{{2,}}|(?:(?<=:)|{_BREAK})/){_ROOT_FOLDER})"
)
# An option with its path attached, as in `-I/home/...` or `/ID:\...`. A longer
# option is told from a relative path, as in `-Iplugin/cli`, by a drive in
# capitals or a usual root folder.
_DRIVE = r":(?:\\|/(?!/))"
_OPTION_PATH = (
    r"(?P<option>(?<![\w.\\/:-])(?:"
    rf"-[A-Za-z](?=~|\\\\|/|[A-Za-z]{_DRIVE})|/[A-Za-z](?=[A-Z]:\\)"
    rf"|--?[A-Za-z][\w-]*?(?=~[\\/]|\\\\|[A-Z]{_DRIVE}"
    r"|/(?:[a-z]|etc|home|mnt|opt|private|root|srv|tmp|Users|usr|var|Volumes)/)))"
    rf"(?:[A-Za-z]:[\\/]|{_SHARE}|{_HOME_MARK}|/{_ROOT_FOLDER})"
)
_UNQUOTED_PATH = re.compile(rf"(?:{_PATH_START}|{_OPTION_PATH}){_PATH_TAIL}")
# A quoted path, with the option, `name=` or `file:` before it in the quotes. An
# apostrophe with a letter after it belongs to a name. The length limit keeps a
# line of many quotes that never close cheap to search.
_QUOTED_PATH = re.compile(
    rf"""(?P<quote>["'`])(?P<name>(?:[\w.-]+=)?(?i:file:/*)?)"""
    rf"""(?:{_PATH_START}|{_OPTION_PATH}|/(?:(?!(?P=quote)){_FOLDER_BODY})+/)"""
    r"""(?:(?!(?P=quote))[^\r\n]|'(?=\w)){0,1000}(?P=quote)(?:(?<!')|(?!\w))""")
_QUOTED_FILE = re.compile(r'(File ")([^"]+)(")')
_ABSOLUTE_START = re.compile(r"[A-Za-z]:[\\/]|[\\/]|~")

# From a private key's first line, which the privacy pattern finds, to its
# last, or to the end of a text that breaks off inside the key.
_KEY_REST = r".*?(?:-----END (?:[A-Z0-9]+ )*PRIVATE KEY-----|\Z)"

_CRASH_BY_LINE = re.compile(r"(?P<error>\S+) at (?P<file>.+):(?P<line>\d+)")
_FRAME = re.compile(r'^[ |]*File "(?P<path>[^"\n]*)", line (?P<line>\d+), in (?P<function>.+)$', re.MULTILINE)
_VERSION_LINE = re.compile(r"""^[ \t]*version:[ \t]*["']?([^\s"'#]+)""", re.MULTILINE)


def _root_forms(path):
    """Regex sources matching `path` however a log spells it: as given, with
    forward slashes, and in the Git Bash `/d/...` form of a drive path."""
    text = str(path).rstrip("\\/")
    if not text:
        return []
    forms = {text, text.replace("\\", "/")}
    drive = re.match(r"([A-Za-z]):[\\/](.*)", text)
    if drive:
        forms.add("/" + drive.group(1).lower() + "/" + drive.group(2).replace("\\", "/"))
    sources = []
    for form in sorted(forms, key=len, reverse=True):
        pieces = [re.escape(piece) for piece in re.split(r"[\\/]+", form)]
        source = r"[\\/]+".join(pieces)
        if not pieces[0]:
            # A match starts at the first or second separator of a run, so a
            # long run is searched once.
            source = r"(?:(?<![\\/])|(?<=[A-Za-z0-9][\\/]))" + source
        sources.append(source)
    return sources


def _default_plugin_root():
    return Path(__file__).resolve().parent.parent


def scrub(text, plugin_root=None, home=None):
    """`text` with every absolute path replaced. A path inside `plugin_root`
    (default: the tree this module is installed in) becomes `<plugin>/...`
    with forward slashes; the home directory and every other absolute path
    (drive, Git Bash, POSIX, UNC or `~`) becomes `<path>`. A quoted path ends
    at its closing quote. An unquoted one ends with the first word after its
    last separator on the line, so spaces in its folder names are part of it;
    one inside the plugin tree ends at its first space.
    A non-string gives an empty string."""
    if not isinstance(text, str):
        return ""
    root = _default_plugin_root() if plugin_root is None else Path(plugin_root)
    base = Path.home() if home is None else Path(home)

    def keep_rest(match):
        rest = re.sub(r"[\\/]+", "/", match.group("rest") or "")
        return PATH_PLACEHOLDER if ".." in rest.split("/") else PLUGIN_PLACEHOLDER + rest

    for source in _root_forms(root):
        text = re.sub(
            rf"{_EDGE}{source}(?:(?P<rest>[\\/]{_PATH_BODY}*)|(?![\w.-]|{_FOLDER_BODY}*[\\/]))",
            keep_rest, text, flags=re.IGNORECASE)

    def quoted(match):
        inner = match.group(2)
        if not _ABSOLUTE_START.match(inner):
            return match.group(0)
        return match.group(1) + PATH_PLACEHOLDER + match.group(3)

    text = _QUOTED_FILE.sub(quoted, text)
    text = _QUOTED_PATH.sub(
        lambda match: match["quote"] + match["name"] + (match["option"] or "") + PATH_PLACEHOLDER + match["quote"],
        text)
    for source in _root_forms(base):
        text = re.sub(
            rf"{_EDGE}{source}(?:(?:{_FOLDER_BODY}*[\\/])+{_LAST_NAME}|(?![\w-]|\.\w))",
            PATH_PLACEHOLDER, text, flags=re.IGNORECASE)
    return _UNQUOTED_PATH.sub(lambda match: (match["option"] or "") + PATH_PLACEHOLDER, text)


def _clean(text):
    """`text` as a record may hold it: credentials, email addresses and
    absolute paths replaced. Addresses that `compassapi.privacy` lets through
    for everyone stay."""
    if not isinstance(text, str):
        return ""
    from compassapi import privacy

    def hide_address(match):
        allowed = privacy._is_email_allowed(match.group(0), match.group("domain"), frozenset())
        return match.group(0) if allowed else _EMAIL_MARK

    # The last patterns match a whole assignment or header, which may hold a
    # credential of an earlier kind.
    for name, pattern in reversed(privacy._TOKEN_PATTERNS):
        if name == "private-key":
            pattern = re.compile(pattern.pattern + _KEY_REST, re.DOTALL)
        text = pattern.sub(_SECRET_MARK, text)
    text = scrub(privacy._EMAIL.sub(hide_address, text))
    return text.replace(_EMAIL_MARK, EMAIL_PLACEHOLDER).replace(_SECRET_MARK, SECRET_PLACEHOLDER)


def find_main_vault(vault_root):
    """The vault that keeps the project's bugs: for a vault in a linked
    worktree the main checkout's, when that one exists, else the vault itself."""
    vault = main = Path(os.path.abspath(vault_root))
    with contextlib.suppress(Exception):  # a broken module must not cost the report of its own crash
        import reviewprojects
        main = reviewprojects._main_of(vault.parent) / vault.name
    return main if main.is_dir() else vault


def is_switched_on(is_crash=False):
    """Whether this machine's developer switch is on. A `bugswitch` that cannot
    be loaded reads as off, so that a crash caused by it is recorded too. For a
    crash the answer comes without a wait for a drive or share."""
    try:
        import bugswitch
        return bugswitch.developer_vault(is_local_only=is_crash) is not None
    except Exception:
        return False


def records_dir(vault):
    """The folder of the records that the vault `vault` itself holds."""
    return Path(vault) / "tmp" / "compass-bugs"


def _bugs_dir(vault_root):
    return records_dir(find_main_vault(vault_root))


def _now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_version(vault_root):
    """The Compass version `meta/plugin.yaml` names, None when it gives none."""
    try:
        text = (Path(vault_root) / "meta" / "plugin.yaml").read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    match = _VERSION_LINE.search(text)
    return match.group(1) if match else None


def normalize(text):
    """`text` without what may differ between two reports of one bug: capitals
    and the kind and number of spaces."""
    return re.sub(r"\s+", " ", text.strip().lower())


def fingerprint(command, signature):
    """Stable short id for a (command, signature) pair, normalized so the same
    bug from different sessions or repos produces the same fingerprint."""
    norm = normalize(f"{command}|{signature}")
    return hashlib.sha1(norm.encode("utf-8", "replace")).hexdigest()[:8]


def _hold_records(directory, seconds=LOCK_SECONDS):
    """The lock every writer of the records in `directory` holds. A writer goes
    on without it when `reviewserve` cannot be loaded, so that a crash caused
    by that module is recorded too."""
    directory.mkdir(parents=True, exist_ok=True)
    try:
        import reviewserve
    except Exception:
        return contextlib.nullcontext()
    return reviewserve.hold_file_lock(directory / LOCK_NAME, seconds)


def _pauses():
    """The waits, one second in all, that the file operations given them share."""
    return itertools.repeat(0.01, 100)


def _retry(action, pauses):
    """The result of `action`, tried again after each of `pauses` while Windows
    refuses it because the file is in use."""
    while True:
        try:
            return action()
        except PermissionError:
            pause = next(pauses, None)
            if pause is None:
                raise
            time.sleep(pause)


def name_draft(path, pid):
    """The file in which the process `pid` writes what becomes `path`."""
    return path.with_name(f"{path.name}.compass-{pid}.tmp")


def drop_draft(draft):
    """Remove a file that `put_file` has not moved into place."""
    with contextlib.suppress(OSError):
        # Windows removes no file that may not be written.
        os.chmod(draft, 0o600)
        draft.unlink()


def put_file(path, content, pauses=None, mode=0o666, check=None):
    """Move the bytes `content` into place whole, from a draft of this process.
    A new draft has the permissions `mode`. `check` runs right before the move
    and stops it by an OSError or ValueError. A draft that stays is removed."""
    draft = name_draft(path, os.getpid())
    pauses = _pauses() if pauses is None else pauses

    def write_draft():
        with open(draft, "wb", opener=lambda name, flags: os.open(name, flags, mode)) as file:
            file.write(content)

    def move():
        if check is not None:
            check()
        os.replace(draft, path)

    try:
        _retry(write_draft, pauses)
        _retry(move, pauses)
    except (OSError, ValueError):
        drop_draft(draft)
        raise


def _write(path, record, pauses=None):
    put_file(path, _format(record).encode("utf-8"), pauses)


def _format(record):
    return json.dumps(record, indent=2) + "\n"


def _read(path, pauses):
    """The record in the file `path`. ValueError when the file holds none that
    can be written again, OSError when it cannot be read."""
    content = _retry(path.read_bytes, pauses)
    try:
        record = json.loads(content)
        _format(record)
    except RecursionError:
        raise ValueError(f"{path.name} is nested too deep") from None
    if not isinstance(record, dict) or type(record.get("count")) is not int:
        raise ValueError(f"{path.name} holds no bug record")
    return {**record, "fingerprint": path.stem}


def _read_or_set_aside(path, pauses):
    """The record in `path`, None when there is none. A file that holds no
    record is moved aside, unchanged, to a name of its own."""
    try:
        return _read(path, pauses)
    except FileNotFoundError:
        return None
    except ValueError:
        aside = path.with_name(f"{path.stem}.{time.time_ns()}.unreadable")
        _retry(lambda: os.replace(path, aside), pauses)
        return None


def _was(record):
    return str(record.get("was") or "").split()


def names_of(record):
    """Every fingerprint the bug has had, the present one first."""
    return [record["fingerprint"], *_was(record)]


def _joining(record):
    """`{name: {"count", "first_seen"}}` of the records counted in `record`
    whose files may remain."""
    counted = (record or {}).get("joining")
    if not isinstance(counted, dict):
        return {}
    return {name: mark for name, mark in counted.items()
            if isinstance(mark, dict) and type(mark.get("count")) is int}


def read_took(record):
    """`{name: [first_seen, ...]}` of the records that were joined to `record`."""
    took = record.get("took")
    return {name: times for name, times in took.items() if isinstance(times, list)} if isinstance(took, dict) else {}


def _mark(older):
    return {"count": older["count"], "first_seen": older.get("first_seen")}


def _crash_signature(error, file, function):
    return f"{error} at {file} in {function}"


def _signature_by_function(record):
    """The signature by function of a record that names its crash by line, with
    the function its traceback gives for that line; None for another record."""
    crash = _CRASH_BY_LINE.fullmatch(str(record.get("signature")))
    if crash is None:
        return None
    for frame in reversed(list(_FRAME.finditer(str(record.get("detail"))))):
        name = re.split(r"[\\/]", frame["path"])[-1]
        if frame["line"] == crash["line"] and name in (crash["file"], PATH_PLACEHOLDER):
            return _crash_signature(crash["error"], crash["file"], frame["function"])
    return None


def _join(record, older, counted):
    """Add to `record` the reports of `older`, another record of its crash.
    `counted` is the mark of those that are in it already, None when none are.
    A smaller count or another `first_seen` shows that `older` was begun anew."""
    known = counted and counted["first_seen"] == older.get("first_seen") and counted["count"] <= older["count"]
    record["count"] += older["count"] - (counted["count"] if known else 0)
    first, second = sorted((record, older), key=lambda one: str(one.get("first_seen")))
    record["version"] = first.get("version") or second.get("version")
    record["first_seen"] = first.get("first_seen")
    record["filed"] = bool(record.get("filed") or older.get("filed"))
    record["issue_url"] = record.get("issue_url") or older.get("issue_url")


def _join_older(directory, fp, record, pauses, stop):
    """`(record, joined, unread)`: the record of the crash `fp` with every
    record that names this crash by line joined to it, `{file: record}` of
    those records, and the marks of the files that were counted before and not
    read now. A file is counted and still there when its writer ended, or was
    refused, before removing it. The search ends at the time `stop`, and a later
    crash joins the records it did not reach."""
    joined = {}
    counted = _joining(record)
    unread = dict(counted)
    for path in sorted(directory.glob("*.json")):
        if time.monotonic() > stop:
            break
        try:
            older = _read(path, pauses)
        except (OSError, ValueError):
            continue
        unread.pop(path.stem, None)
        signature = _signature_by_function(older)
        if signature is None or fingerprint(_clean(older.get("command")), _clean(signature)) != fp:
            continue
        joined[path] = older
        if record is None:
            record = {**older, "was": path.stem}
        else:
            _join(record, older, counted.get(path.stem))
            record["was"] = " ".join(dict.fromkeys([*_was(record), path.stem]))
    return record, joined, {name: mark for name, mark in unread.items() if (directory / f"{name}.json").exists()}


def add_report(record, fp, command, signature, detail, version, is_crash):
    """`record`, None when there is none, with one more report of the bug `fp`.
    The three texts are clean."""
    now = _now()
    if record is None:
        record = {"detail": detail, "version": version, "count": 0, "first_seen": now,
                  "filed": False, "issue_url": None}
    return {
        **record,
        **({"crash": signature} if is_crash else {}),
        "fingerprint": fp,
        "command": command,
        "signature": signature,
        "detail": _clean(record.get("detail")) or detail,
        "version": record.get("version") or version,
        "last_version": version or record.get("last_version") or record.get("version"),
        "count": record["count"] + 1,
        "last_seen": now,
    }


def capture(vault_root, command, signature, detail, version=None, is_crash=False):
    """Record a bug. `signature` drives the fingerprint (so duplicates merge);
    `detail` is the human-readable body (a message or a traceback). `version`
    is read from the vault's `meta/plugin.yaml` when not given. For a crash,
    records that name it by line are joined to its record."""
    start = time.monotonic()
    command, signature, detail = _clean(command), _clean(signature), _clean(detail)
    version = version or _read_version(vault_root)
    vault = find_main_vault(vault_root)
    directory = records_dir(vault)
    fp = fingerprint(command, signature)
    path = directory / f"{fp}.json"
    with _hold_records(directory, CRASH_LOCK_SECONDS if is_crash else LOCK_SECONDS):
        pauses = _pauses()
        record, joined = _read_or_set_aside(path, pauses), {}
        if is_crash:
            record, joined, unread = _join_older(directory, fp, record, pauses, start + CRASH_SECONDS)
        record = add_report(record, fp, command, signature, detail, version, is_crash)
        if is_crash:
            record["joining"] = {**unread, **{file.stem: _mark(older) for file, older in joined.items()}}
            took = read_took(record)
            for file, older in joined.items():
                took[file.stem] = list(dict.fromkeys([*took.get(file.stem, []), str(older.get("first_seen") or "")]))
            if took:
                record["took"] = took
        _write(path, record)
        for file, older in joined.items():
            with contextlib.suppress(OSError, ValueError):
                # A Compass that takes no lock may have added a report since.
                if _read(file, pauses) == older:
                    file.unlink()
        if joined:
            left = {file.stem: _mark(older) for file, older in joined.items() if file.exists()}
            # The record is complete without this: the marks in it still hold.
            with contextlib.suppress(OSError):
                _write(path, {**record, "joining": {**unread, **left}})
    seconds = COPY_SECONDS
    if is_crash:
        seconds = min(CRASH_COPY_SECONDS, start + CRASH_END_SECONDS - time.monotonic())
    _copy_to_inbox(vault, fp, seconds, is_crash)
    return fp


def _copy_to_inbox(vault, fp, seconds, is_crash):
    """Copy the record of the bug `fp` when the developer switch is on. A sweep
    of the inbox makes the copy that fails here."""
    if is_switched_on(is_crash):
        with contextlib.suppress(Exception):
            import buginbox
            buginbox.copy_record(vault, fp, seconds)


def describe_crash(exc):
    """`(signature, detail)` of an unexpected CLI exception. The signature is
    the exception type plus the file and function of its last traceback frame,
    so the same crash dedups regardless of the incidental message and of its
    line."""
    frames = traceback_mod.extract_tb(exc.__traceback__)
    error = type(exc).__name__
    if frames:
        signature = _crash_signature(error, Path(frames[-1].filename).name, frames[-1].name)
    else:
        signature = f"{error} at ?"
    return signature, "".join(traceback_mod.format_exception(type(exc), exc, exc.__traceback__))


def capture_exception(vault_root, command, exc, version=None):
    """Capture an unexpected CLI exception, named by `describe_crash`."""
    signature, detail = describe_crash(exc)
    return capture(vault_root, command, signature, detail, version, is_crash=True)


def read_records(directory):
    """`(records, unreadable)`: the bug records in the folder `directory`, save
    those counted in another one, and the names of the files that hold none."""
    records = []
    unreadable = [path.name for path in directory.glob("*.unreadable")]
    pauses = _pauses()
    for path in sorted(directory.glob("*.json")):
        try:
            records.append(_read(path, pauses))
        except FileNotFoundError:
            continue
        except (OSError, ValueError):
            unreadable.append(path.name)
    joined = {name for record in records for name in _joining(record)}
    return [record for record in records if record["fingerprint"] not in joined], sorted(unreadable)


def load_all(vault_root):
    """The project's bug records. Each file that holds no readable record is
    named on standard error."""
    records, unreadable = read_records(_bugs_dir(vault_root))
    for name in unreadable:
        sys.stderr.write(f"compass: no bug record can be read from tmp/compass-bugs/{name} in the vault\n")
    return records


def mark_filed(vault_root, fp, issue_url):
    """Note the issue of the bug `fp`, also when its record has a new name.
    OSError when no record is noted and one could not be read."""
    directory = _bugs_dir(vault_root)
    if not directory.is_dir():
        return
    with _hold_records(directory):
        pauses, noted, refused = _pauses(), False, None
        for path in sorted(directory.glob("*.json")):
            try:
                record = _read(path, pauses)
            except FileNotFoundError:
                continue
            except OSError as error:
                refused = error
                continue
            except ValueError:
                continue
            if fp in names_of(record):
                _write(path, {**record, "filed": True, "issue_url": issue_url})
                noted = True
        if refused and not noted:
            raise refused
