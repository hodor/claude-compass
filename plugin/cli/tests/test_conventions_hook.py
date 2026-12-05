"""Tests for TASK-502: `compass conventions --hook`, the harness-fired
side of the fetch.

The hook entry point does not exist yet. Events are fed on stdin in the
harness's PostToolUse shape (`hook_event_name`, `session_id`,
`transcript_path`, `tool_name`, `tool_input.file_path`, and `agent_id` on
subagent events) and the command is dispatched through `maincli.main`
(never imported directly), so collection never trips on a missing module:
the existing `conventions` command reports an unknown subcommand for
`--hook`, which is itself the red result these tests pin against until
the fetch is built.

Fixtures come from the plan text only: one file per convention under
`.compass/conventions/` in a throwaway vault, with `CLAUDE_PROJECT_DIR`
pointing at it so the per-session memory and the fixture events never
touch this repository's own store.

Adversarial themes: exactly the matching active entries inject, once per
session per agent; draft, retired, unmatched and malformed input prints
nothing and exits 0; a compaction clears the memory and its state block
names the ids it forgets; the injected block is capped and names its
overflow by id with the fetch command; the manifest registers the hook
for Read, Edit, Write and MultiEdit.
"""

import contextlib
import io
import json
import os
import shutil
import sys
import unittest
import unittest.mock
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402


def make_vault(test_case):
    """A throwaway vault root under `.compass/tmp/`, the plan's fixture
    home. A plain unique directory is used instead of `tempfile.mkdtemp()`
    because some hosts deny child processes any write under a temp-created
    root; the cleanup removes it."""
    base = Path(__file__).resolve().parents[3] / ".compass" / "tmp" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    project = base / uuid.uuid4().hex
    project.mkdir()
    (project / ".compass").mkdir()
    test_case.addCleanup(shutil.rmtree, project, True)
    return project / ".compass"


def with_vault_env(test_case, vault_root):
    old = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(vault_root.parent)

    def restore():
        if old is None:
            os.environ.pop("CLAUDE_PROJECT_DIR", None)
        else:
            os.environ["CLAUDE_PROJECT_DIR"] = old

    test_case.addCleanup(restore)


def call_run(func, args):
    """Run a `main` entry point, converting a raw SystemExit into the same
    int-or-1 shape a normal return gives."""
    try:
        return func(args)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 1


def check_rows(test_case, cases):
    """Run every named case as its own subtest, collecting each row's
    failure message, and assert the collection is empty afterwards. One
    failing row cannot hide the rest, and the test method itself fails
    while any row failed."""
    failures = []
    for name, run in cases.items():
        with test_case.subTest(name=name):
            try:
                run()
            except Exception as exc:  # noqa: BLE001 - collected, not swallowed
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
    test_case.assertEqual(failures, [], "; ".join(failures))


def write(root, rel, body):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def entry_text(conv_id, status, tier, paths, summary, body, title=None):
    """One convention file's full text in the TASK-501 entry schema, the
    id written in both the filename and the frontmatter."""
    front = {
        "title": title or f"Rule {conv_id}",
        "type": "convention",
        "id": conv_id,
        "status": status,
        "tier": tier,
        "paths": paths,
        "area": "cli",
        "tags": "[naming]",
        "summary": f'"{summary}"',
        "created": "2026-12-05",
        "updated": "2026-12-05",
    }
    lines = "\n".join(f"{key}: {value}" for key, value in front.items())
    return f"---\n{lines}\n---\n\n{body}\n"


def hook_event(path, tool="Read", session="s1", agent_id=None):
    """One PostToolUse event in the harness's shape for a touch of `path`.
    The file path is absolute, the way the harness sends it."""
    event = {
        "hook_event_name": "PostToolUse",
        "session_id": session,
        "transcript_path": str(Path(path).parent / "session.jsonl"),
        "tool_name": tool,
        "tool_input": {"file_path": str(path)},
    }
    if agent_id is not None:
        event["agent_id"] = agent_id
    return event


