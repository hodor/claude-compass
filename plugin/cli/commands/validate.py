"""`compass validate` - vault integrity check.

Reports two severities. Errors are things that break machine-readability (a
file with no frontmatter, or missing a core field title/type/status) and make
the command exit 1. A scanned file that is not UTF-8 is such an error too,
reported with its file. Convention entries add their own errors through
`convlib.check_store`: an unknown status or tier, a missing summary, an empty
paths list, or a duplicate id, each naming its file. Warnings are advisory
(dangling wikilinks, ambiguous wikilinks, unclassified root folders, missing
recommended fields, hot-path cap breaches, unreconciled sizing decisions) and
do not fail the command -
dangling links are valid stubs in an Obsidian vault. Wikilinks resolve through
`vaultlib.resolvable_names_map`, the same resolution `sync` emits against,
covering every markdown file in the vault including archive/ and custom type
dirs. A link name that maps to more than one file is flagged
`ambiguous_wikilink`; a root folder that is neither reserved, a marked unit,
nor a typed artifact dir is flagged `unclassified_root_folder` - reported for
the human, never guessed at. Every unit folder and folder spec on disk is
checked against `.compass/meta/sizing-log.yaml`: a `sizing_id`
absent from frontmatter is flagged `sizing_unrecorded`, and a `sizing_id`
present but naming no row in the log is flagged `sizing_orphaned_id` -
neither ever changes the exit code, since the vault predates the log and
every pre-existing shape starts out unrecorded. A block link
`[[doc#^id]]` whose target resolves to one file with no line ending in `^id`
is flagged `broken_block_link`. A lesson whose body (the text above its
`## Record (preserved)` section) runs past the 5-line cap is flagged
`lesson_body_over_cap`. An open task line in `archive/done.md` whose task
neither `active.md` nor `backlog.md` holds, and that the done log does not
also hold checked, is flagged `done_open_task`. When the newest row of the `compass drift` run log
names a report, one `drift_open` warning names that report.
"""

import re
import sys

import convlib
import decisionslib
import vaultlib
from commands import drift
from commands import lesson_check
from commands import sizing
from commands import sweep
from commands.hot_path import HOT_PATH_CAP, measure

# Missing one of these is an error - the artifact cannot be classified/indexed.
CORE_REQUIRED = ["title", "type", "status"]

# Full expected frontmatter per known type. Anything here beyond CORE_REQUIRED
# is recommended: missing it is a warning, not an error.
# `summary` is expected on every type: the root index renders it as the
# artifact's one-line description, so an artifact without one leaves that line
# as the only copy of its description and the index can never be shortened
# without losing it.
EXPECTED_FIELDS = {
    "spec": ["title", "type", "status", "area", "tags", "created", "updated", "summary"],
    "plan": ["title", "type", "status", "area", "tags", "created", "updated", "depends_on", "summary"],
    "research": ["title", "type", "status", "area", "tags", "created", "updated", "summary"],
    "decision": ["title", "type", "status", "confidence", "area", "tags", "created", "updated", "summary"],
    "lesson": ["title", "type", "status", "category", "area", "tags", "created", "updated", "score", "summary"],
    "handoff": ["title", "type", "status", "area", "tags", "created", "updated", "summary"],
    "loop": ["title", "type", "status", "area", "tags", "created", "updated", "summary"],
    "domain": ["title", "type", "status", "tags", "created", "updated", "summary"],
}

# Direct-children ceiling for taxonomy-governed folders (the type dirs
# specs/, research/, decisions/, and lessons/, and every domain folder
# inside them - lessons and ADRs taxonomize like everything else, SPEC-022
# D-12). Past it, validate suggests a split; the number is a tunable
# default, and exempt dirs (plans/ mirror their specs; handoffs/ and prs/
# are chronological) never warn so the suggestion stays meaningful.
FOLDER_CEILING = 12
CEILING_GOVERNED_DIRS = ("specs", "research", "decisions", "lessons")

SPECIAL_TARGETS = {"active", "backlog", "index", "vision"}
# Top-level vault files whose own wikilinks are validated. A stale index entry
# (a link to a deleted artifact) surfaces here, since sync is append-only for
# index.md and cannot remove it.
TOP_LEVEL_FILES = ["index.md", "active.md", "backlog.md", "vision.md"]
INDEX_LINE_CAP = 250

