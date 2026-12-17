"""Tests for the venue, year, label and title readings of `compass citations
verify` that real research documents needed.

A short venue name that is not the initials of the full name (ASSETS, ACM MM,
NeurIPS) or whose initials are blocked by an extra word (CHIIR, CVPR) is read
through the venue table `venue_names.yaml`, which a project extends in
`.compass/meta/venue_names.yaml`. A leading `Proceedings of`, `In` or an
ordinal is set aside before venues are compared; a page range, an article
number or an unclosed parenthetical is not part of the venue. A conference
year one before the record's year is reported under its own status. An id
after a label such as `Follow-on:` is a second work, retrieved and reported
under its label and never compared with the line. Titles that differ only in
spacing agree.

Adversarial themes: a short name the table knows accepted against another
venue's record; a leading word that lets a wrong venue through; a year two or
more apart, or a line dated after the record, excused as a conference year; a
journal line excused as a conference; a labelled id compared with the line's
authors, year and title; a labelled id left unretrieved in silence; a title
that differs in more than spacing agreeing.

Every reply comes from `LookupServices` in `fixtures/citations/`; no test
opens a connection or reads a real key.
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

import citelib  # noqa: E402

TITLE = "Evaluating Chart Generation Benchmarks"
AUTHORS = (("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque"))
NEXT_YEAR_STATUS = "year: conference year, record dated the next year"
STATED_STATUS = "year: the line states the record's year"


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    support.isolate_environment(monkeypatch, tmp_path, vault=True)


def build_paper(venue, year=2020, doi="10.9999/rd-001", title=TITLE):
    return make_paper(title, doi=doi, year=year, venue=venue,
                      authors=AUTHORS, on=("crossref",))


def build_line(venue, year=2020, doi="10.9999/rd-001", title=TITLE,
               number=1, extra=""):
    return (f"{number}. **{title}.** I. Halvorsen, P. Albuquerque. "
            f"{venue} {year}. doi {doi}{extra}. Relevance 5: the method.")


def run_lines(tmp_path, lines, papers):
    document = write_document(tmp_path, lines)
    services = build_services(papers)
    code, out, _ = run_verify(document, services)
    return code, out


def list_flags(out, field):
    return [line for line in out.splitlines()
            if f": {field}:" in line and "conference year" not in line
            and "the line states" not in line]


def check_venue(tmp_path, line_venue, record_venue, year=2020):
    return run_lines(tmp_path, [build_line(line_venue, year)],
                     [build_paper(record_venue, year)])


# --- a short name through the venue table ------------------------------------

AGREEING_VENUES = [
    ("ACM CHIIR", "ACM SIGIR Conference on Human Information Interaction "
                  "and Retrieval"),
    ("ACM ASSETS", "Proceedings of the 20th International ACM SIGACCESS "
                   "Conference on Computers and Accessibility"),
    ("ACM MM", "Proceedings of the 33rd ACM International Conference on "
               "Multimedia"),
    ("NeurIPS", "Advances in Neural Information Processing Systems 38"),
    ("CVPR", "2025 IEEE/CVF Conference on Computer Vision and Pattern "
             "Recognition (CVPR)"),
    ("ICML", "Proceedings of the 40th International Conference on Machine "
             "Learning"),
    ("EMNLP", "Proceedings of the 2021 Conference on Empirical Methods in "
              "Natural Language Processing"),
    ("NAACL", "Proceedings of the 2019 Conference of the North American "
              "Chapter of the Association for Computational Linguistics"),
    ("ACL", "Proceedings of the 58th Annual Meeting of the Association for "
            "Computational Linguistics"),
    ("ECCV", "European Conference on Computer Vision"),
    ("ICCV", "2021 IEEE/CVF International Conference on Computer Vision"),
    ("UIST", "Proceedings of the 35th Annual ACM Symposium on User "
             "Interface Software and Technology"),
    ("IUI", "Proceedings of the 25th International Conference on "
            "Intelligent User Interfaces"),
    ("SIGIR", "Proceedings of the 45th International ACM SIGIR Conference "
              "on Research and Development in Information Retrieval"),
    ("PNAS", "Proceedings of the National Academy of Sciences"),
    ("IEEE VISSOFT", "2009 5th IEEE International Workshop on Visualizing "
                     "Software for Understanding and Analysis"),
    ("CHI", "Proceedings of the SIGCHI Conference on Human Factors in "
            "Computing Systems"),
]


@pytest.mark.parametrize("line_venue, record_venue", AGREEING_VENUES,
                         ids=[v for v, _ in AGREEING_VENUES])
def test_a_short_name_the_table_knows_agrees_with_its_full_name(
        tmp_path, line_venue, record_venue):
    code, out = check_venue(tmp_path, line_venue, record_venue)
    assert not list_flags(out, "venue"), out
    assert code == 0, out


DIFFERENT_VENUES = [
    ("NeurIPS", "Proceedings of the 40th International Conference on "
                "Machine Learning"),
    ("ICML", "Advances in Neural Information Processing Systems 38"),
    ("ACM ASSETS", "Proceedings of the SIGCHI Conference on Human Factors "
                   "in Computing Systems"),
    ("SIGIR", "ACM SIGIR Conference on Human Information Interaction and "
              "Retrieval"),
    ("ACM MM", "IEEE Transactions on Multimedia"),
    ("CVPR", "2021 IEEE/CVF International Conference on Computer Vision"),
    ("ACL", "Proceedings of the 2019 Conference of the North American "
            "Chapter of the Association for Computational Linguistics"),
    ("CHIIR", "Proceedings of the 45th International ACM SIGIR Conference "
              "on Research and Development in Information Retrieval"),
    ("IEEE VISSOFT", "Proceedings of the IEEE Conference on Visual "
                     "Analytics Science and Technology"),
    ("CHI", "Proceedings of the 40th International Conference on Machine "
            "Learning"),
]


@pytest.mark.parametrize("line_venue, record_venue", DIFFERENT_VENUES,
                         ids=[f"{v} against another venue"
                              for v, _ in DIFFERENT_VENUES])
def test_a_short_name_the_table_knows_is_flagged_against_another_venue(
        tmp_path, line_venue, record_venue):
    code, out = check_venue(tmp_path, line_venue, record_venue)
    assert list_flags(out, "venue"), out
    assert code == 1, out


def test_the_shipped_table_names_the_venues_of_the_families_found():
    table = citelib.load_venue_table()
    for name in ("chi", "uist", "cscw", "iui", "vis", "tvcg", "eurovis",
                 "assets", "mm", "vissoft", "neurips", "icml", "iclr", "acl", "emnlp",
                 "naacl", "cvpr", "iccv", "eccv", "siggraph", "sigir",
                 "chiir", "kdd", "www", "icse", "fse", "ase", "esem",
                 "pnas"):
        assert name in table, name
        assert table[name]["words"], name


def test_a_project_table_adds_a_short_name(tmp_path):
    meta = tmp_path / ".compass" / "meta"
    meta.mkdir()
    (meta / "venue_names.yaml").write_text(
        'venues:\n  - name: "FOOCONF"\n    words: "frobnication quux"\n'
        '    kind: "conference"\n', encoding="utf-8")
    record = "Proceedings of the Symposium on Frobnication and Quux Systems"
    code, out = check_venue(tmp_path, "FOOCONF", record)
    assert not list_flags(out, "venue"), out
    assert code == 0, out
    code, out = run_lines(
        tmp_path, [build_line("FOOCONF", doi="10.9999/rd-002")],
        [build_paper("Nature Communications", doi="10.9999/rd-002")])
    assert list_flags(out, "venue"), out


def test_a_project_table_removes_a_shipped_short_name(tmp_path):
    meta = tmp_path / ".compass" / "meta"
    meta.mkdir()
    (meta / "venue_names.yaml").write_text(
        'venues:\n  - name: "ASSETS"\n    remove: true\n', encoding="utf-8")
    record = ("Proceedings of the 20th International ACM SIGACCESS "
              "Conference on Computers and Accessibility")
    code, out = check_venue(tmp_path, "ACM ASSETS", record)
    assert list_flags(out, "venue"), out


def test_a_project_table_that_cannot_be_read_leaves_the_shipped_one(tmp_path):
    meta = tmp_path / ".compass" / "meta"
    meta.mkdir()
    (meta / "venue_names.yaml").write_bytes(b"\xff\xfe not text \x00")
    code, out = check_venue(
        tmp_path, "NeurIPS",
        "Advances in Neural Information Processing Systems 38")
    assert not list_flags(out, "venue"), out


# --- leading words and an edition ordinal ------------------------------------

@pytest.mark.parametrize("line_venue", [
    "Proceedings of CHI", "Proc. CHI", "In CHI", "Proceedings of the CHI",
    "In Proceedings of ACM CHI", "33rd ACM CHI",
])
def test_leading_words_of_a_venue_are_set_aside_before_comparing(
        tmp_path, line_venue):
    record = ("Proceedings of the SIGCHI Conference on Human Factors in "
              "Computing Systems")
    code, out = check_venue(tmp_path, line_venue, record)
    assert not list_flags(out, "venue"), out
    assert code == 0, out


@pytest.mark.parametrize("line_venue", [
    "Proceedings of UIST", "Proc. NeurIPS", "In ICML",
])
def test_leading_words_do_not_excuse_a_different_venue(tmp_path, line_venue):
    record = ("Proceedings of the SIGCHI Conference on Human Factors in "
              "Computing Systems")
    code, out = check_venue(tmp_path, line_venue, record)
    assert list_flags(out, "venue"), out
    assert code == 1, out


def test_a_flagged_venue_prints_the_text_the_line_has(tmp_path):
    code, out = check_venue(tmp_path, "Proceedings of UIST", "Nature")
    flags = list_flags(out, "venue")
    assert flags and "'Proceedings of UIST'" in flags[0], out


# --- page ranges, article numbers and an unclosed parenthetical --------------

AAAI = "Proceedings of the International AAAI Conference on Web and Social Media"


@pytest.mark.parametrize("text, venue", [
    (AAAI + " 10, 259-268 (conference", AAAI),
    (AAAI + " 10, 259\u2013268", AAAI),
    ("BMJ Open 13, e067624", "BMJ Open"),
    ("BMJ Open 13(6), e067624", "BMJ Open"),
    ("Scientific Reports 12, Article 4521", "Scientific Reports"),
    ("Journal of Tests 12, 33-40", "Journal of Tests"),
    ("Journal of Tests (conference", "Journal of Tests"),
    ("Journal of Tests 12(3", "Journal of Tests"),
])
def test_a_page_range_an_article_number_or_an_open_note_is_not_the_venue(
        text, venue):
    source = citelib.parse_source_line(
        f"1. **A Title.** I. Halvorsen. {text} 2016) doi 10.9999/rd-001.")
    assert source["venue"] == venue, source


def test_a_venue_that_ends_in_a_word_is_kept_whole():
    source = citelib.parse_source_line(
        "1. **A Title.** I. Halvorsen. Journal of Tests, 2016. "
        "doi 10.9999/rd-001.")
    assert source["venue"] == "Journal of Tests"


def test_a_line_with_a_page_range_after_the_venue_is_not_flagged(tmp_path):
    line = ("1. **Evaluating Chart Generation Benchmarks.** I. Halvorsen, "
            "P. Albuquerque. Journal of Fixtures 13, e067624, 2020. "
            "doi 10.9999/rd-001.")
    code, out = run_lines(tmp_path, [line],
                          [build_paper("Journal of Fixtures")])
    assert not list_flags(out, "venue"), out
    assert code == 0, out


# --- a conference year one before the record's year --------------------------

MM = "Proceedings of the 33rd ACM International Conference on Multimedia"


def test_a_conference_line_one_year_before_the_record_has_its_own_status(
        tmp_path):
    code, out = run_lines(tmp_path, [build_line("ACM MM", 2024)],
                          [build_paper(MM, 2025)])
    assert NEXT_YEAR_STATUS in out, out
    assert not list_flags(out, "year"), out
    assert "1 conference year, record dated the next year" in out, out
    assert "0 to fix" in out, out
    assert code == 0, out


def test_a_record_that_marks_proceedings_makes_the_line_a_conference(
        tmp_path):
    record = "Proceedings of the Fixture Symposium on Charts"
    code, out = run_lines(tmp_path, [build_line(record, 2024)],
                          [build_paper(record, 2025)])
    assert NEXT_YEAR_STATUS in out, out
    assert code == 0, out


@pytest.mark.parametrize("record_year", [2026, 2027])
def test_a_conference_line_two_or_more_years_before_the_record_is_flagged(
        tmp_path, record_year):
    code, out = run_lines(tmp_path, [build_line("ACM MM", 2024)],
                          [build_paper(MM, record_year)])
    flags = list_flags(out, "year")
    assert flags and "'2024'" in flags[0], out
    assert NEXT_YEAR_STATUS not in out, out
    assert code == 1, out


def test_a_conference_line_dated_after_the_record_is_flagged(tmp_path):
    code, out = run_lines(tmp_path, [build_line("ACM MM", 2026)],
                          [build_paper(MM, 2025)])
    assert list_flags(out, "year"), out
    assert code == 1, out


def test_a_journal_line_one_year_before_the_record_is_flagged(tmp_path):
    code, out = run_lines(
        tmp_path, [build_line("Journal of Fixtures", 2024)],
        [build_paper("Journal of Fixtures", 2025)])
    assert list_flags(out, "year"), out
    assert NEXT_YEAR_STATUS not in out, out
    assert code == 1, out


def test_a_table_journal_line_one_year_before_the_record_is_flagged(
        tmp_path):
    record = "IEEE Transactions on Visualization and Computer Graphics"
    code, out = run_lines(tmp_path, [build_line("IEEE TVCG", 2024)],
                          [build_paper(record, 2025)])
    assert list_flags(out, "year"), out
    assert code == 1, out


def test_a_preprint_record_one_year_after_a_conference_line_is_flagged(
        tmp_path):
    paper = make_paper(TITLE, arxiv="2204.99001", year=2025, venue="",
                       authors=AUTHORS, on=("arxiv",))
    line = (f"1. **{TITLE}.** I. Halvorsen, P. Albuquerque. ACM MM 2024. "
            "arXiv 2204.99001. Relevance 5: the method.")
    code, out = run_lines(tmp_path, [line], [paper])
    assert list_flags(out, "year"), out
    assert code == 1, out


def test_the_next_year_status_does_not_hide_a_wrong_author(tmp_path):
    line = build_line("ACM MM", 2024).replace("Halvorsen", "Zimmermann")
    code, out = run_lines(tmp_path, [line], [build_paper(MM, 2025)])
    assert NEXT_YEAR_STATUS in out, out
    assert list_flags(out, "author"), out
    assert code == 1, out


# --- an id after a label is a second work ------------------------------------

def build_labelled_papers():
    return [build_paper("Journal of Fixtures"),
            make_paper("A Different Follow-on Paper About Notes",
                       doi="10.9999/fo-002", year=2031,
                       venue="Another Journal",
                       authors=(("Zoe", "Quentin"),), on=("crossref",))]


def build_labelled_line(label, note=""):
    return (f"1. **{TITLE}.** I. Halvorsen, P. Albuquerque. Journal of "
            f"Fixtures 2020. doi 10.9999/rd-001. Type: peer-reviewed. "
            f"{label} Quentin, \"A Different Follow-on Paper\", Another "
            f"Journal 2031, https://doi.org/10.9999/fo-002{note}.")


LABELS = ["Follow-on:", "See also:", "Extended version:", "Erratum:",
          "Correction:", "Replication:"]


@pytest.mark.parametrize("label", LABELS)
def test_an_id_after_a_label_is_not_the_cited_id(label):
    source = citelib.parse_source_line(build_labelled_line(label))
    assert source["idents"] == [("doi", "10.9999/rd-001")], source
    assert source["labelled"] == [(label.rstrip(":"), "doi",
                                   "10.9999/fo-002")], source
    assert source["year"] == 2020, source
    assert source["venue"] == "Journal of Fixtures", source


@pytest.mark.parametrize("label", LABELS)
def test_an_id_after_a_label_is_retrieved_and_not_compared(tmp_path, label):
    code, out = run_lines(tmp_path, [build_labelled_line(label)],
                          build_labelled_papers())
    assert "10.9999/fo-002" in out, out
    assert label.rstrip(":") in out, out
    assert "A Different Follow-on Paper About Notes" in out, out
    for field in ("author", "year", "venue", "title"):
        assert not list_flags(out, field), out
    assert code == 0, out


def test_a_labelled_id_that_no_service_returns_is_reported(tmp_path):
    code, out = run_lines(tmp_path, [build_labelled_line("Follow-on:")],
                          build_labelled_papers()[:1])
    assert "Follow-on" in out and "10.9999/fo-002 could not be checked" in out
    assert code == 1, out


def test_the_cited_id_is_still_compared_beside_a_labelled_one(tmp_path):
    line = build_labelled_line("Follow-on:").replace("Fixtures 2020",
                                                     "Fixtures 2018")
    code, out = run_lines(tmp_path, [line], build_labelled_papers())
    assert list_flags(out, "year"), out
    assert code == 1, out


def test_an_id_before_a_label_and_one_after_it_are_read_apart():
    line = ("1. **A Title.** I. Halvorsen. Journal of Tests 2016. "
            "doi 10.9999/rd-001. Erratum: https://doi.org/10.9999/er-001 "
            "and arXiv 2204.99001, See also: doi 10.9999/sa-001.")
    source = citelib.parse_source_line(line)
    assert source["idents"] == [("doi", "10.9999/rd-001")]
    assert source["labelled"] == [
        ("Erratum", "doi", "10.9999/er-001"),
        ("Erratum", "arxiv", "2204.99001"),
        ("See also", "doi", "10.9999/sa-001")]


def test_a_line_with_no_label_has_no_labelled_ids():
    source = citelib.parse_source_line(build_line("Journal of Tests"))
    assert source["labelled"] == []


def test_an_id_in_a_label_word_that_is_not_a_label_is_cited():
    line = ("1. **A Title.** I. Halvorsen. Journal of Tests 2016. "
            "Followed on later; doi 10.9999/rd-001.")
    assert citelib.parse_source_line(line)["idents"] == [
        ("doi", "10.9999/rd-001")]


# --- titles that differ in spacing -------------------------------------------

def test_a_record_title_with_a_missing_space_agrees(tmp_path):
    line = build_line("Journal of Fixtures", title="Ready to Fight Now")
    paper = build_paper("Journal of Fixtures", title="Ready toFight Now")
    code, out = run_lines(tmp_path, [line], [paper])
    assert not list_flags(out, "title"), out
    assert code == 0, out


def test_a_record_title_with_an_extra_space_agrees(tmp_path):
    line = build_line("Journal of Fixtures", title="Ready toFight Now")
    paper = build_paper("Journal of Fixtures", title="Ready to Fight Now")
    code, out = run_lines(tmp_path, [line], [paper])
    assert not list_flags(out, "title"), out
    assert code == 0, out


@pytest.mark.parametrize("record_title", [
    "Ready toFlight Now", "Ready to Fight Later", "Steady to Fight Now",
])
def test_a_title_that_differs_in_more_than_spacing_is_flagged(
        tmp_path, record_title):
    line = build_line("Journal of Fixtures", title="Ready to Fight Now")
    paper = build_paper("Journal of Fixtures", title=record_title)
    code, out = run_lines(tmp_path, [line], [paper])
    assert list_flags(out, "title"), out
    assert code == 1, out


# --- a year the line states as the record's -----------------------------------

def build_noted_line(note, year=2016, venue="Journal of Fixtures"):
    return (f"1. **{TITLE}.** I. Halvorsen, P. Albuquerque. {venue} {year} "
            f"{note}. doi 10.9999/rd-001. Relevance 5: the method.")


def run_noted(tmp_path, note, record_year=2021, year=2016,
              venue="Journal of Fixtures"):
    return run_lines(tmp_path, [build_noted_line(note, year, venue)],
                     [build_paper(venue, record_year)])


@pytest.mark.parametrize("note", [
    "(conference 2016; Crossref lists the online year as 2021)",
    "(Crossref lists 2021)",
    "(the DOI record is dated 2021)",
    "(the publisher record gives 2021)",
    "(online year 2021)",
    "(CROSSREF: 2021)",
])
def test_a_note_that_states_the_records_year_has_its_own_status(
        tmp_path, note):
    code, out = run_noted(tmp_path, note)
    assert STATED_STATUS in out, out
    assert not list_flags(out, "year"), out
    assert "1 year stated by the line" in out, out
    assert "0 to fix" in out, out
    assert code == 0, out


@pytest.mark.parametrize("note", [
    "(Crossref lists the online year as 2019)",
    "(Crossref lists 2019 and 2021)",
    "(presented at IEEE VIS 2021)",
    "(presented at IEEE VIS 2024)",
    "(online 2021)",
    "(2021)",
    "(Crossref)",
    "(Crossref lists the online year as 2021",
    "(see the record of 2021; Crossref lists 2019)",
])
def test_a_note_that_does_not_state_the_records_year_does_not_excuse_it(
        tmp_path, note):
    code, out = run_noted(tmp_path, note)
    assert list_flags(out, "year"), out
    assert STATED_STATUS not in out, out
    assert code == 1, out


def test_a_bare_year_in_a_note_does_not_excuse_a_wrong_year(tmp_path):
    venue = "IEEE Transactions on Visualization and Computer Graphics"
    code, out = run_noted(tmp_path, "(presented at IEEE VIS 2024)",
                          record_year=2026, year=2025, venue=venue)
    assert list_flags(out, "year"), out
    assert code == 1, out


def test_a_stated_year_does_not_hide_a_wrong_venue(tmp_path):
    line = build_noted_line("(Crossref lists the online year as 2021)")
    code, out = run_lines(tmp_path, [line], [build_paper("Nature", 2021)])
    assert list_flags(out, "venue"), out
    assert code == 1, out


def test_a_matching_year_needs_no_note(tmp_path):
    code, out = run_noted(tmp_path, "(Crossref lists the online year as 2021)",
                          record_year=2016)
    assert STATED_STATUS not in out, out
    assert not list_flags(out, "year"), out
    assert code == 0, out


def test_a_source_holds_the_notes_written_in_parentheses():
    source = citelib.parse_source_line(
        build_noted_line("(conference 2016; Crossref lists 2021)"))
    assert source["notes"] == ["conference 2016; Crossref lists 2021"]
