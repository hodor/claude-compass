"""compass CLI entry point: argument dispatch and exit-code policy.

The hook runtime invokes `compass sync` in the path of the user's vault write.
A command hook that exits 2 *blocks that write*, so this module guarantees the
process never exits 2: argparse's own error exit is clamped, the exit helpers
clamp, and the dispatch catch-all returns 1 on any exception.
"""

import argparse
import errno
import os
import sys

EXIT_OK = 0
EXIT_ERROR = 1

# Error numbers a write to stdout reports when its reader is gone. A POSIX
# pipe raises EPIPE (BrokenPipeError); a Windows pipe raises EINVAL instead.
_READER_GONE_ERRNOS = (errno.EINVAL, errno.EPIPE)

# (name, help) for every subcommand. Handlers live in `commands/<name>.py`
# and expose `run(args)`; a command whose module is absent reports
# not-implemented rather than crashing.
COMMAND_SPECS = [
    ("guard", "Automatic step before a tool runs: deny a tool call that would delete or discard "
              "(Bash rm/git discard, a Write that empties or guts, a blanking Edit)."),
    ("sync", "Regenerate index.md + tag-index.yaml, move done tasks from active.md to the done list, check size limits, clean tmp logs. Automatic-step entry point."),
    ("sweep", "Move finished tasks from active.md to the done list (archive/done.md), whole sections when fully done (dry-run; --apply to write)."),
    ("self-update", "Refresh this project's Compass install from its recorded source; sha-gated, throttled, silent unless it updated. SessionStart automatic-step entry point."),
    ("validate", "Check links, properties, and the start-here size limit. Non-zero exit on any defect."),
    ("drift", "Check vault code references, index lines and catalog rows against git and the files they describe; write a dated report of what no longer matches."),
    ("fix-frontmatter", "Add missing properties / core fields to artifacts (dry-run; --apply to write)."),
    ("with-tmp", "Run a command with a temp folder of the project, removed when it ends."),
    ("next-num", "Print the next local artifact number for a type."),
    ("usage", "Report the per-command invocation record: run by judgment, run by an automatic step, and commands you have not run; `usage tokens` reports where your Claude Code tokens and cost went, by part of Compass; `usage trial` runs your own tasks with and without Compass and compares them."),
    ("graph", "orphans | hubs [--top N] | impact <name> [--depth N] - link-graph queries computed from the markdown at invocation, every answer naming its edges."),
    ("overlay", "List or re-apply local additions from .compass/meta/local/ onto shipped agents, rules, and skills (list-only; --apply to write)."),
    ("tree", "Render every artifact under every type dir and workstream folder with its summary, indented by depth - the whole vault at a glance, computed at invocation."),
    ("canvas", "Draw the spec tree as a board in Obsidian (.compass/specs.canvas): one card per spec and a line from each folder spec to its parts; running it again keeps your card positions."),
    ("hot-path", "Print the estimated token size of the start-here files (file size, not a session measure) against the limit."),
    ("promote", "Turn a spec file into a folder and rewrite inbound links (dry-run; --apply to write)."),
    ("demote", "Turn a childless spec folder back into a file, the inverse of promote (dry-run; --apply to write)."),
    ("unit-check", "Report workstreams that could get their own folder: 3+ kinds of document tied to one spec via depends_on."),
    ("make-domain", "Create a topic folder with its index.md saying what belongs in it, inside a type dir, at any depth; --undo removes an empty one after archiving its scope text; --rename <old> <new> renames one and rewrites its links (dry-run; --apply to write)."),
    ("make-unit", "Create a workstream folder, optionally git-moving named artifacts into it and rewriting the root index; --undo reverses it (dry-run; --apply to write)."),
    ("move", "Git-move artifacts into a topic folder or back to a type-dir root, rewriting inbound path-qualified links vault-wide (dry-run; --apply to write)."),
    ("idea", "add | status | find | import - file an idea in his words, change its status with a dated history line, look one up by id, text or shared words, or import a hand-made table grouped by category headings (add, status and import are dry-run; --apply to write)."),
    ("placement", "Report where an artifact could sit in its type dir's taxonomy: candidate parents, pairs, topic folders, redirects and hint paths, each with its evidence; --hints reports every pending filing hint (read-only)."),
    ("touched", "Record a working-set marker for the start-here size check."),
    ("admit-check", "Exit 0/1 for whether a spec may join the start-here files."),
    ("capture-bug", "Record a Compass bug in this project, once, with a count; --developer on|off sets this machine's developer switch after a typed yes, and with it on --inbox lists the bugs of every project."),
    ("file-bugs", "File captured Compass bugs as deduplicated GitHub issues (dry-run; --apply to create)."),
    ("resolve-model", "Print an agent's resolved model and effort (result on stdout, warnings on stderr)."),
    ("models", "Print the full resolved model/effort roster with the winning source per agent."),
    ("apply-models", "Rewrite model:/effort: frontmatter of the installed Compass agent files from the resolved table."),
    ("dispatch", "Choose the cheapest model family that fits one task: --explain prints the size letter, the families enabled on this machine, the starting family with its resolved model, the families it may climb to and the reason, and runs nothing."),
    ("routing", "Report what ran and what it cost: one line per family, model and agent with the task count, tokens and dollars, naming every model it cannot price; --json for programs."),
    ("decisions", "List a document's D-NN decisions with flags for which the plan must cover; exit 1 on a format mismatch."),
    ("coverage", "Check a plan carries every decision of its sources that it must cover; exit 1 on any gap."),
    ("requirements", "List a spec's numbered requirements (O-n outcomes, C-n constraints) with their tags; --for-task shows those a plan task covers; --json for programs."),
    ("reach", "Report which changed lines of a diff were never run, from a coverage report of the program's real entry point, and print a PASS, FINDING, N/A or SKIP verdict."),
    ("ablate", "Revert a task's code and rerun its tests, which must then fail; --refactor covers tasks that change no behavior; the last line is a PASS, FINDING or SKIP verdict."),
    ("evidence", "run | rerun | show - keep a check's command, commit and output as a record anyone can run again (run keeps one; rerun reports match or mismatch)."),
    ("capture-signal", "Record a subagent-captures file and a hint that a lesson is worth recording from SubagentStop event JSON. Automatic-step entry point."),
    ("capture-note", "Record an agent's in-flight observation as lesson evidence and a strong hint; the background helper judges it at the next Stop."),
    ("capture-check", "Bump the turn counter, evaluate due(), and emit the Stop block contract when it is a moment to record a lesson. Automatic-step entry point."),
    ("context-check", "Automatic step after a tool runs: measure the main session's context from its transcript and show one note at 80%% and once more at 95%% of the window, naming /compass:handoff; work carries on."),
    ("capture-stats", "Report moments to record a lesson opened, fire rate, write rate, and per-trigger breakdown from the lesson recording trace log."),
    ("capture-close", "Close a moment to record a lesson with an outcome and candidate/written/recurrence/rejected/revised/archived/error counts."),
    ("capture-worker", "Run the extract-lessons pass against a moment to record a lesson in a spawned headless child; writes only worker-finished/worker-failed run log rows. Background helper entry point."),
    ("doctor", "Diagnose install drift: plugin.yaml, automatic step registration, CLI completeness, agents/skills, lessons catalog. Exit 1 on any FAIL."),
    ("lessons", "Ranked catalog rows for an area, tag set, free text, or a document. Exit 1 on a malformed catalog row or missing catalog."),
    ("conventions", "List and show the project's conventions (one file per rule) with status and tier filters."),
    ("lesson-check", "Check an edited lesson against its committed version: body within 5 lines, no body or Record text lost, no seen, tags or score taken away."),
    ("lesson-coverage", "Report cited, relevant-but-not-cited, and unresolvable lesson citations for a plan's `lessons:` fields. Advisory: exit 1 only on an unresolvable citation."),
    ("test-checkpoint", "record | verify | open-ids | cycle for pre-build failing-test checkpoints, tamper-evident against git. Never exits 2."),
    ("test-smells", "AST-based test-smell checks over test files: empty test, duplicate assert, literal-only assertion (gate), assertion-free (advisory). Exit 1 on any gate finding, never 2."),
    ("stations", "Per complexity letter, family, model and station: spawns, bugs found, FAIL items, fix cycles and unparsed rows, joined from the station log to the plans; --plan PLAN-NNN limits it to one plan (read-only)."),
    ("sizing","stats reports the sizing-log.yaml decision/correction record: by shape, by provenance, and a qualified correction rate."),
    ("sources", "Print the curated research-source catalog; --check classifies each scripted entry by response body shape (--live to probe for real)."),
    ("sessions", "list | show | record - rank the project's past sessions that finished a feature (read from Claude Code's transcripts in place), print a kept clone as text, log a clone run's outcome."),
    ("clone", "Run a headless, non-persisted fork of old sessions that writes the lessons each learned to a lesson file in ~/.compass/sessions; --discard keeps no transcript."),
    ("loop", "new | status | activate | pause | resume | review | run | check | baseline | schedule | reconcile | sense-context | sense-ast-grep | usage-scan - control loops: a sensor, a controller and an actuator that move the project toward an end state under a budget."),
    ("review", "Put a document in front of the human in Obsidian through the Compass Review plugin and wait for the verdict; --no-wait returns after sending, --status lists pending reviews; --editor <obsidian|vscode|cursor|web> picks the editor reviews open in (web opens them in your browser)."),
    ("turn", "Automatic step for review pages: record whether the Claude Code session that asked for a review is in a turn, and with --wake wait in the background to wake it when the human answers."),
    ("cache", "Report how well Claude Code's prompt cache served the project's sessions: first-request and whole-session hit, first differing block, cache writes; --all-compass, --days N, --json, --save [FILE], --compare FILE."),
    ("retention","Report the effective cleanupPeriodDays (how long Claude Code keeps sessions); --set N writes it to the user's settings.json."),
    ("session-state", "Automatic step around a compaction, and the handoff's mechanical sections: print the session's open tasks, files touched, decisions and git state, built from the transcript, vault and git with no model call."),
    ("citations", "follow | view | rank - follow seeds backward and forward on OpenAlex and Semantic Scholar into an append-only record file that keeps each work's path and both services' counts, view one row per work, and rank by relevance, normalised percentile, then year; stops cleanly at a call budget or a 429."),
    ("terms", "Grow, count and check candidate field words for a research search."),
    ("icons", "list | check [file...] | build [--check] | sheet | guesses <file> | probe - print the icon meaning list with each word, hold SVG icon files to the 24 px template and name each failing file, build every format from the icon folder, show the whole set on one page (--guess hides the words), store a guess page's download, or print the terminal mark candidates; exit 1 on any failure."),
    ("code", "-c \"<python>\" | <file.py> | stdin | --list | --where - run a short Python script that imports modules from the compassapi folder (`from compassapi import shot`); --list prints each module with its one-line summary, --where prints the folder to read. Errors print one line and exit 1."),
    ("deck", "check <page> [--json] [--units sections|plan] [--meaning] [--cold-read [--words <file>]] - check a review page beside its record: no load from outside the page but a picture or video file in its folder, ids on every slide and card, a picture and a source note on every card, no plain table, ideas last, every guess on the overview; --meaning also compares each card with the record lines it cites (a dropped condition, an inverted negation, a changed number or an unsupported claim fails); --cold-read also has a blind reader score each card 0 to 4 from his own words (--words) and that card alone."),
]


