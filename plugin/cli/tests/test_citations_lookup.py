"""Tests for `compass citations lookup`: a paper named by its full title is
matched through Semantic Scholar's title match, then arXiv's title search,
then OpenAlex's search, and the answer is only ever an id a service
returned.

Adversarial themes: an id printed that no service returned, a near-miss or
derivative or unrelated top result accepted as the paper, a same-title work
of another year accepted when a year was given, the chain stopping at a
rejected candidate or running past a match, a blank or punctuation-only
title equal to a record that has no words, a title damaged on its way into
the query string, a failing or malformed service reply crashing the run or
printing a guess, and a key leaving for a service it does not belong to.

Every reply comes from `LookupServices` in
`fixtures/citations/fake_lookup_services.py`; no test opens a connection or
reads a real key.

Output contract the tests pin. `lookup --title TITLE [--year Y] [--json]`
exits 0 on a match and 1 otherwise. `--json` prints one object: `matched`
(boolean), `match` (null, or an object with `doi`, `arxiv`, `title` and
`year`) and `candidates` (at most 3 objects with `doi`, `arxiv`, `title`,
`year` and `status`, which is `"unmatched"`). The plain output marks every
candidate line `unmatched`.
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
    LookupServices, build_openalex_json, extract_ids, find_nothing,
    make_paper, search_exact_titles, serve_papers)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-oa-71d0c3a9"
SEMANTIC_SENTINEL = "sentinel-s2-e40b7f12"

TITLE = "Reflective Planning Loops for Language Agents"
AUTHORS = (("Mira", "Castellanos"), ("Tomas", "Oyelaran-Ng"))


def build_paper(**fields):
    options = {"year": 2023, "authors": AUTHORS,
               "venue": "Conference on Fixture Learning"}
    options.update(fields)
    title = options.pop("title", TITLE)
    return make_paper(title, **options)


S2_PAPER = build_paper(doi="10.9999/lk-0001", arxiv="2612.01001")
ARXIV_PAPER = build_paper(arxiv="2612.01002")
OPENALEX_PAPER = build_paper(doi="10.9999/lk-0003")
DECOY_ONE = build_paper(title="Hierarchical Memory for Embodied Planners",
                        doi="10.9999/lk-0100", arxiv="2612.01100")
DECOY_TWO = build_paper(title="Sparse Attention Kernels on Small Devices",
                        doi="10.9999/lk-0101", arxiv="2612.01101")
DECOY_THREE = build_paper(title="A Survey of Tabletop Robot Benchmarks",
                          doi="10.9999/lk-0102", arxiv="2612.01102")


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    """No key from this machine, no connection, and a working directory
    that holds nothing of the repository."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    monkeypatch.chdir(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def run_lookup(args, services):
    return run_citations(["lookup", *args], services=services,
                         clock=FakeClock())


def fetch_lookup_json(title, services, year=None):
    args = ["--title", title, "--json"]
    if year is not None:
        args += ["--year", str(year)]
    code, out, err = run_lookup(args, services)
    assert out.strip(), f"no output; stderr: {err!r}"
    return code, json.loads(out), out, err


def list_consulted_services(services):
    return list(dict.fromkeys(c["service"] for c in services.calls))


def strip_arxiv_version(value):
    return re.sub(r"v\d+$", "", value or "")


def assert_ids_were_retrieved(text, services):
    invented = extract_ids(text) - services.served_ids
    assert not invented, f"ids no service returned: {sorted(invented)}"