def run_hook(argv, payload):
    """Dispatch `argv` with `payload` on stdin, the way the hook runtime
    pipes the event in."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        with unittest.mock.patch("sys.stdin", io.StringIO(payload)):
            code = call_run(maincli.main, argv)
    return code, out.getvalue(), err.getvalue()


def without_worker_session(test_case):
    """The session-state hook answers worker sessions with silence; a test
    driving the compact path needs a plain session."""
    old = os.environ.get("COMPASS_WORKER_SESSION")
    os.environ.pop("COMPASS_WORKER_SESSION", None)

    def restore():
        if old is not None:
            os.environ["COMPASS_WORKER_SESSION"] = old

    test_case.addCleanup(restore)


# Four entries covering the hook's matching space: the governed src rule,
# a docs rule that must not ride along, and matching draft and retired
# entries that must never load.
HOOK_STORE = {
    "CONV-911-src.md": entry_text(
        "CONV-911", "active", "mechanical", '[src/**]',
        "name locals snake case",
        "Local variable names use snake_case; see maincli.py:1.",
    ),
    "CONV-912-docs.md": entry_text(
        "CONV-912", "active", "judgment", '[docs/**]',
        "docs verbs first", "Documentation sentences open with a verb.",
    ),
    "CONV-913-draft.md": entry_text(
        "CONV-913", "draft", "judgment", '[src/**]',
        "draft naming rule", "Draft rules never load.",
    ),
    "CONV-914-retired.md": entry_text(
        "CONV-914", "retired", "mechanical", '["**"]',
        "retired naming rule", "Retired rules never load.",
    ),
}


def compact_event(project):
    """The SessionStart event the compact path answers: the harness's own
    signal that a compaction just happened."""
    return json.dumps({
        "hook_event_name": "SessionStart",
        "source": "compact",
        "session_id": "s1",
        "transcript_path": str(project / "session.jsonl"),
    })


class HookInjectTests(unittest.TestCase):
    def _project(self, entries):
        root = make_vault(self)
        with_vault_env(self, root)
        for name, text in entries.items():
            write(root, f"conventions/{name}", text)
        governed = write(root.parent, "src/main.py", "# main\n")
        return root, governed

    def test_read_of_a_governed_file_injects_exactly_the_matching_active_entries(self):
        """Adversarial where: matching is mechanical and exact. An
        implementation that loads a non-matching entry, lets a draft or
        retired rule through, or repeats the matching rule breaks the
        "exactly the matching active entries" promise the observed
        injection depends on."""
        root, governed = self._project(HOOK_STORE)
        code, out, err = run_hook(
            ["conventions", "--hook"], json.dumps(hook_event(governed))
        )
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)
        self.assertIn(
            "Local variable names use snake_case; see maincli.py:1.", out
        )
        self.assertEqual(out.count("CONV-911"), 1)
        for conv_id in ("CONV-912", "CONV-913", "CONV-914"):
            self.assertNotIn(conv_id, out)
        for text in (
            "Documentation sentences open with a verb.",
            "Draft rules never load.",
            "Retired rules never load.",
        ):
            self.assertNotIn(text, out)

    def _check_tool_row(self, tool, edits=None):
        root, governed = self._project(HOOK_STORE)
        event = hook_event(governed, tool=tool)
        if edits is not None:
            event["tool_input"]["edits"] = edits
        code, out, err = run_hook(["conventions", "--hook"], json.dumps(event))
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)

    def test_edit_write_and_multiedit_touches_trigger_the_fetch(self):
        """Adversarial where: the hook is registered for Read, Edit, Write
        and MultiEdit, so each of those touches must fetch. An
        implementation that only answers a Read event leaves every edit
        convention-free, and one that trips over a MultiEdit edits list
        fails the tool it is registered for. (The Read shape is pinned by
        the exactness test.)"""
        cases = {
            "Edit": lambda: self._check_tool_row("Edit"),
            "Write": lambda: self._check_tool_row("Write"),
            "MultiEdit": lambda: self._check_tool_row(
                "MultiEdit",
                edits=[{"old_string": "# main", "new_string": "# main\n"}],
            ),
        }
        check_rows(self, cases)


class HookQuietTests(unittest.TestCase):
    def _check_quiet_row(self, kind):
        root = make_vault(self)
        with_vault_env(self, root)
        if kind == "src-rule-present":
            write(root, "conventions/CONV-911-src.md", HOOK_STORE["CONV-911-src.md"])
            governed = write(root.parent, "docs/guide.md", "# guide\n")
        else:
            governed = write(root.parent, "src/main.py", "# main\n")
            if kind == "empty-folder":
                (root / "conventions").mkdir()
        code, out, err = run_hook(
            ["conventions", "--hook"], json.dumps(hook_event(governed))
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")

    def test_unmatched_missing_or_empty_store_prints_nothing_and_exits_zero(self):
        """Adversarial where: an unmatched touch, a missing store and an
        empty store are quiet normal states, never errors: the hook exits
        0 with no output, per the hook contract. An implementation that
        reports an unmatched read or a project without conventions as a
        failure spams every tool call with noise."""
        cases = {
            "unmatched path": lambda: self._check_quiet_row("src-rule-present"),
            "no store folder": lambda: self._check_quiet_row(None),
            "empty store folder": lambda: self._check_quiet_row("empty-folder"),
        }
        check_rows(self, cases)

    def _check_malformed_row(self, payload):
        root = make_vault(self)
        with_vault_env(self, root)
        write(root, "conventions/CONV-911-src.md", HOOK_STORE["CONV-911-src.md"])
        code, out, err = run_hook(["conventions", "--hook"], payload)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")

    def test_malformed_event_exits_zero_with_no_output(self):
        """Adversarial where: a malformed event is quiet, not fatal: the
        hook exits 0 with no output for non-JSON, JSON that is not an
        object, an object missing its fields, an object with a null tool
        input, and empty input. An implementation that crashes or
        complains on any of these violates the hook contract and can
        block the harness's own pipeline."""
        cases = {
            "not json": (lambda: self._check_malformed_row("{broken")),
            "json not an object": (lambda: self._check_malformed_row("[1, 2]")),
            "object without hook fields": (lambda: self._check_malformed_row("{}")),
            "object with null tool input": (lambda: self._check_malformed_row(
                json.dumps(
                    {"hook_event_name": "PostToolUse", "tool_name": "Read",
                     "tool_input": None}
                )
            )),
            "empty input": (lambda: self._check_malformed_row("")),
        }
        check_rows(self, cases)


