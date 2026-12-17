"""Adversarial tests for `compass citations verify`, written against the
finished implementation.

Themes: formatting-only differences read as mismatches (surname then
initials, transliterated or non-decomposing letters, `&` for `and`, markup
or entities in a retrieved title, an abbreviated venue, a year inside a
venue's name, a placeholder where the authors go); a real disagreement
passed in silence (an arXiv id that names another paper than the DOI beside
it, a numbered line the reader does not recognise, a record trusted after
the call budget ended); an identifier cut short or overlong by the markup
around it; a document with a byte-order mark, CRLF line ends or an encoding
that is not UTF-8; a retrieval cache holding a record that cannot be used; a
document of 300 sources against the call budget; a non-ASCII title on a
console code page.

Every reply comes from `LookupServices` in
`fixtures/citations/fake_lookup_services.py`; no test opens a connection or
reads a real key.
"""

import glob
import json
import os
import subprocess
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "citations"))

import citation_test_support as support  # noqa: E402
from citation_test_support import (  # noqa: E402
    build_services, run_verify, write_document)
from fake_lookup_services import (  # noqa: E402
    ARXIV_ERROR_ENTRY, build_arxiv_feed, make_paper)

LAUNCHER = os.path.join(os.path.dirname(TESTS_DIR), "compass")
FIXTURES = os.path.join(TESTS_DIR, "fixtures", "citations")

TITLE = "Snowball Guidelines for Reviews in Software Engineering"
VENUE = "Information and Software Technology"
UUID = "123e4567-e89b-12d3-a456-426614174000"
NOTES = "Peer-reviewed. Citations: 12."


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    support.isolate_environment(monkeypatch, tmp_path, vault=True)


def build_paper(**fields):
    options = {"doi": "10.9999/vf-001", "year": 2019, "venue": VENUE,
               "on": ("crossref", "s2"),
               "authors": (("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque"))}
    options.update(fields)
    title = options.pop("title", TITLE)
    return make_paper(title, **options)


def build_line(number, paper, *, title=None, authors="I. Halvorsen, "
               "P. Albuquerque", venue=None, year=None, ident=None,
               notes=NOTES):
    title = paper["title"] if title is None else title
    venue = paper["venue"] if venue is None else venue
    year = paper["year"] if year is None else year
    if ident is None:
        ident = f"https://doi.org/{paper['doi']}"
    where = f"{venue}, {year}." if venue else f"{year}."
    authors = authors if authors.endswith(".") else authors + "."
    return (f"{number}. **{title}.** {authors} {where} {notes} {ident} . "
            "Relevance 5: the procedure.")


def check_lines(tmp_path, lines, papers, **options):
    document = write_document(tmp_path, lines)
    services = build_services(papers, **options)
    code, out, err = run_verify(document, services)
    return code, out, err, services


def list_mismatches(out, field):
    return [line for line in out.splitlines() if f": {field}:" in line]


@pytest.mark.parametrize("authors", [
    "Halvorsen I et al.", "Halvorsen I., et al.", "HALVORSEN I et al.",
    "Halvorsen I, Albuquerque Pedro", "Halvorsen, I., Albuquerque, P.",
], ids=["initial then et al", "initial with stop then et al",
        "upper case", "second author in full", "comma after surname"])
def test_a_first_author_written_surname_then_initials_is_the_same_person(
        tmp_path, authors):
    """Adversarial where: the surname read as the last word of the author
    text, so the initial after the surname (Vancouver style) is taken for
    the surname and a correct line is flagged."""
    paper = build_paper()
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper, authors=authors)], [paper])
    assert list_mismatches(out, "author") == [], out
    assert code == 0, out


@pytest.mark.parametrize("authors", [
    "Wrongname I., Albuquerque P.", "Wrongname I, Albuquerque P",
    "Wrongname R. E.", "I. Wrongname, P. A.",
], ids=["surname first with stops", "surname first", "one author, two initials",
        "initial last"])
def test_a_wrong_first_author_is_flagged_when_the_list_ends_in_an_initial(
        tmp_path, authors):
    """Adversarial where: the full stop after a final initial read as no
    sentence end, so the author text runs on into the venue and year, is
    dropped as containing digits, and a wrong first author is never
    compared."""
    paper = build_paper()
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper, authors=authors)], [paper])
    assert len(list_mismatches(out, "author")) == 1, out
    assert code == 1, out


