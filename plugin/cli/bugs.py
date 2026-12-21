"""Local capture of Compass bugs, deduplicated by fingerprint.

A bug is recorded as one JSON file per fingerprint under
`.compass/tmp/compass-bugs/`. The same bug seen many times (across writes or
sessions) collapses to one record with an occurrence count - that is the local
half of "do not duplicate". The remote half (one GitHub issue per fingerprint)
lives in the file-bugs command. `tmp/` is gitignored, so the queue is local.

A record never holds an absolute path: `scrub` rewrites a path inside the
plugin tree as `<plugin>/...` and every other path as `<path>`, so a record
and the issue built from it carry no home directory or project location.
"""

import datetime
import hashlib
import json
import re
import traceback as traceback_mod
from pathlib import Path


PLUGIN_PLACEHOLDER = "<plugin>"
PATH_PLACEHOLDER = "<path>"

# A path runs until white space, a quote or a bracket.
_PATH_BODY = r"""[^\s"'<>|*?()\[\]{},;]"""
_WINDOWS_PATH = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]" + _PATH_BODY + "*")
_UNC_PATH = re.compile(r"(?<![A-Za-z0-9\\])\\\\[A-Za-z0-9_.$-]+[\\/]" + _PATH_BODY + "*")
_TILDE_PATH = re.compile(r"(?<![A-Za-z0-9_.])~[\\/]" + _PATH_BODY + "*")
_POSIX_PATH = re.compile(
    r"(?<![A-Za-z0-9_.:/<>~\\-])/(?:[A-Za-z0-9_.@+-]+/)+[A-Za-z0-9_.@+-]*")
_QUOTED_FILE = re.compile(r'(File ")([^"]+)(")')
_ABSOLUTE_START = re.compile(r"[A-Za-z]:[\\/]|[\\/]|~")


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
        sources.append(r"[\\/]+".join(pieces))
    return sources


def _default_plugin_root():
    return Path(__file__).resolve().parent.parent


def scrub(text, plugin_root=None, home=None):
    """`text` with every absolute path replaced. A path inside `plugin_root`
    (default: the tree this module is installed in) becomes `<plugin>/...`
    with forward slashes; the home directory and every other absolute path
    (drive, Git Bash, POSIX, UNC or `~`) becomes `<path>`. A non-string gives
    an empty string."""
    if not isinstance(text, str):
        return ""
    root = _default_plugin_root() if plugin_root is None else Path(plugin_root)
    base = Path.home() if home is None else Path(home)

    def keep_rest(match):
        return PLUGIN_PLACEHOLDER + match.group("rest").replace("\\", "/")

    for source in _root_forms(root):
        text = re.sub(
            r"(?<![A-Za-z0-9])" + source + r"(?P<rest>(?:[\\/]" + _PATH_BODY + r"*)?)",
            keep_rest, text, flags=re.IGNORECASE)
    for source in _root_forms(base):
        text = re.sub(
            r"(?<![A-Za-z0-9])" + source + r"(?:[\\/]" + _PATH_BODY + r"*)?",
            PATH_PLACEHOLDER, text, flags=re.IGNORECASE)

    def quoted(match):
        inner = match.group(2)
        if not _ABSOLUTE_START.match(inner):
            return match.group(0)
        return match.group(1) + PATH_PLACEHOLDER + match.group(3)

    text = _QUOTED_FILE.sub(quoted, text)
    for pattern in (_WINDOWS_PATH, _UNC_PATH, _TILDE_PATH, _POSIX_PATH):
        text = pattern.sub(PATH_PLACEHOLDER, text)
    return text


def _bugs_dir(vault_root):
    return Path(vault_root) / "tmp" / "compass-bugs"


def _today():
    return datetime.date.today().isoformat()


def fingerprint(command, signature):
    """Stable short id for a (command, signature) pair, normalized so the same
    bug from different sessions or repos produces the same fingerprint."""
    norm = re.sub(r"\s+", " ", f"{command}|{signature}".strip().lower())
    return hashlib.sha1(norm.encode("utf-8")).hexdigest()[:8]


def _write(path, record):
    path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8", newline="\n")


def capture(vault_root, command, signature, detail, version=None):
    """Record a bug. `signature` drives the fingerprint (so duplicates merge);
    `detail` is the human-readable body (a message or a traceback)."""
    command, signature, detail = scrub(command), scrub(signature), scrub(detail)
    directory = _bugs_dir(vault_root)
    directory.mkdir(parents=True, exist_ok=True)
    fp = fingerprint(command, signature)
    path = directory / f"{fp}.json"
    if path.is_file():
        record = json.loads(path.read_text(encoding="utf-8"))
        record["count"] = record.get("count", 1) + 1
        record["last_seen"] = _today()
    else:
        record = {
            "fingerprint": fp,
            "command": command,
            "signature": signature,
            "detail": detail,
            "version": version,
            "count": 1,
            "first_seen": _today(),
            "last_seen": _today(),
            "filed": False,
            "issue_url": None,
        }
    _write(path, record)
    return fp


def capture_exception(vault_root, command, exc, version=None):
    """Capture an unexpected CLI exception. The signature is the exception type
    plus its last traceback frame, so the same crash dedups regardless of the
    incidental message."""
    frames = traceback_mod.extract_tb(exc.__traceback__)
    frame = frames[-1] if frames else None
    where = f"{Path(frame.filename).name}:{frame.lineno}" if frame else "?"
    signature = f"{type(exc).__name__} at {where}"
    return capture(vault_root, command, signature, traceback_mod.format_exc(), version)


def load_all(vault_root):
    directory = _bugs_dir(vault_root)
    if not directory.is_dir():
        return []
    records = []
    for path in sorted(directory.glob("*.json")):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except ValueError:
            continue
    return records


def mark_filed(vault_root, fp, issue_url):
    path = _bugs_dir(vault_root) / f"{fp}.json"
    if path.is_file():
        record = json.loads(path.read_text(encoding="utf-8"))
        record["filed"] = True
        record["issue_url"] = issue_url
        _write(path, record)
