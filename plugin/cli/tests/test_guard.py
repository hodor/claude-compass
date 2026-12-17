"""Tests for `compass guard`, the PreToolUse hook that denies a tool call
which would destroy information: deleting or discarding files from Bash,
emptying or gutting a vault file with Write, or blanking a vault passage
with Edit. Scratch areas (the session scratchpad, `.compass/tmp/`, agent
worktrees) stay open so cleanup keeps working."""

import contextlib
import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands import guard  # noqa: E402


class GuardFixture(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, True)
        self.vault = self.project / ".compass"
        (self.vault / "specs").mkdir(parents=True)
        (self.vault / "tmp").mkdir()
        (self.project / "src").mkdir()
        self.env_backup = dict(os.environ)
        os.environ["CLAUDE_PROJECT_DIR"] = str(self.project)
        self.addCleanup(lambda: (os.environ.clear(), os.environ.update(self.env_backup)))

    def decide(self, tool_name, tool_input):
        return guard.decide(tool_name, tool_input, self.project)

    def bash(self, command):
        return self.decide("Bash", {"command": command})

    def assert_denied(self, verdict, *needles):
        denied, reason = verdict
        self.assertTrue(denied, f"expected a denial, got allow: {reason!r}")
        for needle in needles:
            self.assertIn(needle, reason)

    def assert_allowed(self, verdict):
        denied, reason = verdict
        self.assertFalse(denied, f"expected allow, got denial: {reason!r}")


class BashDeletionTests(GuardFixture):
    def test_rm_of_a_project_file_is_denied_naming_the_rule(self):
        # Defect class: a subagent under bypassPermissions removes files
        # with no prompt and no rule standing in front of it.
        self.assert_denied(self.bash("rm -rf src/old"), "rm", "archive")

    def test_each_deleting_command_is_denied(self):
        # Defect class: only `rm` is guarded and every sibling spelling of
        # delete walks through.
        cases = {
            "rmdir src/old": "rmdir",
            "del src\\old.py": "del",
            "Remove-Item -Recurse src/old": "Remove-Item",
            "rd /s /q src\\old": "rd",
            "git rm -r src/old": "git rm",
            "git clean -fd": "git clean",
            "git checkout -- src/main.py": "git checkout --",
            "git restore src/main.py": "git restore",
            "git reset --hard HEAD~1": "git reset --hard",
            "git branch -D feature": "git branch -D",
            "git stash": "git stash",
            "git stash push -u": "git stash",
            "git stash save wip": "git stash",
            "git stash -u": "git stash",
            "find src -name '*.bak' -delete": "find -delete",
            "find src -name '*.bak' -exec rm {} \\;": "rm",
            "ls src | xargs rm": "rm",
            "python -c \"import shutil; shutil.rmtree('src/old')\"": "rmtree",
            "python -c \"import os; os.unlink('src/a.py')\"": "unlink",
            "trash src/old": "trash",
        }
        for command, token in cases.items():
            with self.subTest(command=command):
                self.assert_denied(self.bash(command), token)

    def test_delete_hidden_behind_a_chain_is_still_denied(self):
        # Defect class: the guard reads only the first command of a line.
        for command in (
            "ls && rm -rf src/old",
            "echo ok; rm src/a.py",
            "true || rm src/a.py",
            "cd src && rm a.py",
            "ls\nrm src/a.py",
            "sudo rm -rf src/old",
            "FOO=1 rm src/a.py",
        ):
            with self.subTest(command=command):
                self.assert_denied(self.bash(command), "rm")

    def test_word_rm_inside_another_token_is_not_a_delete(self):
        # Defect class: a substring match denies `grep rm`, `format`, `rmdir`
        # mentioned in text, or a path containing rm.
        for command in (
            "grep -rn 'rm -rf' docs/",
            "python -m pytest tests/ -q",
            "echo 'do not rm this'",
            "cat src/firmware.c",
            "git log --format=%s",
            "ls storm/",
            "git status --short",
            "git checkout feature-branch",
            "git reset --soft HEAD~1",
            "git branch -d merged-branch",
            "git stash list",
            "git stash show -p stash@{0}",
            "mv src/a.py src/b.py",
            "git mv src/a.py src/b.py",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.bash(command))

    def test_scratch_paths_stay_deletable(self):
        # Defect class: the guard blocks cleanup of the session scratchpad,
        # the vault tmp dir, and agent worktrees, breaking every builder.
        scratch = Path(tempfile.gettempdir()) / "claude" / "x" / "scratchpad"
        for command in (
            f"rm -rf {scratch}/clone",
            f"rm -rf \"{scratch}/clone\"",
            "rm -rf .compass/tmp/phase-reports/old",
            f"rm -rf {self.vault / 'tmp' / 'x'}",
            "rm -rf .claude/worktrees/agent-abc",
            "rm -rf __pycache__ src/__pycache__",
            "rm src/a.pyc",
            "rm -rf /tmp/build-123",
        ):
            with self.subTest(command=command):
                self.assert_allowed(self.bash(command))

    def test_one_project_path_among_scratch_paths_denies_the_whole_command(self):
        # Defect class: a deleted project file rides along with scratch
        # cleanup and the guard only checks the first path.
        self.assert_denied(self.bash("rm -rf .compass/tmp/x src/a.py"), "rm")

    def test_delete_with_no_path_argument_is_denied(self):
        # Defect class: `git clean -fd` names no path so the path filter
        # finds nothing to object to and allows it.
        self.assert_denied(self.bash("git clean -fdx"), "git clean")

    def test_truncating_an_existing_vault_file_is_denied(self):
        # Defect class: `: > file` empties a vault document without any
        # delete verb appearing in the command.
        target = self.vault / "specs" / "SPEC-001-a.md"
        target.write_text("---\ntitle: a\n---\nbody\n", encoding="utf-8")
        self.assert_denied(self.bash(": > .compass/specs/SPEC-001-a.md"), "truncat")
        self.assert_allowed(self.bash("echo hi > .compass/tmp/log.txt"))
        self.assert_allowed(self.bash("echo hi >> .compass/specs/SPEC-001-a.md"))


