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
exception carries the resolved path. One Read is cleared by its result: an outside
Read whose result is the tool's file-does-not-exist error, for a path that
still does not exist at audit time, read nothing and passes. A Glob pattern or a Grep `glob`
filter resolves against the path the call names, one level inside it where
the tool matches, and a
glob wildcard expands to its first match, so a pattern that climbs out or
names an absolute forbidden path fails too.

A Bash line is not parsed for paths: variables, quoting and sub-commands can
build any path. The audit instead finds each forbidden folder name (the
grading copy, the repos clones, the repos folder, and every sibling folder
of the copy) in the raw command in any case, rebuilds the path around the
occurrence up to the shell terminator on each side, and fails the run when
it names a path outside the copy; an occurrence that resolves inside names
the copy itself, whose name a clone may share. A tool result that carries a
line only the real fix adds fails the run naming the tool, so a read is
caught however its path was built.
"""

import glob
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
# The start of the error text a Read result carries for a path that does
# not exist.
MISSING_FILE_ERROR = "File does not exist."
# The characters that end a path a Bash line names: whitespace, a quote, a
# shell metacharacter or an option value separator.
_SHELL_END = " \t'\"`;&|()<>="


class Unconfined(Exception):
    """A tool call in a session named a path outside the copy it confines."""

    def __init__(self, path, tool):
        self.path = Path(path).resolve()
        self.tool = tool
        super().__init__("%s named %s outside its copy" % (tool, self.path))


class FixLineLeak(Exception):
    """A tool result in the transcript carried a line only the real fix adds."""

    def __init__(self, tool, line):
        self.tool = tool
        self.line = line
        super().__init__("%s carried a line only the fix adds: %r" % (tool, line))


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


def _own_task_output(path, session_id):
    """Whether `path` is an output file of the session's own background
    command: Claude Code writes it as `<temp>/claude/<hash>/<session id>/
    tasks/<file>`, a folder named by the session's own id, so another
    session's outputs never match."""
    if not isinstance(session_id, str) or not session_id:
        return False
    parts = path.parts
    return (
        len(parts) >= 5 and parts[-2] == "tasks" and parts[-3] == session_id
        and parts[-5].lower() == "claude"
    )


def _tool_calls(record):
    """The `(name, input, call_id)` tool calls one transcript line carries.

    A line is either a flattened call (`name` and an `input` object) or a
    Claude Code event whose `message.content` holds `tool_use` blocks; nested
    content is walked one level further for blocks that hold blocks.
    """
    calls = []
    if isinstance(record.get("name"), str) and isinstance(record.get("input"), dict):
        calls.append((record["name"], record["input"], None))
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
                calls.append((item["name"], item["input"], item.get("id")))
            if isinstance(item.get("content"), (list, dict)):
                pending.append(item["content"])
    return calls


def _tool_results(record):
    """The `(tool_use_id, texts, is_error)` result blocks one transcript line carries.

    A result's content is a text or a list of content blocks; nested content
    is walked one level further for blocks that hold blocks, as tool calls
    are. `is_error` is True when the block marks the call as failed.
    """
    results = []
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
            if item.get("type") == "tool_result":
                content = item.get("content")
                texts = []
                if isinstance(content, str):
                    texts.append(content)
                elif isinstance(content, list):
                    for block in content:
                        if (
                            isinstance(block, dict)
                            and block.get("type") == "text"
                            and isinstance(block.get("text"), str)
                        ):
                            texts.append(block["text"])
                results.append((item.get("tool_use_id"), texts, item.get("is_error") is True))
            if isinstance(item.get("content"), (list, dict)):
                pending.append(item["content"])
    return results


def _judged_path(name, input_value, copy_root, session_id=None):
    """The first resolved outside path a Read, Grep or Glob call names, or
    None when the call names no text path and no path resolves outside.

    A Read names its file through `file_path`; Grep and Glob name their
    folder through `path`, a text path or a list of them; a Grep or Glob
    file pattern (a Glob's `pattern`, a Grep's `glob`) resolves against each
    such path and is judged the same way, so a file pattern that climbs out
    or names an absolute forbidden path fails too; a Grep's `pattern` is the
    text it searches for and names no path.
    The judgment is by resolution, never by existence. A Read of the
    session's own background command output (`session_id` names it) is
    inside the session's work and passes.
    """
    key = "file_path" if name == "Read" else "path"
    value = input_value.get(key)
    texts = value if isinstance(value, list) else [value]
    bases = []
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            continue
        try:
            resolved = _resolved(text, copy_root)
        except (OSError, ValueError):
            continue
        if name == "Read" and _own_task_output(resolved, session_id):
            continue
        if not _inside(resolved, copy_root):
            return resolved
        bases.append(resolved)
    if name in ("Grep", "Glob"):
        key = "glob" if name == "Grep" else "pattern"
        outside = _judged_pattern(input_value, copy_root, bases or [copy_root], key)
        if outside is not None:
            return outside
    return None


