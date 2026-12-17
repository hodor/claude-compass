"""Tests for TASK-503's conventions identity index and the start-here
templates that carry it.

`sync` regenerates `.compass/conventions/index.md` from the convention
entries: one identity line per active rule carrying its id, tier and
summary, with draft and retired entries absent, byte-identical across
runs that change nothing, and fully generated rather than hand edited.
The capped start-here set counts the index against the 5,000 token cap,
so validate warns when the identity lines alone push the total over.
The builder, reviewer, tester and debug templates plus the session-start
rule name the file; every other agent template stays silent.

Adversarial themes: regeneration must not duplicate lines when an entry
is added or keep lines when a status flips; a generated file must not
preserve human edits; and the cap warning must fire exactly at the
breach, not for a store well under it.
"""

import datetime
import os
import shutil
import sys
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vaultlib  # noqa: E402
from commands import hot_path, sync, validate  # noqa: E402

TEMPLATES = Path(__file__).resolve().parents[2] / "templates"
CONVENTIONS_INDEX = ".compass/conventions/index.md"
CHECKED_AGENTS = ("builder.md", "reviewer.md", "tester.md", "debug.md")

INDEX_TEMPLATE = (
    "# Index\n\n## Specs\n\n- [[SPEC-001-existing]] - hand written, do not touch\n\n"
    "## Plans\n\n## Research\n\n## Decisions\n\n## Lessons\n\n## Handoffs\n"
)
CATALOG_TEMPLATE = (
    'lessons:\n  - file: "LESSON-known.md"\n    status: active\n    category: process\n'
    '    area: workflow\n    tags: [a]\n    score: 5\n    summary: "known lesson"\n'
)
SPEC_TEMPLATE = (
    "---\ntitle: Existing\ntype: spec\nstatus: approved\narea: w\ntags: [x]\n"
    "created: 2026-06-14\nupdated: 2026-06-14\n---\n\nbody\n"
)


def make_vault(test_case):
    """A throwaway vault under the worktree's `.compass/tmp/fixtures`, the
    plan's own fixture home, holding the minimal set sync accepts plus
    nothing else, so every measured number comes from the fixture."""
    base = Path(__file__).resolve().parents[3] / ".compass" / "tmp" / "fixtures"
    base.mkdir(parents=True, exist_ok=True)
    project = base / uuid.uuid4().hex
    project.mkdir()
    test_case.addCleanup(shutil.rmtree, project, True)
    root = project / ".compass"
    (root / "meta").mkdir(parents=True)
    (root / "specs").mkdir()
    (root / "lessons").mkdir()
    (root / "index.md").write_text(INDEX_TEMPLATE, encoding="utf-8")
    (root / "meta" / "lessons-catalog.yaml").write_text(CATALOG_TEMPLATE, encoding="utf-8")
    (root / "specs" / "SPEC-001-existing.md").write_text(SPEC_TEMPLATE, encoding="utf-8")
    return root


def write(root, rel, body):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    return path


def entry_body(conv_id, status, tier, summary):
    return (
        f"---\ntitle: Rule {conv_id}\ntype: convention\nid: {conv_id}\n"
        f"status: {status}\ntier: {tier}\npaths: [plugin/cli/**]\narea: cli\n"
        f'tags: [naming]\nsummary: "{summary}"\ncreated: 2026-12-05\n'
        f"updated: 2026-12-05\n---\n\n{summary}; see maincli.py:1.\n"
    )


def index_text(root):
    path = root / "conventions" / "index.md"
    if not path.exists():
        return None
    return path.read_text(encoding="utf-8")


def check_rows(test_case, cases):
    """Run every named case as its own subtest, collect each row's
    failure, and assert the collection is empty afterwards, so one
    failing row cannot hide the rest and the test method itself fails
    while any row failed."""
    failures = []
    for name, run in cases.items():
        with test_case.subTest(name=name):
            try:
                run()
            except Exception as exc:  # noqa: BLE001 - collected, not swallowed
                failures.append(f"{name}: {type(exc).__name__}: {exc}")
    test_case.assertEqual(failures, [], "; ".join(failures))