WIKILINK = re.compile(r"\[\[([^\]]+)\]\]")
INLINE_CODE = re.compile(r"`[^`]*`")
# The block id a link suffix names: `#^id`, with an optional alias after it.
BLOCK_LINK_SUFFIX = re.compile(r"^#\^([A-Za-z0-9-]+)")


def _check_links(rel, text, resolve, warnings, attachments=frozenset(), vault_root=None):
    """Append a warning for each wikilink in `text` that does not resolve to
    exactly one file: `broken_wikilink` when the name maps to nothing,
    `ambiguous_wikilink` (with every matching path listed) when it maps to
    more than one. A name in `attachments` (`vaultlib.attachment_names`)
    reaches an image, canvas or base and resolves. Other resolution goes
    through `vaultlib.resolve_link` - exact name first, then the
    unique-prefix glob `rules/wikilinks.md` documents - over
    `vaultlib.resolvable_names_map` output, the same resolution `sync` emits
    links against. With `vault_root` given, a link of the form
    `[[target#^id]]` that resolves to one file also warns
    `broken_block_link` when that file has no line ending in `^id`."""
    block_ids = {}
    for lineno, target, suffix in _wikilinks_in(text):
        if target in SPECIAL_TARGETS or target in attachments:
            continue
        paths = vaultlib.resolve_link(resolve, target)
        if not paths:
            warnings.append(f"broken_wikilink: {rel}:{lineno}: [[{target}]]")
        elif len(paths) > 1:
            listed = ", ".join(sorted(paths))
            warnings.append(f"ambiguous_wikilink: {rel}:{lineno}: [[{target}]] -> {listed}")
        elif vault_root is not None:
            block = BLOCK_LINK_SUFFIX.match(suffix)
            if not block:
                continue
            if paths[0] not in block_ids:
                block_ids[paths[0]] = _block_ids_in(
                    vaultlib.read_vault_text(vault_root / paths[0]))
            if block.group(1) not in block_ids[paths[0]]:
                warnings.append(
                    f"broken_block_link: {rel}:{lineno}: [[{target}#^{block.group(1)}]] "
                    f"- {paths[0]} has no line ending in ^{block.group(1)}"
                )


def _block_ids_in(text):
    """The set of block ids a document carries: ids ending a line outside
    fenced code, where Obsidian reads them."""
    lines = text.split("\n")
    fenced, _ = vaultlib.fence_mask(lines)
    ids = set()
    for line, in_fence in zip(lines, fenced):
        if in_fence:
            continue
        match = decisionslib.BLOCK_ID_AT_END.search(line)
        if match:
            ids.add(match.group(1))
    return ids


def _wikilinks_in(text):
    """Yield (line_number, target, suffix) for wikilinks outside code
    blocks/spans; `suffix` is the `#heading` / `^id` / `|alias` tail."""
    lines = text.splitlines()
    fenced, _ = vaultlib.fence_mask(lines)
    for lineno, (line, in_fence) in enumerate(zip(lines, fenced), start=1):
        if in_fence:
            continue
        cleaned = INLINE_CODE.sub("", line)
        for match in WIKILINK.finditer(cleaned):
            target, suffix = vaultlib.split_link(match.group(1))
            if target:
                yield lineno, target, suffix


def _check_sizing_id(name, path, known_ids, warnings):
    """Append a `sizing_unrecorded` or `sizing_orphaned_id` warning for one
    unit folder or folder spec, or nothing when its `sizing_id` resolves in
    `known_ids`. `name` is the artifact's wikilink identity; `path` is its
    own `index.md`. A frontmatter parse error is skipped rather than
    warned on here - a broken artifact is already reported once, as
    `frontmatter_error`, by `check_vault`'s main loop."""
    try:
        data, error = vaultlib.parse_frontmatter(path)
    except (OSError, UnicodeDecodeError):
        return
    if error:
        return
    sizing_id = data.get("sizing_id")
    if not sizing_id:
        warnings.append(
            f"sizing_unrecorded: {name}: predates the sizing log, no "
            f"sizing_id recorded"
        )
    elif sizing_id not in known_ids:
        warnings.append(
            f"sizing_orphaned_id: {name}: sizing_id {sizing_id} names "
            f"no row in the sizing log"
        )


