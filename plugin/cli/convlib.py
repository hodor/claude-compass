"""Parser and validator for the conventions store, one file per convention.

`parse_entry(path)` returns `(entry, error)`, the same `(data, error)` shape
`vaultlib.parse_frontmatter` uses across the CLI: `entry` is a dict of every
schema field plus the rule body for a valid file and `error` is None; for a
file that fails, `entry` is None and `error` is a message naming the file and
the offending value. A malformed frontmatter, an id that is missing or does
not match the filename, an unknown status or tier, a missing summary, a
summary past the 120-character identity-line cap, and an empty `paths` list
all fail here, so every reader sees the same validation.

`load_store(vault_root)` runs `parse_entry` over every file in
`.compass/conventions/` except the store's own `index.md` and returns
`(entries, errors)`; `check_store(vault_root)` returns the validate-shaped
error strings, adding the cross-file duplicate-id check that names both
files. The `conventions` command and `validate` both read the store through
these functions, so one parser stays the single source of truth.
"""

import re
from pathlib import Path

import vaultlib

STATUSES = ("draft", "active", "retired")
TIERS = ("mechanical", "judgment")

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


def parse_entry(path):
    """Parse and validate one convention file. Returns `(entry, error)` with
    exactly one side set."""
    path = Path(path)
    try:
        text = vaultlib.read_vault_text(path)
    except OSError as exc:
        return None, f"{path.name}: unreadable: {exc}"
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
    if len(str(summary)) > 120:
        return None, f"{path.name}: summary over 120 characters"

    raw_paths = data.get("paths")
    if raw_paths in (None, "", []):
        return None, f"{path.name}: empty paths"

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
        "enforced_by": data.get("enforced_by"),
        "retired_reason": data.get("retired_reason"),
        "supersedes": data.get("supersedes"),
        "body": _body_after(lines, end),
    }
    return entry, None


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
