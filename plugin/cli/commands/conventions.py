"""`compass conventions` - the convention store's read surface.

`list [--status s] [--tier t] [--json]` prints one line per entry carrying
its id, tier, status and summary; retired entries print only when asked, and
draft entries print with the default list. `show CONV-NNN` prints that one
entry in full, retired entries included (a retired entry keeps its file and
number, so `show` must still reach it). An empty or missing store prints one
line saying so and exits 0, the way `compass lessons` treats an empty
catalog.

Exit 1 on a store file that fails to parse, on an id `show` does not know,
or on an unknown flag. Never exits 2.
"""

import json
import sys

import convlib
import vaultlib

USAGE = (
    "compass conventions list [--status s] [--tier t] [--json]\n"
    "compass conventions show CONV-NNN"
)

EMPTY_LINE = "compass conventions: no conventions in store"


def _error(message):
    sys.stderr.write(f"compass conventions: {message}\n")
    return 1


def _parse_list_args(args):
    """Flags for `list` as an options dict. Returns `(options, error)` with
    exactly one side set."""
    options = {"status": None, "tier": None, "json": False}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--json":
            options["json"] = True
            i += 1
            continue
        if arg not in ("--status", "--tier"):
            return None, f"unknown flag {arg}"
        if i + 1 >= len(args):
            return None, f"{arg} expects a value"
        options[arg[2:]] = args[i + 1]
        i += 2
    return options, None


def _shown(entries, options):
    """The entries `list` prints: retired only when asked, the asked tier
    only when one is given, every other entry with the default list."""
    status, tier = options["status"], options["tier"]
    shown = []
    for entry in entries:
        if status is None:
            if entry["status"] == "retired":
                continue
        elif entry["status"] != status:
            continue
        if tier is not None and entry["tier"] != tier:
            continue
        shown.append(entry)
    return shown


def _render_show(entry):
    """The full text of one entry: id, title and the schema fields, then
    the rule body. Optional fields print only when the entry carries them."""
    lines = [
        f"{entry['id']}: {entry['title']}",
        f"status: {entry['status']}",
        f"tier: {entry['tier']}",
        f"paths: {', '.join(entry['paths'])}",
        f"area: {entry['area']}",
        f"tags: {', '.join(entry['tags'])}",
        f"summary: {entry['summary']}",
    ]
    for field in ("enforced_by", "retired_reason", "supersedes"):
        if entry[field] is not None:
            lines.append(f"{field}: {entry[field]}")
    if entry["seen"]:
        lines.append(f"seen: {', '.join(entry['seen'])}")
    body = entry["body"].strip()
    if body:
        lines.append("")
        lines.append(body)
    return "\n".join(lines) + "\n"


def _row(entry):
    """The `--json` row for one entry: the identity fields a program reads,
    without the machine-specific path or the rule body (fetch those with
    `show CONV-NNN`)."""
    return {
        "id": entry["id"],
        "tier": entry["tier"],
        "status": entry["status"],
        "summary": entry["summary"],
        "title": entry["title"],
        "paths": entry["paths"],
        "area": entry["area"],
        "tags": entry["tags"],
    }


def _loaded_entries():
    """The store's parsed entries, or an exit code: loads the store and
    prints each parse error, returning 1 when any file fails."""
    vault_root = vaultlib.find_vault_root()
    entries, errors = convlib.load_store(vault_root)
    if errors:
        for message in errors:
            _error(message)
        return None, 1
    return entries, None


def _run_list(args):
    options, error = _parse_list_args(args)
    if error:
        return _error(error)
    entries, code = _loaded_entries()
    if code is not None:
        return code
    if not entries:
        sys.stdout.write(EMPTY_LINE + "\n")
        return 0
    shown = _shown(entries, options)
    if options["json"]:
        sys.stdout.write(json.dumps([_row(entry) for entry in shown]) + "\n")
        return 0
    for entry in shown:
        sys.stdout.write(
            f"{entry['id']} {entry['tier']} {entry['status']} {entry['summary']}\n"
        )
    return 0


def _run_show(args):
    if len(args) != 1:
        return _error("show expects one CONV-NNN id")
    entries, code = _loaded_entries()
    if code is not None:
        return code
    for entry in entries:
        if entry["id"] == args[0]:
            sys.stdout.write(_render_show(entry))
            return 0
    return _error(f"unknown convention {args[0]}")


def run(args):
    if not args:
        return _error("expected 'list' or 'show'")
    subcommand, rest = args[0], args[1:]
    if subcommand == "list":
        return _run_list(rest)
    if subcommand == "show":
        return _run_show(rest)
    return _error(f"unknown subcommand {subcommand!r}")
