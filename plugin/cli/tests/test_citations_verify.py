"""Tests for `compass citations verify`: every numbered source line of a
document that carries a DOI or an arXiv id is checked against the record
retrieved for that id.

Adversarial themes: a detail written from memory (author, year, venue,
title) passed because the check looked at the wrong number, matched a
substring or compared only part of the record; a formatting-only difference
(case, punctuation, spacing, initials, an accent, a DOI spelling) flagged as
a mismatch; a DOI, arXiv id or year read from the wrong part of a line; a
source with no identifier looked up by title or passed in silence; a UUID
URL left unflagged; a cached record shared between two ids, written outside
`.compass/tmp/`, kept after a failed call or trusted after it was damaged;
and a key leaving for the wrong service or landing in the cache.

Every reply comes from `LookupServices` in
`fixtures/citations/fake_lookup_services.py`; no test opens a connection or
reads a real key.

Output contract the tests pin. `verify DOCUMENT` reads the numbered lines
(`N. **Title.** Authors. Venue, Year. ... URL .`). It prints one line per
mismatch holding the source's number, the field (`author`, `year`, `venue` or
`title`) and the retrieved value, and exits 1 when any mismatch was found; a
clean document exits 0. It prints one line naming each source with no
identifier. A UUID-shaped URL path segment gets a line naming the UUID, with
the line's DOI when it carries one. Records are cached under the vault's
`.compass/tmp/`.
"""

import json
import os
import re
import socket
import sys
import urllib.request

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "citations"))

from fake_citation_services import FakeClock, run_citations  # noqa: E402
from fake_lookup_services import (  # noqa: E402
    LookupServices, extract_ids, make_paper)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-oa-5d2e9b04"
SEMANTIC_SENTINEL = "sentinel-s2-a81c6f37"

NOTES = "Peer-reviewed. OpenAlex 6855 citations, Semantic Scholar 4665."
VENUE = "Information and Software Technology"
UUID = "123e4567-e89b-12d3-a456-426614174000"

SNOWBALL = make_paper(
    "Snowball Guidelines for Reviews in Software Engineering",
    doi="10.9999/vf-001", year=2019, venue=VENUE, on=("crossref", "s2"),
    authors=(("Ingrid", "Halvorsen"), ("Pedro", "Albuquerque")))
HYBRID = make_paper(
    "Hybrid Search Strategies for Literature Studies",
    arxiv="2004.99001", year=2020, on=("arxiv", "s2"),
    authors=(("Anneli", "Virtanen"),))
GUIDANCE = make_paper(
    "Guidance on Citation Searching Statements",
    doi="10.9999/bmj-2023-078384", year=2024, on=("crossref", "s2"),
    venue="Fixture Medical Journal", authors=(("Jana", "Hirt"),))


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    """A project directory with its own vault, no key from this machine and
    no connection."""
    (tmp_path / ".compass").mkdir()
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def format_author_text(paper):
    parts = []
    for author in paper["authors"]:
        given, family = (author, "") if isinstance(author, str) else author
        parts.append(f"{given[:1]}. {family}".strip() if family else given)
    return ", ".join(parts)


def pick_default_ident(paper):
    if paper["doi"]:
        return f"https://doi.org/{paper['doi']}"
    return f"https://arxiv.org/abs/{paper['arxiv']}"


def make_source_line(number, paper, *, title=None, authors=None, venue=None,
                     year=None, ident=None, notes=NOTES):
    """The numbered source line for `paper`, each detail overridable."""
    title = paper["title"] if title is None else title
    authors = format_author_text(paper) if authors is None else authors
    venue = paper["venue"] if venue is None else venue
    year = paper["year"] if year is None else year
    ident = pick_default_ident(paper) if ident is None else ident
    authors = authors if authors.endswith(".") else authors + "."
    where = f"{venue}, {year}." if venue else f"{year}."
    return (f"{number}. **{title}.** {authors} {where} {notes} "
            f"{ident} . Relevance 5: the procedure.")


