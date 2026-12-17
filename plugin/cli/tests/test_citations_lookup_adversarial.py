"""Adversarial tests for `compass citations lookup`, written against the
finished implementation.

Themes: a malformed or empty id in a service's reply printed as if it were an
id; a match reported with no id to cite; candidates built by joining the ids
of two different works; two works of one title resolved without a word;
titles that differ only by a meaningful symbol collapsing to one; markup in a
service's title hiding the right paper; a rate limit or a spent call budget
reported as "no service lists" the paper; the JSON output rewritten so that a
text search for a DOI finds nothing; a non-ASCII title on a console code
page.

Every reply comes from `LookupServices` in
`fixtures/citations/fake_lookup_services.py`; no test opens a connection or
reads a real key.
"""

import json
import os
import re
import subprocess
import sys

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "citations"))

import citation_test_support as support  # noqa: E402
from citation_test_support import (  # noqa: E402
    build_services, collect_invented_ids, fetch_lookup_json, read_printed_ids,
    run_lookup)
from fake_lookup_services import (  # noqa: E402
    ARXIV_ERROR_ENTRY, build_arxiv_feed, find_nothing, make_paper,
    search_exact_titles, serve_papers)

LAUNCHER = os.path.join(os.path.dirname(TESTS_DIR), "compass")
FIXTURES = os.path.join(TESTS_DIR, "fixtures", "citations")

TITLE = "Reflective Planning Loops for Language Agents"
DOI_SHAPE = re.compile(r"^10\.\d{4,9}/\S+$")
ARXIV_SHAPE = re.compile(r"^(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Za-z]{2})?/\d{7})$")


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    support.isolate_environment(monkeypatch, tmp_path)


def build_paper(title=TITLE, **fields):
    options = {"year": 2023, "authors": (("Mira", "Castellanos"),),
               "venue": "Conference on Fixture Learning"}
    options.update(fields)
    return make_paper(title, **options)


def build_s2_reply(title, doi="", arxiv="", year=2023):
    external = {}
    if doi is not None:
        external["DOI"] = doi
    if arxiv is not None:
        external["ArXiv"] = arxiv
    return json.dumps({"data": [{
        "paperId": "p1", "externalIds": external, "title": title,
        "year": year, "venue": "", "authors": []}]}).encode("utf-8")


def test_json_output_writes_a_doi_as_plain_text_a_search_can_find():
    """Adversarial where: `--json` rewriting every `/` as `\\/`, so a DOI in
    the output is `10.9999\\/lk-0001` to a regular expression, a grep or a
    reader of the raw text, and an id checker built on that pattern sees
    no DOI at all."""
    paper = build_paper(doi="10.9999/lk-0001")
    services = build_services(searches={"s2": search_exact_titles([paper])})
    code, payload, out, _ = fetch_lookup_json(TITLE, services)
    assert code == 0
    assert payload["match"]["doi"] == "10.9999/lk-0001"
    assert "10.9999/lk-0001" in out, out
    assert "\\/" not in out, out


def test_a_match_with_no_id_does_not_stop_the_chain_or_exit_zero():
    """Adversarial where: Semantic Scholar holding the paper with no DOI and
    no arXiv id, and the run ending there with `matched` and nothing to
    cite while arXiv holds the id."""
    bare = build_paper()
    on_arxiv = build_paper(arxiv="2612.07001")
    services = build_services(searches={
        "s2": serve_papers([bare]), "arxiv": serve_papers([on_arxiv])})
    code, out, _ = run_lookup(["--title", TITLE], services)
    assert code == 1 or read_printed_ids(out), out
    assert collect_invented_ids(out, services) == set()


@pytest.mark.parametrize("bad", ["not a doi", "10.1234/", "N/A", " ", "doi:",
                                 "10.12/short"],
                         ids=["words", "no suffix", "n/a", "blank", "prefix",
                              "short registrant"])
