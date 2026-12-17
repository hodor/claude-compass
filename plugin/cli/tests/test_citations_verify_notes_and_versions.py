"""Tests for three readings of a source line by `compass citations verify`.

A parenthetical that follows the venue and year is a note: the year and venue
are read from the text before it, and nothing inside it is compared. An id
inside a parenthetical that calls it wrong, earlier, superseded, retracted,
corrected or not resolving is not a cited id. A preprint line dated to a later
version of the arXiv record agrees; a year no version and no published record
holds does not.

Adversarial themes: a year inside a note read as the publication year; the
text of a note read as part of the venue; a wrong year or venue before the
note passed because a note followed; an id the line disowns retrieved and
flagged; a second id with no disowning words skipped; a year that no version
holds passed because some version exists.

Every reply comes from `LookupServices` or `VersionedServices` in
`fixtures/citations/`; no test opens a connection or reads a real key.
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
from fake_lookup_services import make_paper  # noqa: E402
from fake_versioned_services import VersionedServices  # noqa: E402

import citelib  # noqa: E402

TVCG = "IEEE Transactions on Visualization and Computer Graphics"
CGA = "IEEE Computer Graphics and Applications"
AUTHORS = (("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque"))


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    support.isolate_environment(monkeypatch, tmp_path, vault=True)


def run_lines(tmp_path, lines, papers, services=None):
    document = write_document(tmp_path, lines)
    services = services or build_services(papers)
    code, out, _ = run_verify(document, services)
    return code, out, services


def list_flags(out, field):
    return [line for line in out.splitlines() if f": {field}:" in line]


# --- a note after the venue and year -----------------------------------------

def build_visual_paper():
    return make_paper(
        "Evaluating Chart Generation Benchmarks", doi="10.9999/ve-001",
        arxiv="2407.99001", year=2025, venue=TVCG, authors=AUTHORS,
        on=("crossref", "arxiv"))


def build_note_line(venue="IEEE TVCG", year=2025,
                    note="(presented at IEEE VIS 2024)"):
    return ("1. **Evaluating Chart Generation Benchmarks.** "
            f"I. Halvorsen, P. Albuquerque. {venue} {year} {note}, "
            "arXiv 2407.99001, doi 10.9999/ve-001.")


def test_a_note_with_a_year_after_the_venue_and_year_is_not_compared(tmp_path):
    code, out, _ = run_lines(tmp_path, [build_note_line()],
                             [build_visual_paper()])
    assert not list_flags(out, "year"), out
    assert not list_flags(out, "venue"), out
    assert code == 0, out


def test_the_year_and_venue_are_read_from_the_text_before_the_note():
    source = citelib.parse_source_line(build_note_line())
    assert source["year"] == 2025
    assert source["venue"] == "IEEE TVCG"


def test_a_year_inside_a_note_that_precedes_the_year_is_not_the_year():
    source = citelib.parse_source_line(
        "1. **A Title.** I. Halvorsen. IEEE TVCG (presented at IEEE VIS 2024) "
        "2025, doi 10.9999/ve-001.")
    assert source["year"] == 2025
    assert source["venue"] == "IEEE TVCG"


def test_a_line_whose_only_year_is_inside_parentheses_keeps_that_year():
    source = citelib.parse_source_line(
        "1. **A Title.** I. Halvorsen. Journal of Tests (2019), "
        "doi 10.9999/ve-001.")
    assert source["year"] == 2019


def test_a_wrong_year_before_the_note_is_flagged(tmp_path):
    code, out, _ = run_lines(tmp_path, [build_note_line(year=2023)],
                             [build_visual_paper()])
    flags = list_flags(out, "year")
    assert flags and "'2023'" in flags[0] and "'2025'" in flags[0], out
    assert code == 1, out


def test_a_wrong_venue_before_the_note_is_flagged(tmp_path):
    code, out, _ = run_lines(tmp_path, [build_note_line(venue="ACM CHI")],
                             [build_visual_paper()])
    flags = list_flags(out, "venue")
    assert flags and "'ACM CHI'" in flags[0], out
    assert not list_flags(out, "year"), out
    assert code == 1, out


def test_a_note_naming_the_right_venue_does_not_excuse_a_wrong_venue(tmp_path):
    line = build_note_line(venue="ACM CHI",
                           note="(presented at IEEE TVCG 2025)")
    code, out, _ = run_lines(tmp_path, [line], [build_visual_paper()])
    assert list_flags(out, "venue"), out
    assert code == 1, out


# --- an id the line calls wrong ----------------------------------------------

def build_rainbow_papers():
    return [make_paper(
        "Rainbow Color Map Considered Harmful", doi="10.9999/rb-002",
        year=2007, venue=CGA,
        authors=(("David", "Borland"), ("Russell", "Taylor")),
        on=("crossref",))]


def build_rainbow_line(note):
    return ("1. **Rainbow Color Map Considered Harmful.** Borland and Taylor. "
            f"IEEE CG&A 2007, doi 10.9999/rb-002 {note}.")


@pytest.mark.parametrize("note", [
    "(the earlier DOI 10.9999/rb-001 does not resolve)",
    "(DOI 10.9999/rb-001 is wrong)",
    "(10.9999/rb-001 was superseded)",
    "(the retracted DOI 10.9999/rb-001)",
    "(corrected from 10.9999/rb-001)",
    "(an incorrect DOI, 10.9999/rb-001, appears elsewhere)",
])
def test_an_id_in_a_note_that_disowns_it_is_not_retrieved(tmp_path, note):
    code, out, services = run_lines(
        tmp_path, [build_rainbow_line(note)], build_rainbow_papers())
    assert "rb-001" not in out, out
    assert not [c for c in services.calls if "rb-001" in c["url"].lower()]
    assert code == 0, out


def test_the_ids_a_line_disowns_are_left_out_of_its_identifiers():
    source = citelib.parse_source_line(build_rainbow_line(
        "(the earlier DOI 10.9999/rb-001 does not resolve)"))
    assert source["idents"] == [("doi", "10.9999/rb-002")]


def test_an_id_in_a_note_that_does_not_disown_it_is_still_checked(tmp_path):
    code, out, _ = run_lines(
        tmp_path, [build_rainbow_line("(also DOI 10.9999/rb-001)")],
        build_rainbow_papers())
    assert "10.9999/rb-001" in out, out
    assert code == 1, out


def test_two_ids_with_no_disowning_words_are_both_checked(tmp_path):
    line = ("1. **Rainbow Color Map Considered Harmful.** Borland and Taylor. "
            "IEEE CG&A 2007, doi 10.9999/rb-002 and doi 10.9999/rb-001.")
    code, out, _ = run_lines(tmp_path, [line], build_rainbow_papers())
    assert "10.9999/rb-001 could not be checked" in out, out
    assert code == 1, out


def test_a_second_id_outside_a_note_is_still_compared_with_the_title(tmp_path):
    papers = build_rainbow_papers() + [make_paper(
        "An Unrelated Paper About Graph Layout", doi="10.9999/rb-001",
        year=2007, venue=CGA, authors=(("David", "Borland"),),
        on=("crossref",))]
    line = ("1. **Rainbow Color Map Considered Harmful.** Borland and Taylor. "
            "IEEE CG&A 2007, doi 10.9999/rb-002 and doi 10.9999/rb-001.")
    code, out, _ = run_lines(tmp_path, [line], papers)
    assert list_flags(out, "title"), out
    assert code == 1, out


def test_a_cited_id_stays_checked_beside_a_note_that_disowns_another(tmp_path):
    papers = [make_paper(
        "Rainbow Color Map Considered Harmful", doi="10.9999/rb-002",
        year=2010, venue=CGA,
        authors=(("David", "Borland"), ("Russell", "Taylor")),
        on=("crossref",))]
    line = build_rainbow_line("(the earlier DOI 10.9999/rb-001 is wrong)")
    code, out, _ = run_lines(tmp_path, [line], papers)
    assert list_flags(out, "year"), out
    assert code == 1, out


# --- a preprint line dated to a later version --------------------------------

PLANNING = "Visualizations for an Explainable Planning Agent"


def build_preprint_papers():
    return [make_paper(PLANNING, arxiv="1709.99017", year=2017, venue="",
                       authors=(("Tathagata", "Chakraborti"),
                                ("Kshitij", "Fadnis")), on=("arxiv",))]


def build_versioned_services(updated, papers=None):
    return VersionedServices(
        papers=papers or build_preprint_papers(), clock=support.FakeClock(),
        updated={"1709.99017": updated})


def build_version_line(year):
    return (f"1. **{PLANNING}.** Chakraborti, Fadnis. arXiv 1709.99017 "
            f"(v2, {year}); IJCAI {year} demo track version. Preprint (a "
            "version peer-reviewed).")


def test_a_year_the_arxiv_record_holds_as_its_updated_date_agrees(tmp_path):
    services = build_versioned_services("2018-03-02T11:00:00Z")
    code, out, _ = run_lines(tmp_path, [build_version_line(2018)], [],
                             services)
    assert not list_flags(out, "year"), out
    assert "0 year not checkable" in out, out
    assert code == 0, out


def test_the_first_posting_year_still_agrees(tmp_path):
    services = build_versioned_services("2018-03-02T11:00:00Z")
    code, out, _ = run_lines(tmp_path, [build_version_line(2017)], [],
                             services)
    assert not list_flags(out, "year"), out
    assert code == 0, out


@pytest.mark.parametrize("year", [2016, 2019, 2021])
def test_a_year_no_version_of_the_record_holds_is_flagged(tmp_path, year):
    services = build_versioned_services("2018-03-02T11:00:00Z")
    code, out, _ = run_lines(tmp_path, [build_version_line(year)], [],
                             services)
    flags = list_flags(out, "year")
    assert flags and f"'{year}'" in flags[0] and "'2017'" in flags[0], out
    assert code == 1, out


def test_an_entry_without_an_updated_date_dates_only_its_posting_year(tmp_path):
    code, out, _ = run_lines(tmp_path, [build_version_line(2018)],
                             build_preprint_papers())
    assert list_flags(out, "year"), out
    assert code == 1, out


def test_a_year_the_published_version_holds_agrees_beside_the_versions(
        tmp_path):
    papers = build_preprint_papers() + [make_paper(
        PLANNING, doi="10.9999/pl-777", arxiv="1709.99017", year=2019,
        venue="Fixture Conference", authors=(("Tathagata", "Chakraborti"),),
        on=("s2", "crossref"))]
    services = VersionedServices(
        papers=papers, clock=support.FakeClock(),
        updated={"1709.99017": "2018-03-02T11:00:00Z"})
    code, out, _ = run_lines(tmp_path, [build_version_line(2019)], [],
                             services)
    assert not list_flags(out, "year"), out
    assert code == 0, out


def test_the_atom_feed_keeps_the_updated_year_beside_the_published_year():
    raw = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><id>http://arxiv.org/abs/1709.99017v2</id>"
        "<published>2017-09-13T10:00:00Z</published>"
        "<updated>2018-03-02T11:00:00Z</updated>"
        "<title>A Title</title><author><name>A B</name></author></entry>"
        "</feed>")
    record = citelib.parse_atom_feed(raw)[0]
    assert record["year"] == 2017
    assert record["years"] == [2018]


@pytest.mark.parametrize("updated", ["", "<updated>soon</updated>"],
                         ids=["absent", "unreadable"])
def test_an_absent_or_unreadable_updated_date_adds_no_year(updated):
    raw = (
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        "<entry><id>http://arxiv.org/abs/1709.99017v1</id>"
        f"<published>2017-09-13T10:00:00Z</published>{updated}"
        "<title>A Title</title><author><name>A B</name></author></entry>"
        "</feed>")
    assert citelib.parse_atom_feed(raw)[0]["years"] == []


# --- a DOI written as Markdown link text -------------------------------------

def build_link_line():
    return ("1. **Evaluating Chart Generation Benchmarks.** Halvorsen, "
            "Albuquerque. IEEE TVCG 18(12), 2749-2758, 2025. "
            "[doi 10.9999/ve-001](https://doi.org/10.9999/ve-001). "
            "Experiments; 80 citations.")


def test_a_doi_written_as_markdown_link_text_ends_where_the_url_begins():
    source = citelib.parse_source_line(build_link_line())
    assert source["idents"] == [("doi", "10.9999/ve-001")]


def test_a_markdown_linked_doi_is_retrieved_and_compared(tmp_path):
    papers = [build_visual_paper()]
    code, out, services = run_lines(tmp_path, [build_link_line()], papers)
    assert "could not be checked" not in out, out
    assert code == 0, out
    wrong = build_link_line().replace("2025", "2021")
    code, out, _ = run_lines(tmp_path, [wrong], papers)
    assert list_flags(out, "year"), out
    assert code == 1, out