def test_the_chain_stops_at_the_first_service_whose_title_equals_the_query():
    """Adversarial where: a lookup that asks every service, or skips a
    service that should have been asked, or returns an id from a later
    service than the one that matched."""
    rows = {
        "semantic scholar holds it": (
            {"s2": search_exact_titles([S2_PAPER]), "arxiv": serve_papers([DECOY_ONE]),
             "openalex": serve_papers([DECOY_TWO])},
            ("doi", "10.9999/lk-0001"), ["s2"]),
        "arxiv holds it": (
            {"s2": find_nothing, "arxiv": search_exact_titles([ARXIV_PAPER]),
             "openalex": serve_papers([DECOY_TWO])},
            ("arxiv", "2612.01002"), ["s2", "arxiv"]),
        "openalex holds it": (
            {"s2": find_nothing, "arxiv": find_nothing,
             "openalex": search_exact_titles([OPENALEX_PAPER])},
            ("doi", "10.9999/lk-0003"), ["s2", "arxiv", "openalex"]),
    }
    for name, (searches, (field, expected), order) in rows.items():
        services = LookupServices(searches=searches, clock=FakeClock())
        code, payload, out, _ = fetch_lookup_json(TITLE, services)
        assert code == 0, name
        assert payload["matched"] is True, name
        assert strip_arxiv_version(payload["match"][field]) == expected, name
        assert list_consulted_services(services) == order, name
        assert_ids_were_retrieved(out, services)
    arxiv_row = LookupServices(
        searches={"s2": find_nothing, "arxiv": search_exact_titles([ARXIV_PAPER])},
        clock=FakeClock())
    _, payload, _, _ = fetch_lookup_json(TITLE, arxiv_row)
    assert not payload["match"].get("doi"), "a DOI no service returned"


def test_a_match_in_plain_output_prints_the_retrieved_id_and_exits_zero():
    """Adversarial where: the plain output printing no id for a match, or
    an id other than the one the matching service returned."""
    services = LookupServices(
        searches={"s2": search_exact_titles([S2_PAPER])}, clock=FakeClock())
    code, out, _ = run_lookup(["--title", TITLE], services)
    assert code == 0
    assert "10.9999/lk-0001" in out.lower()
    assert_ids_were_retrieved(out, services)


@pytest.mark.parametrize("query", [
    "reflective planning loops for language agents",
    "REFLECTIVE PLANNING LOOPS FOR LANGUAGE AGENTS",
    "Reflective Planning Loops, for Language Agents.",
    "  Reflective   Planning  Loops for Language Agents  ",
    "Reflective-Planning Loops for Language Agents",
], ids=["lower", "upper", "punctuation", "spacing", "hyphen"])
def test_a_query_that_differs_only_in_case_punctuation_or_spacing_matches(
        query):
    """Adversarial where: an exact string comparison that rejects the right
    paper because the title was typed with another case, spacing or
    punctuation."""
    services = LookupServices(
        searches={"s2": search_exact_titles([S2_PAPER])}, clock=FakeClock())
    code, payload, _, _ = fetch_lookup_json(query, services)
    assert code == 0
    assert payload["match"]["doi"] == "10.9999/lk-0001"


def test_a_record_title_that_differs_only_in_spacing_or_a_final_period_matches():
    """Adversarial where: formatting noise in the service's own title (the
    line break arXiv wraps a title with, doubled spaces, a final period)
    making the right paper unmatched."""
    rows = {
        "arxiv wraps the title over two lines": (
            "arxiv", build_paper(arxiv="2612.01003"), "arxiv", "2612.01003"),
        "doubled space and final period": (
            "s2", build_paper(
                title="Reflective  Planning Loops for Language Agents.",
                doi="10.9999/lk-0004"), "doi", "10.9999/lk-0004"),
    }
    for name, (service, paper, field, expected) in rows.items():
        services = LookupServices(
            searches={service: serve_papers([paper])}, clock=FakeClock())
        code, payload, _, _ = fetch_lookup_json(TITLE, services)
        assert code == 0, name
        assert strip_arxiv_version(payload["match"][field]) == expected, name


def test_a_title_with_reserved_characters_reaches_each_service_intact():
    """Adversarial where: a title with `&`, `#`, `%`, `+`, quotes, a colon
    and an accented letter cut short or damaged on its way into the query
    string, so the right paper is never found."""
    title = 'Q&A on 100% Agents: Why "C#" and C++ Fail at Café Menus?'
    paper = build_paper(title=title, doi="10.9999/lk-0005",
                        arxiv="2612.01005")
    for service in ("s2", "arxiv", "openalex"):
        searches = {service: search_exact_titles([paper])}
        services = LookupServices(searches=searches, clock=FakeClock())
        code, payload, _, _ = fetch_lookup_json(title, services)
        assert code == 0, service
        assert payload["match"]["doi"] == "10.9999/lk-0005", service