class WriteTests(GuardFixture):
    def _spec(self, body):
        path = self.vault / "specs" / "SPEC-001-a.md"
        path.write_text(body, encoding="utf-8")
        return path

    def test_emptying_an_existing_file_is_denied_anywhere(self):
        # Defect class: a Write of empty content is a delete in disguise.
        src = self.project / "src" / "a.py"
        src.write_text("print(1)\n", encoding="utf-8")
        self.assert_denied(self.decide("Write", {"file_path": str(src), "content": ""}), "empt")
        self.assert_denied(self.decide("Write", {"file_path": str(src), "content": "  \n"}), "empt")

    def test_gutting_a_vault_file_is_denied_with_the_archive_route(self):
        # Defect class: a Write that keeps a third of a spec destroys the
        # rest, which the Data rule forbids; the reason names where the
        # text should go instead.
        path = self._spec("---\ntitle: a\n---\n" + "line of spec text\n" * 60)
        verdict = self.decide("Write", {"file_path": str(path), "content": "---\ntitle: a\n---\nshort\n"})
        self.assert_denied(verdict, "archive")

    def test_rewriting_a_vault_file_with_most_text_kept_is_allowed(self):
        # Defect class: the shrink threshold blocks ordinary editing.
        body = "---\ntitle: a\n---\n" + "line of spec text\n" * 60
        path = self._spec(body)
        trimmed = body.replace("line of spec text\n" * 10, "", 1)
        self.assert_allowed(self.decide("Write", {"file_path": str(path), "content": trimmed}))

    def test_source_file_rewrite_that_shrinks_is_allowed(self):
        # Defect class: the vault shrink rule leaks onto source code, where
        # a rewrite that removes dead code is normal work.
        src = self.project / "src" / "a.py"
        src.write_text("x = 1\n" * 100, encoding="utf-8")
        self.assert_allowed(self.decide("Write", {"file_path": str(src), "content": "x = 1\n"}))

    def test_new_file_and_scratch_writes_are_allowed(self):
        # Defect class: the guard compares against a file that does not
        # exist and denies creation.
        self.assert_allowed(self.decide("Write", {"file_path": str(self.vault / "specs" / "new.md"), "content": ""}))
        tmp = self.vault / "tmp" / "x.md"
        tmp.write_text("a\n" * 50, encoding="utf-8")
        self.assert_allowed(self.decide("Write", {"file_path": str(tmp), "content": ""}))

    def test_archive_and_done_files_may_be_rewritten_by_the_sweep(self):
        # Defect class: the sync sweep's own rewrite of active.md, which
        # moves sections to archive/done.md, is denied as a gut.
        active = self.vault / "active.md"
        active.write_text("# Active\n\n" + "- [x] TASK-001: done\n" * 40, encoding="utf-8")
        self.assert_allowed(self.decide("Write", {"file_path": str(active), "content": "# Active\n"}))