@pytest.mark.parametrize("family,written", [
    ("Müller", "Mueller"), ("Sørensen", "Sorensen"),
    ("Hornbæk", "Hornbaek"), ("Łukasiewicz", "Lukasiewicz"),
    ("Çelik", "Celik"), ("Straße", "Strasse"),
], ids=["u umlaut", "o stroke", "ae ligature", "l stroke", "c cedilla",
        "sharp s"])
def test_a_surname_transliterated_to_ascii_is_not_a_mismatch(
        tmp_path, family, written):
    """Adversarial where: a surname with a letter that Unicode does not
    split into base and accent (ø, æ, ł, ß) or that is written with two
    letters (ü as ue) compared letter by letter, so the ASCII spelling every
    citation style allows is flagged as a wrong author."""
    paper = build_paper(authors=(("Ingrid", family),))
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper, authors=f"{written}")], [paper])
    assert list_mismatches(out, "author") == [], out
    assert code == 0, out


@pytest.mark.parametrize("line_author,family,given", [
    ("van der Bles et al.", "van der Bles", "Anne Marthe"),
    ("de la Cruz", "de la Cruz", "Ana"),
    ("al-Khwarizmi", "al-Khwarizmi", "Muhammad"),
    ("Oyelaran-Ng", "Oyelaran-Ng", "Tomas"),
    ("Oyelaran Ng", "Oyelaran-Ng", "Tomas"),
    ("Mendling, Reijers, van der Aalst", "Mendling", "Jan"),
], ids=["dutch particles", "spanish particles", "arabic article",
        "hyphenated", "hyphen as space", "first of three"])
def test_surname_particles_and_hyphens_do_not_make_the_same_author_differ(
        tmp_path, line_author, family, given):
    """Adversarial where: a surname with a particle, an article or a hyphen
    split so that the line and the record keep different words."""
    paper = build_paper(authors=((given, family),))
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper, authors=line_author)], [paper])
    assert list_mismatches(out, "author") == [], out
    assert code == 0, out


@pytest.mark.parametrize("name", ["venue and", "title and", "title entity",
                                  "title italic", "title subscript"])
def test_markup_or_an_ampersand_difference_is_not_a_title_or_venue_mismatch(
        tmp_path, name):
    """Adversarial where: `&` against `and`, an HTML entity such as `&amp;`,
    or an `<i>` or `<sub>` tag in the title Crossref returns compared as
    text, so a line that is right is flagged."""
    rows = {
        "venue and": ({"venue": "Learning and Instruction"},
                      TITLE, "Learning & Instruction"),
        "title and": ({"title": "Evidence and Gap Maps for Review Methods"},
                      "Evidence & Gap Maps for Review Methods", VENUE),
        "title entity": ({"title": "Evidence &amp; Gap Maps for Review "
                                   "Methods"},
                         "Evidence & Gap Maps for Review Methods", VENUE),
        "title italic": ({"title": "Snowball <i>Guidelines</i> for Reviews "
                                   "in Software Engineering"}, TITLE, VENUE),
        "title subscript": ({"title": "Counting H<sub>2</sub>O Papers in "
                                      "Review Methods"},
                            "Counting H2O Papers in Review Methods", VENUE),
    }
    record_fields, line_title, line_venue = rows[name]
    paper = build_paper(**record_fields)
    line = build_line(1, paper, title=line_title, venue=line_venue)
    code, out, _, _ = check_lines(tmp_path, [line], [paper])
    assert list_mismatches(out, "title") == [], out
    assert list_mismatches(out, "venue") == [], out
    assert code == 0, out


def test_a_year_inside_the_venue_name_is_not_read_as_the_publication_year(
        tmp_path):
    """Adversarial where: the first year-like number of the line taken as the
    publication year, so a venue named `Proceedings of the 2018 Symposium`
    cited for a 2019 paper reports a wrong year and cuts the venue short."""
    venue = "Proceedings of the 2018 Symposium on Review Methods"
    paper = build_paper(venue=venue)
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper)], [paper])
    assert list_mismatches(out, "year") == [], out
    assert list_mismatches(out, "venue") == [], out
    assert code == 0, out


