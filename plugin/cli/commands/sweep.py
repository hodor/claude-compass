"""`compass sweep` - move completed tasks out of active.md (ADR-014).

active.md is hot-path: every agent turn re-pays its tokens, so a done task
line is a permanent tax once nobody removes it. The sweep is the mechanical
remover: a top-level `- [x]` item whose block has no unchecked descendant
leaves active.md, and a section that holds a done item and no open task on any
line moves wholesale - heading, prose and all - so initiative context survives
in the record. An open task is an unchecked box under any list marker, at any
indent, quoted or not, and a task's descendants include what follows a
wrapped line of its text.
Everything reaped is appended verbatim to `archive/done.md` under a per-day
heading naming its source section; removal is relocation, never destruction.

Membership is never judged: checkbox state, indentation and headings are the
whole grammar. A box inside fenced code is text, never a task. Anything the
grammar cannot classify stays in place.

`compass sync` calls `sweep_active(apply=True)` on every run, which makes the
PostToolUse hook the guaranteed zero-token trigger. The standalone command
dry-runs by default; `--apply` performs the move. A move holds `tmp/sweep.lock`
from reading active.md to writing done.md, so runs started together move each
block once.
"""

import datetime
import itertools
import re
import sys

import vaultlib

ACTIVE_FILE = "active.md"
DONE_FILE = "archive/done.md"
LOCK_FILE = "tmp/sweep.lock"
LOCK_SECONDS = 10

TASK_LINE = re.compile(r"^- \[( |x|X)\] ")
OPEN_TASK = re.compile(r"^[\s>]*(?:[-*+]|\d+[.)])\s+\[ \](?:\s|$)")
QUOTE_PREFIX = re.compile(r"^[\s>]*>")
# A line at column 0 that starts a block of its own, so it never continues the
# text of the list item above it.
NEW_BLOCK = re.compile(r"^(?:(?:[-*+]|\d+[.)])(?:\s|$)|#|>|```|~~~)")

DONE_HEADER = """---
title: Done Log
summary: "completed tasks swept out of active.md by compass sweep, verbatim, newest day last"
---

# Done Log
"""


def _split_frontmatter(lines):
    """Return (frontmatter_lines, body_lines); frontmatter kept verbatim."""
    if lines and lines[0].strip() == "---":
        for i in range(1, len(lines)):
            if lines[i].rstrip() == "---":
                return lines[: i + 1], lines[i + 1 :]
    return [], lines


def _parse_sections(body):
    """Split body lines into [(heading_line_or_None, lines)] where the first
    tuple is the preamble (heading None). Fence state is tracked so a `##`
    inside a code block never opens a section."""
    sections = [(None, [])]
    fenced, _ = vaultlib.fence_mask(body)
    for line, in_fence in zip(body, fenced):
        if not in_fence and line.startswith("## "):
            sections.append((line, []))
            continue
        sections[-1][1].append(line)
    return sections


def open_task_lines(lines):
    """`(index, line)` of each line outside fenced code that is an open task.
    A fence opened in a quote ends where the quote ends."""
    fenced, _ = vaultlib.fence_mask(lines)
    for quoted, run in itertools.groupby(
        range(len(lines)),
        lambda i: not fenced[i] and lines[i].lstrip().startswith(">"),
    ):
        if not quoted:
            continue
        run = list(run)
        inner, _ = vaultlib.fence_mask([QUOTE_PREFIX.sub("", lines[i]) for i in run])
        for i, in_fence in zip(run, inner):
            fenced[i] = in_fence
    return [
        (i, line)
        for i, (line, in_fence) in enumerate(zip(lines, fenced))
        if not in_fence and OPEN_TASK.match(line)
    ]


def _fence_spans(lines):
    """`{start: (end, closed)}` for each fenced block in `lines`, `end`
    exclusive. A block that never closes runs to the last line."""
    fenced, _ = vaultlib.fence_mask(lines)
    spans = {}
    start = None
    for i, in_fence in enumerate(fenced):
        if not in_fence:
            continue
        if start is None:
            start = i
        closed = not vaultlib.fence_mask(lines[start : i + 1])[1]
        spans[start] = (i + 1, closed)
        if closed:
            start = None
    return spans


def _has_open_child_after_wrap(block, lines, end, open_at):
    """True when an open task indented under `block` follows its last line
    `end - 1` through wrapped text: unindented lines that directly continue the
    item's text."""
    after_blank = not block[-1].strip()
    for i in range(end, len(lines)):
        line = lines[i]
        if not line.strip():
            after_blank = True
            continue
        if not line.startswith((" ", "\t")):
            if after_blank or NEW_BLOCK.match(line):
                return False
        elif i in open_at:
            return True
        after_blank = False
    return False


