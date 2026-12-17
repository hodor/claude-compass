"""Planted-error tests for `compass citations verify`.

Each test is one real error that a run over a document with 24 planted
errors passed in silence. Every case is a line that disagrees with its
retrieved record on one detail, written so the tolerance that excused it is
the only thing between the line and a flag: a preprint record that accepts
any later year, a year the retrieved record lists beside its own, a venue
that is a word group inside the record's venue, an acronym that spells its
letters from words of the record's venue in order, and a second author that
is never compared.

Every reply comes from `LookupServices` in
`fixtures/citations/fake_lookup_services.py`; no test opens a connection or
reads a real key.
"""

import os
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "citations"))

import citation_test_support as support  # noqa: E402
from citation_test_support import (  # noqa: E402
    build_services, run_verify, write_document)
from fake_lookup_services import (  # noqa: E402
    build_crossref_json, make_paper)

JOURNAL = "Information and Software Technology"
TITLE = "Snowball Guidelines for Reviews in Software Engineering"
NOTES = "Peer-reviewed. Citations: 12."


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    support.isolate_environment(monkeypatch, tmp_path, vault=True)


def build_crossref_paper(**fields):
    options = {"doi": "10.9999/pl-001", "year": 2010, "venue": JOURNAL,
               "on": ("crossref",),
               "authors": (("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque"))}
    options.update(fields)
    return make_paper(options.pop("title", TITLE), **options)


def build_preprint(**fields):
    options = {"doi": None, "arxiv": "2204.99001", "year": 2022, "venue": "",
               "on": ("arxiv",),
               "authors": (("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque"))}
    options.update(fields)
    return make_paper(options.pop("title", TITLE), **options)


def build_line(paper, *, authors="I. Halvorsen, P. Albuquerque", venue="",
               year=None, ident=None):
    year = paper["year"] if year is None else year
    if ident is None:
        ident = (f"doi {paper['doi']}" if paper["doi"]
                 else f"arXiv {paper['arxiv']}")
    where = f"{venue}, {year}." if venue else f"{year}."
    return (f"1. **{paper['title']}.** {authors}. {where} {NOTES} "
            f"{ident} . Relevance 5: the procedure.")


def check_line(tmp_path, line, paper, raw=None):
    document = write_document(tmp_path, [line])
    services = build_services([paper], raw=raw)
    return run_verify(document, services)


def list_mismatches(out, field):
    return [line for line in out.splitlines() if f": {field}:" in line]


@pytest.mark.parametrize("line_year", [2023, 2025], ids=[
    "one year after the preprint", "three years after the preprint"])
def test_a_preprint_line_dated_after_the_record_is_flagged_as_a_year_mismatch(
        tmp_path, line_year):
    """Adversarial where: a preprint record accepts any later year as the
    year of a journal version, so a line dated 2023 or 2025 for an arXiv
    record of 2022 passes however far the year is from the record."""
    paper = build_preprint()
    line = build_line(paper, venue="ACM CHI", year=line_year)
    code, out, _ = check_line(tmp_path, line, paper)
    assert list_mismatches(out, "year"), out
    assert code == 1, out


def test_a_line_year_the_crossref_record_lists_only_as_a_secondary_date_is_flagged(
        tmp_path):
    """Adversarial where: the record's other dates (its creation date) are
    counted as agreeing years, so a line one year after the issued year
    passes when Crossref dated the record's creation to that year."""
    paper = build_crossref_paper(year=2001)
    body = build_crossref_json(paper)
    body["message"]["created"] = {"date-parts": [[2002, 5, 1]]}
    line = build_line(paper, venue=JOURNAL, year=2002)
    code, out, _ = check_line(tmp_path, line, paper,
                              raw={("crossref", "id"): body})
    assert list_mismatches(out, "year"), out
    assert code == 1, out


@pytest.mark.parametrize("line_venue, record_venue", [
    ("Nature", "Nature Communications"),
    ("Epidemiology", "Journal of Clinical Epidemiology"),
], ids=["journal name that begins the record's", "journal name that ends the "
        "record's"])
def test_a_line_venue_that_is_a_word_group_inside_the_record_venue_is_flagged(
        tmp_path, line_venue, record_venue):
    """Adversarial where: a venue held inside the other as whole words counts
    as the same venue, so a different journal whose name is part of the
    record's journal name passes."""
    paper = build_crossref_paper(venue=record_venue)
    line = build_line(paper, venue=line_venue)
    code, out, _ = check_line(tmp_path, line, paper)
    assert list_mismatches(out, "venue"), out
    assert code == 1, out


@pytest.mark.parametrize("line_venue, record_venue", [
    ("IEEE TCG", "IEEE Transactions on Visualization and Computer Graphics"),
    ("ESE", "2011 International Symposium on Empirical Software Engineering "
            "and Measurement"),
], ids=["acronym that skips a word in the middle", "acronym that stops before "
        "the last word"])
def test_a_line_acronym_that_spells_only_some_words_of_the_record_venue_is_flagged(
        tmp_path, line_venue, record_venue):
    """Adversarial where: an acronym passes when its letters start words of
    the record's venue in order with any words left out between them, so a
    different venue whose letters are a subsequence of the right one's words
    passes."""
    paper = build_crossref_paper(venue=record_venue)
    line = build_line(paper, venue=line_venue)
    code, out, _ = check_line(tmp_path, line, paper)
    assert list_mismatches(out, "venue"), out
    assert code == 1, out


@pytest.mark.parametrize("record_authors, line_authors", [
    ((("Jessica", "Hullman"), ("Paul", "Resnick"), ("Eytan", "Adar")),
     "J. Hullman, R. Rosenthal, E. Adar"),
    ((("Lace", "Padilla"), ("Sarah", "Creem-Regehr"), ("Mary", "Hegarty")),
     "L. Padilla, S. Creswell, M. Hegarty"),
    ((("Dominik", "Moritz"), ("Chenglong", "Wang"), ("Greg", "Nelson")),
     "D. Moritz, C. Whitaker, G. Nelson"),
    ((("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque"), ("Rui", "Ocampo")),
     "I. Halvorsen, P. Albuquerque, R. Ocampa"),
], ids=["second of three, surname from nowhere",
        "second of three, similar surname",
        "second of three, other initial",
        "third of three"])
def test_a_wrong_later_author_surname_is_flagged_as_an_author_mismatch(
        tmp_path, record_authors, line_authors):
    """Adversarial where: only the first author of a line is compared, so a
    list whose second or third surname is another person's passes whenever
    the first surname is right."""
    paper = build_crossref_paper(authors=record_authors)
    line = build_line(paper, authors=line_authors, venue=JOURNAL)
    code, out, _ = check_line(tmp_path, line, paper)
    assert list_mismatches(out, "author"), out
    assert code == 1, out


@pytest.mark.parametrize("line_venue, record_venue", [
    ("IEEE TVCG", "IEEE Transactions on Visualization and Computer Graphics"),
    ("PNAS", "Proceedings of the National Academy of Sciences"),
    ("Nature Communications", "Nature Communications"),
], ids=["initials of every word", "organisation acronym", "identical name"])
def test_a_line_venue_that_names_the_record_venue_is_not_flagged(
        tmp_path, line_venue, record_venue):
    """Adversarial where: a fix that closes the substring and subsequence
    holes by demanding an exact venue turns every correct abbreviation into
    a flag."""
    paper = build_crossref_paper(venue=record_venue)
    line = build_line(paper, venue=line_venue)
    code, out, _ = check_line(tmp_path, line, paper)
    assert list_mismatches(out, "venue") == [], out
