"""Source identification, known-set reading, recall and overlap.

Adversarial themes: the same paper written in different forms must count once,
extra or repeated sources must not move recall, and empty inputs must never be
reported as a score.
"""

import os

import pytest

from blinding_helpers import REPO_ROOT, load, source_line


def test_a_source_key_is_the_same_for_every_written_form_of_one_paper():
    """Adversarial where: a DOI or arXiv id written with a URL prefix, upper case,
    a version suffix or trailing punctuation maps to a different key than the
    plain form, so a found paper is missed against the known set and recall is
    understated."""
    score = load("score")
    rows = {
        "doi url with trailing space and period": ("https://doi.org/10.1145/2601248.2601268 .", "doi:10.1145/2601248.2601268"),
        "doi upper case with trailing period": ("DOI: 10.1136/BMJ-2023-078384.", "doi:10.1136/bmj-2023-078384"),
        "doi in parentheses": ("(10.1002/jrsm.1729)", "doi:10.1002/jrsm.1729"),
        "doi with trailing comma": ("see 10.1002/jrsm.1563, and", "doi:10.1002/jrsm.1563"),
        "doi on the dx host": ("https://dx.doi.org/10.1002/jrsm.1563", "doi:10.1002/jrsm.1563"),
        "arxiv with the word and a space": ("arXiv 2501.10120", "arxiv:2501.10120"),
        "arxiv with a version suffix": ("arXiv:2501.10120v2", "arxiv:2501.10120"),
        "arxiv abstract url with a version": ("https://arxiv.org/abs/2501.10120v3", "arxiv:2501.10120"),
        "arxiv pdf url": ("https://arxiv.org/pdf/2501.10120v1", "arxiv:2501.10120"),
        "arxiv written as its doi": ("10.48550/arXiv.2501.10120", "arxiv:2501.10120"),
    }
    for name, (text, expected) in rows.items():
        assert score.source_key(text) == expected, name


def test_a_source_key_prefers_the_doi_over_a_url_on_the_same_line():
    """Adversarial where: a line carrying a DOI plus a mirror URL (an accepted
    manuscript link) keys on the mirror, so the same paper gets two keys across
    two documents."""
    score = load("score")
    line = (
        "https://doi.org/10.1136/bmj-2023-078384 (accepted manuscript read: "
        "https://eprints.whiterose.ac.uk/id/eprint/214348/8/Hirt_etal.pdf)"
    )
    assert score.source_key(line) == "doi:10.1136/bmj-2023-078384"


def test_a_source_with_only_a_url_gets_a_stable_key_and_text_without_an_id_gets_none():
    """Adversarial where: a code repository source with no DOI is dropped from the
    known set (no key), or two spellings of one URL get different keys; a line with
    no identifier at all must give None, never an invented key."""
    score = load("score")
    plain = score.source_key("https://github.com/nealhaddaway/citationchaser .")
    slashed = score.source_key("https://github.com/nealhaddaway/citationchaser/")
    other = score.source_key("https://github.com/nealhaddaway/paperfetcher")
    assert plain is not None
    assert plain == slashed
    assert plain != other
    assert score.source_key("Relevance 5: a source with no identifier at all") is None


def test_found_sources_are_the_ids_on_numbered_lines_once_each_in_first_seen_order():
    """Adversarial where: a DOI mentioned in running prose counts as a found source,
    a paper listed twice in different forms counts twice, a numbered line with no
    id adds an empty entry, or the order of first appearance is lost."""
    score = load("score")
    text = "\n".join(
        [
            "# Findings",
            "A claim cites 10.9999/prose.only in a sentence, not in the source list.",
            "",
            "## Sources",
            source_line(1, "First", doi="10.9999/First.A"),
            source_line(2, "Second", arxiv="2501.10120v2"),
            "3. **No identifier here.** A. Author. Relevance 4: nothing to key on.",
            source_line(4, "First again", doi="10.9999/first.a"),
            source_line(10, "Tenth", arxiv="2403.09295"),
            "- 10.9999/bullet.not.numbered",
        ]
    )
    assert score.parse_found_sources(text) == [
        "doi:10.9999/first.a",
        "arxiv:2501.10120",
        "arxiv:2403.09295",
    ]


