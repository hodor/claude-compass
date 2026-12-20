"""Read, grow, mine and check the project's conventions store.

`list [--status s] [--tier t] [--json]` prints one line per entry carrying
its id, tier, status and summary; retired entries print only when asked, and
draft entries print with the default list. `show CONV-NNN` prints that one
entry in full, retired entries included (a retired entry keeps its file and
number, so `show` must still reach it). An empty or missing store prints one
line saying so and exits 0, the way `compass lessons` treats an empty
catalog.

`--for PATH...` prints every active entry whose globs cover any path, each
once with its rule text; a path nothing covers is an empty answer, not an
error. `--hook` reads a PostToolUse event on stdin and returns the same
matches as additional context, once per session per agent, capped at 600
tokens with the overflow named by id and the fetch command; a malformed
event, a missing store or an unmatched path exits 0 with no output, and the
hook never exits 2.

`mine [repository]` builds an evidence pack for a repository (the project
root when none is named): per folder, the dominant identifier case and the
verb-first rate of function names with their measured strengths, plus the
rename and style-fix commits from git history with their shas. The pack is
printed and written under the vault's scratch; the findings that clear the
consistency threshold are drafted as entries under the store with evidence
links and status draft, and a folder under the threshold is recorded as "no
convention here". A repository with no commit history completes with no
drafts. The subcommand records no usage invocation: it promises its writes
stay inside the store and the scratch, and the harness usage row under
`.compass/meta/` would break that promise.

`gate --diff REF --review PATH` reads the changed files from
`git diff --name-only REF`, fetches the active rules whose globs cover one
of them, and exits 1 naming each id the review never mentions. An entry
with `enforced_by` is exempt because the tool listed there gates it, draft
and retired entries never apply, and an id counts only as a whole
`CONV-NNN` token. Each run with at least one applicable rule appends one
row to `.compass/tmp/conventions-gate.jsonl` with `at`, `diff`,
`applicable`, `cited` and `missing`. The gate never edits the review and
never asks a question.

`enforce [--paths PATH...]` runs the commands attached to active mechanical
rules over their covered files. Config entries identify the linter config
and rule; entries without an enforcer report their language. With no paths,
the command checks every file git tracks or would track. Enforcement records no usage row.

`add` writes an active rule from stdin with evidence and dated sightings.
`seen` records today's date and reports the third distinct date once.
`retire` preserves the entry with a reason and an updated date.

Exit 1 on a store file that fails to parse, on an id `show` does not know,
on an unknown flag, on a repository path `mine` cannot read as a git
repository, on a review file or diff ref the gate cannot read, and when
the pack or a draft entry cannot be written. Never exits 2.
"""

import datetime
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import convlib
import convmine
import repolib
import vaultlib

USAGE = (
    "compass conventions list [--status s] [--tier t] [--json]\n"
    "compass conventions show CONV-NNN\n"
    "compass conventions --for PATH...\n"
    "compass conventions --hook\n"
    "compass conventions mine [repository]\n"
    "compass conventions gate --diff REF --review PATH\n"
    "compass conventions enforce [--paths PATH...]\n"
    "compass conventions add --title TITLE --summary SUMMARY --paths GLOBS\n"
    "  --tier mechanical|judgment --area AREA --evidence EVIDENCE [--seen YYYY-MM-DD]...\n"
    "  Read the rule body from stdin, capped at 6 lines above Evidence:.\n"
    "  For add, --paths takes one or more globs separated by commas.\n"
    "  Repeat --seen YYYY-MM-DD for earlier sighting dates.\n"
    "  Today's date is always added; dates are stored sorted and unique.\n"
    "compass conventions seen CONV-NNN\n"
    "  Add today's date once; a second run on the same day prints 'nothing changed'.\n"
    "  The third distinct date sets escalated and prints it once.\n"
    "compass conventions retire CONV-NNN --reason REASON"
)

EMPTY_LINE = "compass conventions: no conventions in store"

INJECTION_TOKEN_CAP = 600

GATE_LOG = Path("tmp") / "conventions-gate.jsonl"

# A citation is a whole id: the characters around it may be punctuation or
# space, never another letter, digit, underscore or hyphen, so `CONV-0010`
# never satisfies `CONV-001`.
CITATION = re.compile(r"(?<![A-Za-z0-9_-])CONV-\d+(?![A-Za-z0-9_-])")