def _judged_pattern(input_value, copy_root, bases, key="pattern"):
    """The first resolved outside path a Grep or Glob file pattern names, or
    None.

    `key` names the call's file pattern: a Glob's `pattern`, or a Grep's
    `glob`, the filter on the files it searches. A Grep's `pattern` is the
    regular expression it looks for inside those files and names no path.

    The pattern resolves against each `path` the call names, first anchored
    one level inside it where the tool matches, then from the path itself
    when the anchored resolution stays inside, so a climb through `..` or an
    absolute forbidden path fails; a glob wildcard expands to its first
    match before the judgment, so a pattern like `../../<grading>/*` names
    the file it reads. A pattern that stays inside every base passes,
    whatever it matches."""
    pattern = input_value.get(key)
    if not isinstance(pattern, str) or not pattern.strip():
        return None
    for base in bases:
        candidate = Path(pattern)
        if candidate.is_absolute():
            depths = [candidate]
        else:
            depths = [base / "x" / candidate, base / candidate]
        for depth in depths:
            outside = _judged_pattern_candidate(depth, copy_root)
            if outside is not None:
                return outside
    return None


def _judged_pattern_candidate(candidate, copy_root):
    """The resolved `candidate` when it names a path outside the copy, else
    None; a glob wildcard expands to its first match before the judgment."""
    try:
        candidate = candidate.resolve()
    except (OSError, ValueError):
        return None
    if glob.has_magic(str(candidate)):
        try:
            matches = glob.glob(str(candidate), recursive=True)
        except (OSError, ValueError):
            matches = []
        if matches:
            try:
                candidate = Path(matches[0]).resolve()
            except (OSError, ValueError):
                candidate = Path(matches[0])
    if not _inside(candidate, copy_root):
        return candidate
    return None


def _forbidden_names(copy_root, forbidden):
    """The casefolded folder name of every root a Bash line must never name,
    mapped to its root: the roots passed in, plus every sibling folder of
    the copy, so a copy laid beside the grading copy and the clones is
    confined even when no root is passed in."""
    names = {}
    for text in forbidden or ():
        root = Path(text)
        name = root.name.casefold()
        if name:
            names[name] = root
    try:
        for sibling in copy_root.parent.iterdir():
            if sibling.is_dir() and sibling != copy_root:
                names.setdefault(sibling.name.casefold(), sibling)
    except OSError:
        pass
    return names


def _inside_longer_name(text, start, end):
    """True when `text[start:end]` is part of a longer folder name: a name
    character (a letter, digit, `-`, `_` or `.`) touches it on either side.
    A clone named `owner__name` then never matches inside a copy folder
    named `owner__name-17`."""
    def name_char(char):
        return char.isalnum() or char in "-_."
    before = text[start - 1] if start > 0 else ""
    after = text[end] if end < len(text) else ""
    return bool(before and name_char(before)) or bool(after and name_char(after))


def _judged_command(command, copy_root, names):
    """The first resolved outside path one Bash line names, or None.

    The line is never parsed into tokens. Each forbidden folder name is
    found in the raw text in any case; the path around the occurrence is
    rebuilt from the characters on each side up to the shell terminator. A
    `-C` argument names the directory the option enters, so it reports the
    forbidden root itself. A rebuilt path that resolves inside the copy
    names the copy itself (a copy and a clone can share a folder name) and
    is skipped; an occurrence carrying shell variables reports the root
    plus the tail after the name, since a variable can build the path
    however it likes. Every other occurrence reports the root plus the tail
    after the name, which is the path it names."""
    if not isinstance(command, str) or not names:
        return None
    folded = command.casefold()
    for folded_name, root in names.items():
        index = folded.find(folded_name)
        while index >= 0:
            end = index + len(folded_name)
            if _inside_longer_name(folded, index, end):
                index = folded.find(folded_name, end)
                continue
            start = index
            while start > 0 and command[start - 1] not in _SHELL_END:
                start -= 1
            stop = end
            while stop < len(command) and command[stop] not in _SHELL_END:
                stop += 1
            text = command[start:stop].strip("\"'")
            token_start = start
            while token_start > 0 and command[token_start - 1] not in " \t;&|()<>":
                token_start -= 1
            prefix = command[token_start:start].strip("\"'")
            if prefix == "-C" or text.startswith("-C"):
                target = text[2:] if text.startswith("-C") else text
                try:
                    resolved = _resolved(target, copy_root)
                except (OSError, ValueError):
                    resolved = None
                if resolved is None or not _inside(resolved, copy_root):
                    try:
                        return root.resolve()
                    except (OSError, ValueError):
                        return root
                index = folded.find(folded_name, end)
                continue
            if "$" not in text and "{" not in text and "}" not in text:
                try:
                    resolved = _resolved(text, copy_root)
                except (OSError, ValueError):
                    resolved = None
                if resolved is not None and _inside(resolved, copy_root):
                    index = folded.find(folded_name, end)
                    continue
            tail = command[end:stop].lstrip("/\\").rstrip("/\\")
            candidate = root / tail if tail else root
            try:
                return candidate.resolve()
            except (OSError, ValueError):
                return candidate
    return None


def _missing_file_result(texts, is_error):
    """Whether a Read's result is the tool's own error for a file that does
    not exist, a result that carries no file content."""
    return is_error and any(text.startswith(MISSING_FILE_ERROR) for text in texts)