class EditTests(GuardFixture):
    def test_blanking_a_long_vault_passage_is_denied(self):
        # Defect class: an Edit with an empty replacement removes a section
        # of a spec with no delete verb anywhere.
        path = self.vault / "specs" / "SPEC-001-a.md"
        passage = "\n".join(f"line {i}" for i in range(12))
        path.write_text("---\ntitle: a\n---\n" + passage + "\n", encoding="utf-8")
        verdict = self.decide("Edit", {"file_path": str(path), "old_string": passage, "new_string": ""})
        self.assert_denied(verdict, "archive")

    def test_short_blanking_and_replacements_are_allowed(self):
        # Defect class: every Edit that shortens text is denied, which is
        # every edit that fixes prose.
        path = self.vault / "specs" / "SPEC-001-a.md"
        path.write_text("---\ntitle: a\n---\nsome text here\n", encoding="utf-8")
        self.assert_allowed(self.decide("Edit", {"file_path": str(path), "old_string": "some text here", "new_string": ""}))
        self.assert_allowed(self.decide("Edit", {"file_path": str(path), "old_string": "some text here", "new_string": "other"}))

    def test_source_edits_are_never_judged(self):
        # Defect class: the vault passage rule leaks onto source code.
        src = self.project / "src" / "a.py"
        passage = "\n".join(f"x{i} = {i}" for i in range(30))
        src.write_text(passage + "\n", encoding="utf-8")
        self.assert_allowed(self.decide("Edit", {"file_path": str(src), "old_string": passage, "new_string": ""}))


class UnderReviewTests(GuardFixture):
    """A document with a pending `compass review` request is the human's until
    the verdict; Obsidian would merge an agent's write into his open editor."""

    def setUp(self):
        super().setUp()
        (self.vault / ".obsidian").mkdir()
        self.doc = self.vault / "specs" / "SPEC-001-x.md"
        self.doc.write_text("# X\n\nbody\n", encoding="utf-8")
        self.other = self.vault / "specs" / "SPEC-002-y.md"
        self.other.write_text("# Y\n", encoding="utf-8")
        self.review_dir = self.vault / "tmp" / "review"
        self.review_dir.mkdir(parents=True)
        (self.review_dir / "r1.request.json").write_text(json.dumps(
            {"id": "r1", "file": "specs/SPEC-001-x.md", "title": None, "return": True}), encoding="utf-8")

    def test_write_to_the_reviewed_file_is_denied(self):
        self.assert_denied(self.decide("Write", {"file_path": str(self.doc), "content": "# X\n\nbody\nmore\n"}),
                           "under review", "r1")

    def test_edit_and_multiedit_by_relative_path_are_denied(self):
        rel = ".compass/specs/SPEC-001-x.md"
        self.assert_denied(self.decide("Edit", {"file_path": rel, "old_string": "body", "new_string": "BODY"}), "r1")
        self.assert_denied(self.decide("MultiEdit", {"file_path": rel, "edits": []}), "r1")

    def test_answered_request_frees_the_file(self):
        (self.review_dir / "r1.verdict.json").write_text("{}", encoding="utf-8")
        self.assert_allowed(self.decide("Edit", {"file_path": str(self.doc), "old_string": "body", "new_string": "BODY"}))

    def test_other_files_stay_open(self):
        self.assert_allowed(self.decide("Edit", {"file_path": str(self.other), "old_string": "Y", "new_string": "Z"}))

    def test_reading_and_bash_are_not_judged_by_review(self):
        self.assert_allowed(self.bash(f"cat {self.doc}"))

    def test_main_agent_write_to_reviewed_file_is_allowed(self):
        sys.stdin = io.StringIO(json.dumps({
            "hook_event_name": "PreToolUse", "tool_name": "Write",
            "tool_input": {"file_path": str(self.doc), "content": "x"},
        }))
        self.addCleanup(setattr, sys, "stdin", sys.__stdin__)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = guard.run(["--hook"])
        self.assertEqual((code, out.getvalue()), (0, ""))


