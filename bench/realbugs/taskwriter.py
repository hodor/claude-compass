"""The real-bug task writer: pool issues become Compass tasks, fix never shown.

`write` rewrites each pool row as one Compass task file: frontmatter naming
the issue, the arm label fixed at construction and the writer model, a task
line in the planner's format, the issue's own text with its reproduction
steps and error text kept, acceptance criteria, and verification bullets.
The row's fix patch, its reproduction test and every later commit never
enter the task file, the prompt or the reply, because every surface below is
built from a whitelist of pool fields: the issue id, the repository and the
problem statement. The failing-report variant arm drops one named cue class
from the issue text.

    python bench/realbugs/taskwriter.py write --pool POOL --out DIR \\
        [--writer-model MODEL] [--drop-cue {error,reproduction}] [--live]

- The complete arm (no --drop-cue) keeps the issue text whole. The
  cue-removed arm removes the named cue's section from the issue text, and
  the label written into the file is `complete`, or `cue-removed: <cue>`.
  The label is fixed at construction, before any run record exists, and no
  agent's own clarity rating ever decides it.
- The writer model is recorded per task from --writer-model. Without --live
  the task text is assembled mechanically and the file says so
  (`writer_kind: template`). With --live the acceptance criteria and the
  task description are asked of an outside writer session through the
  headless launcher in `bench/overhead/launch.py` on the named model; the
  file then records `writer_kind: live`. A live session that does not end
  done fails the run: a task is never silently written without its writer.
  Sending this writer itself to a cheaper model family is the build flow's
  dispatcher, not this file.
- `writer_prompt` returns the exact text the outside writer receives, so the
  no-leak rule is checkable on the prompt itself, not only on the files.
"""

import argparse
import json
import re
import sys
from pathlib import Path

_OVERHEAD_DIR = Path(__file__).resolve().parent.parent / "overhead"
_REALBUGS_DIR = Path(__file__).resolve().parent
# The overhead folder holds its own `sandbox.py`; the real-bug folder goes
# first on the path so `import sandbox` resolves to the real-bug sandbox.
for _directory in (_OVERHEAD_DIR, _REALBUGS_DIR):
    while str(_directory) in sys.path:
        sys.path.remove(str(_directory))
    sys.path.insert(0, str(_directory))

import launch  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

# The writer is volume work, not the measured checker, so its default is the
# shipped sonnet tier; a run names another model through --writer-model.
DEFAULT_WRITER_MODEL = "claude-sonnet-5-5"

# Seconds one outside writer session may run before the batch moves on.
WRITER_TIMEOUT = 600

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]")

# The cue classes the variant arm can drop and the section headings that mark
# each class in an issue. Matching is exact after the line loses its markdown
# markers, a trailing colon and inline emphasis, and the whole line must
# match, so prose that merely starts with the word is never cut away with the
# section.
CUE_HEADINGS = {
    "reproduction": (
        "reproduction steps",
        "steps to reproduce",
        "steps to reproduce the issue",
        "how to reproduce",
        "to reproduce",
        "reproduce",
        "repro steps",
        "reproduction",
    ),
    "error": (
        "error text",
        "error message",
        "error output",
        "actual error",
        "stack trace",
        "stacktrace",
        "traceback",
        "exception",
        "errors",
        "error",
    ),
}

# The task line, acceptance criteria and bullets the template arm writes.
# None of them names the fix: they restate what the issue itself asks for,
# which is all a blind task may claim.
TEMPLATE_DESCRIPTION = "deliver what the issue below asks for"

_TEMPLATE_CRITERIA = {
    "reproduction": (
        "- The reported defect no longer reproduces: the issue's reproduction steps end with the "
        "expected behavior, not the failure the issue reports."
    ),
    "error": "- The reported error no longer occurs in the scenario the issue describes.",
    "scope": "- Behavior the issue does not describe is unchanged.",
}

_TEMPLATE_VERIFICATION = {
    "reproduction": (
        "- The issue's reproduction steps run to completion without the reported failure."
    ),
    "error": "- The reported error no longer occurs in the issue's scenario.",
    "suite": "- The repository's existing test suite still passes.",
}

_MANUAL_VERIFICATION = (
    "- A human confirms the issue's reported scenario now behaves as the issue describes, "
    "with nothing unrelated changed."
)


class WriterError(Exception):
    """The task write failed; the message says why."""


