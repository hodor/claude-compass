"""Corpus tests: the decision parser against sample vault documents.

Every non-mutated fixture is a sample decision record or spec written in the
shapes a vault holds. The five prose-decision ADRs (Decision sections with no
D-NN bullets) must parse `none-present`, proving the parser reads documents
written without the convention. The D-NN-authored documents must parse their
exact ID lists. Each `mutated-*` fixture is a sample document with one seeded
defect and must fail loud.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import decisionslib  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures" / "decisions"


def _ids(count):
    return ["D-%02d" % n for n in range(1, count + 1)]


# (fixture filename, expected outcome, expected ID list) per document.
CORPUS = [
    # Prose-decision ADRs: prose Decision sections, zero D-NN units.
    ("ADR-001-plant-catalog-as-bundled-data-pack.md", "none-present", []),
    ("ADR-002-harvest-notes-at-season-end.md", "none-present", []),
    ("ADR-003-drop-label-counter-file.md", "none-present", []),
    ("ADR-004-nested-garden-zones-with-tags.md", "none-present", []),
    ("ADR-005-sprout-command-owns-bookkeeping.md", "none-present", []),
    # D-NN-authored documents.
    ("SPEC-007-plan-decisions-survive-into-the-schedule.md", "parsed", _ids(6)),
    ("SPEC-009-configurable-growing-season.md", "parsed", _ids(1)),
    ("ADR-006-shared-plots-at-garden-root.md", "parsed", _ids(7)),
    ("ADR-007-plan-decision-coverage-gate.md", "parsed", _ids(9)),
    ("ADR-008-watering-tiers-at-install.md", "parsed", _ids(6)),
    # Seeded defects in sample documents. One broken bold close poisons the
    # whole document; the surviving bullets are still reported.
    (
        "mutated-SPEC-007-broken-bullet.md",
        "could-not-parse",
        ["D-01", "D-02", "D-04", "D-05", "D-06"],
    ),
    # A fence opened in prose and never closed swallows the Decision
    # section; the unterminated-fence flag keeps that loud.
    ("mutated-ADR-008-unterminated-fence.md", "could-not-parse", []),
    # A bare D- token inside a Decision section that has no parseable
    # bullets is evidence of entries the parser could not read.
    ("mutated-ADR-003-stray-token.md", "could-not-parse", []),
    # A fenced D-NN example inside the Decisions section is documentation;
    # only the real bullet parses.
    ("mutated-SPEC-009-fenced-example.md", "parsed", _ids(1)),
]


class DecisionCorpusTests(unittest.TestCase):
    def test_every_fixture_file_is_used_by_a_test(self):
        """Adversarial where: a fixture document sits in the folder, of any
        type or in a subfolder, and no test module names it, so its sample
        shape is never parsed and a parser regression on it passes."""
        sources = "\n".join(
            path.read_text(encoding="utf-8")
            for path in Path(__file__).parent.glob("test_*.py"))
        fixtures = [path for path in FIXTURES.rglob("*") if path.is_file()]
        self.assertTrue(fixtures, "the decision fixture folder is empty")
        unused = sorted(path.relative_to(FIXTURES).as_posix()
                        for path in fixtures if path.name not in sources)
        self.assertEqual(unused, [])

    def test_every_corpus_document(self):
        for filename, expected_outcome, expected_ids in CORPUS:
            with self.subTest(document=filename):
                text = (FIXTURES / filename).read_text(encoding="utf-8")
                decisions, outcome = decisionslib.extract_decisions(text)
                self.assertEqual(outcome, expected_outcome)
                self.assertEqual([d["id"] for d in decisions], expected_ids)

    def test_parsed_sample_documents_are_fully_trackable(self):
        for filename, expected_outcome, _ in CORPUS:
            if expected_outcome != "parsed" or filename.startswith("mutated-"):
                continue
            with self.subTest(document=filename):
                text = (FIXTURES / filename).read_text(encoding="utf-8")
                decisions, _ = decisionslib.extract_decisions(text)
                self.assertTrue(all(d["trackable"] for d in decisions))


if __name__ == "__main__":
    unittest.main()