class UnderReviewSeveralFilesTests(GuardFixture):
    """A request listing several files holds every one of them for the human."""

    def setUp(self):
        super().setUp()
        (self.vault / ".obsidian").mkdir()
        (self.vault / "plans").mkdir()
        self.listed = [self.vault / "plans" / "PLAN-001-z.md",
                       self.vault / "specs" / "SPEC-001-x.md",
                       self.vault / "specs" / "SPEC-002-y.md"]
        for path in self.listed:
            path.write_text("# T\n\nbody\n", encoding="utf-8")
        self.unlisted = self.vault / "specs" / "SPEC-003-w.md"
        self.unlisted.write_text("# W\n\nbody\n", encoding="utf-8")
        self.review_dir = self.vault / "tmp" / "review"
        self.review_dir.mkdir(parents=True)
        (self.review_dir / "r7.request.json").write_text(json.dumps({
            "id": "r7", "surface": "obsidian", "file": "plans/PLAN-001-z.md",
            "files": [{"file": "plans/PLAN-001-z.md", "why": None},
                      {"file": "specs/SPEC-001-x.md", "why": "the change"},
                      {"file": "specs/SPEC-002-y.md", "why": None}],
            "session": "s1", "project": self.project.name, "title": None, "return": True, "commit": "abc",
        }), encoding="utf-8")

    def test_a_write_to_any_listed_file_is_denied_and_an_unlisted_one_stays_open(self):
        """Adversarial where: the guard reads only `file` (so only the first
        listed file is held), stops before the last entry, loses an entry
        reached by relative path, or holds a file the request never listed."""
        for path in self.listed:
            rel = path.relative_to(self.project).as_posix()
            with self.subTest(path.name):
                self.assert_denied(self.decide("Write", {"file_path": str(path), "content": "# T\n\nbody\nmore\n"}),
                                   "under review", "r7")
                self.assert_denied(self.decide("Edit", {"file_path": rel, "old_string": "body", "new_string": "BODY"}), "r7")
        self.assert_allowed(self.decide("Edit", {"file_path": str(self.unlisted), "old_string": "body", "new_string": "BODY"}))

    def test_an_answered_several_file_request_frees_every_file(self):
        """Adversarial where: the verdict frees only the first listed file and
        the rest stay locked."""
        (self.review_dir / "r7.verdict.json").write_text("{}", encoding="utf-8")
        for path in self.listed:
            with self.subTest(path.name):
                self.assert_allowed(self.decide("Edit", {"file_path": str(path), "old_string": "body", "new_string": "BODY"}))


class HookContractTests(GuardFixture):
    def _run(self, payload):
        sys.stdin = io.StringIO(json.dumps(payload))
        self.addCleanup(setattr, sys, "stdin", sys.__stdin__)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = guard.run(["--hook"])
        return code, out.getvalue(), err.getvalue()

    def test_denial_is_a_json_deny_decision_on_exit_zero(self):
        # Defect class: the CLI clamps exit 2 to 1, so a denial by exit
        # code never reaches the runtime; the JSON contract must carry it.
        code, out, _ = self._run({
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "agent_id": "abc", "agent_type": "builder",
            "tool_input": {"command": "rm -rf src"},
        })
        self.assertEqual(code, 0)
        decision = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(decision["hookEventName"], "PreToolUse")
        self.assertEqual(decision["permissionDecision"], "deny")
        self.assertIn("rm", decision["permissionDecisionReason"])

    def test_allow_prints_nothing_and_exits_zero(self):
        # Defect class: an allow that prints JSON changes the runtime's
        # default permission flow.
        code, out, err = self._run({
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "ls"},
        })
        self.assertEqual((code, out, err), (0, "", ""))

    def test_malformed_stdin_allows(self):
        # Defect class: a guard that fails closed on a parse error blocks
        # every tool call in the session.
        sys.stdin = io.StringIO("not json")
        self.addCleanup(setattr, sys, "stdin", sys.__stdin__)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = guard.run(["--hook"])
        self.assertEqual((code, out.getvalue()), (0, ""))

    def test_main_agent_calls_are_never_judged(self):
        # Defect class: the guard fences the human's own session, so the
        # main agent cannot clean up a project file the human asked about.
        code, out, err = self._run({
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "tool_input": {"command": "rm -rf src"},
        })
        self.assertEqual((code, out, err), (0, "", ""))

    def test_subagent_calls_are_judged_the_same(self):
        # Defect class: a subagent under bypassPermissions is treated as trusted.
        code, out, _ = self._run({
            "hook_event_name": "PreToolUse", "tool_name": "Bash",
            "agent_id": "abc", "agent_type": "builder", "permission_mode": "bypassPermissions",
            "tool_input": {"command": "git clean -fd"},
        })
        self.assertEqual(json.loads(out)["hookSpecificOutput"]["permissionDecision"], "deny")