def write_document(path, lines, name="research.md"):
    target = path / name
    body = "# Research\n\nProse before the list.\n\n## Sources\n\n"
    target.write_text(body + "\n".join(lines) + "\n", encoding="utf-8")
    return target


def build_services(papers, **options):
    options.setdefault("clock", FakeClock())
    return LookupServices(papers=papers, **options)


def run_verify(document, services):
    return run_citations(["verify", str(document)], services=services,
                         clock=services.clock)


def find_lines_with(out, value):
    return [line for line in out.splitlines() if value in line]


def check_names_source(line, number, snippet=""):
    if snippet and snippet in line:
        return True
    pattern = (rf"^\s*\[?#?{number}[\].:)]|"
               rf"\b(?:source|line|number|no\.?)\s*#?{number}\b")
    return bool(re.search(pattern, line, re.I))


FIELD_WORDS = {"author": ("author", "surname"), "year": ("year",),
               "venue": ("venue",), "title": ("title",)}


def check_names_field(line, field):
    return any(word in line.lower() for word in FIELD_WORDS[field])


def list_cache_files(root):
    return [p for p in (root / ".compass" / "tmp").rglob("*") if p.is_file()]


def test_a_document_whose_every_detail_matches_its_record_exits_zero(tmp_path):
    """Adversarial where: a clean document flagged because a year was read
    from a DOI or arXiv id, a citation count or a volume, or because a
    record was fetched from the wrong service."""
    doc_lines = [make_source_line(1, SNOWBALL), make_source_line(2, HYBRID),
                 make_source_line(3, GUIDANCE)]
    services = build_services([SNOWBALL, HYBRID, GUIDANCE])
    code, out, err = run_verify(write_document(tmp_path, doc_lines), services)
    assert code == 0, out + err
    assert len(services.list_calls_to("crossref")) == 2
    assert len(services.list_calls_to("arxiv")) == 1
    assert services.list_calls_to("s2") == []


@pytest.mark.parametrize("ident,service", [
    ("https://doi.org/10.9999/vf-001", "crossref"),
    ("http://dx.doi.org/10.9999/vf-001", "crossref"),
    ("doi:10.9999/vf-001", "crossref"),
    ("DOI 10.9999/VF-001", "crossref"),
    ("(https://doi.org/10.9999/vf-001)", "crossref"),
    ("https://doi.org/10.9999/vf-001,", "crossref"),
    ("https://arxiv.org/abs/2004.99001", "arxiv"),
    ("arXiv:2004.99001", "arxiv"),
    ("arxiv.org/abs/2004.99001v3", "arxiv"),
    ("https://arxiv.org/abs/2004.99001.", "arxiv"),
], ids=["doi url", "dx url", "doi prefix", "upper-case doi", "parenthesised",
        "trailing comma", "arxiv url", "arxiv prefix", "arxiv version",
        "arxiv trailing period"])
def test_a_source_is_retrieved_whichever_way_its_identifier_is_written(
        tmp_path, ident, service):
    """Adversarial where: a trailing bracket, comma or period taken as part
    of the id, a version suffix or upper-case DOI not recognised, so the
    right record is never retrieved and the line passes or fails by
    accident."""
    paper = SNOWBALL if service == "crossref" else HYBRID
    services = build_services([SNOWBALL, HYBRID])
    document = write_document(
        tmp_path, [make_source_line(1, paper, ident=ident)])
    code, out, err = run_verify(document, services)
    assert code == 0, out + err
    assert len(services.list_calls_to(service)) == 1