def _read_pool(pool_path):
    """The pool rows, one JSON object per line; blank lines are skipped.

    The manifest is decoded strictly: bytes that are not UTF-8 fail the
    write with a named WriterError, never a silent U+FFFD replacement, so a
    corrupted manifest cannot become tasks full of replacement characters.
    """
    path = Path(pool_path)
    if not path.is_file():
        raise WriterError(f"the pool {path} cannot be read")
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise WriterError(f"the pool {path} cannot be read: {error}") from error
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise WriterError(f"the pool {path} is not UTF-8: {error}") from error
    rows = []
    for number, line in enumerate(text.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError as error:
            raise WriterError(f"the pool row {number} is not JSON: {error}") from error
        if not isinstance(row, dict):
            raise WriterError(f"the pool row {number} is not a JSON object")
        rows.append(row)
    return rows


def _row_id(row, number):
    """The row's instance id, which names its task file."""
    instance_id = row.get("instance_id")
    if not isinstance(instance_id, str) or not instance_id.strip():
        raise WriterError(f"the pool row {number} lacks an instance_id")
    return instance_id.strip()


def _row_field(row, number, field):
    """The row's non-empty string value for `field`, or fail naming the row.

    The pool manifest promises these fields, and the siblings fail loudly on
    a row that lacks them, so a task is never written with an empty
    repository name in its line.
    """
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise WriterError(f"the pool row {number} lacks {field!r}")
    return value.strip()


def _row_problem(row, number):
    """The row's problem statement: a string, which may be empty."""
    value = row.get("problem_statement")
    if not isinstance(value, str):
        raise WriterError(f"the pool row {number} lacks a problem_statement")
    return value


def _safe_name(name):
    """The instance id as a file name, characters outside [A-Za-z0-9._-] replaced."""
    safe = SAFE_NAME.sub("-", str(name))
    return safe or "task"


def _heading_cue(line):
    """The cue class a line names, or None when it is not a section heading.

    A heading is a line whose text, after leading markdown heading markers,
    a trailing colon and inline emphasis are stripped, equals one of the
    known heading phrases. The colon may sit inside or outside the emphasis
    markers, so each is stripped in either order. The whole line must match,
    so a paragraph that begins with the word is not mistaken for the start
    of a section.
    """
    text = re.sub(r"^(?:#{1,6}\s+)?", "", line.strip()).strip()
    if text.endswith(":"):
        text = text[:-1].strip()
    if text.startswith("**") and text.endswith("**") and len(text) > 4:
        text = text[2:-2].strip()
    elif text.startswith("*") and text.endswith("*") and len(text) > 2:
        text = text[1:-1].strip()
    if text.endswith(":"):
        text = text[:-1].strip()
    key = text.lower()
    for cue, phrases in CUE_HEADINGS.items():
        if key in phrases:
            return cue
    return None


def remove_cue(text, cue):
    """The issue text with the `cue` class's section removed.

    A section runs from its heading line to the next heading line of any
    class, or the end of the text. Sections of the other class stay, headings
    included, and text with no section of the named class comes back
    unchanged. The variant arm removes a whole cue class, never an
    occurrence of a marker string, so text outside the section is untouched.
    """
    if cue not in CUE_HEADINGS:
        raise WriterError(f"{cue!r} is not a cue class; choose {sorted(CUE_HEADINGS)}")
    kept = []
    dropping = False
    for line in str(text).split("\n"):
        found = _heading_cue(line)
        if found is not None:
            dropping = found == cue
        if not dropping:
            kept.append(line)
    return "\n".join(kept).strip("\n")


def _arm_label(drop_cue):
    """`complete`, or `cue-removed: <cue>` for the variant arm."""
    return "complete" if drop_cue is None else "cue-removed: " + drop_cue


def _issue_text(row, drop_cue):
    """The issue's own text, with the named cue section removed in the variant arm."""
    text = str(row.get("problem_statement") or "")
    if drop_cue is not None:
        text = remove_cue(text, drop_cue)
    return text


def _template_criteria(drop_cue):
    """The acceptance criteria the template arm writes, cue-aware."""
    criteria = []
    if drop_cue != "reproduction":
        criteria.append(_TEMPLATE_CRITERIA["reproduction"])
    if drop_cue != "error":
        criteria.append(_TEMPLATE_CRITERIA["error"])
    criteria.append(_TEMPLATE_CRITERIA["scope"])
    return "\n".join(criteria)


def _template_verification(drop_cue):
    """The automated-verification bullets the template arm writes, cue-aware."""
    bullets = []
    if drop_cue != "reproduction":
        bullets.append(_TEMPLATE_VERIFICATION["reproduction"])
    if drop_cue != "error":
        bullets.append(_TEMPLATE_VERIFICATION["error"])
    bullets.append(_TEMPLATE_VERIFICATION["suite"])
    return "\n".join(bullets)


def writer_prompt(row, drop_cue=None):
    """The exact text an outside writer model receives for one pool row.

    Built from the whitelisted fields only: the issue id, the repository and
    the problem statement with the named cue section removed. The fix patch,
    the reproduction test and any later-commit field are never read here, so
    they cannot enter the prompt by construction, and the cue-removed arm's
    prompt lacks the dropped cue, so the writer cannot hand it back in the
    acceptance criteria it drafts.
    """
    instance_id = row.get("instance_id")
    repo = row.get("repo")
    return (
        "You rewrite one real bug report as the body of a Compass task file. "
        "Read the issue below and reply with exactly two parts.\n"
        "\n"
        "Task: one line stating what the issue asks for, without naming how to fix it.\n"
        "Acceptance criteria: one bullet line per criterion, each a testable statement of "
        "when the task is done, derived only from the issue text below.\n"
        "\n"
        f"Issue {instance_id} from {repo} (arm {_arm_label(drop_cue)}):\n"
        "\n"
        f"{_issue_text(row, drop_cue)}\n"
        "\n"
        "Reply with the two parts and nothing else."
    )


def _plain_heading(text, phrase):
    """True when `text` is the phrase alone, case-insensitive, an optional
    trailing colon allowed. Emphasis-wrapped headings do not match: the
    prompt asked for plain headings, and a decorated reply's parts are not
    reliably nameable."""
    return re.fullmatch(re.escape(phrase) + r"\s*:?", text, flags=re.IGNORECASE) is not None


def _split_live_reply(reply):
    """(description, criteria) parsed from a live writer's reply.

    The prompt asks for a `Task:` line and an `Acceptance criteria:` block.
    The split lands on the first line that is a plain acceptance-criteria
    heading, so a task line that merely mentions the phrase keeps its whole
    text and the criteria start under the heading. When the reply carries no
    such heading, or the heading carries no criteria under it, the whole
    reply becomes the criteria section and the template description stays,
    so a live run is never blocked by a writer that reworded or decorated
    its headings.
    """
    text = reply.strip()
    description = TEMPLATE_DESCRIPTION
    criteria = text
    lines = text.splitlines()
    for index, line in enumerate(lines):
        if not _plain_heading(line.strip(), "acceptance criteria"):
            continue
        tail = "\n".join(lines[index + 1 :]).strip()
        if not tail:
            break
        head = "\n".join(lines[:index]).strip()
        first = head.splitlines()[0] if head else ""
        if first.lower().startswith("task:"):
            value = first[len("task:"):].strip()
            if value:
                description = value
        criteria = tail
        break
    return description, criteria


def _one_line(value):
    """The value with every whitespace run replaced by one hyphen, so a
    frontmatter field or task line built from it stays on one line."""
    return re.sub(r"\s+", "-", str(value))


def build_task(instance_id, repo, issue_text, writer_model, drop_cue=None, live_reply=None):
    """The UTF-8 text of one task file for the given pieces of one pool row.

    Frontmatter names the issue, the arm label fixed at construction, the
    writer model and whether a live writer or the template wrote the body.
    Every row field interpolated into the file is flattened to one line
    first, so no field can inject extra frontmatter or task lines. The body
    carries the task line in the planner's format, the issue's own text,
    acceptance criteria and verification bullets. The pool fields carrying
    the fix, its test or later commits never reach this function.
    """
    instance_id = _one_line(instance_id)
    repo = _one_line(repo or "")
    writer_model = _one_line(writer_model)
    label = _arm_label(drop_cue)
    if live_reply is None:
        kind = "template"
        description = TEMPLATE_DESCRIPTION
        criteria = _template_criteria(drop_cue)
    else:
        kind = "live"
        description, criteria = _split_live_reply(live_reply)
    frontmatter = (
        "---\n"
        f"instance_id: {instance_id}\n"
        f"label: {label}\n"
        f"writer_model: {writer_model}\n"
        f"writer_kind: {kind}\n"
        "---\n"
    )
    body = (
        f"- [ ] TASK-{instance_id}: {description} - complexity: M, depends_on: none, "
        f"files: [{repo}]\n"
        "\n"
        "## The issue\n"
        "\n"
        f"{issue_text}\n"
        "\n"
        "## Acceptance criteria\n"
        "\n"
        f"{criteria}\n"
        "\n"
        "## Automated verification\n"
        "\n"
        f"{_template_verification(drop_cue)}\n"
        "\n"
        "## Manual verification\n"
        "\n"
        f"{_MANUAL_VERIFICATION}\n"
    )
    return frontmatter + "\n" + body


def _live_rewrite(row, drop_cue, writer_model, out):
    """The reply of one outside writer session for `row`, or raise.

    The session runs through the headless launcher on the model the run
    named, with `writer_prompt` on its input, so the fix and its test never
    enter it. A session that does not end done, or ends with no reply, fails
    the run: a task is never silently written without its writer.
    """
    prompt = writer_prompt(row, drop_cue)
    result = launch.run_session(
        out,
        prompt,
        repo_root=REPO_ROOT,
        extra_args=["--model", writer_model],
        timeout=WRITER_TIMEOUT,
    )
    if result.status != launch.DONE:
        raise WriterError(
            f"the writer session for {row.get('instance_id')!r} exited {result.status}"
        )
    finals = [event for event in result.events if event.get("type") == "result"]
    reply = finals[-1].get("result") if finals else None
    if not isinstance(reply, str) or not reply.strip():
        raise WriterError(f"the writer session for {row.get('instance_id')!r} produced no reply")
    return reply.strip()


def write(pool_path, out_dir, writer_model, drop_cue=None, live=False):
    """Write one task file per pool row under `out_dir`; returns the counts."""
    rows = _read_pool(pool_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    used = set()
    written = 0
    for number, row in enumerate(rows, start=1):
        instance_id = _row_id(row, number)
        repo = _row_field(row, number, "repo")
        problem = _row_problem(row, number)
        live_reply = _live_rewrite(row, drop_cue, writer_model, out) if live else None
        name = _safe_name(instance_id)
        counter = number
        while name in used:
            counter += 1
            name = f"{_safe_name(instance_id)}-{counter}"
        used.add(name)
        path = out / (name + ".md")
        text = build_task(
            instance_id,
            repo,
            remove_cue(problem, drop_cue) if drop_cue is not None else problem,
            writer_model,
            drop_cue,
            live_reply,
        )
        try:
            path.write_text(text, encoding="utf-8", newline="\n")
        except UnicodeEncodeError as error:
            raise WriterError(
                f"the pool row {number} cannot be written as UTF-8: {error}"
            ) from error
        written += 1
    return {"read": len(rows), "written": written, "out": str(out)}


def _build_parser():
    parser = argparse.ArgumentParser(
        prog="taskwriter.py",
        description="Rewrite pool issues as blind Compass tasks, fix never shown.",
    )
    verbs = parser.add_subparsers(dest="verb", required=True)
    write_parser = verbs.add_parser("write", help="write one task file per pool row")
    write_parser.add_argument("--pool", required=True, help="pool JSONL written by pool.py")
    write_parser.add_argument("--out", required=True, help="directory the task files go into")
    write_parser.add_argument(
        "--writer-model",
        default=DEFAULT_WRITER_MODEL,
        help="the model recorded as the writer of each task (default: %(default)s)",
    )
    write_parser.add_argument(
        "--drop-cue",
        choices=sorted(CUE_HEADINGS),
        default=None,
        help="the cue class the failing-report variant arm drops; without it, the "
        "complete arm is written",
    )
    write_parser.add_argument(
        "--live",
        action="store_true",
        help="ask an outside writer session for each task's description and acceptance "
        "criteria instead of the template; a failed session fails the run",
    )
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    if args.verb == "write":
        try:
            counts = write(args.pool, args.out, args.writer_model, args.drop_cue, args.live)
        except (WriterError, OSError, launch.Refused) as error:
            print(f"taskwriter: {error}", file=sys.stderr)
            return 1
        kind = "live writer" if args.live else "template"
        print(
            f"taskwriter: wrote {counts['written']} tasks for {counts['read']} pool rows to "
            f"{counts['out']} (arm: {_arm_label(args.drop_cue)}, writer: {args.writer_model}, "
            f"{kind})"
        )
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