@pytest.mark.parametrize("abbreviation,full,agrees", [
    ("IEEE TVCG", "IEEE Transactions on Visualization and Computer "
                  "Graphics", True),
    ("PNAS", "Proceedings of the National Academy of Sciences of the "
             "United States of America", True),
    ("ESEM", "International Symposium on Empirical Software Engineering "
             "and Measurement", True),
    ("ACM CHI", "Proceedings of the SIGCHI Conference on Human Factors in "
                "Computing Systems", True),
    ("IEEE TVCG", "Journal of Fixture Medicine", False),
], ids=["tvcg", "pnas", "esem", "chi", "a different venue"])
def test_a_venue_abbreviation_agrees_with_its_full_name_and_no_other(
        tmp_path, abbreviation, full, agrees):
    """Adversarial where: an abbreviation compared as text with the full
    venue name, so every line that cites `IEEE TVCG` or `PNAS` is flagged,
    or a check loosened until a different venue also passes."""
    paper = build_paper(venue=full)
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper, venue=abbreviation)], [paper])
    assert (list_mismatches(out, "venue") == []) is agrees, out
    assert code == (0 if agrees else 1), out


@pytest.mark.parametrize("rest", [
    "Authors not retrieved. {venue}, 2019. doi 10.9999/vf-001.",
    "{venue}, 2019. Peer-reviewed. Citations: 3. doi 10.9999/vf-001.",
    "doi 10.9999/vf-001. Peer-reviewed. Citations: 3.",
], ids=["placeholder", "venue first", "no authors or venue"])
def test_text_where_the_authors_go_that_is_not_a_name_is_not_an_author(
        tmp_path, rest):
    """Adversarial where: the first sentence after the title taken as the
    authors whatever it says, so `Authors not retrieved`, a venue or
    `Peer-reviewed` is compared with the record's first author."""
    paper = build_paper()
    line = f"1. **{TITLE}.** " + rest.format(venue=VENUE)
    code, out, _, _ = check_lines(tmp_path, [line], [paper])
    assert list_mismatches(out, "author") == [], out


def test_a_doi_and_an_arxiv_id_on_one_line_that_name_other_papers_are_flagged(
        tmp_path):
    """Adversarial where: only the DOI of a line retrieved, so an arXiv id
    on the same line that belongs to another paper passes without a word."""
    paper = build_paper()
    stranger = make_paper("Hybrid Search Strategies for Literature Studies",
                          arxiv="2004.99001", year=2020, on=("arxiv", "s2"),
                          authors=(("Anneli", "Virtanen"),))
    line = build_line(1, paper, ident="doi 10.9999/vf-001, arXiv 2004.99001")
    code, out, _, _ = check_lines(tmp_path, [line], [paper, stranger])
    assert code == 1, out
    assert "source 1" in out, out


def test_a_doi_that_appears_only_in_the_notes_is_not_the_sources_identifier(
        tmp_path):
    """Adversarial where: the first DOI anywhere after the title, including
    one in the relevance note about another paper, retrieved and compared
    with a source whose own link is a plain URL."""
    stranger = build_paper(title="Hybrid Search Strategies for Studies",
                           authors=(("Anneli", "Virtanen"),))
    line = (f"1. **{TITLE}.** I. Halvorsen. {VENUE}, 2019. "
            "https://example.org/report . Relevance 4: compare "
            "10.9999/vf-001.")
    code, out, _, services = check_lines(tmp_path, [line], [stranger])
    assert services.calls == [], [c["url"] for c in services.calls]
    assert "no DOI or arXiv id" in out, out


@pytest.mark.parametrize("ident", [
    "**10.9999/vf-001**", "`10.9999/vf-001`",
    "https://publisher.example/article/10.9999/vf-001?error=cookies",
    "https://doi.org/10.9999/vf-001#abstract",
    "https://doi.org/10.9999/vf-001),", "(doi:10.9999/vf-001);",
    "[doi](https://doi.org/10.9999/vf-001)",
    "<https://doi.org/10.9999/vf-001>",
], ids=["bold", "backticks", "query string", "fragment", "paren and comma",
        "paren and semicolon", "markdown link", "angle brackets"])
def test_an_identifier_wrapped_in_markup_or_a_url_is_retrieved_intact(
        tmp_path, ident):
    """Adversarial where: the DOI read together with the `**`, the backtick,
    the query string or the fragment that follows it, so the lookup asks for
    an id that does not exist and the source is reported as unretrievable."""
    paper = build_paper()
    code, out, _, services = check_lines(
        tmp_path, [build_line(1, paper, ident=ident)], [paper])
    assert "could not be checked" not in out, out
    assert code == 0, out
    asked = [c["path"] for c in services.calls if c["service"] == "crossref"]
    assert asked == ["/works/10.9999/vf-001"], asked


