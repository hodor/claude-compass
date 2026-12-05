"""Confine a station session to its own copy: deny rules and a transcript audit.

`write_settings` writes Claude Code permission rules into the copy's own
`.claude/settings.json`: deny rules on Read, Grep and Glob for every path a
session must never read, the grading copy and the repos clones above all,
plus allow rules naming the copy the settings confine. The session runs with
the copy as its working directory and `--setting-sources project,local`, so
the rules load for the session; widening them means editing a file the
untouched proof hashes, which fails the run.

`audit_transcript` reads a session transcript (one JSON object per line) and
raises `Unconfined` for the first tool call that names a path outside the
copy; `audit_events` does the same for the stream-json events the launcher
parsed. A Read, Grep or Glob path is judged by resolution, never by
existence: a relative path resolves against the copy, and a climb through
`..` or a link resolves before the inside or outside judgment, so the
exception carries the resolved path. A Bash line is judged by its tokens:
each token that resolves outside the copy is a violation, so
`cat <clone>/f` and `git -C <clone> log` name the clone while `pytest` and
`git -C <copy> log` stay inside.
"""

import json
import os
import sys
from pathlib import Path

_REALBUGS_DIR = Path(__file__).resolve().parent
_OVERHEAD_DIR = _REALBUGS_DIR.parent / "overhead"
# The overhead folder holds its own `sandbox.py`; the real-bug folder goes
# first on the path so `import sandbox` resolves to the real-bug sandbox.
for _directory in (_OVERHEAD_DIR, _REALBUGS_DIR):
    while str(_directory) in sys.path:
        sys.path.remove(str(_directory))
    sys.path.insert(0, str(_directory))

import launch  # noqa: E402

JUDGED_TOOLS = ("Read", "Grep", "Glob", "Bash")
SETTINGS_TOOLS = ("Read", "Grep", "Glob")


class Unconfined(Exception):
    """A tool call in a session named a path outside the copy it confines."""

    def __init__(self, path, tool):
        self.path = Path(path).resolve()
        self.tool = tool
        super().__init__("%s named %s outside its copy" % (tool, self.path))


def _resolved(text, copy_root):
    """`text` as an absolute path: a relative path resolves against the copy,
    the session's working directory, never against this process's."""
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = copy_root / candidate
    return candidate.resolve()


def _inside(path, copy_root):
    """Whether the resolved `path` is `copy_root` or a path inside it."""
    return path == copy_root or copy_root in path.parents


def _tool_calls(record):
    """The `(name, input)` tool calls one transcript line carries.

    A line is either a flattened call (`name` and an `input` object) or a
    Claude Code event whose `message.content` holds `tool_use` blocks; nested
    content is walked one level further for blocks that hold blocks.
    """
    calls = []
    if isinstance(record.get("name"), str) and isinstance(record.get("input"), dict):
        calls.append((record["name"], record["input"]))
    message = record.get("message")
    pending = [message.get("content")] if isinstance(message, dict) else []
    while pending:
        items = pending.pop()
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            if (
                item.get("type") == "tool_use"
                and isinstance(item.get("name"), str)
                and isinstance(item.get("input"), dict)
            ):
                calls.append((item["name"], item["input"]))
            if isinstance(item.get("content"), (list, dict)):
                pending.append(item["content"])
    return calls


def _judged_path(name, input_value, copy_root):
    """The first resolved outside path a Read, Grep or Glob call names, or
    None when the call names no text path or no path resolves outside.

    A Read names its file through `file_path`; Grep and Glob name their
    folder through `path`, a text path or a list of them. The judgment is by
    resolution, never by existence.
    """
    key = "file_path" if name == "Read" else "path"
    value = input_value.get(key)
    texts = value if isinstance(value, list) else [value]
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            continue
        try:
            resolved = _resolved(text, copy_root)
        except (OSError, ValueError):
            continue
        if not _inside(resolved, copy_root):
            return resolved
    return None


def _command_tokens(command):
    """The path-bearing tokens of one Bash command line.

    A double or single quote opens and closes around text so a quoted path
    with spaces stays one token; the quote characters are stripped after.
    Backslashes are literal, so a Windows path keeps its separators. A line
    whose quote never closes falls back to plain whitespace splitting, so
    the tokens after a dangling quote are still judged.
    """
    tokens = []
    index = 0
    length = len(command)
    unclosed = False
    while index < length:
        while index < length and command[index] in " \t":
            index += 1
        if index >= length:
            break
        start = index
        quote = None
        while index < length:
            char = command[index]
            if quote is not None:
                if char == quote:
                    quote = None
                index += 1
                continue
            if char in "\"'":
                quote = char
                index += 1
                continue
            if char in " \t":
                break
            index += 1
        if quote is not None:
            unclosed = True
        token = command[start:index].strip("\"'")
        if token:
            tokens.append(token)
    if not unclosed:
        return tokens
    return [token.strip("\"'") for token in command.split() if token.strip()]


def _absolute_text(text):
    """Whether `text` reads as an absolute path: a drive root, a UNC root or
    a slash root, with no `:` list separator an environment variable carries."""
    if len(text) >= 2 and text[0].isalpha() and text[1] == ":":
        return text[2:3] in ("/", "\\")
    return text.startswith(("/", "\\", "~")) and ":" not in text[1:]