def _reconcile_sizing(vault_root, layout, records, warnings):
    """Warn about every unit folder and folder spec on disk whose shape
    change was never reconciled against `.compass/meta/sizing-log.yaml`:
    a `sizing_id` absent from frontmatter names a shape that
    predates the log, and a `sizing_id` present but naming no row in the log
    names an orphaned id - reported as two distinct warning classes so
    neither reading is mistaken for the other. A missing log file is not a
    crash: it parses as zero rows, so every id present is correctly reported
    orphaned and every id absent is correctly reported unrecorded. A folder
    spec that a *decision to stay flat* would have avoided is out of reach
    here - reconciliation only sees artifacts that already exist on disk.
    """
    log_path = sizing.log_path(vault_root)
    log_text = vaultlib.read_vault_text(log_path) if log_path.is_file() else ""
    rows, _skipped = sizing.parse_log(log_text)
    known_ids = {row["id"] for row in rows}

    for name in layout["units"]:
        _check_sizing_id(name, vault_root / name / "index.md", known_ids, warnings)
    for record in records:
        if record["kind"] == "folder-index":
            _check_sizing_id(record["name"], record["path"], known_ids, warnings)


def _check_loops_shape(vault_root, layout, warnings):
    """Warn about every entry under a `loops/` dir that is not a
    `LOOP-NNN-name/` folder holding an `index.md`: the scanner reads only
    those, so anything else under `loops/` is invisible to the vault."""
    bases = [vault_root / "loops"]
    for unit in layout["units"]:
        bases.append(vault_root / unit / "loops")
    for base in bases:
        if not base.is_dir():
            continue
        for entry in sorted(base.iterdir()):
            if entry.name.startswith("."):
                continue
            if (entry.is_dir() and vaultlib.LOOP_FOLDER.match(entry.name)
                    and (entry / "index.md").is_file()):
                continue
            rel = entry.relative_to(vault_root).as_posix()
            warnings.append(
                f"loop_misshapen: {rel}: not a LOOP-NNN-name/ folder holding "
                f"index.md - not scanned"
            )


def _taxonomy_checks(vault_root, records, warnings):
    """The taxonomy's standing suggestions: `folder_over_ceiling` when a
    governed folder's direct children pass the ceiling, `empty_scope` when
    a domain's Scope has no Class-here line, and `taxonomy_hints: N
    pending` naming every artifact whose author recorded placement doubt.
    Suggestions surface on every run so nothing waits on anyone's memory;
    all are warnings and never touch the exit code."""
    for root_name in CEILING_GOVERNED_DIRS:
        base = vault_root / root_name
        if not base.is_dir():
            continue
        # The type-dir root appears both as `base` and as its own
        # index.md's parent once it carries one; dedupe so each folder
        # warns at most once.
        candidates = list(dict.fromkeys(
            [base] + [p.parent for p in base.rglob("index.md")]
        ))
        for folder in candidates:
            children = [
                e for e in folder.iterdir()
                if e.name != "index.md" and not e.name.startswith(".")
                and (e.suffix == ".md" or e.is_dir())
            ]
            if len(children) > FOLDER_CEILING:
                rel = folder.relative_to(vault_root).as_posix()
                warnings.append(
                    f"folder_over_ceiling: {rel}: {len(children)} direct children "
                    f"(ceiling {FOLDER_CEILING}) - propose the grouping; the ceiling "
                    f"only triggers the proposal, domains form at their second member"
                )

    hints = []
    for record in records:
        data = record.get("_v_data")
        if data is None:
            try:
                data, error = vaultlib.parse_frontmatter(record["path"])
            except (OSError, UnicodeDecodeError):
                continue
            if error:
                continue
        if data.get("type") == "domain":
            body = record["path"].read_text(encoding="utf-8")
            if not any(l.startswith("Class here:") for l in body.splitlines()):
                rel = record["path"].relative_to(vault_root).as_posix()
                warnings.append(
                    f"empty_scope: {rel}: Scope has no Class-here line - a blank "
                    f"at the point of doubt reads as 'nothing belongs here'"
                )
        if data.get("taxonomy_hint"):
            hints.append(record["path"].stem if record["path"].name != "index.md"
                         else record["path"].parent.name)
    if hints:
        warnings.append(
            f"taxonomy_hints: {len(hints)} pending - {', '.join(sorted(hints))}"
        )