class ConventionsIndexTests(unittest.TestCase):
    def test_index_carries_one_identity_line_per_active_entry(self):
        """Adversarial where: two active entries differ only in tier. The
        index must hold one line per entry, each line carrying the id, the
        tier and the summary, so a reader can name the rule from its line
        alone."""
        root = make_vault(self)
        entries = [
            ("CONV-001", "mechanical", "name locals snake_case"),
            ("CONV-002", "judgment", "review findings cite the rule id"),
        ]
        for conv_id, tier, summary in entries:
            write(
                root,
                f"conventions/{conv_id}-x.md",
                entry_body(conv_id, "active", tier, summary),
            )
        sync.sync(root)
        text = index_text(root)
        self.assertIsNotNone(text, "sync did not generate conventions/index.md")
        cases = {}
        for conv_id, tier, summary in entries:

            def run(conv_id=conv_id, tier=tier, summary=summary):
                lines = [line for line in text.splitlines() if summary in line]
                self.assertEqual(
                    len(lines), 1, f"summary {summary!r} on {len(lines)} lines"
                )
                self.assertIn(conv_id, lines[0])
                self.assertIn(tier, lines[0])

            cases[f"{conv_id} {tier}"] = run
        check_rows(self, cases)

    def test_added_entry_appears_as_exactly_one_line(self):
        """Adversarial where: sync regenerates after an entry is added.
        The new entry must contribute exactly one line and the earlier
        lines must survive unchanged, so regeneration appends instead of
        duplicating or rewriting what a previous run wrote."""
        root = make_vault(self)
        first_summary = "name locals snake_case"
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "mechanical", first_summary),
        )
        sync.sync(root)
        first = index_text(root)
        self.assertIsNotNone(first, "sync did not generate conventions/index.md")
        second_summary = "review findings cite the rule id"
        write(
            root,
            "conventions/CONV-002-x.md",
            entry_body("CONV-002", "active", "judgment", second_summary),
        )
        sync.sync(root)
        text = index_text(root)
        self.assertIsNotNone(text, "sync did not regenerate conventions/index.md")
        cases = {
            "existing entry": (
                lambda: self.assertEqual(
                    [line for line in text.splitlines() if first_summary in line],
                    [line for line in first.splitlines() if first_summary in line],
                )
            ),
            "added entry": (
                lambda: self.assertEqual(
                    len([line for line in text.splitlines() if second_summary in line]), 1
                )
            ),
        }
        check_rows(self, cases)

    def test_retired_entry_disappears_from_the_index(self):
        """Adversarial where: an active entry flips to retired. Its line
        must vanish from the regenerated index while the active entries
        stay, so a retired rule never reaches a session's start-here
        read."""
        root = make_vault(self)
        retired_summary = "name locals snake_case"
        active_summary = "verbs first in commit subjects"
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "mechanical", retired_summary),
        )
        write(
            root,
            "conventions/CONV-002-x.md",
            entry_body("CONV-002", "active", "mechanical", active_summary),
        )
        sync.sync(root)
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "retired", "mechanical", retired_summary),
        )
        sync.sync(root)
        text = index_text(root)
        self.assertIsNotNone(text, "sync did not regenerate conventions/index.md")
        self.assertNotIn(retired_summary, text)
        self.assertIn(active_summary, text)

    def test_draft_entry_never_appears(self):
        """Adversarial where: a mined draft sits beside active entries. A
        draft must contribute no line, so a session never reads a rule
        the human has not approved."""
        root = make_vault(self)
        draft_summary = "name locals snake_case"
        active_summary = "verbs first in commit subjects"
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "draft", "mechanical", draft_summary),
        )
        write(
            root,
            "conventions/CONV-002-x.md",
            entry_body("CONV-002", "active", "mechanical", active_summary),
        )
        sync.sync(root)
        text = index_text(root)
        self.assertIsNotNone(text, "sync did not generate conventions/index.md")
        self.assertNotIn(draft_summary, text)
        self.assertIn(active_summary, text)

    def test_sync_with_no_entry_change_rewrites_nothing(self):
        """Adversarial where: sync runs twice over unchanged entries. The
        second run must reproduce the file byte for byte, so the hook
        that runs sync on every vault write never dirties a file that
        did not change."""
        root = make_vault(self)
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "mechanical", "name locals snake_case"),
        )
        sync.sync(root)
        path = root / "conventions" / "index.md"
        self.assertTrue(path.exists(), "sync did not generate conventions/index.md")
        first = path.read_bytes()
        sync.sync(root)
        self.assertEqual(first, path.read_bytes())

    def test_generated_index_discards_hand_edits(self):
        """Adversarial where: a human edits the generated index by hand.
        The next sync must drop the hand content, so a line added outside
        the entries cannot masquerade as a rule."""
        root = make_vault(self)
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "mechanical", "name locals snake_case"),
        )
        write(root, "conventions/index.md", "# Conventions\n\n- HAND EDITED stale line\n")
        sync.sync(root)
        text = index_text(root)
        self.assertIsNotNone(text, "sync did not regenerate conventions/index.md")
        self.assertNotIn("HAND EDITED stale line", text)
        self.assertIn("name locals snake_case", text)

    def test_cap_breach_warning_fires_only_when_identity_lines_breach(self):
        """Adversarial where: the identity lines alone push the capped set
        over the 5,000 token cap. Validate must warn on the breach and
        stay silent while the store is under the cap, so a store the cap
        cannot hold is caught instead of trimmed silently."""

        def under_cap():
            root = make_vault(self)
            write(
                root,
                "conventions/CONV-001-x.md",
                entry_body("CONV-001", "active", "mechanical", "name locals snake_case"),
            )
            sync.sync(root)
            _, warnings = validate.check_vault(root)
            self.assertFalse(
                [w for w in warnings if "hot path" in w],
                f"unexpected hot path warning under the cap: {warnings}",
            )

        def over_cap():
            root = make_vault(self)
            write(
                root,
                "conventions/CONV-001-x.md",
                entry_body("CONV-001", "active", "mechanical", "name locals snake_case"),
            )
            lines = []
            number = 0
            while vaultlib.count_tokens("\n".join(lines)) <= hot_path.HOT_PATH_CAP:
                number += 1
                lines.append(
                    f"- CONV-{number:03d} mechanical: bulk identity line number"
                    f" {number} prefers the plain form"
                )
            write(root, "conventions/index.md", "\n".join(lines) + "\n")
            _, warnings = validate.check_vault(root)
            self.assertTrue(
                [w for w in warnings if "hot path" in w],
                f"no hot path warning despite the breach: {warnings}",
            )

        check_rows(self, {"under cap": under_cap, "over cap": over_cap})