def _try_capture(command, exc):
    """Record an unexpected CLI crash as a Compass bug. Best-effort:
    never let bug capture itself raise. With the developer switch on, a crash
    in a folder with no vault is recorded in the inbox, the error of a missing
    vault is not recorded, and the fingerprint of the recorded crash is
    returned; else None. The switch may name a vault on a drive or share that
    does not answer, so a caller prints the crash's message first."""
    try:
        import bugs
        import vaultlib
        is_missing_vault = isinstance(exc, FileNotFoundError) and str(exc).startswith("no .compass vault found from ")
        if is_missing_vault and bugs.is_switched_on(is_crash=True):
            return None
        try:
            vault = vaultlib.find_vault_root()
        except FileNotFoundError:
            if not bugs.is_switched_on(is_crash=True):
                return None
            import buginbox
            return buginbox.capture_direct(command, *bugs.describe_crash(exc), is_crash=True)
        fp = bugs.capture_exception(vault, command, exc)
        return fp if bugs.is_switched_on(is_crash=True) else None
    except Exception:
        return None


def cli_ok(message=None):
    if message:
        sys.stdout.write(message + "\n")
    return EXIT_OK


def cli_err(message=None, code=EXIT_ERROR):
    # The one place the never-exit-2 rule lives for command results: exit 2
    # would block the user's write, so any caller asking for 2 gets 1.
    if code == 2:
        code = EXIT_ERROR
    if message:
        sys.stderr.write(message + "\n")
    return code


