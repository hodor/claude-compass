"""Building the labelled set from the review documents.

Adversarial themes: counting checkbox bullets outside Part B, labels taken from
the wrong heading, the reviewer's own answer ("Held by ...") leaking into the
idea text a method will be shown, id collisions across reviews, text encoding
on the Windows default, and dispute handling that must never overwrite an
agreed label.
"""

import re

import pytest

from helpers import REAL_REVIEWS, load, write_review

PART_B = """\
## Axis 1: planning

Sources from [[RESEARCH-axis-1]].

### New

- [x] **Draft search string per axis.** (Recommended) Each axis carries a draft search. (A1 F1. [1] [PRISMA-P 2015](https://doi.org/10.1186/2046-4053-4-1), Systematic Reviews 2015, read in full.)
- [ ] **Pilot the plan.** Each axis's search runs on a small sample first. (A1 F2. [5] [Kitchenham](https://example.org/k), report 2007, sections read.)

### Already held

- [ ] **A plan reviewed before research runs.** Question, where, out of scope. Held by SPEC-041 D-02 and the gate in step 7. (A1 F1. [1] [PRISMA-P 2015](https://doi.org/10.1186/2046-4053-4-1), Systematic Reviews 2015, read in full.)

## Gap passes

#### New

- [ ] **Recency as a ranking key.** Age cut the score by 2.4 points. (GA F3. [2] [Paper](https://example.org/p), 2024, abstract only.)

#### Already held

- [ ] **A warning on every output.** A notice on each generated item. Held in part by SPEC-044 D-01 and the pipeline rule. (GA F4. [3] [Help](https://example.org/h), 2026, read.)

## Similar research worth a look

1. [PRESS 2015 guideline](https://doi.org/10.1016/j.jclinepi.2016.01.021). Journal 2016, abstract only.
- a plain bullet that is not an idea
"""

PART_A_DECOYS = (
    "- [ ] **A Part A checkbox that is not an idea.** Evidence line.",
    "- [x] **Another Part A checkbox.** Evidence line.",
)


def _review(tmp_path, name="REVIEW-demo.md", part_b=PART_B):
    return write_review(tmp_path / name, part_a_bullets=PART_A_DECOYS, part_b=part_b)


def test_read_ideas_takes_every_part_b_checkbox_and_nothing_else(tmp_path):
    """Adversarial where: the count includes Part A checkboxes or the Similar
    research list, or stops at the first heading level and misses the
    `####` sections, so the set is smaller or larger than Part B holds."""
    build_set = load("build_set")
    ideas = build_set.read_ideas(_review(tmp_path))
    assert len(ideas) == 5
    assert [i["title"].rstrip(".") for i in ideas] == [
        "Draft search string per axis",
        "Pilot the plan",
        "A plan reviewed before research runs",
        "Recency as a ranking key",
        "A warning on every output",
    ]


def test_labels_follow_the_heading_not_the_tick_mark(tmp_path):
    """Adversarial where: a ticked box read as "new" or an unticked one as
    "held" (the tick records the human's choice, not novelty), or a label
    taken from the previous section after a heading change."""
    build_set = load("build_set")
    ideas = build_set.read_ideas(_review(tmp_path))
    labels = {i["title"].rstrip("."): i["label"] for i in ideas}
    assert labels == {
        "Draft search string per axis": "new",
        "Pilot the plan": "new",
        "A plan reviewed before research runs": "held",
        "Recency as a ranking key": "new",
        "A warning on every output": "held",
    }


def test_a_part_b_idea_outside_any_label_heading_is_refused(tmp_path):
    """Adversarial where: a checkbox bullet under neither New nor Already held
    is dropped silently, so the set no longer matches the review's count."""
    build_set = load("build_set")
    stray = "## Axis 1\n\n- [ ] **Unlabelled idea.** No heading above it.\n\n### New\n\n- [ ] **Fine.** Ok.\n"
    path = _review(tmp_path, part_b=stray)
    with pytest.raises(ValueError):
        build_set.read_ideas(path)


def test_held_clause_becomes_the_passage_and_leaves_the_idea_text(tmp_path):
    """Adversarial where: the reviewer's "Held by ..." sentence stays in the
    text a method is shown, handing it the answer; the passage field must
    still carry what the reviewer named, for both phrasings."""
    build_set = load("build_set")
    ideas = build_set.read_ideas(_review(tmp_path))
    by_title = {i["title"].rstrip("."): i for i in ideas}

    plain = by_title["A plan reviewed before research runs"]
    assert "SPEC-041 D-02" in plain["passage"]
    assert "Held by" not in plain["text"] and "SPEC-041" not in plain["text"]
    assert "Question, where, out of scope" in plain["text"]

    partial = by_title["A warning on every output"]
    assert "SPEC-044 D-01" in partial["passage"]
    assert "Held in part" not in partial["text"] and "SPEC-044" not in partial["text"]
    assert "A notice on each generated item" in partial["text"]

    for title in ("Draft search string per axis", "Recency as a ranking key"):
        assert by_title[title]["passage"] is None, title