def records_usage(args):
    """Return whether the subcommand records a usage row: `mine`, `enforce`,
    `add`, `seen` and `retire` record none."""
    return not args or args[0] not in ("mine", "enforce", "add", "seen", "retire")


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
    for field in ("enforced_by", "retired_reason", "supersedes", "escalated"):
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


def _entry_block(entry):
    """One entry the way the fetch prints it: the id, tier and summary on
    one line, the rule text below."""
    enforcer = f"enforced_by: {entry['enforced_by']}\n" if entry.get("enforced_by") else ""
    return (f"{entry['id']} ({entry['tier']}): {entry['summary']}\n"
            f"{enforcer}{entry['body'].strip()}\n")


def _run_for(paths):
    if not paths:
        return _error("--for expects one or more paths")
    try:
        vault_root = vaultlib.find_vault_root()
    except FileNotFoundError:
        return 0
    matches, errors = convlib.fetch(vault_root, paths)
    if errors:
        for message in errors:
            _error(message)
        return 1
    for entry in matches:
        sys.stdout.write(_entry_block(entry))
    return 0


def _hook_event():
    """The fetch fields of the PostToolUse event on stdin, or None when the
    event is missing, malformed or carries no file to fetch for."""
    raw = sys.stdin.read()
    if not raw.strip():
        return None
    try:
        event = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(event, dict) or event.get("hook_event_name") != "PostToolUse":
        return None
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    file_path = tool_input.get("file_path")
    if not isinstance(file_path, str) or not file_path:
        return None
    session_id = event.get("session_id")
    if not isinstance(session_id, str) or not session_id:
        return None
    agent_id = event.get("agent_id")
    if agent_id is not None and not isinstance(agent_id, str):
        return None
    return file_path, session_id, agent_id


def _render_injection(rel, entries):
    """`(text, seen_ids)` for the fresh entries: one block each in store
    order until the 600-token cap, then the rest named by id with the fetch
    command, never silently dropped. Every id the touch handled comes back
    as seen, the named overflow included, so the once-per-session promise
    holds through the cap and a repeat touch injects nothing. A first entry
    alone past the cap still injects, so no rule's only chance is lost to
    the cap."""
    lines = [f"Compass conventions for {rel}:"]
    budget = INJECTION_TOKEN_CAP - vaultlib.count_tokens(lines[0])
    seen = []
    overflow = []
    first = True
    for entry in entries:
        block = _entry_block(entry)
        cost = vaultlib.count_tokens(block)
        if not first and budget < cost:
            overflow.append(entry)
            continue
        first = False
        lines.append(block)
        budget -= cost
        seen.append(entry["id"])
    if overflow:
        ids = ", ".join(entry["id"] for entry in overflow)
        lines.append(
            f"More matching conventions: {ids}; fetch them with: compass conventions --for {rel}"
        )
        seen.extend(entry["id"] for entry in overflow)
    return "\n".join(lines), seen


def _run_hook(args):
    """The harness-fired fetch: return the matching active entries for the
    touched file as additional context, once per session per agent. A
    malformed event, a missing store, an unmatched path or a repeated
    touch exits 0 with no output; nothing here may block a tool call."""
    try:
        event = _hook_event()
        if event is None:
            return 0
        file_path, session_id, agent_id = event
        try:
            vault_root = vaultlib.find_vault_root()
        except FileNotFoundError:
            return 0
        rel = convlib.normalize_path(file_path, Path(vault_root).parent)
        matches, errors = convlib.fetch(vault_root, [rel])
        if errors or not matches:
            return 0
        seen = convlib.injected_ids(vault_root, session_id, agent_id)
        fresh = [entry for entry in matches if entry["id"] not in seen]
        if not fresh:
            return 0
        text, handled = _render_injection(rel, fresh)
        convlib.remember_injected(vault_root, session_id, agent_id, handled)
        if text:
            sys.stdout.write(json.dumps({
                "hookSpecificOutput": {
                    "hookEventName": "PostToolUse",
                    "additionalContext": text,
                }
            }) + "\n")
    except Exception as exc:  # a fetch fault must not stall the session
        try:
            import bugs
            bugs.capture_exception(vaultlib.find_vault_root(), "conventions", exc)
        except Exception:
            pass
    return 0