def _check_lesson_cap(rel, path, warnings):
    """Append a `lesson_body_over_cap` warning when the lesson at `path` has
    a body longer than `lesson_check.BODY_CAP` lines. The Record section is
    exempt, exactly as `compass lesson-check` counts."""
    _, error, after = lesson_check.split_lesson(vaultlib.read_vault_text(path))
    if error:
        return
    count = len(lesson_check.body_lines(after))
    if count > lesson_check.BODY_CAP:
        warnings.append(
            f"lesson_body_over_cap: {rel}: {count} lines (cap {lesson_check.BODY_CAP})")


def _check_drift_open(vault_root, warnings):
    """Append a `drift_open` warning when the latest `compass drift` run left
    a report; a later clean run clears it."""
    latest = drift.latest_open_report(vault_root)
    if latest:
        report, total = latest
        warnings.append(
            f"drift_open: {'/'.join(drift.DRIFT_DIR)}/{report}: {total} finding(s)")


# The lists that hold work still to be done.
OPEN_WORK_FILES = (sweep.ACTIVE_FILE, "backlog.md")
TASK_TEXT = re.compile(r"^[\s>]*(?:[-*+]|\d+[.)])\s+\[([ xX])\]\s+(.*)$")
TASK_ID = re.compile(r"\bTASK-\d+\b")


def _task_key(line):
    """What names the task on a task line: its first TASK-NNN id, else its text
    after the checkbox with whitespace collapsed. None for any other line."""
    found = TASK_TEXT.match(line)
    if not found:
        return None
    text = found.group(2)
    task_id = TASK_ID.search(text)
    return task_id.group() if task_id else " ".join(text.split()) or None


def _unfenced_lines(path):
    """The lines of the vault file `path` outside fenced code, none when the
    file is absent."""
    if not path.is_file():
        return []
    lines = vaultlib.read_vault_text(path).split("\n")
    fenced, _ = vaultlib.fence_mask(lines)
    return [line for line, in_fence in zip(lines, fenced) if not in_fence]


def _accounted_tasks(vault_root):
    """The keys of the tasks OPEN_WORK_FILES list and of those the done log
    holds checked."""
    keys = {
        _task_key(line)
        for name in OPEN_WORK_FILES
        for line in _unfenced_lines(vault_root / name)
    }
    for line in _unfenced_lines(vault_root / sweep.DONE_FILE):
        found = TASK_TEXT.match(line)
        if found and found.group(1) != " ":
            keys.add(_task_key(line))
    keys.discard(None)
    return keys


def _check_done_open_tasks(vault_root, warnings):
    """Append one `done_open_task` warning, naming the line, per open task line
    in the done log whose task is neither in the active list or the backlog nor
    checked in the done log."""
    path = vault_root / sweep.DONE_FILE
    if not path.is_file():
        return
    lines = vaultlib.read_vault_text(path).split("\n")
    accounted = _accounted_tasks(vault_root)
    for index, line in sweep.open_task_lines(lines):
        if _task_key(line) in accounted:
            continue
        warnings.append(
            f"done_open_task: {sweep.DONE_FILE}:{index + 1}: {line.strip()}")