class StartHereTemplateTests(unittest.TestCase):
    def checked_templates(self):
        paths = [TEMPLATES / "agents" / name for name in CHECKED_AGENTS]
        paths.append(TEMPLATES / "rules" / "session-start.md")
        return paths

    def test_checked_agents_and_session_start_name_the_conventions_index(self):
        """Adversarial where: one of the agents whose work the review
        checks misses the new file. Each checked template and the
        session-start rule must name the conventions index beside the
        existing three files, so the identity lines reach every agent
        that starts a session or checks work."""
        cases = {
            str(path.relative_to(TEMPLATES)): (
                lambda path=path: self.assertTrue(
                    CONVENTIONS_INDEX in path.read_text(encoding="utf-8"),
                    f"{path.name} does not name {CONVENTIONS_INDEX}",
                )
            )
            for path in self.checked_templates()
        }
        check_rows(self, cases)

    def test_other_agent_templates_do_not_name_the_conventions_index(self):
        """Adversarial where: an agent outside the checked set gains the
        file reference. Every other agent template must stay silent, so
        the load stays on exactly the agents the plan names."""
        others = [
            path
            for path in (TEMPLATES / "agents").glob("*.md")
            if path.name not in CHECKED_AGENTS
        ]
        self.assertTrue(others, "no other agent templates found")
        cases = {
            path.name: (
                lambda path=path: self.assertFalse(
                    CONVENTIONS_INDEX in path.read_text(encoding="utf-8"),
                    f"{path.name} names {CONVENTIONS_INDEX}",
                )
            )
            for path in others
        }
        check_rows(self, cases)


class _LaterDay(datetime.date):
    """A `date` whose `today()` is a fixed day far from any real run."""

    @classmethod
    def today(cls):
        return datetime.date(2099, 1, 2)