def _parse_gate_args(args):
    """Flags for `gate` as an options dict. Returns `(options, error)` with
    exactly one side set."""
    options = {"diff": None, "review": None}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg not in ("--diff", "--review"):
            return None, f"unknown flag {arg}"
        if i + 1 >= len(args):
            return None, f"{arg} expects a value"
        options[arg[2:]] = args[i + 1]
        i += 2
    missing = [flag for flag in ("--diff", "--review") if not options[flag[2:]]]
    if missing:
        return None, f"gate expects {' and '.join(missing)}"
    return options, None


def _own_vault(repo):
    """The vault folder when it is a git repository of its own, nested in the
    project's work tree, else None: the project's git commands then miss its
    files."""
    vault = Path(repo) / ".compass"
    if not vault.is_dir():
        return None
    top, outer = repolib.top_of(vault), repolib.top_of(repo)
    if top is None or (outer is not None and os.path.normcase(os.path.realpath(top))
                       == os.path.normcase(os.path.realpath(outer))):
        return None
    return vault


def _listed(command, folder):
    """`(lines, error)` of a git command run in `folder`: stdout lines
    stripped, or one line naming why git failed. Raises OSError when git
    cannot be started."""
    done = subprocess.run(command, cwd=str(folder), capture_output=True, text=True)
    if done.returncode != 0:
        detail = (done.stderr or "").strip().splitlines()
        return None, detail[0] if detail else f"git exited {done.returncode}"
    return [line.strip() for line in done.stdout.splitlines() if line.strip()], None


def _vault_range_command(repo, vault, ref):
    """The git command listing the files of the vault repository changed in the
    project range REF (`A..B` or `A...B`, either end empty for HEAD): each end
    is the vault's last commit at or before the time of that end. None when
    the vault has no commit at the end B; an end A with no commit at or before
    it lists every file of B, as the vault then held nothing."""
    start, dots, end = re.match(r"^(.*?)(\.\.\.?)(.*)$", ref).groups()
    last = repolib.commit_beside(repo, vault, end or "HEAD")
    if last is None:
        return None
    first = repolib.commit_beside(repo, vault, start or "HEAD")
    if first is None:
        return ["git", "ls-tree", "-r", "--name-only", last]
    return ["git", "diff", "--name-only", "--relative", f"{first}{dots}{last}"]


def _changed_files(repo, ref):
    """`(paths, error)` for the files changed since REF inside `repo`, each
    once: what `git diff --name-only --relative REF` reports, then the
    untracked files git does not ignore, so a new file not yet committed is
    checked too. Paths are relative to `repo`, the folder holding the vault,
    the spelling the store's globs use. A ref git cannot resolve is an error
    naming the ref in one line. A range `A..B` names committed changes
    only, so it reads no untracked file.

    A vault that is a repository of its own is read in that repository, its
    paths prefixed `.compass/`. For a single REF, a commit of the project, the
    vault's changes are those since REF when the vault knows it, else those not
    yet committed. For a range, both ends map by time to the vault's commits
    and the vault's changes are the committed ones between them."""
    paths = []
    commands = [["git", "diff", "--name-only", "--relative", ref]]
    if ".." not in ref:
        commands.append(["git", "ls-files", "--others", "--exclude-standard"])
    try:
        for command in commands:
            lines, error = _listed(command, repo)
            if lines is None:
                return None, f"cannot read changed files for {ref}: {error}"
            paths.extend(path for path in lines if path not in paths)
        vault = _own_vault(repo)
        if vault is not None and ".." in ref:
            mapped = _vault_range_command(repo, vault, ref)
            commands = [mapped] if mapped else []
        for command in commands if vault is not None else ():
            lines, error = _listed(command, vault)
            if lines is None and command[1] == "diff" and ".." not in ref:
                lines, error = _listed(command[:-1] + ["HEAD"], vault)
            for line in lines or []:
                path = f".compass/{line}"
                if path not in paths:
                    paths.append(path)
    except OSError as exc:
        return None, f"cannot run git in {repo}: {exc}"
    return paths, None