from tests.test_review_notes import make_note, make_notes_body, make_send_body  # noqa: E402


class UnderReviewSendRoundTests(GuardFixture):
    """From a send handed on until Compass reports done, the documents of that
    review are open to a subagent; before the send and after done they are the
    human's."""

    def setUp(self):
        super().setUp()
        (self.vault / ".obsidian").mkdir()
        (self.vault / "plans").mkdir()
        self.listed = [self.vault / "plans" / "PLAN-001-z.md",
                       self.vault / "specs" / "SPEC-001-x.md",
                       self.vault / "specs" / "SPEC-002-y.md"]
        self.rels = [path.relative_to(self.vault).as_posix() for path in self.listed]
        for path in self.listed:
            path.write_text("# T\n\nbody\n", encoding="utf-8")
        self.elsewhere = self.vault / "specs" / "SPEC-003-w.md"
        self.elsewhere.write_text("# W\n\nbody\n", encoding="utf-8")
        self.review_dir = self.vault / "tmp" / "review"
        self.review_dir.mkdir(parents=True)
        self.write_request("r7", self.rels)
        self.write_request("r8", ["specs/SPEC-003-w.md"])

    def write_request(self, rid, rels):
        request = {"id": rid, "surface": "obsidian", "file": rels[0], "title": None, "return": True,
                   "commit": "abc", "revisable": True}
        if len(rels) > 1:
            request["files"] = [{"file": rel, "why": None} for rel in rels]
        (self.review_dir / f"{rid}.request.json").write_text(json.dumps(request), encoding="utf-8")

    def send(self, rid, n, taken):
        (self.review_dir / f"{rid}.send.{n}.json").write_text(
            json.dumps(make_send_body(rid, n, 0, self.rels[0])), encoding="utf-8")
        if taken:
            (self.review_dir / f"{rid}.send.{n}.taken").write_bytes(b"")

    def report(self, rid, rels, state):
        status = {"state": state, "text": "the note changes", "step": 2, "of": 5}
        for index, rel in enumerate(rels):
            (self.review_dir / f"{rid}.notes.{index}.json").write_text(
                json.dumps(make_notes_body(rid, index, rel, [make_note("n1")], status=status)), encoding="utf-8")

    def edits(self, path):
        rel = path.relative_to(self.project).as_posix()
        return {
            "Write": {"file_path": str(path), "content": "# T\n\nbody\nmore\n"},
            "Edit": {"file_path": rel, "old_string": "body", "new_string": "BODY"},
            "MultiEdit": {"file_path": rel, "edits": []},
        }

    def assert_every_edit(self, path, allowed):
        for tool, tool_input in self.edits(path).items():
            with self.subTest(f"{path.name} {tool}"):
                verdict = self.decide(tool, tool_input)
                if allowed:
                    self.assert_allowed(verdict)
                else:
                    self.assert_denied(verdict, "under review")

    def test_the_documents_stay_the_humans_until_a_send_is_handed_on(self):
        """Adversarial where: a notes file or a send that no waiter has
        taken yet already opens the documents to the agent, so it writes into
        an editor the human still holds."""
        for path in self.listed:
            self.assert_every_edit(path, allowed=False)
        self.send("r7", 1, taken=False)
        self.report("r7", self.rels, "working")
        for path in self.listed:
            self.assert_every_edit(path, allowed=False)

    def test_a_taken_send_opens_every_document_of_its_review_and_no_other(self):
        """Adversarial where: only the first listed document opens, the
        round opens every review in the vault instead of the one that was
        sent, or a tool other than Edit stays denied."""
        self.send("r7", 1, taken=True)
        self.report("r7", self.rels, "working")
        for path in self.listed:
            self.assert_every_edit(path, allowed=True)
        self.assert_every_edit(self.elsewhere, allowed=False)

    def test_done_closes_the_round_and_a_new_taken_send_opens_the_next(self):
        """Adversarial where: done leaves the documents open for good, a send
        that is written but not taken after done opens them again, or the
        next round's taken send does not reopen them."""
        self.send("r7", 1, taken=True)
        self.report("r7", self.rels, "done")
        for path in self.listed:
            self.assert_every_edit(path, allowed=False)
        self.send("r7", 2, taken=False)
        for path in self.listed:
            self.assert_every_edit(path, allowed=False)
        self.send("r7", 2, taken=True)
        self.report("r7", self.rels, "working")
        for path in self.listed:
            self.assert_every_edit(path, allowed=True)

    def test_an_answered_request_frees_the_documents_whatever_the_round(self):
        """Adversarial where: a round that never reached done keeps a
        verdict's documents locked, or the verdict is ignored once a send
        exists."""
        self.send("r7", 1, taken=True)
        self.report("r7", self.rels, "done")
        (self.review_dir / "r7.verdict.json").write_text("{}", encoding="utf-8")
        for path in self.listed:
            self.assert_every_edit(path, allowed=True)

    def run_hook(self, tool_name, tool_input, subagent):
        payload = {"hook_event_name": "PreToolUse", "tool_name": tool_name, "tool_input": tool_input}
        if subagent:
            payload.update({"agent_id": "abc", "agent_type": "builder"})
        sys.stdin = io.StringIO(json.dumps(payload))
        self.addCleanup(setattr, sys, "stdin", sys.__stdin__)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = guard.run(["--hook"])
        return code, out.getvalue()

    def test_a_subagent_edit_is_allowed_in_the_round_denied_outside_it_and_the_main_agent_is_never_denied(self):
        """Adversarial where: the round is applied to the main agent as a
        denial before the send, or the hook prints a decision for an edit the
        round allows."""
        tool_input = self.edits(self.listed[1])["Edit"]

        def decisions():
            code, out = self.run_hook("Edit", tool_input, subagent=True)
            subagent = json.loads(out)["hookSpecificOutput"]["permissionDecision"] if out else "allow"
            return (code, subagent, self.run_hook("Edit", tool_input, subagent=False))

        main_agent = (0, "")
        self.assertEqual(decisions(), (0, "deny", main_agent), "before a send")
        self.send("r7", 1, taken=True)
        self.report("r7", self.rels, "working")
        self.assertEqual(decisions(), (0, "allow", main_agent), "in the round")
        self.report("r7", self.rels, "done")
        self.assertEqual(decisions(), (0, "deny", main_agent), "after done")