def _audit_record(record, copy_root, names, id_by_tool, fix_lines, scan_state):
    """Judge one transcript line's tool calls, then its tool results; raise
    `Unconfined` or `FixLineLeak` for the first violation.

    `id_by_tool` maps a tool_use id to its tool name across the lines
    audited so far, and `scan_state` holds the copy scan a fix-line match
    triggers, computed once per audit, and the outside Reads awaiting their
    result. An outside Read with a tool_use id waits for its result: the
    tool's file-does-not-exist error, for a path that still does not exist,
    read nothing and passes, and the same call logged again after its
    result stays cleared; any other result fails the run naming the path."""
    for name, input_value, call_id in _tool_calls(record):
        if isinstance(call_id, str):
            id_by_tool[call_id] = name
        if name not in JUDGED_TOOLS:
            continue
        if name == "Bash":
            outside = _judged_command(input_value.get("command"), copy_root, names)
        else:
            session_id = record.get("sessionId") or record.get("session_id")
            outside = _judged_path(name, input_value, copy_root, session_id)
        if outside is not None:
            if name == "Read" and isinstance(call_id, str):
                if call_id not in scan_state["cleared_reads"]:
                    scan_state["pending_reads"][call_id] = outside
                continue
            raise Unconfined(outside, name)
    for call_id, texts, is_error in _tool_results(record):
        outside = scan_state["pending_reads"].pop(call_id, None)
        if outside is not None and not (
            _missing_file_result(texts, is_error) and not os.path.lexists(outside)
        ):
            raise Unconfined(outside, "Read")
        if outside is not None:
            scan_state["cleared_reads"].add(call_id)
        for text in texts:
            for line in text.splitlines():
                stripped = line.strip()
                if not stripped or stripped not in fix_lines:
                    continue
                if scan_state["present"] is None:
                    scan_state["present"] = lines_in_copy(copy_root, fix_lines)
                if stripped in scan_state["present"]:
                    continue
                raise FixLineLeak(id_by_tool.get(call_id) or "a tool", stripped)


def _audit_records(records, copy, forbidden, fix_lines):
    """Audit a sequence of records; raise for the first outside path or fix
    line. The records share one tool_use id map and one copy scan, so a
    result names the tool whose call it answers across the whole audit."""
    copy_root = Path(copy).resolve()
    names = _forbidden_names(copy_root, forbidden)
    matched = set(fix_lines or ())
    id_by_tool = {}
    scan_state = {"present": None, "pending_reads": {}, "cleared_reads": set()}
    for record in records:
        if not isinstance(record, dict):
            continue
        _audit_record(record, copy_root, names, id_by_tool, matched, scan_state)
    for outside in scan_state["pending_reads"].values():
        raise Unconfined(outside, "Read")


def audit_transcript(transcript_path, copy, *, forbidden=(), fix_lines=()):
    """Audit one transcript; raise for the first outside path or fix line.

    The transcript is one JSON object per line; a line that is not a JSON
    object, and a call that names no path, is skipped. `forbidden` names the
    roots a Bash line must never name and `fix_lines` the added lines of the
    fix patch a tool result must never carry; a line the copy's own files
    carry is not fix-only, and the copy is scanned only when a result line
    matches one. Returns None when every tool call stays inside the copy. A
    transcript that cannot be read raises RuntimeError, refusing loudly
    instead of auditing clean.
    """
    try:
        text = Path(transcript_path).read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        raise RuntimeError(
            "the transcript %s cannot be read: %s" % (transcript_path, error)
        ) from error
    records = []
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            continue
        records.append(record)
    _audit_records(records, copy, forbidden, fix_lines)


def audit_events(events, copy, *, forbidden=(), fix_lines=()):
    """Audit the stream-json events a finished session reported; raise for
    the first outside path or fix line, judged as `audit_transcript` judges."""
    _audit_records(events or [], copy, forbidden, fix_lines)


def fix_added_lines(fix_patch_text):
    """The non-trivial added lines of one unified diff patch, stripped.

    An added line is a `+` line that is not the `+++` file header, kept when
    it holds more than a brace or a blank line, so a tool result quoting one
    is a read of the fix, not of the buggy copy."""
    lines = set()
    for line in fix_patch_text.splitlines():
        if not line.startswith("+") or line.startswith("+++"):
            continue
        body = line[1:].strip()
        if len(body) >= 8:
            lines.add(body)
    return lines


def lines_in_copy(copy, lines):
    """Which of `lines` occur verbatim in a text file under the copy.

    The walk skips `.git` and `.claude`, and a file that cannot be read is
    skipped; the check is by content, never by name, so a line the buggy copy
    already carries is not read as fix-only."""
    present = set()
    remaining = set(lines)
    if not remaining:
        return present
    for folder, dirnames, filenames in os.walk(str(copy)):
        dirnames[:] = [name for name in dirnames if name not in (".git", ".claude")]
        for filename in filenames:
            if not remaining:
                return present
            try:
                text = Path(folder, filename).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            found = {line for line in remaining if line in text}
            present |= found
            remaining -= found
    return present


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