class ConventionsIndexImplementationTests(unittest.TestCase):
    def test_sync_on_a_later_day_with_unchanged_entries_rewrites_nothing(self):
        """Adversarial where: the generated header stamps today's date.
        A sync on a later day over the same entries must leave the file
        byte-identical, so the hook's sync never dirties the index (and
        never resets its `created` date) just because the calendar moved."""
        root = make_vault(self)
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "mechanical", "name locals snake_case"),
        )
        sync.sync(root)
        path = root / "conventions" / "index.md"
        first = path.read_bytes()
        with mock.patch.object(sync.datetime, "date", _LaterDay):
            sync.sync(root)
        self.assertEqual(first, path.read_bytes())

    def test_identity_lines_order_by_number_past_three_digits(self):
        """Adversarial where: the sort key parses the id's number. CONV-999
        must precede CONV-1000, which a plain string sort reverses."""
        root = make_vault(self)
        for conv_id, summary in (("CONV-1000", "rule one thousand"), ("CONV-999", "rule nine")):
            write(
                root,
                f"conventions/{conv_id}-x.md",
                entry_body(conv_id, "active", "judgment", summary),
            )
        sync.sync(root)
        ids = [line.split()[1] for line in index_text(root).splitlines() if line.startswith("- CONV-")]
        self.assertEqual(ids, ["CONV-999", "CONV-1000"])

    def test_vault_without_a_store_gains_no_conventions_folder(self):
        """Adversarial where: the regenerator meets a vault with no store.
        Sync must create nothing, so a project that never adopted
        conventions gets no stray folder or empty index."""
        root = make_vault(self)
        report = sync.sync(root)
        self.assertFalse((root / "conventions").exists())
        self.assertEqual(report["conventions_index"], 0)

    def test_malformed_active_entry_is_skipped_without_breaking_sync(self):
        """Adversarial where: one entry fails to parse (unknown tier) beside
        a valid one. Sync must still write the valid line and drop the
        broken entry, never crash or emit a half-parsed rule."""
        root = make_vault(self)
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "sometimes", "broken tier rule"),
        )
        write(
            root,
            "conventions/CONV-002-x.md",
            entry_body("CONV-002", "active", "judgment", "valid rule"),
        )
        sync.sync(root)
        text = index_text(root)
        self.assertNotIn("broken tier rule", text)
        self.assertIn("- CONV-002 judgment - valid rule", text)

    def test_entries_stay_out_of_the_root_index(self):
        """Adversarial where: the root index heal lists every artifact. A
        convention entry must not be appended to the root index, so its
        summary does not load on the hot path twice."""
        root = make_vault(self)
        write(
            root,
            "conventions/CONV-001-x.md",
            entry_body("CONV-001", "active", "mechanical", "name locals snake_case"),
        )
        sync.sync(root)
        self.assertNotIn("CONV-001", (root / "index.md").read_text(encoding="utf-8"))

    def test_generated_output_covers_the_index_but_not_entries(self):
        """Adversarial where: the hook classifies a written path as sync's
        own output. The conventions index (either slash style) is
        generated; an entry file is a real edit that records a signal."""
        cases = {
            "index forward": lambda: self.assertTrue(
                sync._is_generated_output("C:/p/.compass/conventions/index.md")
            ),
            "index backslash": lambda: self.assertTrue(
                sync._is_generated_output("C:\\p\\.compass\\conventions\\index.md")
            ),
            "entry": lambda: self.assertFalse(
                sync._is_generated_output("C:/p/.compass/conventions/CONV-001-x.md")
            ),
        }
        check_rows(self, cases)

    def test_breakdown_names_a_missing_capped_file_at_zero(self):
        """Adversarial where: a capped file does not exist yet. The marker's
        per-file breakdown must still list it at 0, so every member of the
        capped set is named and none is silently omitted."""
        root = make_vault(self)
        breakdown = dict(sync._hot_path_breakdown(root, "# Index\n"))
        self.assertEqual(breakdown.get("conventions/index.md"), 0)
        self.assertEqual(list(breakdown), hot_path.HOT_PATH_FILES)


if __name__ == "__main__":
    unittest.main()
