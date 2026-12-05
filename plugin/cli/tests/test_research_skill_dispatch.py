"""Tests for the research skill's dispatch text: step 8 asks the routing policy
which family an axis starts on, sends that axis through `compass dispatch` with
a one-line brief and an explicit `--files` path when the start is not Claude,
and keeps the reviewer and the consolidation on Claude.

Adversarial themes: a researcher spawn that never asks the policy, a dispatched
axis with no file declaration so its write goes unmeasured, a `scope=failed` or
`scope=unknown` run whose path is kept, a start on Claude losing its spawn, and
the reviewer moved off Claude.
"""

import re
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]
RESEARCH = REPO / "plugin" / "skills" / "research" / "SKILL.md"


def read(path):
    return path.read_text(encoding="utf-8")


def squash(text):
    return re.sub(r"\s+", " ", text).lower()


def sentences(text):
    return re.split(r"(?<=[.!?])\s+", squash(text))


def has_sentence(text, *patterns):
    return any(all(re.search(p, s) for p in patterns) for s in sentences(text))


def step(text, number, heading):
    """The body of `### <number>. <heading>`, up to the next level-3 heading."""
    match = re.search(
        rf"^### {number}\. {re.escape(heading)}[^\n]*$(.*?)(?=^### )",
        text,
        re.MULTILINE | re.DOTALL,
    )
    assert match, f"research SKILL.md has no step {number} '{heading}'"
    return match.group(1)


class ResearchSkillDispatchTests(unittest.TestCase):
    def setUp(self):
        self.text = read(RESEARCH)
        self.step = step(self.text, 8, "Spawn one researcher per axis")

    def test_step_eight_asks_the_policy_which_family_an_axis_starts_on(self):
        """Adversarial where: researchers spawn without first asking the
        routing policy, so an axis never reaches a cheaper family."""
        body = squash(self.step)
        self.assertIn(
            "compass dispatch --explain researcher --task research-<axis>", body
        )
        self.assertIn("--complexity m", body)
        self.assertIn("start=", body)

    def test_step_eight_sends_the_axis_through_dispatch_with_a_brief_and_files(self):
        """Adversarial where: the researcher run carries no brief, or carries
        no `--files` declaration, so the scope check has nothing to measure."""
        body = squash(self.step)
        self.assertIn("compass dispatch researcher --task research-<axis>", body)
        self.assertIn("--brief", body)
        self.assertIn("--files", body)

    def test_a_dispatched_axis_writes_only_the_path_named_in_files(self):
        """Adversarial where: a dispatched researcher is free to write
        anywhere, so its work cannot be checked against a declaration."""
        self.assertTrue(
            has_sentence(self.step, r"only the path named in `--files`"),
            "no sentence bounds a dispatched axis to its declared path",
        )

    def test_a_scope_failure_or_unknown_path_is_not_kept(self):
        """Adversarial where: an axis whose write could not be measured, or
        measured outside its file, still contributes a research document."""
        body = squash(self.step)
        for state in ("scope=failed", "scope=unknown"):
            self.assertIn(state, body)
        self.assertTrue(
            has_sentence(
                self.step, r"scope=failed", r"scope=unknown", r"not kept"
            ),
            "no sentence keeps a scope failure or unknown run out of the research",
        )

    def test_a_start_on_claude_keeps_the_researcher_spawn(self):
        """Adversarial where: every axis is forced through dispatch, so a
        machine with only Claude can run no research."""
        self.assertTrue(
            has_sentence(self.step, r"start on `claude`", r"researcher", r"spawn"),
            "no sentence keeps the researcher spawn for a start on Claude",
        )

    def test_the_brief_stays_one_line(self):
        """Adversarial where: the brief carries a newline, which the
        dispatcher refuses because it travels as one argument."""
        self.assertTrue(
            has_sentence(self.step, r"brief", r"one line"),
            "no sentence keeps the axis brief to one line",
        )

    def test_every_axis_spawns_in_parallel_whichever_route_it_takes(self):
        """Adversarial where: dispatched axes run one at a time, paying a
        serial wait the direct spawns did not."""
        self.assertTrue(
            has_sentence(self.step, r"parallel", r"whichever route"),
            "no sentence spawns every axis in parallel on either route",
        )

    def test_the_reviewer_and_the_consolidation_stay_on_claude(self):
        """Adversarial where: the reviewer runs on the cheap family that wrote
        an axis, so the consolidation is judged by the same model."""
        reviewer_step = step(self.text, 9, "Consolidate with the reviewer")
        self.assertTrue(
            has_sentence(
                reviewer_step, r"reviewer", r"consolidation", r"claude"
            ),
            "no sentence keeps the reviewer and the consolidation on Claude",
        )


if __name__ == "__main__":
    unittest.main()