FORMATTING_ROWS = {
    "title in lower case": ({}, {"title": SNOWBALL["title"].lower()}),
    "title with other punctuation": (
        {}, {"title": "Snowball Guidelines, for Reviews in Software-"
                      "Engineering"}),
    "full first names": (
        {}, {"authors": "Ingrid Halvorsen, Pedro Albuquerque"}),
    "initials without periods": ({}, {"authors": "I Halvorsen, P Albuquerque"}),
    "surname in capitals": ({}, {"authors": "I. HALVORSEN, P. ALBUQUERQUE"}),
    "et al after the first author": ({}, {"authors": "I. Halvorsen et al."}),
    "and the group after the first author": (
        {}, {"authors": "I. Halvorsen and the Fixture group"}),
    "venue in lower case": ({}, {"venue": VENUE.lower()}),
    "venue with doubled spaces": ({}, {"venue": "Information  and Software "
                                                "Technology"}),
    "accent in the record only": (
        {"authors": (("Pontus", "Sj\u00f6garde"), ("Per", "Ahlgren"))},
        {"authors": "P. Sjogarde, P. Ahlgren"}),
    "surname of several words": (
        {"authors": (("Anna", "van der Berg"),)}, {"authors": "A. van der Berg"}),
    "hyphenated surname": (
        {"authors": (("Tomas", "Oyelaran-Ng"),)}, {"authors": "T. Oyelaran-Ng"}),
    "two letter surname": (
        {"authors": (("Yu", "He"),)}, {"authors": "Y. He et al."}),
}


@pytest.mark.parametrize("name", sorted(FORMATTING_ROWS))
def test_a_formatting_only_difference_is_not_a_mismatch(tmp_path, name):
    """Adversarial where: case, punctuation, spacing, initials, an accent,
    a multi-word or hyphenated surname or an `et al.` tail flagged as a
    wrong detail, so a correct document exits 1."""
    record_fields, line_fields = FORMATTING_ROWS[name]
    paper = make_paper(
        SNOWBALL["title"], doi="10.9999/vf-001", year=2019, venue=VENUE,
        on=("crossref", "s2"),
        authors=record_fields.get("authors", SNOWBALL["authors"]))
    services = build_services([paper])
    document = write_document(
        tmp_path, [make_source_line(1, paper, **line_fields)])
    code, out, err = run_verify(document, services)
    assert code == 0, out + err


MISMATCH_ROWS = {
    "author": ({"authors": "R. Okonkwo, P. Albuquerque"}, "Halvorsen"),
    "year": ({"year": 2017}, "2019"),
    "venue": ({"venue": "Journal of Systems and Software"}, VENUE),
    "title": ({"title": "Sampling Guidelines for Reviews in Software "
                        "Engineering"}, "Snowball"),
}


@pytest.mark.parametrize("field", sorted(MISMATCH_ROWS))
def test_one_wrong_detail_prints_one_line_with_the_retrieved_value_and_exits_one(
        tmp_path, field):
    """Adversarial where: a detail written from memory (author, year, venue
    or title) passing, or reported on several lines, without the retrieved
    value that shows what to write instead."""
    line_fields, retrieved = MISMATCH_ROWS[field]
    services = build_services([SNOWBALL])
    document = write_document(
        tmp_path, [make_source_line(4, SNOWBALL, **line_fields)])
    code, out, _ = run_verify(document, services)
    assert code == 1
    flagged = find_lines_with(out, retrieved)
    assert len(flagged) == 1, out
    assert check_names_field(flagged[0], field), flagged[0]
    assert check_names_source(flagged[0], 4, "Snowball"), flagged[0]


def test_a_source_with_three_wrong_details_prints_three_separate_lines(
        tmp_path):
    """Adversarial where: only the first wrong detail of a source reported,
    or all of them folded into one line."""
    services = build_services([SNOWBALL])
    document = write_document(tmp_path, [make_source_line(
        1, SNOWBALL, authors="R. Okonkwo, P. Albuquerque", year=2017,
        venue="Journal of Systems and Software")])
    code, out, _ = run_verify(document, services)
    assert code == 1
    lines = {field: find_lines_with(out, value) for field, value in (
        ("author", "Halvorsen"), ("year", "2019"), ("venue", VENUE))}
    for field, found in lines.items():
        assert len(found) == 1, (field, out)
        assert check_names_field(found[0], field), found[0]
    assert len({found[0] for found in lines.values()}) == 3