class _Parser(argparse.ArgumentParser):
    """ArgumentParser that never exits 2, so a malformed invocation in the
    hook path cannot block the user's write."""

    def exit(self, status=0, message=None):
        if message:
            sys.stderr.write(message)
        if status == 2:
            status = EXIT_ERROR
        sys.exit(status)


VALID_COMMANDS = {name for name, _ in COMMAND_SPECS}


def build_parser():
    """Top-level parser, used only to render `compass --help`. Command args are
    not parsed here - they are passed to the command verbatim (see `main`), so a
    command can accept its own flags like `sync --hook`."""
    parser = _Parser(prog="compass", description="Compass vault bookkeeping CLI.")
    sub = parser.add_subparsers(dest="command", metavar="<command>")
    for name, help_text in COMMAND_SPECS:
        sub.add_parser(name, help=help_text, add_help=False)
    return parser


def dispatch(name, args):
    module_name = "commands." + name.replace("-", "_")
    try:
        module = __import__(module_name, fromlist=["run"])
    except ImportError:
        return cli_err(f"compass {name}: not implemented yet")
    from commands import usage
    # A command module may decline the invocation record for a run that does
    # nothing a person would count, by publishing `records_usage(args)`.
    records_usage = getattr(module, "records_usage", None)
    if records_usage is None or records_usage(args):
        usage.record(name)
    # A command that publishes USAGE answers `-h` or `--help` in any position
    # with it; one without USAGE reads the flag itself.
    command_usage = getattr(module, "USAGE", None)
    if command_usage and any(arg in ("-h", "--help") for arg in args):
        return cli_ok(command_usage.rstrip("\n"))
    return module.run(args)