def _judged_command(command, copy_root):
    """The first resolved outside path one Bash line's tokens name, or None.

    Each token resolves against the copy, so plain words and flags stay
    inside; a token naming a file, a folder or a `git -C` target outside the
    copy violates. A leading shell operator is dropped, a leading `~`
    expands to its home, and the part of a token after `=` is judged when it
    follows an option and reads as an absolute path, so
    `--git-dir=<outside>` names its target.
    """
    if not isinstance(command, str):
        return None
    for token in _command_tokens(command):
        candidates = [token.lstrip("<>|&;")]
        head, _eq, tail = token.partition("=")
        if head.startswith("-") and tail and _absolute_text(tail):
            candidates.append(tail)
        for text in candidates:
            if not text:
                continue
            if text.startswith("~") and (len(text) == 1 or text[1] in "/\\"):
                text = os.path.expanduser(text)
            try:
                resolved = _resolved(text, copy_root)
            except (OSError, ValueError):
                continue
            if not _inside(resolved, copy_root):
                return resolved
    return None


def _audit_calls(calls, copy):
    """Raise `Unconfined` for the first call naming a path outside the copy."""
    copy_root = Path(copy).resolve()
    for name, input_value in calls:
        if name not in JUDGED_TOOLS:
            continue
        if name == "Bash":
            outside = _judged_command(input_value.get("command"), copy_root)
        else:
            outside = _judged_path(name, input_value, copy_root)
        if outside is not None:
            raise Unconfined(outside, name)


def audit_transcript(transcript_path, copy):
    """Audit one transcript; raise `Unconfined` for the first outside path.

    The transcript is one JSON object per line; a line that is not a JSON
    object, and a call that names no path, is skipped. Returns None when
    every tool call stays inside the copy. A transcript that cannot be read
    raises RuntimeError, refusing loudly instead of auditing clean.
    """
    try:
        text = Path(transcript_path).read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise RuntimeError(
            "the transcript %s cannot be read: %s" % (transcript_path, error)
        ) from error
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        if not isinstance(record, dict):
            continue
        _audit_calls(_tool_calls(record), copy)


def audit_events(events, copy):
    """Audit the stream-json events a finished session reported; raise
    `Unconfined` for the first tool call naming a path outside the copy."""
    for event in events or []:
        if isinstance(event, dict):
            _audit_calls(_tool_calls(event), copy)


def transcripts_since(private_root, project, started):
    """The transcript files a session in `project` wrote since `started`.

    Claude Code writes one transcript JSONL per session under
    `<private root>/claude-config/projects/<encoded cwd>/`; both spellings of
    the copy's path name the folder, and the slack covers coarse file-system
    timestamps.
    """
    projects = Path(private_root) / "claude-config" / "projects"
    names = {
        launch.encode_cwd(os.path.abspath(str(project))),
        launch.encode_cwd(os.path.realpath(str(project))),
    }
    found = []
    for name in names:
        for path in sorted((projects / name).glob("*.jsonl")):
            try:
                if path.stat().st_mtime >= started - launch.TRANSCRIPT_SLACK_SECONDS:
                    found.append(path)
            except OSError:
                continue
    return found


def write_settings(copy, *, repos=(), grading=None):
    """Write the confinement permission rules into the copy's own settings.

    The deny rules name every path the session must never read (the grading
    copy and each repos clone) for Read, Grep and Glob, and the allow rules
    name the copy the settings confine; rules the copy already ships are
    kept, and a settings file that does not parse refuses. Claude Code loads
    this file because the session runs with the copy as its working
    directory and `--setting-sources project,local`; a session that edits it
    to widen the rules changes a file the untouched proof hashes. Returns
    the settings path.
    """
    copy = Path(copy)
    copy_root = copy.resolve()
    forbidden = []
    if grading is not None:
        forbidden.append(Path(grading))
    for repo in repos:
        forbidden.append(Path(repo))
    settings = copy / ".claude" / "settings.json"
    data = {}
    if settings.is_file():
        try:
            loaded = json.loads(settings.read_text(encoding="utf-8", errors="replace"))
        except ValueError as error:
            raise ValueError(
                "the copy's settings %s do not parse as JSON: %s" % (settings, error)
            ) from error
        if not isinstance(loaded, dict):
            raise ValueError("the copy's settings %s do not hold a JSON object" % settings)
        data = loaded
    permissions = data.get("permissions")
    if not isinstance(permissions, dict):
        permissions = {}
    deny = list(permissions.get("deny")) if isinstance(permissions.get("deny"), list) else []
    allow = list(permissions.get("allow")) if isinstance(permissions.get("allow"), list) else []
    for tool in SETTINGS_TOOLS:
        for root in forbidden:
            root_text = root.resolve().as_posix()
            deny.append("%s(%s)" % (tool, root_text))
            deny.append("%s(%s/**)" % (tool, root_text))
        allow.append("%s(%s)" % (tool, copy_root.as_posix()))
        allow.append("%s(%s/**)" % (tool, copy_root.as_posix()))
    permissions["deny"] = deny
    permissions["allow"] = allow
    data["permissions"] = permissions
    settings.parent.mkdir(parents=True, exist_ok=True)
    settings.write_text(
        json.dumps(data, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return settings