def test_each_mismatch_line_names_its_own_source_by_the_documents_numbering(
        tmp_path):
    """Adversarial where: mismatches attributed to a neighbouring source, or
    to a position in the list instead of the number the document gives."""
    wrong_author = make_source_line(12, HYBRID, authors="R. Okonkwo")
    wrong_year = make_source_line(7, GUIDANCE, year=2021)
    document = write_document(tmp_path, [
        make_source_line(3, SNOWBALL), wrong_year, wrong_author])
    services = build_services([SNOWBALL, HYBRID, GUIDANCE])
    code, out, _ = run_verify(document, services)
    assert code == 1
    year_line = find_lines_with(out, "2024")
    author_line = find_lines_with(out, "Virtanen")
    assert len(year_line) == 1 and len(author_line) == 1, out
    assert check_names_source(year_line[0], 7, "Guidance")
    assert check_names_source(author_line[0], 12, "Hybrid")
    assert not check_names_source(year_line[0], 12) and not check_names_source(
        author_line[0], 7)


@pytest.mark.parametrize("name,record_authors,doc_authors", [
    ("authors in reverse order", SNOWBALL["authors"],
     "P. Albuquerque, I. Halvorsen"),
    ("surname that starts the real one", (("Tom", "Hendricks"),), "Y. He et al."),
    ("surname inside the real one", (("Karl", "Lindqvist"),), "K. Li et al."),
])
def test_the_first_authors_surname_must_equal_the_records_not_appear_in_it(
        tmp_path, name, record_authors, doc_authors):
    """Adversarial where: a check that finds the record's surname anywhere
    in the author list, or compares a prefix, so a document that names the
    wrong first author still passes."""
    paper = make_paper(SNOWBALL["title"], doi="10.9999/vf-001", year=2019,
                       venue=VENUE, on=("crossref", "s2"),
                       authors=record_authors)
    document = write_document(
        tmp_path, [make_source_line(1, paper, authors=doc_authors)])
    code, out, _ = run_verify(document, build_services([paper]))
    assert code == 1, name
    assert find_lines_with(out, record_authors[0][1]), out


def test_a_doi_that_retrieves_another_paper_is_flagged_with_that_papers_title(
        tmp_path):
    """Adversarial where: a wrong DOI accepted because the record exists,
    without its title being compared to the line's title."""
    document = write_document(tmp_path, [
        make_source_line(1, SNOWBALL, ident="https://doi.org/"
                         + GUIDANCE["doi"])])
    code, out, _ = run_verify(document, build_services([SNOWBALL, GUIDANCE]))
    assert code == 1
    assert find_lines_with(out, "Guidance")


def test_a_source_with_no_identifier_is_named_once_and_never_looked_up(
        tmp_path):
    """Adversarial where: a source without a DOI or arXiv id passed in
    silence, searched by its title (which would put a retrieved id in the
    document that the author never wrote), or named on several lines."""
    document = write_document(tmp_path, [
        make_source_line(1, SNOWBALL),
        make_source_line(2, SNOWBALL, title="Unlinked Blog Essay",
                         ident="https://example.org/posts/unlinked"),
        "3. **Printed Report on Tabletop Robots.** K. Moreau. Fixture Press, "
        "2018. Read in full."])
    services = build_services([SNOWBALL])
    code, out, _ = run_verify(document, services)
    assert [c["service"] for c in services.calls] == ["crossref"]
    for number, snippet in ((2, "Unlinked Blog Essay"),
                            (3, "Printed Report on Tabletop Robots")):
        named = [line for line in out.splitlines()
                 if check_names_source(line, number, snippet)]
        assert len(named) == 1, (number, out)
    assert extract_ids(out) <= services.served_ids