def check_vault(vault_root):
    """Return (errors, warnings), each a list of human-readable strings."""
    errors, warnings = [], []
    records = vaultlib.scan_artifacts(vault_root)
    resolve = vaultlib.resolvable_names_map(vault_root)
    attachments = vaultlib.attachment_names(vault_root)
    layout = vaultlib.classify_root_dirs(vault_root)

    for name in layout["unclassified"]:
        warnings.append(
            f"unclassified_root_folder: {name}: holds markdown but is not a "
            f"reserved dir, has no 'type: unit' index.md marker, and has no "
            f"typed artifacts - not scanned"
        )

    for record in records:
        path = record["path"]
        rel = str(path.relative_to(vault_root)).replace("\\", "/")
        try:
            data, error = vaultlib.parse_frontmatter(path)
        except UnicodeDecodeError as exc:
            errors.append(f"frontmatter_error: {rel}: not UTF-8: {exc}")
            continue
        if error:
            errors.append(f"frontmatter_error: {rel}: {error}")
            continue
        for field in EXPECTED_FIELDS.get(data.get("type"), CORE_REQUIRED):
            if data.get(field) in (None, "", []):
                msg = f"frontmatter_missing_field: {rel}: {field}"
                (errors if field in CORE_REQUIRED else warnings).append(msg)

        _check_links(rel, path.read_text(encoding="utf-8"), resolve, warnings,
                     attachments, vault_root)
        if data.get("type") == "lesson":
            _check_lesson_cap(rel, path, warnings)

    for rel in TOP_LEVEL_FILES:
        path = vault_root / rel
        if not path.is_file():
            continue
        _check_links(rel, path.read_text(encoding="utf-8"), resolve, warnings,
                     attachments, vault_root)

    # Convention entry checks: every failure names its file, and a duplicate
    # id names both files sharing it.
    errors.extend(convlib.check_store(vault_root))

    index_path = vault_root / "index.md"
    if index_path.is_file():
        index_text = index_path.read_text(encoding="utf-8")
        if vaultlib.count_tokens(index_text) > HOT_PATH_CAP:
            warnings.append(f"cap_exceeded: index.md over {HOT_PATH_CAP} tokens")
        if len(index_text.splitlines()) > INDEX_LINE_CAP:
            warnings.append(f"cap_exceeded: index.md over {INDEX_LINE_CAP} lines")
    if measure(vault_root) > HOT_PATH_CAP:
        warnings.append(f"cap_exceeded: hot path over {HOT_PATH_CAP} tokens")

    _reconcile_sizing(vault_root, layout, records, warnings)
    _check_loops_shape(vault_root, layout, warnings)
    _taxonomy_checks(vault_root, records, warnings)
    _check_drift_open(vault_root, warnings)
    _check_done_open_tasks(vault_root, warnings)

    _, active_sections = sweep.collect(vault_root)
    lingering = sum(
        1
        for sec in active_sections
        for kind, _ in sec["blocks"]
        if kind == "done"
    )
    if lingering:
        warnings.append(
            f"active_done: {lingering} completed task(s) still in active.md "
            f"- compass sync sweeps them to archive/done.md"
        )

    return errors, warnings


# A finding as `check_vault` returns it: `<code>: <details>`.
FINDING = re.compile(r"^([a-z]+(?:_[a-z]+)+): (.*)$", re.DOTALL)


def _split_location(details):
    """Split `details` at its first `: ` into (location, remainder); a
    details string with no `: ` is all location."""
    location, sep, rest = details.partition(": ")
    return location, rest if sep else ""


def _link_sentence(details):
    location, rest = _split_location(details)
    target = f" to {rest}" if rest else ""
    return f"{location}: a link{target} points to a document that does not exist."


def _ambiguous_sentence(details):
    location, rest = _split_location(details)
    link, _, matches = rest.partition(" -> ")
    named = f" {link}" if link else ""
    listed = f" ({matches})" if matches else ""
    return (f"{location}: the link{named} could mean more than one document{listed}; "
            f"write the longer form.")


def _unreadable_sentence(details):
    location, rest = _split_location(details)
    why = f": {rest.rstrip('.')}" if rest else ""
    return f"{location}: the properties at the top of this document cannot be read{why}."


def _missing_property_sentence(details):
    location, rest = _split_location(details)
    which = f" {rest}" if rest else ""
    return f"{location}: the document lacks the property{which} its type needs."


def _size_limit_sentence(details):
    named = details.replace("hot path", "start-here files")
    return f"The start-here files are over their size limit: {named}."


def _active_done_sentence(details):
    count = re.match(r"(\d+) ", details)
    if count:
        return (f"Finished tasks are still in the active list ({count.group(1)} of "
                f"them); compass sync moves them to the done list.")
    return (f"{details}: finished tasks are still in the active list; compass sync "
            f"moves them to the done list.")


def _done_open_task_sentence(details):
    location, rest = _split_location(details)
    which = f": {rest}" if rest else ""
    return (f"{location}: the done list holds a task that is still open{which}; "
            f"copy it to the active list if the work is still wanted.")


def _unrecorded_shape_sentence(details):
    location, _ = _split_location(details)
    return f"{location}: this folder was made before the shape record existed."


def _orphaned_shape_sentence(details):
    location, rest = _split_location(details)
    named = re.match(r"sizing_id (\S+)", rest)
    which = f" ({named.group(1)})" if named else ""
    return f"{location}: this document names a shape record{which} that is missing."


def _over_ceiling_sentence(details):
    location, rest = _split_location(details)
    counts = re.match(r"(\d+) direct children \(ceiling (\d+)\)", rest)
    held = (f"holds {counts.group(1)} items, more than the {counts.group(2)} that read easily"
            if counts else "holds more items than read easily")
    return f"{location}: this folder {held}; Compass will propose topic folders."


def _empty_scope_sentence(details):
    location, _ = _split_location(details)
    return f"{location}: a topic folder says nothing about what belongs in it."