def make_unmatched_rows():
    """Each row: query, year, the three services' replies, and the fewest
    candidates the output must list (an unrelated top result may list
    none)."""
    def everywhere(*papers):
        return {name: serve_papers(list(papers))
                for name in ("s2", "arxiv", "openalex")}

    return {
        "title with extra words": (
            TITLE, None, everywhere(build_paper(
                title=TITLE + " in Practice", doi="10.9999/lk-0010",
                arxiv="2612.01010")), 1),
        "singular for plural": (
            TITLE, None, everywhere(build_paper(
                title="Reflective Planning Loop for Language Agents",
                doi="10.9999/lk-0011", arxiv="2612.01011")), 1),
        "one word dropped": (
            TITLE, None, everywhere(build_paper(
                title="Reflective Planning for Language Agents",
                doi="10.9999/lk-0012", arxiv="2612.01012")), 1),
        "talk short name": (
            "TriPosT", None, everywhere(build_paper(
                title="Teaching Language Models to Self-Improve through "
                      "Interactive Demonstrations",
                arxiv="2612.01013")), 1),
        "one word title and a derivative paper": (
            "Scaffolding", None, everywhere(build_paper(
                title="Scaffolding Tests for Language Agents",
                doi="10.9999/lk-0014", arxiv="2612.01014")), 1),
        "top result of each service is unrelated": (
            TITLE, None, {"s2": serve_papers([DECOY_ONE]),
                          "arxiv": serve_papers([DECOY_TWO]),
                          "openalex": serve_papers([DECOY_THREE])}, 0),
        "same title and another year": (
            TITLE, 2023, everywhere(build_paper(
                year=2015, doi="10.9999/lk-0016", arxiv="2612.01016")), 1),
    }


UNMATCHED_ROWS = make_unmatched_rows()


@pytest.mark.parametrize("name", sorted(UNMATCHED_ROWS))
def test_no_confident_match_is_reported_unmatched_with_at_most_three_candidates(
        name):
    """Adversarial where: a near-miss, short name, derivative, unrelated top
    result or same-title work of another year accepted as the paper, an
    unmatched answer that lists no candidate for a near-miss, or one that
    lists more than 3."""
    query, year, searches, minimum = UNMATCHED_ROWS[name]
    services = LookupServices(searches=searches, clock=FakeClock())
    code, payload, out, _ = fetch_lookup_json(query, services, year)
    assert code == 1
    assert payload["matched"] is False
    assert payload["match"] is None
    assert minimum <= len(payload["candidates"]) <= 3
    assert {c["status"] for c in payload["candidates"]} <= {"unmatched"}
    assert list_consulted_services(services) == ["s2", "arxiv", "openalex"]
    assert_ids_were_retrieved(out, services)


@pytest.mark.parametrize("name", sorted(UNMATCHED_ROWS))
def test_plain_output_marks_every_id_it_prints_unmatched_when_nothing_matched(
        name):
    """Adversarial where: the plain output of a failed lookup printing a
    candidate's id as if it were the answer, or an id nobody returned."""
    query, year, searches, minimum = UNMATCHED_ROWS[name]
    services = LookupServices(searches=searches, clock=FakeClock())
    args = ["--title", query] + (["--year", str(year)] if year else [])
    code, out, _ = run_lookup(args, services)
    assert code == 1
    assert minimum == 0 or "unmatched" in out
    assert list_consulted_services(services) == ["s2", "arxiv", "openalex"]
    assert_ids_were_retrieved(out, services)
    for line in out.splitlines():
        if extract_ids(line):
            assert "unmatched" in line, line


def test_candidates_are_capped_at_three_when_services_list_many_near_misses():
    """Adversarial where: an unmatched answer that lists every result of
    every service instead of at most 3 candidates."""
    near = [build_paper(title=f"{TITLE} Volume {n}", doi=f"10.9999/lk-02{n}0",
                        arxiv=f"2612.0{n}200") for n in range(1, 5)]
    services = LookupServices(
        searches={"s2": serve_papers(near[:1]), "arxiv": serve_papers(near),
                  "openalex": serve_papers(near)}, clock=FakeClock())
    code, payload, _, _ = fetch_lookup_json(TITLE, services)
    assert code == 1
    assert len(payload["candidates"]) == 3


def test_the_year_flag_must_agree_with_the_matching_work():
    """Adversarial where: a same-title work published in another year
    accepted when a year was given, or rejected when the year agrees or
    was not given."""
    work = build_paper(year=2015, doi="10.9999/lk-0020", arxiv="2612.01020")
    rows = [("agreeing year", 2015, 0), ("no year given", None, 0),
            ("year eight later", 2023, 1)]
    for name, year, expected in rows:
        services = LookupServices(
            searches={"s2": search_exact_titles([work])}, clock=FakeClock())
        code, payload, _, _ = fetch_lookup_json(TITLE, services, year)
        assert code == expected, name
        assert payload["matched"] is (expected == 0), name