def test_a_document_of_only_unidentified_sources_names_it_and_makes_no_request(
        tmp_path):
    """Adversarial where: a title search run for a source that carries no
    id, or the source passed in silence."""
    document = write_document(tmp_path, [
        "1. **Printed Report on Tabletop Robots.** K. Moreau. Fixture Press, "
        "2018. Read in full."])
    services = build_services([SNOWBALL])
    _, out, _ = run_verify(document, services)
    assert services.calls == []
    assert [line for line in out.splitlines()
            if check_names_source(line, 1, "Printed Report on Tabletop Robots")]


def test_only_numbered_source_lines_are_checked(tmp_path):
    """Adversarial where: a DOI in a paragraph, a bullet, a heading or a
    quote retrieved and compared as though it were a source line."""
    target = tmp_path / "prose.md"
    target.write_text(
        "# Heading with https://doi.org/10.9999/vf-001\n\n"
        "A paragraph citing https://doi.org/10.9999/vf-001 in running text.\n\n"
        "- A bullet with https://doi.org/10.9999/vf-001\n\n"
        "> A quote with arXiv:2004.99001\n", encoding="utf-8")
    services = build_services([SNOWBALL, HYBRID])
    code, out, err = run_verify(target, services)
    assert services.calls == []
    assert code == 0, out + err


UUID_ROWS = {
    "last segment, with a DOI": (
        f"https://reports.example.org/files/{UUID} "
        "https://doi.org/10.9999/vf-001", True),
    "middle segment, upper case": (
        f"https://reports.example.org/{UUID.upper()}/summary "
        "https://doi.org/10.9999/vf-001", True),
    "UUID in the query only": (
        f"https://reports.example.org/files?id={UUID} "
        "https://doi.org/10.9999/vf-001", False),
    "last group one digit short": (
        f"https://reports.example.org/files/{UUID[:-1]} "
        "https://doi.org/10.9999/vf-001", False),
    "forty hex digit commit id": (
        "https://github.com/org/repo/commit/"
        "ba382a7c9d1e4f5a6b7c8d9e0f1a2b3c4d5e6f70 "
        "https://doi.org/10.9999/vf-001", False),
}


@pytest.mark.parametrize("name", sorted(UUID_ROWS))
def test_a_uuid_shaped_path_segment_is_flagged_with_the_dois_to_cite(
        tmp_path, name):
    """Adversarial where: a URL with a UUID in its path left unflagged, a
    UUID in a query string or a near-UUID flagged, or the flag missing the
    DOI the line already carries."""
    ident, flagged = UUID_ROWS[name]
    document = write_document(
        tmp_path, [make_source_line(1, SNOWBALL, ident=ident)])
    code, out, err = run_verify(document, build_services([SNOWBALL]))
    mentions = [line for line in out.splitlines()
                if "uuid" in line.lower() or UUID[:13] in line.lower()]
    if flagged:
        assert len(mentions) >= 1, out
        assert any("10.9999/vf-001" in line for line in mentions), mentions
    else:
        assert mentions == [], mentions
        assert code == 0, out + err


def test_a_uuid_url_with_no_doi_is_flagged_and_no_doi_is_invented(tmp_path):
    """Adversarial where: the flag naming a DOI that no line carried, or a
    lookup by title run to find one."""
    line = ("1. **Internal Report on Tabletop Robots.** K. Moreau. Fixture "
            f"Press, 2018. https://reports.example.org/files/{UUID} .")
    document = write_document(tmp_path, [line])
    services = build_services([SNOWBALL])
    _, out, _ = run_verify(document, services)
    assert services.calls == []
    assert any("uuid" in l.lower() or UUID[:13] in l for l in out.splitlines())
    assert extract_ids(out) == set()