def test_a_text_with_no_source_lines_has_no_found_sources():
    """Adversarial where: a researcher answer with no source list raises or returns
    a non-list instead of an empty list that scores as recall 0."""
    score = load("score")
    assert score.parse_found_sources("I found nothing useful.\n") == []
    assert score.parse_found_sources("") == []


def test_the_known_set_keeps_sources_scored_four_or_five_only():
    """Adversarial where: the cut at relevance 4 is off by one (a 3 is kept or a 4 is
    lost), a table row or bullet or prose line that mentions relevance is read as a
    source, or a code source with no DOI is lost from the known set."""
    score = load("score")
    text = "\n".join(
        [
            "Relevance is 1 to 5 against the axis question.",
            "",
            source_line(1, "Five", doi="10.9999/five", relevance=5),
            source_line(2, "Four", arxiv="2307.02612", relevance=4),
            source_line(3, "Three", doi="10.9999/three", relevance=3),
            source_line(4, "Two", doi="10.9999/two", relevance=2),
            source_line(5, "One", doi="10.9999/one", relevance=1),
            source_line(6, "Repository", url="https://github.com/nealhaddaway/citationchaser", relevance=5),
            "| 7 | Table row | 1 | Relevance 5: cited-by (OpenAlex) | 10.9999/table |",
            "- Relevance 5: 10.9999/bullet",
        ]
    )
    known = score.read_known_set(text)
    assert sorted(known) == sorted(
        [
            "doi:10.9999/five",
            "arxiv:2307.02612",
            score.source_key("https://github.com/nealhaddaway/citationchaser"),
        ]
    )


def test_the_known_set_reads_a_real_research_axis_document():
    """Adversarial where: the reader works on a hand-built fixture but fails on the
    real document layout (bold titles, parenthesised mirror links, two ids on one
    line)."""
    score = load("score")
    path = REPO_ROOT.joinpath(
        os.environ.get("COMPASS_BLINDING_AXIS_DOC") or ".compass/research/RESEARCH-axis-3.md"
    )
    if not path.is_file():
        pytest.skip(f"the repository's own research document is absent: {path}")
    known = score.read_known_set(path.read_text(encoding="utf-8"))
    assert known and all(":" in key for key in known)
    assert len(known) == len(set(known))


def test_recall_is_the_share_of_the_known_set_found():
    """Adversarial where: recall is diluted by sources outside the known set (that
    is precision), inflated by a repeated found source, or reported as a number when
    the known set is empty."""
    score = load("score")
    known = ["doi:10.9999/a", "doi:10.9999/b", "doi:10.9999/c", "doi:10.9999/d"]
    rows = {
        "half found": (["doi:10.9999/a", "doi:10.9999/b"], 0.5),
        "extras do not dilute": (["doi:10.9999/a", "doi:10.9999/x", "doi:10.9999/y", "doi:10.9999/z"], 0.25),
        "repeats count once": (["doi:10.9999/a", "doi:10.9999/a", "doi:10.9999/a"], 0.25),
        "nothing found": ([], 0.0),
        "all found plus extras": (known + ["doi:10.9999/x"], 1.0),
    }
    for name, (found, expected) in rows.items():
        assert score.recall(known, found) == pytest.approx(expected), name
    assert score.recall([], ["doi:10.9999/a"]) is None


def test_overlap_is_the_shared_share_of_all_sources_either_run_found():
    """Adversarial where: overlap divides by one run's size instead of the union,
    counts repeats, differs by argument order, or divides by zero when neither run
    found anything."""
    score = load("score")
    a = ["doi:10.9999/a", "doi:10.9999/b", "doi:10.9999/c"]
    b = ["doi:10.9999/b", "doi:10.9999/c", "doi:10.9999/d"]
    assert score.overlap(a, b) == pytest.approx(0.5)
    assert score.overlap(b, a) == pytest.approx(0.5)
    assert score.overlap(a + a, b) == pytest.approx(0.5)
    assert score.overlap(a, a) == pytest.approx(1.0)
    assert score.overlap(a, []) == pytest.approx(0.0)
    assert score.overlap([], []) is None