def test_a_same_title_work_of_another_year_does_not_stop_the_chain():
    """Adversarial where: the chain ending at Semantic Scholar's wrong-year
    work, so the right-year work on arXiv is never reached."""
    wrong_year = build_paper(year=2015, doi="10.9999/lk-0021")
    right_year = build_paper(year=2023, arxiv="2612.01021")
    services = LookupServices(
        searches={"s2": search_exact_titles([wrong_year]),
                  "arxiv": search_exact_titles([right_year])}, clock=FakeClock())
    code, payload, _, _ = fetch_lookup_json(TITLE, services, 2023)
    assert code == 0
    assert strip_arxiv_version(payload["match"]["arxiv"]) == "2612.01021"
    assert not payload["match"].get("doi")


def test_an_equal_title_listed_after_a_derivative_is_the_match():
    """Adversarial where: only the first result of a ranked list being
    examined, so the paper listed second is missed, or the derivative ahead
    of it is returned."""
    derivative = build_paper(title=TITLE + " Revisited", doi="10.9999/lk-0030",
                             arxiv="2612.01030")
    right = build_paper(doi="10.9999/lk-0031", arxiv="2612.01031")
    for service, field, expected in (("arxiv", "arxiv", "2612.01031"),
                                     ("openalex", "doi", "10.9999/lk-0031")):
        searches = {service: serve_papers([derivative, right])}
        services = LookupServices(searches=searches, clock=FakeClock())
        code, payload, out, _ = fetch_lookup_json(TITLE, services)
        assert code == 0, service
        assert strip_arxiv_version(payload["match"][field]) == expected, service
        assert "10.9999/lk-0030" not in out and "2612.01030" not in out, service


def test_a_one_word_title_that_equals_the_record_title_matches():
    """Adversarial where: a rule on title length rejecting a paper whose
    whole title is one word, when equality of the normalised titles is the
    only test."""
    single = build_paper(title="Scaffolding", doi="10.9999/lk-0040")
    services = LookupServices(
        searches={"s2": search_exact_titles([single])}, clock=FakeClock())
    code, payload, _, _ = fetch_lookup_json("scaffolding", services)
    assert code == 0
    assert payload["match"]["doi"] == "10.9999/lk-0040"


def test_a_title_made_only_of_punctuation_never_matches_a_record_without_words():
    """Adversarial where: two titles that normalise to the empty string
    counted as equal, so a punctuation-only query takes the id of a record
    whose title has no words."""
    wordless = build_paper(title="!!!", doi="10.9999/lk-0050",
                           arxiv="2612.01050")
    services = LookupServices(
        searches={"s2": serve_papers([wordless]), "arxiv": serve_papers([wordless]),
                  "openalex": serve_papers([wordless])}, clock=FakeClock())
    code, payload, _, _ = fetch_lookup_json("???", services)
    assert code == 1
    assert payload["matched"] is False
    assert payload["match"] is None


@pytest.mark.parametrize("args,needle", [
    ([], "title"), (["--title", ""], "title"), (["--title", "   "], "title"),
    (["--title", TITLE, "--year", "x"], "year"),
    (["--title", TITLE, "--year", ""], "year"),
    (["--title", TITLE, "--no-such-flag"], "no-such-flag"),
], ids=["no title", "empty title", "blank title", "year not a number",
        "empty year", "unknown flag"])
def test_bad_input_exits_one_naming_the_problem_before_any_request(
        args, needle):
    """Adversarial where: a missing, blank or malformed argument reaching a
    service, exiting 0, or exiting 1 without saying which argument is
    wrong."""
    services = LookupServices(searches={"s2": serve_papers([S2_PAPER])},
                              clock=FakeClock())
    code, out, err = run_lookup(args, services)
    assert code == 1
    assert needle in err.lower(), err
    assert services.calls == []
    assert extract_ids(out) == set()