class UnderReviewSendRoundHolesTests(GuardFixture):
    """A send round opens the documents of the one review whose send was
    handed on, for a subagent, until Compass reports done; the files that open
    it are the surface's and the waiter's, never a subagent's."""

    def setUp(self):
        super().setUp()
        (self.vault / ".obsidian").mkdir()
        (self.vault / "plans").mkdir()
        self.listed = [self.vault / "plans" / "PLAN-001-z.md",
                       self.vault / "specs" / "SPEC-001-x.md",
                       self.vault / "specs" / "SPEC-002-y.md"]
        self.rels = [path.relative_to(self.vault).as_posix() for path in self.listed]
        for path in self.listed:
            path.write_text("# T\n\nbody\n", encoding="utf-8")
        self.review_dir = self.vault / "tmp" / "review"
        self.review_dir.mkdir(parents=True)
        self.write_request("r7", self.rels)

    def write_request(self, rid, rels):
        request = {"id": rid, "surface": "obsidian", "file": rels[0], "title": None, "return": True,
                   "commit": "abc", "revisable": True}
        if len(rels) > 1:
            request["files"] = [{"file": rel, "why": None} for rel in rels]
        (self.review_dir / f"{rid}.request.json").write_text(json.dumps(request), encoding="utf-8")

    def send(self, rid, n, taken):
        (self.review_dir / f"{rid}.send.{n}.json").write_text(
            json.dumps(make_send_body(rid, n, 0, self.rels[0])), encoding="utf-8")
        if taken:
            (self.review_dir / f"{rid}.send.{n}.taken").write_bytes(b"")

    def report(self, rid, state):
        status = {"state": state, "text": "the note changes", "step": None, "of": None}
        for index, rel in enumerate(self.rels):
            (self.review_dir / f"{rid}.notes.{index}.json").write_text(
                json.dumps(make_notes_body(rid, index, rel, [make_note("n1")], status=status)), encoding="utf-8")

    def edit(self, path):
        rel = path.relative_to(self.project).as_posix()
        return self.decide("Edit", {"file_path": rel, "old_string": "body", "new_string": "BODY"})

    def test_a_second_round_opens_the_documents_as_soon_as_its_send_is_taken(self):
        """Adversarial where: the status `done` of the first round stays in the
        notes file, so the second round's taken send opens nothing until
        Compass reports `working` again, and the subagent asked to answer the
        second send is refused its first edit."""
        self.send("r7", 1, taken=True)
        self.report("r7", "done")
        self.assert_denied(self.edit(self.listed[1]), "under review")
        self.send("r7", 2, taken=True)
        for path in self.listed:
            with self.subTest(path.name):
                self.assert_allowed(self.edit(path))

    def test_a_taken_marker_without_a_whole_send_opens_nothing(self):
        """Adversarial where: a `.taken` marker alone, or beside a send that is
        torn, has a string for `n` or an index that is not a whole number,
        counts as a handed-on send and opens the documents."""
        rows = {"marker alone": None,
                "torn send": '{"id": "r7", "n": 2, "ind',
                "n is a string": json.dumps({"id": "r7", "n": "3", "index": 0, "file": self.rels[0], "at": "t"}),
                "index is a bool": json.dumps({"id": "r7", "n": 4, "index": True, "file": self.rels[0], "at": "t"})}
        for number, (name, body) in enumerate(rows.items(), 1):
            with self.subTest(name):
                (self.review_dir / f"r7.send.{number}.taken").write_bytes(b"")
                if body is not None:
                    (self.review_dir / f"r7.send.{number}.json").write_text(body, encoding="utf-8")
                self.assert_denied(self.edit(self.listed[1]), "under review")

    def test_a_subagent_cannot_open_its_own_round_by_writing_a_send_or_its_marker(self):
        """Adversarial where: the send file and its `.taken` marker sit in
        `.compass/tmp/`, which the guard leaves open, so a subagent writes both
        with the Write tool and then edits the document the human is
        reviewing."""
        body = json.dumps(make_send_body("r7", 1, 0, self.rels[0]))
        rows = {"the send file": ("r7.send.1.json", body), "the taken marker": ("r7.send.1.taken", "x")}
        for name, (file, content) in rows.items():
            with self.subTest(name):
                self.assert_denied(self.decide("Write", {"file_path": str(self.review_dir / file),
                                                         "content": content}))

    def test_a_document_a_newer_review_took_over_is_not_opened_by_the_older_reviews_round(self):
        """Adversarial where: the older review's round opens every document it
        ever listed, so the document now waiting on the human in a newer
        review is edited under him; the older review's other documents are
        still open."""
        self.send("r7", 1, taken=True)
        self.report("r7", "working")
        (self.review_dir / "r7.moved.1").write_bytes(b"")
        self.write_request("r9", [self.rels[1]])
        self.assert_denied(self.edit(self.listed[1]), "r9")
        self.assert_allowed(self.edit(self.listed[0]))
        self.assert_allowed(self.edit(self.listed[2]))


if __name__ == "__main__":
    unittest.main()