def test_a_byte_order_mark_before_the_first_source_line_does_not_hide_it(
        tmp_path):
    """Adversarial where: a UTF-8 byte-order mark in front of line one making
    its `1.` unrecognisable, so a document that starts with its sources reads
    no source and exits 0 with a wrong year in it."""
    paper = build_paper()
    document = write_document(
        tmp_path, [build_line(1, paper, year=2012)], prefix="\ufeff")
    code, out, _ = run_verify(document, build_services([paper]))
    assert code == 1, out
    assert list_mismatches(out, "year"), out


def test_crlf_line_ends_give_the_same_report_with_no_carriage_return(
        tmp_path):
    """Adversarial where: a `\\r` kept at the end of a line, so the last field
    of a source or a printed value carries it, or a mismatch goes unseen."""
    paper = build_paper()
    lines = [build_line(1, paper, year=2012)]
    plain = write_document(tmp_path, lines, name="lf.md")
    crlf = write_document(tmp_path, lines, name="crlf.md", newline="\r\n")
    first = run_verify(plain, build_services([paper]))
    second = run_verify(crlf, build_services([paper]))
    assert second[0] == first[0] == 1
    assert second[1] == first[1]
    assert "\r" not in second[1]


@pytest.mark.parametrize("encoding", ["utf-16", "cp1252"])
def test_a_document_that_is_not_utf_8_exits_one_naming_it_before_any_call(
        tmp_path, encoding):
    """Adversarial where: an undecodable document raising an exception, or
    read as an empty one and passed with exit 0."""
    paper = build_paper()
    document = write_document(
        tmp_path, [build_line(1, paper, authors="Zoë Halvorsen")],
        encoding=encoding)
    services = build_services([paper])
    code, out, err = run_verify(document, services)
    assert code == 1
    assert document.name in err, err
    assert services.calls == []


def test_a_numbered_line_without_a_bold_title_is_not_passed_in_silence(
        tmp_path):
    """Adversarial where: a source written `1. Title. Authors. doi ...` with
    no bold title skipped, so a document whose every source is written that
    way reports `0 sources read` and exits 0 with a wrong author in it."""
    paper = build_paper()
    line = (f"1. {TITLE}. K. Moreau. {VENUE}, 2019. "
            "https://doi.org/10.9999/vf-001")
    code, out, _, _ = check_lines(tmp_path, [line], [paper])
    assert code == 1 or "source 1" in out or "10.9999/vf-001" in out, out


def test_a_record_cached_by_an_earlier_run_is_still_used_after_the_budget_ends(
        tmp_path):
    """Adversarial where: the call budget ending and every later source
    reported as unchecked, though its record is in the cache and needs no
    call, so a wrong author on a cached source is never reported."""
    papers = [build_paper(doi=f"10.9999/bg-00{i}",
                          title=f"Paper Number {i} on Review Methods")
              for i in (1, 2, 3)]
    warm = write_document(
        tmp_path, [build_line(1, papers[2])], name="warm.md")
    run_verify(warm, build_services(papers))
    lines = [build_line(1, papers[0]), build_line(2, papers[1]),
             build_line(3, papers[2], authors="X. Wrongname")]
    document = write_document(tmp_path, lines, name="all.md")
    services = build_services(papers)
    code, out, err = run_verify(document, services, "--max-calls", "1")
    assert len(services.calls) <= 1
    assert code == 1
    assert any("source 3" in line and "author" in line
               for line in out.splitlines()), out


@pytest.mark.parametrize("authors", [
    [{"name": 5}], [{"name": ["Ingrid Halvorsen"]}], ["Ingrid Halvorsen"],
    [{"name": {"first": "Ingrid"}}],
], ids=["number", "list", "bare string", "object"])
def test_a_cache_file_whose_authors_cannot_be_read_is_ignored_and_refetched(
        tmp_path, authors):
    """Adversarial where: a cache file with the right keys and a first author
    that is no name raising an exception while the authors are compared,
    so one damaged file makes the document unverifiable until it is deleted
    by hand."""
    paper = build_paper()
    document = write_document(tmp_path, [build_line(1, paper)])
    run_verify(document, build_services([paper]))
    files = glob.glob(str(tmp_path / ".compass" / "tmp" / "**" / "*.json"),
                      recursive=True)
    assert len(files) == 1, files
    with open(files[0], encoding="utf-8") as handle:
        data = json.load(handle)
    data["record"]["authors"] = authors
    with open(files[0], "w", encoding="utf-8") as handle:
        json.dump(data, handle)
    services = build_services([paper])
    code, out, err = run_verify(document, services)
    assert code == 0, out + err
    assert len(services.calls) >= 1