def test_an_id_that_is_not_shaped_like_a_doi_or_arxiv_id_is_never_printed(
        bad):
    """Adversarial where: a service's `DOI` or `ArXiv` field holding text
    that is no identifier, printed in the `doi` or `arxiv` field of a match
    and offered for citation."""
    services = build_services(
        raw={("s2", "search"): build_s2_reply(TITLE, doi=bad, arxiv=bad)})
    code, payload, out, _ = fetch_lookup_json(TITLE, services)
    shown = [payload["match"] or {}] + payload["candidates"]
    for entry in shown:
        if entry.get("doi"):
            assert DOI_SHAPE.match(entry["doi"]), entry
        if entry.get("arxiv"):
            assert ARXIV_SHAPE.match(entry["arxiv"]), entry
    _, plain_out, _ = run_lookup(["--title", TITLE], services)
    if bad.strip():
        assert bad.strip() not in plain_out, plain_out


def test_candidates_of_two_different_works_never_share_ids_in_one_line():
    """Adversarial where: two works with one title and year but other first
    authors, one listed with a DOI by Semantic Scholar and one with an arXiv
    id by arXiv, merged into one candidate that pairs a DOI of the first
    with an arXiv id of the second."""
    first = build_paper("Another Title About Planning", year=2020,
                        doi="10.9999/mg-0001",
                        authors=(("Ada", "Lindqvist"),))
    second = build_paper("Another Title About Planning", year=2020,
                         arxiv="2612.07002", authors=(("Bo", "Oyelaran"),))
    services = build_services(searches={
        "s2": serve_papers([first]), "arxiv": serve_papers([second])})
    code, payload, out, _ = fetch_lookup_json(TITLE, services)
    assert code == 1
    assert len(payload["candidates"]) >= 1
    for entry in payload["candidates"]:
        assert not (entry["doi"] and entry["arxiv"]), entry
    assert collect_invented_ids(out, services) == set()


def test_two_works_of_one_title_in_different_years_are_not_resolved_silently():
    """Adversarial where: two works titled alike, 2018 and 2021, by other
    authors, listed in one reply; with no `--year` the first is printed as
    the match and the 2021 work is not mentioned."""
    old = build_paper(year=2018, arxiv="2612.07003",
                      authors=(("Ada", "Lindqvist"),))
    new = build_paper(year=2021, arxiv="2612.07004",
                      authors=(("Bo", "Oyelaran"),))
    services = build_services(searches={
        "s2": find_nothing, "arxiv": serve_papers([old, new])})
    code, out, _ = run_lookup(["--title", TITLE, "--json"], services)
    assert code == 1 or "2612.07004" in out, out


def test_the_year_flag_picks_the_work_of_that_year_among_works_of_one_title():
    """Adversarial where: the first same-title work taken whatever year was
    asked for."""
    old = build_paper(year=2018, arxiv="2612.07003",
                      authors=(("Ada", "Lindqvist"),))
    new = build_paper(year=2021, arxiv="2612.07004",
                      authors=(("Bo", "Oyelaran"),))
    services = build_services(searches={
        "s2": find_nothing, "arxiv": serve_papers([old, new])})
    code, payload, out, _ = fetch_lookup_json(TITLE, services, year=2021)
    assert code == 0
    assert payload["match"]["arxiv"].startswith("2612.07004")
    assert "2612.07003" not in out


@pytest.mark.parametrize("query,record", [
    ("C++ Templates for Language Agents", "C Templates for Language Agents"),
    ("F# Planning Loops for Agents", "F Planning Loops for Agents"),
    ("A* Search for Language Agents", "A Search for Language Agents"),
], ids=["plus signs", "sharp", "star"])
def test_a_title_that_differs_by_a_symbol_which_names_a_language_is_unmatched(
        query, record):
    """Adversarial where: normalisation that drops every symbol, so `C++`
    equals `C` and a paper about one is returned for the other's title."""
    other = build_paper(record, doi="10.9999/sy-0001", arxiv="2612.07005")
    services = build_services(searches={
        "s2": serve_papers([other]), "arxiv": serve_papers([other]),
        "openalex": serve_papers([other])})
    code, payload, _, _ = fetch_lookup_json(query, services)
    assert code == 1
    assert payload["matched"] is False


def test_markup_in_a_services_title_does_not_hide_the_matching_paper():
    """Adversarial where: a title the service returns with `<i>` tags (as
    Crossref and OpenAlex do) compared as text, so the right paper is
    unmatched and the researcher is left with no id."""
    marked = build_paper(
        "Reflective <i>Planning</i> Loops for Language Agents",
        doi="10.9999/mk-0001")
    services = build_services(searches={"s2": serve_papers([marked])})
    code, payload, _, _ = fetch_lookup_json(TITLE, services)
    assert code == 0
    assert payload["match"]["doi"] == "10.9999/mk-0001"