def _filing_hints_sentence(details):
    counts = re.match(r"(\d+) pending(?: - (.*))?$", details)
    if not counts:
        return f"{details}: some documents carry filing hints waiting for a decision."
    names = f": {counts.group(2)}" if counts.group(2) else ""
    return (f"{counts.group(1)} documents carry filing hints waiting for a "
            f"decision{names}.")


def _unmarked_folder_sentence(details):
    location, _ = _split_location(details)
    return (f"{location}: this top-level folder holds notes but is not marked as a "
            f"workstream folder; Compass skips it.")


def _misshapen_loop_sentence(details):
    location, _ = _split_location(details)
    return (f"{location}: this loop folder is not laid out as a LOOP-NNN-name folder "
            f"holding index.md; Compass skips it.")


def _block_link_sentence(details):
    location, rest = _split_location(details)
    link, _, why = rest.partition(" - ")
    named = f" {link}" if link else ""
    reason = f": {why}" if why else ""
    return f"{location}: the link{named} points to a marked line that is missing{reason}."


def _lesson_cap_sentence(details):
    location, rest = _split_location(details)
    counts = re.match(r"(\d+) lines \(cap (\d+)\)", rest)
    held = (f"runs {counts.group(1)} lines, past the {counts.group(2)} a lesson may keep"
            if counts else "runs past the lines a lesson may keep")
    return (f"{location}: the guidance text of this lesson {held}; move the extra "
            f"lines under its preserved record.")


def _drift_open_sentence(details):
    location, rest = _split_location(details)
    count = re.match(r"(\d+) ", rest)
    found = f"{count.group(1)} place(s)" if count else "places"
    return (f"{location}: the last drift check found {found} where text no longer "
            f"matches the file or code it describes; read this report and fix them.")


def _convention_entry_sentence(details):
    location, rest = _split_location(details)
    why = f": {rest}" if rest else ""
    return f"{location}: a convention entry cannot be read{why}."


def _duplicate_convention_sentence(details):
    conv_id, _, names = details.partition(": ")
    return f"{names}: two convention files share the id {conv_id}."


# Each known code maps to a function turning its details into the sentence a
# person reads. The sentence leads with the location; `plain_finding` appends
# the code in brackets.
PLAIN_SENTENCES = {
    "broken_wikilink": _link_sentence,
    "ambiguous_wikilink": _ambiguous_sentence,
    "frontmatter_error": _unreadable_sentence,
    "frontmatter_missing_field": _missing_property_sentence,
    "cap_exceeded": _size_limit_sentence,
    "active_done": _active_done_sentence,
    "done_open_task": _done_open_task_sentence,
    "sizing_unrecorded": _unrecorded_shape_sentence,
    "sizing_orphaned_id": _orphaned_shape_sentence,
    "folder_over_ceiling": _over_ceiling_sentence,
    "empty_scope": _empty_scope_sentence,
    "taxonomy_hints": _filing_hints_sentence,
    "unclassified_root_folder": _unmarked_folder_sentence,
    "loop_misshapen": _misshapen_loop_sentence,
    "broken_block_link": _block_link_sentence,
    "lesson_body_over_cap": _lesson_cap_sentence,
    "drift_open": _drift_open_sentence,
    "convention_error": _convention_entry_sentence,
    "duplicate_convention_id": _duplicate_convention_sentence,
}


def plain_finding(finding):
    """The text a person reads for one `check_vault` finding: a sentence that
    names the location and ends with the code in brackets, so searches still
    find the code. A finding whose code is not in `PLAIN_SENTENCES` (an exact
    match, never a prefix) comes back unchanged."""
    match = FINDING.match(finding)
    if not match or match.group(1) not in PLAIN_SENTENCES:
        return finding
    code, details = match.groups()
    return f"{PLAIN_SENTENCES[code](details)} ({code})"


def run(args):
    errors, warnings = check_vault(vaultlib.find_vault_root())
    if not errors and not warnings:
        sys.stdout.write("compass validate: clean\n")
        return 0
    sys.stderr.write(f"compass validate: {len(errors)} error(s), {len(warnings)} warning(s)\n")
    for finding in errors:
        sys.stderr.write(f"  ERROR   {plain_finding(finding)}\n")
    for finding in warnings:
        sys.stderr.write(f"  warning {plain_finding(finding)}\n")
    return 1 if errors else 0