def test_a_rerun_reads_the_cache_spends_no_call_and_repeats_the_mismatches(
        tmp_path):
    """Adversarial where: a rerun that calls the services again, a cache
    that holds the document's values instead of the retrieved ones (so the
    rerun passes), or a cache written outside `.compass/tmp/`."""
    root = tmp_path
    document = write_document(root, [
        make_source_line(1, SNOWBALL, year=2017), make_source_line(2, HYBRID)])
    first = build_services([SNOWBALL, HYBRID])
    code_one, out_one, _ = run_verify(document, first)
    assert code_one == 1 and first.calls
    second = build_services([SNOWBALL, HYBRID])
    code_two, out_two, _ = run_verify(document, second)
    assert second.calls == []
    assert code_two == 1
    assert len(find_lines_with(out_one, "2019")) == 1
    assert len(find_lines_with(out_two, "2019")) == 1
    assert list_cache_files(root)
    elsewhere = [p for p in root.rglob("*") if p.is_file()
                 and p != document
                 and (root / ".compass" / "tmp") not in p.parents]
    assert elsewhere == []


def test_ids_differing_only_in_unfileable_characters_are_cached_apart(
        tmp_path):
    """Adversarial where: a cache key made by replacing `:` or `/` with an
    underscore, so the second DOI is served the first one's record, or a
    DOI with `:`, `(` and `;` that cannot be a file name crashing the run
    on Windows."""
    colon = make_paper("Layered Rules for Agent Memory Systems",
                       doi="10.9999/vf-005:b", year=2021, venue=VENUE,
                       on=("crossref",), authors=(("Dara", "Mwangi"),))
    underscore = make_paper("Cheap Keys for Large Archives",
                            doi="10.9999/vf-005_b", year=2022, venue=VENUE,
                            on=("crossref",), authors=(("Lena", "Kovacs"),))
    odd = make_paper("Odd Characters in Identifiers",
                     doi="10.9999/vf-004:odd(1);x", year=2020, venue=VENUE,
                     on=("crossref",), authors=(("Noor", "Haddad"),))
    papers = [colon, underscore, odd]
    document = write_document(tmp_path, [
        make_source_line(n, p) for n, p in enumerate(papers, 1)])
    first = build_services(papers)
    code, out, err = run_verify(document, first)
    assert code == 0, out + err
    assert len(first.list_calls_to("crossref")) == 3
    second = build_services(papers)
    code, out, err = run_verify(document, second)
    assert code == 0, out + err
    assert second.calls == []


def test_an_id_cited_on_two_lines_is_retrieved_once_whatever_its_spelling(
        tmp_path):
    """Adversarial where: the cache consulted only between runs, or keyed by
    the spelling of the id, so one DOI costs a call per line."""
    document = write_document(tmp_path, [
        make_source_line(1, SNOWBALL),
        make_source_line(2, SNOWBALL, ident="DOI 10.9999/VF-001", year=2017)])
    services = build_services([SNOWBALL])
    code, out, _ = run_verify(document, services)
    assert code == 1
    assert len(services.list_calls_to("crossref")) == 1
    assert find_lines_with(out, "2019")


def test_a_failed_retrieval_is_not_cached_as_a_clean_pass(tmp_path):
    """Adversarial where: a 500 or 429 stored in the cache, so a later run
    with healthy services skips the record and the wrong year it would have
    caught is never reported."""
    document = write_document(tmp_path, [
        make_source_line(1, SNOWBALL, year=2017)])
    broken = build_services([SNOWBALL], status={"crossref": 500, "s2": 500})
    run_verify(document, broken)
    healthy = build_services([SNOWBALL])
    code, out, _ = run_verify(document, healthy)
    assert healthy.calls, "the cache answered for a failed retrieval"
    assert code == 1
    assert find_lines_with(out, "2019")