def test_build_set_keeps_ids_unique_across_reviews_with_the_same_titles(tmp_path):
    """Adversarial where: two reviews both contain an idea with the same title;
    ids derived from the title or the position alone collide, and the later
    idea overwrites the earlier one when looked up by id."""
    build_set = load("build_set")
    first = _review(tmp_path, "REVIEW-first.md")
    second = _review(tmp_path, "REVIEW-second.md")
    ideas = build_set.build_set([first, second])
    assert len(ideas) == 10
    ids = [i["id"] for i in ideas]
    assert len(set(ids)) == 10
    assert [i["title"] for i in ideas[:5]] == [i["title"] for i in ideas[5:]]
    assert {i["review"] for i in ideas[:5]} != {i["review"] for i in ideas[5:]}


def _real_part_b_counts(path):
    """Count checkbox bullets of Part B, split by label, straight from the file."""
    text = path.read_text(encoding="utf-8")
    part_b = text.split("\n# Part B", 1)[1]
    label = None
    counts = {"new": 0, "held": 0}
    for line in part_b.splitlines():
        heading = re.match(r"#{2,4} (New|Already held)\s*$", line)
        if heading:
            label = "new" if heading.group(1) == "New" else "held"
        elif re.match(r"#{1,4} ", line):
            label = None
        elif re.match(r"- \[[ x]\] ", line):
            counts[label] += 1
    return counts


@pytest.mark.parametrize("path", REAL_REVIEWS, ids=lambda p: p.stem)
def test_real_reviews_yield_as_many_ideas_as_part_b_holds(path):
    """Adversarial where: the set silently loses or gains ideas on the real
    documents (inline markup, long bullets, heading variants) even though
    synthetic fixtures parse cleanly; every held idea must name a passage."""
    if not path.is_file():
        pytest.skip(f"the repository's own review document is absent: {path}")
    build_set = load("build_set")
    expected = _real_part_b_counts(path)
    ideas = build_set.read_ideas(path)
    assert len(ideas) == expected["new"] + expected["held"]
    assert sum(1 for i in ideas if i["label"] == "held") == expected["held"]
    assert all(i["passage"] for i in ideas if i["label"] == "held")
    assert not any(re.search(r"Held (in part )?by", i["text"]) for i in ideas)


def test_set_file_round_trips_text_outside_ascii(tmp_path):
    """Adversarial where: writing with the platform default encoding turns
    accented text and typographic quotes into mojibake or an exception, so the
    set a method reads differs from the set that was built."""
    build_set = load("build_set")
    ideas = [
        {"id": "r-1", "review": "R", "label": "new", "title": "Caf\u00e9 s\u00fcr", "text": "\u201cquoted\u201d na\u00efve \u2192 ok", "passage": None},
        {"id": "r-2", "review": "R", "label": "held", "title": "Plain", "text": "line one\nline two", "passage": "SPEC-041 D-02"},
    ]
    target = tmp_path / "set.json"
    build_set.write_set(ideas, target)
    assert build_set.load_set(target) == ideas


def _items():
    return [
        {"id": "a", "label": "held", "passage": "SPEC-041 D-02"},
        {"id": "b", "label": "new", "passage": None},
        {"id": "c", "label": "new", "passage": None},
        {"id": "d", "label": "held", "passage": "step 7"},
    ]


def test_disputes_are_exactly_the_ids_where_the_two_families_differ():
    """Adversarial where: every label is sent to the human, or a disputed one
    is missed because comparison stops at the first disagreement."""
    build_set = load("build_set")
    checker = {"a": "held", "b": "held", "c": "new", "d": "new"}
    assert build_set.find_disputes(_items(), checker) == ["b", "d"]
    agreed = {"a": "held", "b": "new", "c": "new", "d": "held"}
    assert build_set.find_disputes(_items(), agreed) == []


def test_every_label_must_be_checked_by_the_second_family():
    """Adversarial where: an idea the checker never answered is treated as
    agreed, so an unchecked label enters the final set."""
    build_set = load("build_set")
    with pytest.raises(ValueError):
        build_set.find_disputes(_items(), {"a": "held", "b": "new", "c": "new"})


def test_settling_changes_only_disputed_labels_and_requires_all_of_them():
    """Adversarial where: the human's settlement overwrites an agreed label,
    or a disputed idea with no settlement slips into the final set with the
    reviewer's unconfirmed label."""
    build_set = load("build_set")
    checker = {"a": "new", "b": "held", "c": "new", "d": "held"}
    final = build_set.settle_labels(_items(), checker, {"a": "held", "b": "new"})
    assert {i["id"]: i["label"] for i in final} == {"a": "held", "b": "new", "c": "new", "d": "held"}
    with pytest.raises(ValueError):
        build_set.settle_labels(_items(), checker, {"a": "held"})
    attempted_overwrite = build_set.settle_labels(
        _items(), checker, {"a": "held", "b": "new", "c": "held"}
    )
    assert {i["id"]: i["label"] for i in attempted_overwrite}["c"] == "new"