class HookMemoryTests(unittest.TestCase):
    def _project(self):
        root = make_vault(self)
        with_vault_env(self, root)
        write(root, "conventions/CONV-911-src.md", HOOK_STORE["CONV-911-src.md"])
        governed = write(root.parent, "src/main.py", "# main\n")
        return root, governed

    def _touch(self, governed, agent_id=None):
        event = json.dumps(hook_event(governed, agent_id=agent_id))
        return run_hook(["conventions", "--hook"], event)

    def test_a_second_touch_of_the_same_file_injects_nothing(self):
        """Adversarial where: each rule injects once per session per
        agent. An implementation without the injected-set memory repeats
        the block on every touch and floods the context with text the
        agent has already seen."""
        root, governed = self._project()
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")

    def test_each_agent_gets_one_injection_and_agent_events_are_not_skipped(self):
        """Adversarial where: the hook fires for subagents as well as the
        main session, and the once-per-session memory is per agent. An
        implementation that skips events carrying an agent id starves
        builders and reviewers of their conventions, and one that shares
        one memory across agents re-injects the main session or silences
        the subagent."""
        root, governed = self._project()
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)
        code, out, err = self._touch(governed, agent_id="sub-1")
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")

    def test_a_compact_event_clears_the_memory_so_the_next_touch_reinjects(self):
        """Adversarial where: a compaction erases the injected rules from
        the model's context, so the compact path must clear the
        injected-set memory and the first touch afterwards injects again.
        An implementation whose memory survives compaction leaves the
        compacted session convention-blind for the rest of its run."""
        root, governed = self._project()
        without_worker_session(self)
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "")
        code, out, err = run_hook(
            ["session-state", "--hook"], compact_event(root.parent)
        )
        self.assertEqual(code, 0, err)
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)

    def test_the_compact_state_block_names_the_ids_the_session_has_seen(self):
        """Adversarial where: the state block the compact path prints
        names the ids the session has seen, so the summary written at
        compaction can carry the rules forward. An implementation that
        clears the memory silently gives the summary nothing to re-inject
        and the next touch cannot name what it lost."""
        root, governed = self._project()
        without_worker_session(self)
        code, out, err = self._touch(governed)
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", out)
        code, block, err = run_hook(
            ["session-state", "--hook"], compact_event(root.parent)
        )
        self.assertEqual(code, 0, err)
        self.assertIn("CONV-911", block)