@pytest.mark.parametrize("damage", ["", "{", "[]", "null", "not json at all"],
                         ids=["empty", "truncated", "list", "null", "text"])
def test_a_damaged_cache_file_is_refetched_not_trusted_or_crashed_on(
        tmp_path, damage):
    """Adversarial where: an empty, truncated or wrongly shaped cache file
    raising an exception, or read as a record with no details so that
    every field mismatches or none does."""
    root = tmp_path
    document = write_document(root, [make_source_line(1, SNOWBALL)])
    run_verify(document, build_services([SNOWBALL]))
    stored = list_cache_files(root)
    assert stored
    for path in stored:
        path.write_text(damage, encoding="utf-8")
    services = build_services([SNOWBALL])
    code, out, err = run_verify(document, services)
    assert code == 0, out + err
    assert services.calls


def make_second_service_papers(on, arxiv):
    """Two papers retrievable only as `on` says; with `arxiv` they carry an
    arXiv id and no DOI."""
    ids = ({"arxiv": "2612.99006"}, {"arxiv": "2612.99007"}) if arxiv else (
        {"doi": "10.9999/vf-006"}, {"doi": "10.9999/vf-007"})
    return (make_paper("Layered Rules for Agent Memory Systems", year=2021,
                       venue=VENUE, on=on, authors=(("Dara", "Mwangi"),),
                       **ids[0]),
            make_paper("Cheap Keys for Large Archives", year=2022, venue=VENUE,
                       on=on, authors=(("Lena", "Kovacs"),), **ids[1]))


SECOND_SERVICE_ROWS = {
    "crossref does not hold the doi": (("s2",), False, {}),
    "crossref is rate limited": (("crossref", "s2"), False, {"crossref": 429}),
    "arxiv answers with its error entry": (("s2",), True, {}),
}


@pytest.mark.parametrize("name", sorted(SECOND_SERVICE_ROWS))
def test_semantic_scholar_supplies_the_record_when_the_first_service_cannot(
        tmp_path, name):
    """Adversarial where: an id unknown to Crossref, a Crossref 429 or the
    one-entry "Error" feed arXiv sends for an id it lacks, taken as a record
    (a false mismatch on every field) or as a pass, instead of Semantic
    Scholar being asked second and the line compared with its record."""
    on, arxiv, status = SECOND_SERVICE_ROWS[name]
    clean, wrong = make_second_service_papers(on, arxiv)
    document = write_document(tmp_path, [
        make_source_line(1, clean), make_source_line(2, wrong, year=2019)])
    services = build_services([clean, wrong], status=status)
    code, out, err = run_verify(document, services)
    assert code == 1, out + err
    assert services.list_calls_to("s2")
    year_lines = find_lines_with(out, "2022")
    assert len(year_lines) == 1, out
    assert check_names_source(year_lines[0], 2, "Cheap Keys")
    assert not [l for l in out.splitlines()
                if check_names_source(l, 1, "Layered Rules")], out
    assert "Error" not in out


def test_semantic_scholar_requests_for_several_lines_stay_a_second_apart(
        tmp_path):
    """Adversarial where: the second source asked in a burst for a document
    with many lines, breaking the one-request-per-second limit."""
    first = make_paper("Layered Rules for Agent Memory Systems",
                       doi="10.9999/vf-006", on=("s2",), venue=VENUE)
    second = make_paper("Cheap Keys for Large Archives",
                        doi="10.9999/vf-007", on=("s2",), venue=VENUE)
    document = write_document(tmp_path, [
        make_source_line(1, first), make_source_line(2, second)])
    services = build_services([first, second])
    run_verify(document, services)
    times = [c["time"] for c in services.list_calls_to("s2")]
    assert len(times) == 2
    assert times[1] - times[0] >= 1.0