def cited_ids(review_text):
    """Every whole `CONV-NNN` id the review text mentions, once each."""
    return set(CITATION.findall(review_text))


def _gate_row(vault_root, options, applicable, missing):
    """Append one row to the gate log: the run time, the diff ref, the
    applicable rule count, how many of those the review cites and how many
    it misses."""
    path = Path(vault_root) / GATE_LOG
    path.parent.mkdir(parents=True, exist_ok=True)
    row = {
        "at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "diff": options["diff"],
        "applicable": len(applicable),
        "cited": len(applicable) - len(missing),
        "missing": len(missing),
    }
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row) + "\n")


def _run_gate(args):
    """The completion gate: fail a task whose review never cites an
    applicable convention. A review file and a diff ref the gate cannot
    read each fail with one line; a fault inside the gate is reported as
    exit 1, never 2."""
    try:
        options, error = _parse_gate_args(args)
        if error:
            return _error(error)
        try:
            vault_root = vaultlib.find_vault_root()
        except FileNotFoundError:
            return _error("no .compass vault found")
        repo = Path(vault_root).parent
        review_path = Path(options["review"])
        if not review_path.is_absolute():
            review_path = repo / review_path
        if not review_path.is_file():
            return _error(f"review file not found: {review_path}")
        changed, error = _changed_files(repo, options["diff"])
        if error:
            return _error(error)
        entries, errors = convlib.load_store(vault_root)
        if errors:
            for message in errors:
                _error(message)
            return 1
        applicable, missing = [], []
        for entry in entries:
            if entry["status"] != "active" or entry.get("enforced_by"):
                continue
            covered = convlib.matching_paths(entry, changed)
            if not covered:
                continue
            applicable.append((entry, covered))
        try:
            review_text = review_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            return _error(f"cannot read review {review_path}: {exc}")
        cited = cited_ids(review_text)
        for entry, covered in applicable:
            if entry["id"] not in cited:
                missing.append((entry, covered))
        if applicable:
            _gate_row(vault_root, options, applicable, missing)
        for entry, covered in missing:
            _error(
                f"{entry['id']} is not cited in the review; "
                f"it applies to {covered[0]}"
            )
        return 1 if missing else 0
    except Exception as exc:  # a gate fault must fail the task, never exit 2
        return _error(f"gate failed: {exc}")


def _mine_error(message):
    """A mine error on stderr, under the same prefix `convmine` uses, so
    one subcommand speaks with one voice whatever module fails."""
    sys.stderr.write(f"compass conventions mine: {message}\n")
    return 1


LANGUAGES = {
    ".py": "python", ".pyi": "python", ".js": "javascript",
    ".jsx": "javascript", ".mjs": "javascript", ".cjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".go": "go",
    ".rs": "rust", ".rb": "ruby", ".java": "java", ".kt": "kotlin",
    ".c": "c", ".h": "c", ".cpp": "c++", ".hpp": "c++",
    ".cs": "c#", ".swift": "swift", ".php": "php", ".sh": "shell",
}


def _entry_languages(entry):
    """Read language names from the extensions in an entry's path globs."""
    languages = set()
    for pattern in entry["paths"]:
        suffix = Path(pattern).suffix.lower()
        languages.add(LANGUAGES.get(suffix, suffix.lstrip(".") or "unknown"))
    return ", ".join(sorted(languages))


