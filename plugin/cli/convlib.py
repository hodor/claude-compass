"""Parser and validator for the conventions store, one file per convention.

`parse_entry(path)` returns `(entry, error)`, the same `(data, error)` shape
`vaultlib.parse_frontmatter` uses across the CLI: `entry` is a dict of every
schema field plus the rule body for a valid file and `error` is None; for a
file that fails, `entry` is None and `error` is a message naming the file and
the offending value. A malformed frontmatter, an id that is missing or does
not match the filename, an unknown status or tier, a missing summary, a
summary that parses as a list (the identity line is one scalar), a summary
past the 120-character identity-line cap, an empty `paths` list, and a file
that is not valid UTF-8 all fail here, so every reader sees the same
validation.

`load_store(vault_root)` runs `parse_entry` over every file in
`.compass/conventions/` except the store's own `index.md` and returns
`(entries, errors)`; `check_store(vault_root)` returns the validate-shaped
error strings, adding the cross-file duplicate-id check that names both
files. The `conventions` command and `validate` both read the store through
these functions, so one parser stays the single source of truth.

`fetch(vault_root, paths)` is the fetch side: every active entry whose
`paths` globs cover a touched file, mechanical matching with no ranking or
top-N. `matching_paths(entry, paths)` answers which of those touched paths
one entry covers, through the same matcher, so a caller can name the file
that made a rule apply. The injected-set memory lives here too, in one
state file under `.compass/tmp/`, written by the hook and cleared by the
session-state compact path, so the two surfaces stay consistent.
"""

import fnmatch
import json
import os
import re
import shlex
import tempfile
import time
from pathlib import Path

import vaultlib

STATUSES = ("draft", "active", "retired")
TIERS = ("mechanical", "judgment")
RULE_LINE_CAP = 6

CONV_ID = re.compile(r"^(CONV-\d+)")
ID_SHAPE = re.compile(r"^CONV-\d+$")
SCALAR_LINE = re.compile(r"^([A-Za-z0-9_]+):\s*(.*)$")


def store_dir(vault_root):
    """The conventions store directory under `vault_root`."""
    return Path(vault_root) / "conventions"


def _entry_files(vault_root):
    """Convention files directly under the store, in name order, without the
    store's own `index.md`."""
    store = store_dir(vault_root)
    if not store.is_dir():
        return []
    return [path for path in sorted(store.glob("*.md")) if path.name != "index.md"]


def _as_list(value):
    """A scalar list field as a list; None stays None."""
    if value is None or isinstance(value, list):
        return value
    return [value]


def _unclosed_list_field(lines, end):
    """The name of the first frontmatter field whose value opens an inline
    list without closing it, or None.

    `vaultlib.parse_frontmatter_text` reads such a value as a scalar, so the
    block is rescanned line by line: a value that starts with `[` and does
    not end with `]` cannot be any shape the vault writes, and reading it as
    a scalar would hand the command half a rule nobody can trust.
    """
    for line in lines[:end]:
        match = SCALAR_LINE.match(line)
        if not match:
            continue
        value = match.group(2).strip()
        if value.startswith("[") and not value.endswith("]"):
            return match.group(1)
    return None


def _body_after(lines, end):
    """The rule text below the closing fence, leading blank lines dropped."""
    return "\n".join(lines[end + 1:]).lstrip("\n")