class HookCapTests(unittest.TestCase):
    def test_over_the_cap_the_block_injects_the_cap_and_names_the_rest_by_id(self):
        """Adversarial where: the injected block is capped at 600 tokens
        per event and matches past the cap are named by id with the fetch
        command, never silently dropped. Eight large rules all match one
        read, so some must inject and some must be named; an
        implementation that injects everything, drops the overflow, or
        names no fetch command breaks the contract."""
        store = {}
        for n in range(1, 9):
            conv_id = f"CONV-92{n}"
            body = f"cap-marker-{n} " + "rule sentence " * 40 + f"closing-{n}"
            store[f"{conv_id}-rule-{n}.md"] = entry_text(
                conv_id, "active", "mechanical", '[src/**]',
                f"rule number {n}", body,
            )
        root = make_vault(self)
        with_vault_env(self, root)
        for name, text in store.items():
            write(root, f"conventions/{name}", text)
        governed = write(root.parent, "src/main.py", "# main\n")
        code, out, err = run_hook(
            ["conventions", "--hook"], json.dumps(hook_event(governed))
        )
        self.assertEqual(code, 0, err)
        markers = [f"cap-marker-{n}" for n in range(1, 9)]
        present = sum(marker in out for marker in markers)
        for n in range(1, 9):
            conv_id = f"CONV-92{n}"
            self.assertIn(conv_id, out)
            self.assertEqual(out.count(conv_id), 1)
        self.assertIn("conventions --for", out)
        self.assertGreaterEqual(present, 1)
        self.assertLess(present, len(markers))


class ManifestTests(unittest.TestCase):
    def test_manifest_registers_the_fetch_for_read_edit_write_and_multiedit(self):
        """Adversarial where: the fetch fires from the harness, so the
        manifest must carry a PostToolUse entry whose command runs
        `conventions --hook` and whose matcher covers the four tools the
        task names. A missing entry, a command that never runs the hook,
        or a matcher that leaves one tool out means that tool's touches
        never fetch their conventions."""
        manifest_path = (
            Path(__file__).resolve().parents[3] / "plugin" / "hooks" / "hooks.json"
        )
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        covered = set()
        bare = False
        found = False
        for entry in manifest["hooks"]["PostToolUse"]:
            commands = [h.get("command", "") for h in entry.get("hooks", [])]
            if not any("conventions --hook" in c for c in commands):
                continue
            found = True
            matcher = entry.get("matcher")
            if matcher is None:
                bare = True
            else:
                covered.update(matcher.split("|"))
        self.assertTrue(found, "no PostToolUse entry runs `conventions --hook`")
        if bare:
            return
        for tool in ("Read", "Edit", "Write", "MultiEdit"):
            self.assertIn(tool, covered)


if __name__ == "__main__":
    unittest.main()