def _run_enforce(args):
    if args and (args[0] != "--paths" or len(args) == 1):
        return _error("enforce expects --paths PATH...")
    if any(path.startswith("--") for path in args[1:]):
        return _error("enforce expects file paths after --paths")
    try:
        vault_root = vaultlib.find_vault_root()
    except FileNotFoundError:
        return _error("no .compass vault found")
    repo = Path(vault_root).parent
    entries, errors = convlib.load_store(vault_root)
    if errors:
        for message in errors:
            _error(message)
        return 1
    if args:
        paths = [convlib.normalize_path(path, repo) for path in args[1:]]
    else:
        command = ["git", "ls-files", "--cached", "--others", "--exclude-standard"]
        try:
            lines, _reason = _listed(command, repo)
            vault = _own_vault(repo)
            vault_lines, _reason2 = _listed(command, vault) if vault else ([], None)
        except OSError:
            lines = None
        if lines is None:
            return _error("cannot list the project's files with git ls-files")
        found = set(lines)
        found.update(f".compass/{line}" for line in vault_lines or [])
        paths = sorted(found)
    failed = False
    for entry in entries:
        if entry["status"] != "active" or entry["tier"] != "mechanical":
            continue
        covered = convlib.matching_paths(entry, paths)
        if args and not covered:
            continue
        conv_id = entry["id"]
        if entry["enforced_by"] is None:
            print(f"{conv_id}: no linter configured for {_entry_languages(entry)}")
            continue
        kind, command = convlib.parse_enforcer(entry["enforced_by"])
        if kind == "config":
            print(f"{conv_id}: config {command[0]} rule {command[1]}")
            continue
        if not covered:
            continue
        try:
            done = subprocess.run(
                [*command, "--paths", *covered], cwd=str(repo),
                capture_output=True, text=True,
            )
        except OSError as exc:
            _error(f"{conv_id}: cannot run enforcer: {exc}")
            failed = True
            continue
        sys.stdout.write(done.stdout)
        sys.stderr.write(done.stderr)
        if done.returncode:
            _error(f"{conv_id}: enforcer exited {done.returncode}")
            failed = True
        else:
            print(f"{conv_id}: passed")
    return 1 if failed else 0


def _run_mine(args):
    if len(args) > 1:
        return _mine_error("mine takes at most one repository path")
    try:
        vault_root = vaultlib.find_vault_root()
    except FileNotFoundError:
        return _mine_error("no .compass vault found to write the pack and "
                           "the drafts into")
    repo = args[0] if args else str(Path(vault_root).parent)
    return convmine.mine(repo, vault_root, sys.stdout, sys.stderr)


def _parse_growth_flags(args, required, repeatable=()):
    """Read required scalar flags and repeatable values."""
    options = {name: [] for name in repeatable}
    for i in range(0, len(args), 2):
        flag = args[i]
        name = flag[2:]
        if not flag.startswith("--") or name not in (*required, *repeatable):
            raise ValueError(f"unknown flag {flag}")
        if i + 1 >= len(args) or args[i + 1].startswith("--"):
            raise ValueError(f"{flag} expects a value")
        value = args[i + 1]
        if not value.strip() or value.splitlines() != [value]:
            raise ValueError(f"{flag} expects a nonempty single-line value")
        if name in repeatable:
            options[name].append(value)
        elif name in options:
            raise ValueError(f"{flag} may only be given once")
        else:
            options[name] = value
    missing = [f"--{name}" for name in required if name not in options]
    if missing:
        raise ValueError(f"missing required flags: {', '.join(missing)}")
    return options


def _load_growth_store():
    """Load the complete store and reject invalid or duplicate entries."""
    vault_root = vaultlib.find_vault_root()
    entries, errors = convlib.load_store(vault_root)
    by_id = {}
    for entry in entries:
        if entry["id"] in by_id:
            errors.append(f"duplicate id {entry['id']}: "
                          f"{by_id[entry['id']]['path']}, {entry['path']}")
        by_id[entry["id"]] = entry
    if errors:
        raise ValueError("; ".join(errors))
    return vault_root, by_id


def _find_growth_entry(conv_id):
    """Find one convention by its complete id."""
    _, entries = _load_growth_store()
    if conv_id not in entries:
        raise ValueError(f"unknown convention {conv_id}")
    return entries[conv_id]


def _run_seen(args):
    """Record today's sighting and report an escalation once."""
    if len(args) != 1:
        raise ValueError("seen expects one CONV-NNN id")
    entry = _find_growth_entry(args[0])
    if entry["status"] == "retired":
        print(f"{entry['id']}: nothing changed; a retired entry records no sighting")
        return 0
    today = datetime.date.today().isoformat()
    seen = set(entry["seen"] or [])
    for date in seen:
        try:
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", date) or date > today:
                raise ValueError
            datetime.date.fromisoformat(date)
        except ValueError:
            raise ValueError(f"{Path(entry['path']).name}: invalid seen date {date!r}") from None
    if today in seen:
        print(f"{entry['id']}: nothing changed; already seen {today}")
        return 0
    seen.add(today)
    fields = {"seen": f"[{', '.join(sorted(seen))}]"}
    escalate = len(seen) >= 3 and not entry["escalated"]
    if escalate:
        fields["escalated"] = today
    convlib.update_entry_fields(entry["path"], fields)
    if escalate:
        print(f"escalated: {entry['id']}")
    return 0