def _parse_items(lines):
    """Split a section's lines into blocks: (kind, lines) where kind is
    `text`, `open`, or `done`. An item block is a top-level task line plus
    every following indented or blank line up to the next top-level line;
    trailing blank lines stay with the block. A fenced block is never split:
    one that opens indented under an item and closes belongs to it whole, and
    any other is `text` that ends the item before it. A `done` block has no
    open descendant."""
    blocks = []
    current = None  # (kind, lines) being accumulated for an item
    spans = _fence_spans(lines)

    def flush():
        nonlocal current
        if current:
            blocks.append(current)
            current = None

    i = 0
    while i < len(lines):
        line = lines[i]
        if i in spans:
            end, closed = spans[i]
            if current is not None and closed and line.startswith((" ", "\t")):
                current[1].extend(lines[i:end])
            else:
                flush()
                blocks.extend(("text", [fenced_line]) for fenced_line in lines[i:end])
            i = end
            continue
        i += 1
        match = TASK_LINE.match(line)
        if match:
            flush()
            kind = "open" if match.group(1) == " " else "done"
            current = (kind, [line])
            continue
        if current is not None and (line.startswith((" ", "\t")) or not line.strip()):
            current[1].append(line)
            continue
        flush()
        blocks.append(("text", [line]))
    flush()

    # A checked parent with an unchecked descendant is not done.
    open_at = {i for i, _ in open_task_lines(lines)}
    resolved = []
    end = 0
    for kind, block in blocks:
        start, end = end, end + len(block)
        if kind == "done" and (
            not open_at.isdisjoint(range(start, end))
            or _has_open_child_after_wrap(block, lines, end, open_at)
        ):
            kind = "open"
        resolved.append((kind, block))
    return resolved


def _rstrip_blanks(lines):
    out = list(lines)
    while out and not out[-1].strip():
        out.pop()
    return out


def collect(vault_root):
    """Parse active.md and return (frontmatter, sections) where each section
    is a dict: heading (None for preamble), blocks, all_done (holds a done
    item block, no open task line and no fence left unclosed)."""
    path = vault_root / ACTIVE_FILE
    if not path.is_file():
        return None, []
    lines = vaultlib.read_vault_text(path).split("\n")
    front, body = _split_frontmatter(lines)
    sections = []
    for heading, sec_lines in _parse_sections(body):
        blocks = _parse_items(sec_lines)
        sections.append(
            {
                "heading": heading,
                "blocks": blocks,
                "all_done": any(kind == "done" for kind, _ in blocks)
                and not open_task_lines(sec_lines)
                # An unclosed fence hides whether the lines after it are tasks.
                and not vaultlib.fence_mask(sec_lines)[1]
                # The preamble is never moved wholesale: it holds the H1.
                and heading is not None,
            }
        )
    return front, sections


def sweep_active(vault_root, apply=True, today=None):
    """Reap done items (and fully-done sections) from active.md into
    archive/done.md. Returns {"items", "sections", "moved"} where moved is a
    list of human-readable descriptions. `apply=False` reports only."""
    report = _sweep(vault_root, False, today)
    if not apply or not report["moved"]:
        return report
    import reviewserve  # loaded only by a run that has blocks to move
    with reviewserve.hold_file_lock(vault_root / LOCK_FILE, LOCK_SECONDS):
        return _sweep(vault_root, True, today)


def _sweep(vault_root, apply, today):
    """One pass of `sweep_active` over active.md as it is on disk."""
    today = today or datetime.date.today().isoformat()
    front, sections = collect(vault_root)
    if front is None and not sections:
        return {"items": 0, "sections": 0, "moved": []}

    kept = []
    archived = []  # (source_heading_text, lines) chunks for done.md
    items = swept_sections = 0
    moved = []

    for sec in sections:
        title = (sec["heading"] or "## (preamble)")[3:].strip()
        if sec["all_done"]:
            chunk = [sec["heading"].replace("##", "###", 1)]
            for _, block in sec["blocks"]:
                chunk.extend(block)
            archived.append(_rstrip_blanks(chunk))
            swept_sections += 1
            moved.append(f'section "{title}" (whole)')
            continue
        sec_kept = [sec["heading"]] if sec["heading"] else []
        sec_moved = []
        for kind, block in sec["blocks"]:
            if kind == "done":
                sec_moved.extend(_rstrip_blanks(block))
                items += 1
            else:
                sec_kept.extend(block)
        kept.extend(sec_kept)
        if sec_moved:
            archived.append([f"### {title}"] + sec_moved)
            moved.append(f'{sum(1 for k, _ in sec["blocks"] if k == "done")} item(s) from "{title}"')

    report = {"items": items, "sections": swept_sections, "moved": moved}
    if not archived or not apply:
        return report

    active_text = "\n".join(front + _rstrip_blanks(kept)) + "\n"
    vaultlib.write_text_lf(vault_root / ACTIVE_FILE, active_text)

    done_path = vault_root / DONE_FILE
    done_path.parent.mkdir(parents=True, exist_ok=True)
    done_text = vaultlib.read_vault_text(done_path) if done_path.is_file() else DONE_HEADER
    day_heading = f"## {today}"
    day_headings = [l for l in done_text.split("\n") if l.startswith("## ")]
    parts = [done_text.rstrip("\n")]
    if not day_headings or day_headings[-1] != day_heading:
        parts.append("\n" + day_heading)
    for chunk in archived:
        parts.append("\n" + "\n".join(chunk))
    vaultlib.write_text_lf(done_path, "\n".join(parts) + "\n")
    return report


def run(args):
    apply = "--apply" in args
    vault_root = vaultlib.find_vault_root()
    report = sweep_active(vault_root, apply=apply)
    verb = "swept" if apply else "would sweep"
    if not report["moved"]:
        sys.stdout.write("compass sweep: active.md is clean, nothing to sweep\n")
        return 0
    for desc in report["moved"]:
        sys.stdout.write(f"{verb}: {desc}\n")
    sys.stdout.write(
        f"compass sweep: {verb} {report['items']} item(s), "
        f"{report['sections']} whole section(s) -> {DONE_FILE}\n"
    )
    return 0