@pytest.mark.parametrize("cause", ["rate limit", "budget"])
def test_an_unmatched_run_that_skipped_a_service_does_not_say_none_lists_it(
        cause):
    """Adversarial where: Semantic Scholar rate limited, or the call budget
    spent before the chain ended, and the output stating that no service
    lists the paper, which asserts what was never asked."""
    if cause == "rate limit":
        services = build_services(status={"s2": 429})
        args = ["--title", TITLE]
    else:
        services = build_services()
        args = ["--title", TITLE, "--max-calls", "1"]
    code, out, err = run_lookup(args, services)
    assert code == 1
    said_none = "no service lists" in out.lower()
    assert not said_none or "semantic" in out.lower(), out
    assert "semantic_scholar" in err or "max-calls" in err, err


def test_the_chain_goes_on_after_a_rate_limit_and_prints_only_retrieved_ids():
    """Adversarial where: the service that answered 429 asked again, the
    chain ending at it, or an id printed that the services after it never
    returned."""
    paper = build_paper(arxiv="2612.07006")
    services = build_services(
        searches={"arxiv": search_exact_titles([paper])},
        status={"s2": 429})
    code, payload, out, err = fetch_lookup_json(TITLE, services)
    assert code == 0
    assert len(services.list_calls_to("s2")) == 1
    assert collect_invented_ids(out, services) == set()
    assert "semantic_scholar" in err


def test_an_arxiv_error_entry_is_never_a_match_or_a_candidate():
    """Adversarial where: the one-entry feed titled `Error` that arXiv sends
    for a bad query taken as a paper whose title is `Error`."""
    feed = build_arxiv_feed([ARXIV_ERROR_ENTRY]).encode("utf-8")
    services = build_services(raw={("arxiv", "search"): feed})
    code, payload, out, _ = fetch_lookup_json("Error", services)
    assert code == 1
    assert payload["matched"] is False
    assert payload["candidates"] == []
    assert read_printed_ids(out) == set()


@pytest.mark.parametrize("title,other", [
    ("深層学習による画像認識の研究", "深層学習による音声認識の研究"),
    ("Ελληνική Ανάλυση Προτύπων", "Ελληνική Ανάλυση Σχημάτων"),
    ("Ёжик в тумане и другие истории", "Ёжик в лесу и другие истории"),
], ids=["japanese", "greek", "russian"])
def test_a_non_latin_title_matches_itself_and_not_one_with_a_word_changed(
        title, other):
    """Adversarial where: normalisation that reduces a non-Latin title to
    nothing, so every such title equals every other, or no such title ever
    equals itself."""
    paper = build_paper(title, doi="10.9999/nl-0001")
    wrong = build_paper(other, doi="10.9999/nl-0002")
    found = build_services(searches={"s2": search_exact_titles([paper])})
    code, payload, _, _ = fetch_lookup_json(title, found)
    assert code == 0
    assert payload["match"]["doi"] == "10.9999/nl-0001"
    missed = build_services(searches={"s2": serve_papers([wrong])})
    code, payload, out, _ = fetch_lookup_json(title, missed)
    assert code == 1
    assert payload["matched"] is False


@pytest.mark.parametrize("query,record", [
    ("Attention Is All You Need", "Attention"),
    ("Attention", "Attention: A Survey of Heads"),
    ("Reflective Planning Loops", "Reflective Planning Loops for Agents"),
    ("Reflective Planning Loops: A Study", "Reflective Planning Loops"),
], ids=["record is a prefix", "record has a subtitle", "record is longer",
        "query has a subtitle"])
def test_a_title_that_is_a_prefix_of_the_other_is_unmatched_in_both_directions(
        query, record):
    """Adversarial where: a prefix test or a substring test accepting a
    title that contains the query, or the query containing the record's
    title."""
    paper = build_paper(record, doi="10.9999/pf-0001", arxiv="2612.07007")
    services = build_services(searches={
        "s2": serve_papers([paper]), "arxiv": serve_papers([paper]),
        "openalex": serve_papers([paper])})
    code, payload, _, _ = fetch_lookup_json(query, services)
    assert code == 1
    assert payload["matched"] is False