def test_an_id_no_service_holds_is_reported_not_passed_in_silence(tmp_path):
    """Adversarial where: a fabricated DOI that every service answers with
    404 counted as a clean source, so a made-up citation passes."""
    ghost = make_paper("Ghost Results from Nowhere", doi="10.9999/vf-404",
                       year=2022, venue=VENUE, authors=(("Ola", "Brandt"),))
    document = write_document(tmp_path, [make_source_line(5, ghost)])
    code, out, err = run_verify(document, build_services([]))
    reported = [line for line in (out + err).splitlines()
                if "10.9999/vf-404" in line
                or check_names_source(line, 5, "Ghost Results")]
    assert reported, out + err


def test_a_record_with_no_venue_does_not_make_the_lines_venue_a_mismatch(
        tmp_path):
    """Adversarial where: an empty `container-title` list raising an
    exception, or an absent venue counted as different from the line's."""
    paper = make_paper(SNOWBALL["title"], doi="10.9999/vf-001", year=2019,
                       venue="", on=("crossref",), authors=SNOWBALL["authors"])
    document = write_document(
        tmp_path, [make_source_line(1, paper, venue=VENUE)])
    code, out, err = run_verify(document, build_services([paper]))
    assert code == 0, out + err


def test_a_first_author_that_is_a_name_with_no_surname_field_equals_itself(
        tmp_path):
    """Adversarial where: a record whose first author has only a `name`
    (an organisation) raising an exception, or flagged although the line
    spells it exactly as the record does."""
    paper = make_paper(SNOWBALL["title"], doi="10.9999/vf-001", year=2019,
                       venue=VENUE, on=("crossref",),
                       authors=("Fixture Research Consortium",))
    document = write_document(tmp_path, [make_source_line(
        1, paper, authors="Fixture Research Consortium")])
    code, out, err = run_verify(document, build_services([paper]))
    assert code == 0, out + err


def test_keys_stay_with_their_own_service_and_out_of_output_and_cache(
        tmp_path, monkeypatch):
    """Adversarial where: a Semantic Scholar key sent to Crossref or arXiv,
    an OpenAlex key sent anywhere, or a key echoed in output or written
    into a cached record."""
    root = tmp_path
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    document = write_document(root, [make_source_line(1, SNOWBALL),
                                     make_source_line(2, HYBRID, year=2018)])
    services = build_services([SNOWBALL, HYBRID],
                              status={"crossref": 500, "s2": 500},
                              leak_in_errors=True)
    code, out, err = run_verify(document, services)
    assert code == 1
    assert services.list_calls_to("s2") and services.list_calls_to("arxiv")
    kept = "".join(p.read_text(encoding="utf-8", errors="replace")
                   for p in list_cache_files(root))
    assert kept, "the arXiv record was not cached"
    for sentinel in (OPENALEX_SENTINEL, SEMANTIC_SENTINEL):
        assert sentinel not in out + err + kept
    for call in services.calls:
        sent = call["url"] + json.dumps(call["headers"])
        if call["service"] != "s2":
            assert SEMANTIC_SENTINEL not in sent, call["service"]
        if call["service"] != "openalex":
            assert OPENALEX_SENTINEL not in sent, call["service"]


@pytest.mark.parametrize("make_args,needles", [
    (lambda root: [], ("document", "verify")),
    (lambda root: [str(root / "absent.md")], ("absent.md",)),
    (lambda root: [str(root)], ("test_a_bad_document",)),
], ids=["no document", "a file that does not exist", "a directory"])
def test_a_bad_document_argument_exits_one_naming_it_before_any_request(
        tmp_path, make_args, needles):
    """Adversarial where: a missing, absent or unreadable document raising a
    traceback, exiting 0, reaching a service, or exiting 1 without naming
    what is wrong."""
    services = build_services([SNOWBALL])
    code, out, err = run_citations(
        ["verify", *make_args(tmp_path)], services=services,
        clock=services.clock)
    assert code == 1
    assert any(needle in err.lower() for needle in needles), err
    assert services.calls == []