def _escape_unencodable_output():
    """Print a character the console's encoding lacks as a backslash escape.
    A Windows console runs cp1252, which has no box-drawing or arrow glyph."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass


class _GuardedOutput:
    """Text stream proxy that raises BrokenPipeError when the reader of the
    output is gone, whatever error number the platform reports for it.
    Attribute reads pass through, so `.buffer`, `.encoding`, `.fileno` and
    `.isatty` answer from the stream underneath."""

    def __init__(self, stream):
        self._stream = stream

    def _translate(self, exc):
        if exc.errno in _READER_GONE_ERRNOS:
            return BrokenPipeError(exc.errno, exc.strerror)
        return exc

    def write(self, text):
        try:
            return self._stream.write(text)
        except OSError as exc:
            raise self._translate(exc) from None

    def writelines(self, lines):
        for line in lines:
            self.write(line)

    def flush(self):
        try:
            return self._stream.flush()
        except OSError as exc:
            raise self._translate(exc) from None

    def __getattr__(self, name):
        return getattr(self._stream, name)


def _guard_output():
    """Point stdout and stderr at the guarded proxies, once per stream."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name)
        if not isinstance(stream, _GuardedOutput):
            setattr(sys, name, _GuardedOutput(stream))


def _reader_closed():
    """Exit quietly when stdout's reader has gone, as `| head -1` does after
    its line. Output still buffered is pointed at the null device, so the
    flush at interpreter exit cannot raise a second BrokenPipeError."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (AttributeError, OSError, ValueError):
        pass
    return EXIT_ERROR


def main(argv=None):
    _escape_unencodable_output()
    _guard_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv:
        build_parser().print_help()
        return EXIT_OK
    if argv[0] in ("-h", "--help"):
        build_parser().parse_args(["--help"])  # prints help, exits 0
        return EXIT_OK

    command, rest = argv[0], argv[1:]
    if command not in VALID_COMMANDS:
        cli_err(f"compass: unknown command '{command}'")
        build_parser().print_help(sys.stderr)
        return EXIT_ERROR
    try:
        return dispatch(command, rest)
    except BrokenPipeError:
        return _reader_closed()
    except Exception as exc:  # never surface as a crash/exit-2 that blocks a write
        try:
            code = cli_err(f"compass {command}: {exc}")
        finally:  # a message that nobody reads costs no record
            fp = _try_capture(command, exc)
        if fp:
            cli_err(f"recorded as Compass bug {fp}, nothing to report")
        return code


if __name__ == "__main__":
    raise SystemExit(main())