@pytest.mark.parametrize("query,record", [
    ("Réflective Plánning Loops for Lánguage Agents", TITLE),
    (TITLE, "Réflective Plánning Loops for Lánguage Agents"),
    ("REFLECTIVE PLANNING LOOPS FOR LANGUAGE AGENTS", TITLE),
], ids=["accents in the query", "accents in the record", "upper case"])
def test_a_title_that_differs_only_in_accents_or_case_is_the_match(
        query, record):
    """Adversarial where: accents or case counted as a difference of words,
    so the right paper is unmatched."""
    paper = build_paper(record, doi="10.9999/ac-0001")
    services = build_services(searches={"s2": serve_papers([paper])})
    code, payload, _, _ = fetch_lookup_json(query, services)
    assert code == 0
    assert payload["match"]["doi"] == "10.9999/ac-0001"


def test_every_id_printed_by_any_outcome_was_returned_by_a_service():
    """Adversarial where: an id derived from the query, a neighbouring
    record or an earlier run printed in the match, the candidates or the
    plain text of any outcome."""
    near = build_paper("Reflective Planning for Language Agents",
                       doi="10.9999/ev-0001", arxiv="2612.07008")
    exact = build_paper(doi="10.9999/ev-0002", arxiv="2612.07009")
    rows = {
        "match on s2": {"s2": search_exact_titles([exact])},
        "match on arxiv": {"arxiv": search_exact_titles([exact])},
        "match on openalex": {"openalex": search_exact_titles([exact])},
        "only near misses": {"s2": serve_papers([near]),
                             "arxiv": serve_papers([near]),
                             "openalex": serve_papers([near])},
    }
    for name, searches in rows.items():
        for extra in ([], ["--json"]):
            services = build_services(searches=searches)
            _, out, _ = run_lookup(["--title", TITLE, *extra], services)
            assert collect_invented_ids(out, services) == set(), (name, extra)


@pytest.mark.parametrize("year", ["2023.5", "20 23", "٢٠٢٣٫٥"],
                         ids=["fraction", "space", "arabic fraction"])
def test_a_year_that_is_not_a_whole_number_exits_one_before_any_request(year):
    """Adversarial where: a fractional or spaced year accepted, or turned
    into a different number, so a lookup restricted to the wrong year runs."""
    services = build_services(searches={"s2": serve_papers([build_paper()])})
    code, out, err = run_lookup(["--title", TITLE, "--year", year], services)
    assert code == 1
    assert "year" in err.lower()
    assert services.calls == []


def test_a_non_ascii_title_prints_to_a_pipe_on_the_console_code_page(
        tmp_path):
    """Adversarial where: the plain output of a match or an unmatched title
    with CJK letters raising `UnicodeEncodeError` on a pipe whose encoding is
    the Windows ANSI code page, so the run ends with an error and no id."""
    title = "深層学習による画像認識の研究"
    paper = build_paper(title, doi="10.9999/pp-0001")
    driver = (
        "import sys\n"
        f"sys.path[:0] = [{os.path.dirname(LAUNCHER)!r}, {FIXTURES!r}]\n"
        "import citelib, maincli\n"
        "from fake_lookup_services import (LookupServices, make_paper,\n"
        "                                  serve_papers)\n"
        "title = sys.argv[1]\n"
        "paper = make_paper(title, doi='10.9999/pp-0001', year=2023)\n"
        "other = make_paper(title + 'x', doi='10.9999/pp-0002', year=2023)\n"
        "mode = sys.argv[2]\n"
        "pick = paper if mode == 'match' else other\n"
        "citelib._default_opener = LookupServices(\n"
        "    searches={'s2': serve_papers([pick])})\n"
        "raise SystemExit(maincli.main(['citations', 'lookup', '--title',\n"
        "                               title]))\n")
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["PYTHONUTF8"] = "0"
    env["PYTHONIOENCODING"] = "cp1252"
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    for mode, expected in (("match", 0), ("near", 1)):
        result = subprocess.run(
            [sys.executable, "-c", driver, title, mode], cwd=str(tmp_path),
            env=env, capture_output=True, stdin=subprocess.DEVNULL,
            timeout=120)
        error = result.stderr.decode("utf-8", "replace")
        assert "UnicodeEncodeError" not in error, error
        assert result.returncode == expected, error
        if mode == "match":
            assert b"10.9999/pp-0001" in result.stdout