def _windows_command_args(command):
    """Split a Windows command line, preserving escaped quotes and paths."""
    args, word = [], []
    quoted = started = False
    i = 0
    while i < len(command):
        char = command[i]
        if char.isspace() and not quoted:
            if started:
                args.append("".join(word))
                word = []
                started = False
            i += 1
            continue
        started = True
        if char == "\\":
            end = i
            while end < len(command) and command[end] == "\\":
                end += 1
            count = end - i
            if end < len(command) and command[end] == '"':
                word.append("\\" * (count // 2))
                if count % 2:
                    word.append('"')
                    i = end + 1
                    continue
                i = end
                char = '"'
            else:
                word.append("\\" * count)
                i = end
                continue
        if char == '"':
            if quoted and i + 1 < len(command) and command[i + 1] == '"':
                word.append('"')
                i += 2
                continue
            quoted = not quoted
        else:
            word.append(char)
        i += 1
    if quoted:
        raise ValueError("unclosed command quote")
    if started:
        args.append("".join(word))
    return args


def parse_enforcer(value):
    """Return the enforcer kind and arguments, or raise ValueError."""
    if not isinstance(value, str):
        raise ValueError("expected config:<path> <rule> or command:<command line>")
    kind, separator, command = value.partition(":")
    if not separator or kind not in ("config", "command"):
        raise ValueError("expected config:<path> <rule> or command:<command line>")
    args = _windows_command_args(command) if os.name == "nt" else shlex.split(command)
    if not args or not args[0].strip():
        raise ValueError("expected a nonempty path or command")
    if kind == "config" and (len(args) != 2 or not args[1].strip()):
        raise ValueError("expected config:<path> <rule>")
    return kind, args


def parse_entry(path):
    """Parse and validate one convention file. Returns `(entry, error)` with
    exactly one side set."""
    path = Path(path)
    try:
        text = vaultlib.read_vault_text(path)
    except (OSError, UnicodeDecodeError) as exc:
        return None, f"{path.name}: unreadable: {exc}"
    return parse_entry_text(path, text)


def parse_entry_text(path, text):
    """Validate entry text and return its fields or a file-named error."""
    path = Path(path)
    text = text.lstrip("\ufeff")
    lines = text.splitlines()
    data, error = vaultlib.parse_frontmatter_text(text)
    if error:
        return None, f"{path.name}: {error}"
    end = None
    for i in range(1, len(lines)):
        if lines[i].rstrip() == "---":
            end = i
            break
    field = _unclosed_list_field(lines, end)
    if field:
        return None, f"{path.name}: malformed frontmatter: unclosed list in {field}"

    name_id = CONV_ID.match(path.name)
    fm_id = data.get("id")
    if fm_id is None:
        entry_id = name_id.group(1) if name_id else None
    elif not ID_SHAPE.match(str(fm_id)):
        return None, f"{path.name}: unknown id {fm_id!r}"
    elif name_id and str(fm_id) != name_id.group(1):
        return None, f"{path.name}: id {fm_id} does not match its filename"
    else:
        entry_id = str(fm_id)
    if entry_id is None:
        return None, f"{path.name}: missing id"

    kind = data.get("type")
    if kind is None:
        return None, f"{path.name}: missing type"
    if kind != "convention":
        return None, f"{path.name}: unknown type {kind!r}"

    status = data.get("status")
    if status is None:
        return None, f"{path.name}: missing status"
    if status not in STATUSES:
        return None, f"{path.name}: unknown status {status!r}"

    tier = data.get("tier")
    if tier is None:
        return None, f"{path.name}: missing tier"
    if tier not in TIERS:
        return None, f"{path.name}: unknown tier {tier!r}"

    summary = data.get("summary")
    if summary in (None, "", []):
        return None, f"{path.name}: missing summary"
    if isinstance(summary, list):
        return None, f"{path.name}: summary must be one line, not a list"
    if len(str(summary)) > 120:
        return None, f"{path.name}: summary over 120 characters"

    raw_paths = data.get("paths")
    if raw_paths in (None, "", []):
        return None, f"{path.name}: empty paths"

    if "enforced_by" in data:
        try:
            parse_enforcer(data["enforced_by"])
        except ValueError as exc:
            return None, f"{path.name}: malformed enforced_by: {exc}"

    body = _body_after(lines, end)
    rule = re.split(r"(?m)^(?:#{1,6}[ \t]+)?Evidence:[ \t]*$", body, maxsplit=1)[0]
    if len(rule.strip().splitlines()) > RULE_LINE_CAP:
        return None, f"{path.name}: rule text exceeds the {RULE_LINE_CAP}-line cap"

    entry = {
        "path": str(path),
        "id": entry_id,
        "title": data.get("title") or "",
        "type": "convention",
        "status": status,
        "tier": tier,
        "paths": _as_list(raw_paths),
        "area": data.get("area") or "",
        "tags": _as_list(data.get("tags")) or [],
        "summary": summary,
        "created": data.get("created") or "",
        "updated": data.get("updated") or "",
        "seen": _as_list(data.get("seen")),
        "escalated": data.get("escalated"),
        "enforced_by": data.get("enforced_by"),
        "retired_reason": data.get("retired_reason"),
        "supersedes": data.get("supersedes"),
        "body": body,
    }
    return entry, None


def update_entry_fields(path, fields):
    """Replace named frontmatter fields while preserving all other text."""
    path = Path(path)
    text = path.read_bytes().decode("utf-8")
    _, error = parse_entry_text(path, text)
    if error:
        raise ValueError(error)
    lines = text.splitlines(keepends=True)
    end = next(i for i in range(1, len(lines)) if lines[i].rstrip() == "---")
    newline = "\r\n" if lines[0].endswith("\r\n") else "\n"
    pending = dict(fields)
    result = [lines[0]]
    i = 1
    while i < end:
        match = SCALAR_LINE.match(lines[i])
        if not match or match.group(1) not in fields:
            result.append(lines[i])
            i += 1
            continue
        key = match.group(1)
        if key in pending:
            result.append(f"{key}: {pending.pop(key)}{newline}")
        block = match.group(2).strip() in ("", ">", "|", ">-", "|-", ">+", "|+")
        i += 1
        while block and i < end and (
            not lines[i].strip() or lines[i][0] in " \t"
            or lines[i].startswith(("- ", "#"))
        ):
            if not lines[i].strip() or lines[i].lstrip().startswith("#"):
                result.append(lines[i])
            i += 1
    result.extend(f"{key}: {value}{newline}" for key, value in pending.items())
    result.extend(lines[end:])
    updated = "".join(result)
    _, error = parse_entry_text(path, updated)
    if error:
        raise ValueError(error)
    if updated == text:
        return
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.",
                                         suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(updated.encode("utf-8"))
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def load_store(vault_root):
    """`(entries, errors)` for the store: every parseable entry, and one
    error message per file that failed, each naming the file."""
    entries, errors = [], []
    for path in _entry_files(vault_root):
        entry, error = parse_entry(path)
        if error:
            errors.append(error)
        else:
            entries.append(entry)
    return entries, errors


def render_identity_line(entry):
    """Render one convention index bullet with its id, tier and summary."""
    return f"- {entry['id']} {entry['tier']} - {entry['summary']}"


def check_store(vault_root):
    """Validate-shaped error strings for the store: one `convention_error`
    per file that fails to parse, and one `duplicate_convention_id` per id
    shared by more than one file, naming both. An absent store is clean."""
    errors = []
    entries = []
    for path in _entry_files(vault_root):
        entry, error = parse_entry(path)
        if error:
            errors.append(f"convention_error: {error}")
        else:
            entries.append(entry)
    by_id = {}
    for entry in entries:
        by_id.setdefault(entry["id"], []).append(entry["path"])
    for conv_id in sorted(by_id):
        paths = by_id[conv_id]
        if len(paths) > 1:
            names = ", ".join(sorted(Path(p).name for p in paths))
            errors.append(f"duplicate_convention_id: {conv_id}: {names}")
    return errors


def _segments(text):
    """The path segments a glob or a path presents to the matcher:
    backslashes normalized to slashes, empty and `.` segments dropped."""
    return [part for part in str(text).replace("\\", "/").split("/")
            if part and part != "."]


def _match_segments(pattern, parts):
    """Whether the glob `pattern`, already split into segments, covers the
    path `parts`: the head consumes its own segment unless it is `**`,
    which covers zero or more whole segments."""
    if not pattern:
        return not parts
    head, rest = pattern[0], pattern[1:]
    if head == "**":
        return any(_match_segments(rest, parts[i:]) for i in range(len(parts) + 1))
    if not parts or not fnmatch.fnmatchcase(parts[0], head):
        return False
    return _match_segments(rest, parts[1:])


def glob_covers(pattern, relpath):
    """Whether the convention glob `pattern` covers the path `relpath`."""
    return _match_segments(_segments(pattern), _segments(relpath))


def normalize_path(path, root):
    """`path` relative to `root` with forward slashes when it lies inside
    either the root's own form or its resolved form (a symlinked checkout);
    a path outside both, or already relative, keeps its own shape, so a
    global `**` rule still covers it."""
    text = str(path).replace("\\", "/")
    if os.path.isabs(str(path)):
        rel = None
        for base in (str(root), str(Path(root).resolve())):
            try:
                rel = os.path.relpath(str(path), base).replace("\\", "/")
            except (ValueError, OSError):
                continue
            if rel != ".." and not rel.startswith("../"):
                return rel
    return text[2:] if text.startswith("./") else text


def matching_paths(entry, paths):
    """The paths among `paths` that this entry's globs cover, each once in
    the order given, through the same matcher `fetch` uses. A caller passes
    repository-relative paths, the spelling `fetch` normalizes absolute
    paths to."""
    raw = entry.get("paths") or []
    if isinstance(raw, str):
        raw = [raw]
    patterns = [pattern for pattern in raw if isinstance(pattern, str)]
    covered = []
    for path in paths:
        if path in covered:
            continue
        if any(glob_covers(pattern, path) for pattern in patterns):
            covered.append(path)
    return covered


def fetch(vault_root, paths):
    """`(matches, errors)` for the fetch: every active entry whose globs
    cover any of `paths`, each once in store order, and one message per
    store file that fails to parse. Draft and retired entries never come
    back, and paths nothing covers are an empty answer, not an error."""
    entries, errors = load_store(vault_root)
    if errors:
        return [], errors
    relpaths = [normalize_path(path, Path(vault_root).parent) for path in paths]
    matches = []
    for entry in entries:
        if entry["status"] != "active":
            continue
        if matching_paths(entry, relpaths):
            matches.append(entry)
    return matches, []


# The injected-set memory: which convention ids each session and agent has
# already seen. The hook records the ids it injects and the session-state
# compact path clears them, through this one file.

INJECTED_FILE = "conventions-injected.json"
INJECTED_SESSIONS_KEPT = 50
STATE_ATTEMPTS = 20
STATE_RETRY_SECONDS = 0.01


def injected_path(vault_root):
    """The memory file, under the vault's tmp folder like every runtime
    state the CLI keeps."""
    return Path(vault_root) / "tmp" / INJECTED_FILE


def _retrying(action):
    """Run `action`, retrying while a parallel hook process holds the
    state file on Windows."""
    for attempt in range(STATE_ATTEMPTS):
        try:
            return action()
        except PermissionError:
            if attempt == STATE_ATTEMPTS - 1:
                raise
            time.sleep(STATE_RETRY_SECONDS)


def _load_injected(vault_root):
    try:
        state = json.loads(
            _retrying(lambda: injected_path(vault_root).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _save_injected(vault_root, state):
    """Write the memory through a per-process temp file and an atomic
    replace, trimming the map to the most recently written sessions."""
    if len(state) > INJECTED_SESSIONS_KEPT:
        state = dict(list(state.items())[-INJECTED_SESSIONS_KEPT:])
    path = injected_path(vault_root)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    try:
        _retrying(lambda: os.replace(tmp, path))
    except PermissionError:
        tmp.unlink(missing_ok=True)


def injected_ids(vault_root, session_id, agent_id):
    """The ids this session already injected for this agent."""
    agent_state = _load_injected(vault_root).get(session_id)
    if not isinstance(agent_state, dict):
        return set()
    seen = agent_state.get(agent_id or "")
    return {conv_id for conv_id in seen} if isinstance(seen, list) else set()


def remember_injected(vault_root, session_id, agent_id, ids):
    """Record `ids` as injected for the session and agent."""
    ids = {conv_id for conv_id in ids if isinstance(conv_id, str)}
    if not ids:
        return
    state = _load_injected(vault_root)
    agent_state = state.get(session_id)
    if not isinstance(agent_state, dict):
        agent_state = {}
    key = agent_id or ""
    seen = agent_state.get(key)
    base = set(seen) if isinstance(seen, list) else set()
    agent_state[key] = sorted(base | ids)
    # Reinsert the session so the map's order is write order:
    # `_save_injected` trims to the last entries, and a rewritten session
    # must count as written now, not when it first appeared.
    state.pop(session_id, None)
    state[session_id] = agent_state
    _save_injected(vault_root, state)


def clear_session_injected(vault_root, session_id):
    """Forget one session's injected memory, returning the ids it had seen
    so the compact path can name what it erases. A session the memory does
    not know returns an empty list and writes nothing."""
    state = _load_injected(vault_root)
    agent_state = state.get(session_id)
    if not isinstance(agent_state, dict):
        return []
    seen = {conv_id for ids in agent_state.values() if isinstance(ids, list)
            for conv_id in ids if isinstance(conv_id, str)}
    state.pop(session_id, None)
    _save_injected(vault_root, state)
    return sorted(seen)