def _run_add(args):
    """Write one validated active entry with evidence and sorted sighting dates."""
    options = _parse_growth_flags(
        args, ("title", "summary", "paths", "tier", "area", "evidence"), ("seen",))
    today = datetime.date.today().isoformat()
    dates = {today}
    for value in options["seen"]:
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("--seen expects YYYY-MM-DD")
        try:
            date = datetime.date.fromisoformat(value).isoformat()
        except ValueError:
            raise ValueError(f"--seen has an invalid date: {value}") from None
        if date > today:
            raise ValueError(f"--seen expects a date on or before {today}")
        dates.add(date)
    paths = [pattern.strip() for pattern in options["paths"].split(",")]
    if not all(paths):
        raise ValueError("--paths expects one or more globs separated by commas")
    body = sys.stdin.read().strip()
    if not body:
        raise ValueError("add expects the rule body on stdin")
    if re.search(r"(?mi)^(?:#{1,6}[ \t]+)?(?:Evidence:|Record \(preserved\))[ \t]*$", body):
        raise ValueError("the rule body is rule text only: remove its Evidence: or Record (preserved) heading")
    vault_root, entries = _load_growth_store()
    number = max((int(conv_id.split("-", 1)[1]) for conv_id in entries), default=0) + 1
    conv_id = f"CONV-{number:03d}"
    slug = re.sub(r"[^a-z0-9]+", "-", options["title"].lower()).strip("-")[:80] or "rule"
    path = convlib.store_dir(vault_root) / f"{conv_id}-{slug}.md"
    quote = vaultlib.yaml_double_quote
    text = "\n".join([
        "---", f"title: {quote(options['title'])}", "type: convention",
        f"id: {conv_id}", "status: active", f"tier: {quote(options['tier'])}",
        "paths:", *(f"  - {quote(pattern)}" for pattern in paths),
        f"area: {quote(options['area'])}", "tags: []",
        f"summary: {quote(options['summary'])}",
        f"created: {today}", f"updated: {today}",
        f"seen: [{', '.join(sorted(dates))}]", "---", "", body, "",
        "Evidence:", f"- {options['evidence']}", "",
    ])
    _, error = convlib.parse_entry_text(path, text)
    if error:
        raise ValueError(error)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    print(conv_id)
    return 0


def _run_retire(args):
    """Keep a convention file with a retirement reason and today's date."""
    if not args or not convlib.ID_SHAPE.fullmatch(args[0]):
        raise ValueError("retire expects one CONV-NNN id and --reason REASON")
    options = _parse_growth_flags(args[1:], ("reason",))
    entry = _find_growth_entry(args[0])
    if entry["status"] == "retired":
        print(f"{entry['id']}: nothing changed; already retired")
        return 0
    convlib.update_entry_fields(entry["path"], {
        "status": "retired",
        "retired_reason": vaultlib.yaml_double_quote(options["reason"]),
        "updated": datetime.date.today().isoformat(),
    })
    print(f"retired: {entry['id']}")
    return 0


def run(args):
    if not args:
        return _error("expected 'list', 'show', 'mine', 'gate', 'enforce', "
                      "'add', 'seen', 'retire', '--for' or '--hook'")
    growth = {"add": _run_add, "seen": _run_seen, "retire": _run_retire}
    if args[0] in growth:
        try:
            return growth[args[0]](args[1:])
        except (OSError, UnicodeError, ValueError) as exc:
            return _error(str(exc))
    if args[0] == "--for":
        return _run_for(args[1:])
    if args[0] == "--hook":
        return _run_hook(args[1:])
    subcommand, rest = args[0], args[1:]
    if subcommand == "list":
        return _run_list(rest)
    if subcommand == "show":
        return _run_show(rest)
    if subcommand == "mine":
        return _run_mine(rest)
    if subcommand == "gate":
        return _run_gate(rest)
    if subcommand == "enforce":
        return _run_enforce(rest)
    return _error(f"unknown subcommand {subcommand!r}")