def test_a_failing_service_is_skipped_and_the_chain_goes_on():
    """Adversarial where: a 429 or 5xx from one service ending the lookup,
    or surfacing as a crash, when a later service holds the paper."""
    rows = {
        "semantic scholar is rate limited": (
            {"s2": 429},
            {"s2": find_nothing, "arxiv": search_exact_titles([ARXIV_PAPER])},
            ("arxiv", "2612.01002")),
        "semantic scholar and arxiv fail": (
            {"s2": 500, "arxiv": 503},
            {"openalex": search_exact_titles([OPENALEX_PAPER])},
            ("doi", "10.9999/lk-0003")),
    }
    for name, (status, searches, (field, expected)) in rows.items():
        services = LookupServices(searches=searches, status=status,
                                  clock=FakeClock())
        code, payload, _, _ = fetch_lookup_json(TITLE, services)
        assert code == 0, name
        assert strip_arxiv_version(payload["match"][field]) == expected, name


def test_every_service_failing_exits_one_with_no_match_and_no_candidate():
    """Adversarial where: all services stopped yielding a guessed id from
    the query, a candidate nobody returned, or an exit code of 0."""
    services = LookupServices(
        searches={"s2": search_exact_titles([S2_PAPER])},
        status={"s2": 429, "arxiv": 429, "openalex": 429},
        clock=FakeClock())
    code, payload, out, _ = fetch_lookup_json(TITLE, services)
    assert code == 1
    assert payload["matched"] is False
    assert payload["match"] is None
    assert payload["candidates"] == []
    assert extract_ids(out) == set()


def test_malformed_service_replies_are_skipped_not_crashed_on():
    """Adversarial where: an unreadable JSON body, a truncated Atom feed or
    a record with a null title raising an exception, or being taken for a
    match, instead of falling through to the next service."""
    null_title = json.dumps({"data": [{
        "paperId": "x1", "externalIds": {"DOI": "10.9999/lk-0060"},
        "title": None, "year": 2023, "venue": "", "authors": []}]})
    broken_openalex = json.dumps({"results": [
        {**build_openalex_json(S2_PAPER), "title": None, "display_name": None},
        build_openalex_json(OPENALEX_PAPER)]})
    rows = {
        "garbage json then arxiv match": (
            {("s2", "search"): b"<html>not json"},
            {"arxiv": search_exact_titles([ARXIV_PAPER])}, 0),
        "null title then arxiv match": (
            {("s2", "search"): null_title.encode()},
            {"arxiv": search_exact_titles([ARXIV_PAPER])}, 0),
        "truncated atom then openalex match": (
            {("arxiv", "search"): b"<feed><entry><title>Refl"},
            {"openalex": search_exact_titles([OPENALEX_PAPER])}, 0),
        "null title ahead of the match in openalex": (
            {("openalex", "search"): broken_openalex.encode()}, {}, 0),
        "every reply unreadable": (
            {("s2", "search"): b"{", ("arxiv", "search"): b"<",
             ("openalex", "search"): b"["}, {}, 1),
    }
    for name, (raw, searches, expected) in rows.items():
        services = LookupServices(searches=searches, raw=raw,
                                  clock=FakeClock())
        services.served_ids.update({"10.9999/lk-0003", "10.9999/lk-0060"})
        code, out, _ = run_lookup(["--title", TITLE], services)
        assert code == expected, name
        assert_ids_were_retrieved(out, services)


def test_a_key_goes_only_to_its_own_service_and_never_into_output(
        monkeypatch):
    """Adversarial where: a Semantic Scholar key sent to arXiv or OpenAlex,
    an OpenAlex key sent elsewhere, or either key echoed in the output of a
    failing call."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    services = LookupServices(
        searches={"arxiv": serve_papers([DECOY_ONE]),
                  "openalex": serve_papers([DECOY_TWO])},
        status={"s2": 500}, leak_in_errors=True, clock=FakeClock())
    code, out, err = run_lookup(["--title", TITLE], services)
    assert code == 1
    for sentinel in (OPENALEX_SENTINEL, SEMANTIC_SENTINEL):
        assert sentinel not in out and sentinel not in err
    for call in services.calls:
        sent = call["url"] + json.dumps(call["headers"])
        if call["service"] != "s2":
            assert SEMANTIC_SENTINEL not in sent, call["service"]
        if call["service"] != "openalex":
            assert OPENALEX_SENTINEL not in sent, call["service"]
    assert list_consulted_services(services) == ["s2", "arxiv", "openalex"]
