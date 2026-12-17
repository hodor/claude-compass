"""Tests for the build skill's dispatch text: step 4 asks the routing policy
which family a task starts on, sends a builder through `compass dispatch` when
that start is not Claude, reads the run's header and report before anything is
merged, and keeps every checker on Claude. The fix loop puts its Claude builder
in the dispatch worktree, and the autopilot skill names the same dispatch path.

Adversarial themes: a builder spawn that never asks the policy, a dispatched
run whose header and report are never read, a `scope=failed` or `scope=unknown`
run merged anyway, a post-build tester pointed at the orchestrator's checkout,
a fix spawn that leaves the dispatch worktree, and the validator or a tester
moved off Claude.
"""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
BUILD = REPO / "plugin" / "skills" / "build" / "SKILL.md"
AUTOPILOT = REPO / "plugin" / "skills" / "autopilot" / "SKILL.md"


def read(path):
    return path.read_text(encoding="utf-8")


def squash(text):
    return re.sub(r"\s+", " ", text).lower()


def sentences(text):
    return re.split(r"(?<=[.!?])\s+", squash(text))


def has_sentence(text, *patterns):
    return any(all(re.search(p, s) for p in patterns) for s in sentences(text))


def numbered_step(text, number):
    """The body of numbered step `number` in the build skill, up to the next
    numbered step. A checklist line starts at the beginning of a line."""
    match = re.search(
        rf"^{number}\. .*?(?=^{number + 1}\. )",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert match, f"build SKILL.md has no numbered step {number}"
    return match.group(0)


def autopilot_build_step(text):
    """The body of the autopilot skill's step 4, up to step 5."""
    match = re.search(
        r"^### 4\. Build\s*$(.*?)(?=^### )", text, re.MULTILINE | re.DOTALL
    )
    assert match, "autopilot SKILL.md has no step 4 'Build'"
    return match.group(1)


class BuildSkillDispatchTests(unittest.TestCase):
    def setUp(self):
        self.text = read(BUILD)
        self.step = numbered_step(self.text, 4)

    def test_step_four_asks_the_policy_which_family_the_task_starts_on(self):
        """Adversarial where: a builder spawns without first asking the
        routing policy, so no task ever reaches a cheaper family."""
        body = squash(self.step)
        self.assertIn("compass dispatch --explain builder --task task-nnn", body)
        self.assertIn("--plan", body)
        self.assertIn("start=", body)

    def test_step_four_sends_the_builder_through_dispatch_for_a_cheaper_start(self):
        """Adversarial where: the policy answer is read but the builder still
        spawns through the Agent tool, so the cheap family runs nothing."""
        self.assertIn("compass dispatch builder --task task-nnn", squash(self.step))

    def test_step_four_keeps_the_agent_spawn_for_a_claude_start(self):
        """Adversarial where: every builder is forced through dispatch, so a
        machine with only Claude stops building."""
        body = squash(self.step)
        self.assertIn('isolation: "worktree"', body)
        self.assertIn("start on `claude`", body)

    def test_step_four_reads_the_header_and_report_before_the_merge(self):
        """Adversarial where: a dispatched run is merged on its exit code
        alone, without the orchestrator reading what ran or what it wrote."""
        self.assertTrue(
            has_sentence(self.step, r"header", r"report", r"read"),
            "no sentence reads the header and the report",
        )
        self.assertTrue(
            has_sentence(self.step, r"read the report", r"before"),
            "no sentence orders the read ahead of the merge",
        )

    def test_step_four_never_merges_a_scope_failure_or_unknown(self):
        """Adversarial where: a run whose header prints `scope=failed` or
        `scope=unknown` is merged, passing work nobody measured."""
        for state in ("scope=failed", "scope=unknown"):
            self.assertIn(state, squash(self.step))
        self.assertTrue(
            has_sentence(
                self.step, r"scope=failed", r"scope=unknown", r"never merged"
            ),
            "no sentence sends a scope failure or unknown run away from the merge",
        )

    def test_step_four_merges_a_scoped_ok_run_from_its_worktree(self):
        """Adversarial where: a passing run's files are copied into the
        orchestrator's checkout instead of merged from a branch, losing the
        merge and its `--no-ff` record."""
        self.assertIn("scope=ok", squash(self.step))
        self.assertIn("--no-ff", self.step)
        self.assertTrue(
            has_sentence(self.step, r"scope=ok", r"branch", r"dispatch worktree"),
            "no sentence commits a passing run on a branch from its worktree",
        )

    def test_the_post_build_tester_runs_in_the_dispatch_worktree(self):
        """Adversarial where: the post-build tester reads the orchestrator's
        checkout, so a dispatched run's unmerged work is never measured."""
        self.assertTrue(
            has_sentence(self.step, r"tester", r"dispatch worktree", r"checkout"),
            "no sentence puts the post-build tester in the dispatch worktree",
        )

    def test_every_checker_keeps_its_claude_spawn(self):
        """Adversarial where: the pre-build tester, the post-build tester, the
        fix-loop tester or the validator is dispatched to a cheaper family, so
        the work is checked by the family that produced it."""
        self.assertTrue(
            has_sentence(
                self.step,
                r"checker",
                r"claude",
                r"pre-build tester",
                r"post-build tester",
                r"fix-loop tester",
                r"validator",
            ),
            "no sentence keeps every checker on Claude",
        )

    def test_the_fix_loop_spawns_a_claude_builder_in_the_dispatch_worktree(self):
        """Adversarial where: the fix of a dispatched run is sent to a
        headless child that has already exited, or opens a fresh worktree
        that knows nothing of the first."""
        self.assertTrue(
            has_sentence(
                numbered_step(self.text, 5), r"claude builder", r"dispatch worktree"
            ),
            "the fix loop does not put a Claude builder in the dispatch worktree",
        )

    def test_autopilot_names_that_the_build_dispatches_builders(self):
        """Adversarial where: autopilot describes the build as an Agent-tool
        spawn only, so a pipeline run never uses the dispatcher."""
        body = squash(autopilot_build_step(read(AUTOPILOT)))
        self.assertIn("compass dispatch", body)
        self.assertIn("builder", body)
        self.assertIn("checker", body)


if __name__ == "__main__":
    unittest.main()