def test_three_hundred_sources_stop_at_the_budget_and_name_each_unchecked_one(
        tmp_path):
    """Adversarial where: a document longer than the call budget spending
    more calls than allowed, or leaving the sources past the budget out of
    the report and exiting 0."""
    papers = [build_paper(doi=f"10.9999/big-{i:03d}",
                          title=f"Paper Number {i} on Review Methods")
              for i in range(300)]
    lines = [build_line(i + 1, p) for i, p in enumerate(papers)]
    code, out, err, services = check_lines(tmp_path, lines, papers)
    assert len(services.calls) <= 200
    assert code == 1
    assert "stopped" in err and "max-calls" in err, err
    unchecked = [line for line in out.splitlines()
                 if "could not be checked" in line]
    assert len(unchecked) == 300 - len(services.calls)
    assert any("source 300" in line for line in unchecked)
    assert "300 sources read" in out


def test_an_arxiv_error_entry_for_an_unknown_id_is_not_a_record_titled_error(
        tmp_path):
    """Adversarial where: the one-entry feed titled `Error` that arXiv sends
    for an id it does not hold read as the record of the paper, so the line
    reports a wrong title instead of an id nobody could retrieve."""
    paper = build_paper(doi=None, arxiv="2004.99002", on=("arxiv",))
    line = build_line(1, paper, ident="arXiv 2004.99002")
    document = write_document(tmp_path, [line])
    feed = build_arxiv_feed([ARXIV_ERROR_ENTRY]).encode("utf-8")
    services = build_services([], raw={("arxiv", "id"): feed})
    code, out, _ = run_verify(document, services)
    assert code == 1
    assert "could not be checked" in out, out
    assert "'Error'" not in out, out


def test_a_uuid_in_a_path_segment_with_a_file_extension_is_flagged(tmp_path):
    """Adversarial where: only a path segment that is exactly a UUID flagged,
    so `files/<uuid>.pdf` reaches the vault and the private-data check
    refuses the commit."""
    paper = build_paper()
    ident = (f"https://reports.example.org/files/{UUID}.pdf "
             "https://doi.org/10.9999/vf-001")
    code, out, _, _ = check_lines(
        tmp_path, [build_line(1, paper, ident=ident)], [paper])
    assert any("uuid" in line.lower() or UUID[:13] in line
               for line in out.splitlines()), out
    assert code == 1


def test_a_non_ascii_title_and_author_print_to_a_pipe_on_the_ansi_code_page(
        tmp_path):
    """Adversarial where: the mismatch lines of a source with CJK letters
    in its title and the retrieved author's name raising
    `UnicodeEncodeError` on a pipe whose encoding is the Windows ANSI code
    page, so the run ends in an error and the report is lost."""
    title = "深層学習 Über Planung für Überprüfung"
    document = tmp_path / "unicode.md"
    document.write_text(
        "## Sources\n\n"
        f"1. **{title}.** Zhang. {VENUE}, 2019. doi 10.9999/pp-0001 . "
        "Relevance 3: x.\n", encoding="utf-8")
    driver = (
        "import sys\n"
        f"sys.path[:0] = [{os.path.dirname(LAUNCHER)!r}, {FIXTURES!r}]\n"
        "import citelib, maincli\n"
        "from fake_lookup_services import LookupServices, make_paper\n"
        "paper = make_paper(sys.argv[1], doi='10.9999/pp-0001', year=2019,\n"
        f"    venue={VENUE!r}, on=('crossref',),\n"
        "    authors=(('Wéi', 'Łi'),))\n"
        "citelib._default_opener = LookupServices(papers=[paper])\n"
        "raise SystemExit(maincli.main(['citations', 'verify',\n"
        "                               sys.argv[2]]))\n")
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["PYTHONUTF8"] = "0"
    env["PYTHONIOENCODING"] = "cp1252"
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", driver, title, str(document)],
        cwd=str(tmp_path), env=env, capture_output=True,
        stdin=subprocess.DEVNULL, timeout=120)
    error = result.stderr.decode("utf-8", "replace")
    assert "UnicodeEncodeError" not in error, error
    assert result.returncode == 1, error
    assert b"source 1" in result.stdout, result.stdout
