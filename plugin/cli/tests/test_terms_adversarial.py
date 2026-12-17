"""Adversarial tests for `compass terms`, written against the finished
implementation.

Themes: a malformed or failed reply read as "no such keyword", a call budget
that ends in the middle of a seed or a term, a punctuation-only or oversized
term reaching the service, filter syntax in a term escaping its quotes, the
same paper counted as two seeds, round two of `grow` (its search count, its
termination, what it lists and how it counts works), keys in output after a
failed call, and non-ASCII text on a Windows pipe.

Every reply comes from a fake opener built on `fixtures/terms/`; no test
opens a connection or reads a real key.
"""

import json
import os
import re
import socket
import subprocess
import sys
import urllib.parse
import urllib.request

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
CLI_DIR = os.path.dirname(TESTS_DIR)
FIXTURES_DIR = os.path.join(TESTS_DIR, "fixtures", "terms")
sys.path.insert(0, CLI_DIR)
sys.path.insert(0, TESTS_DIR)
sys.path.insert(0, FIXTURES_DIR)

from fake_term_services import (  # noqa: E402
    FakeClock, FakeResponse, FakeTermServices, TermWorld, make_http_error,
    make_seed, run_terms)
from test_terms import (  # noqa: E402
    OPENALEX_ENV, OPENALEX_SENTINEL, SEED_DOIS, SEMANTIC_ENV,
    SEMANTIC_SENTINEL, build_world, grow_args, normalise_name, records_in)

LAUNCHER = os.path.join(CLI_DIR, "compass")


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


class JunkResponse(FakeResponse):
    """A 200 reply whose body is not JSON."""

    def __init__(self):
        super().__init__({})
        self.seek(0)
        self.truncate()
        self.write(b"<html>gateway page</html>")
        self.seek(0)


class ScriptedServices(FakeTermServices):
    """The fake opener with extra scripted behaviour.

    - `works_for` maps a lower-case search term to the works (dicts with
      `keywords` and `topics` name lists, or raw dicts) a grow search for
      that term returns.
    - `keyword_reply` replaces the `/keywords` reply with a raw payload.
    - `keyword_all` makes `/keywords` return every held keyword for any
      search, as a fuzzy service may.
    - `fail_mode` (`status`, `oserror` or `junk`) takes effect on every
      OpenAlex request after the first `fail_after` of them.
    """

    def __init__(self, world, clock=None, works_for=None, keyword_reply=None,
                 keyword_all=False, fail_mode=None, fail_after=0,
                 fail_status=429, **options):
        super().__init__(world, clock=clock, **options)
        self.works_for = {k.lower(): v for k, v in (works_for or {}).items()}
        self.keyword_reply = keyword_reply
        self.keyword_all = keyword_all
        self.fail_mode = fail_mode
        self.fail_after = fail_after
        self.fail_status = fail_status

    def _openalex(self, request, parsed, query):
        if self.fail_mode and len(self.calls_to("openalex")) > self.fail_after:
            if self.fail_mode == "oserror":
                raise OSError(f"connection reset for {request.full_url}")
            if self.fail_mode == "junk":
                return JunkResponse()
            raise make_http_error(request.full_url, self.fail_status, 60,
                                  f"HTTP {self.fail_status} {request.full_url}")
        path = urllib.parse.unquote(parsed.path).rstrip("/")
        if path.endswith("/keywords"):
            if self.keyword_reply is not None:
                return FakeResponse(self.keyword_reply)
            if self.keyword_all:
                return FakeResponse({
                    "meta": {"count": len(self.world.keywords)},
                    "results": [{"display_name": name}
                                for name in self.world.keywords]})
        if path.endswith("/works") and "keywords" in " ".join(
                query.get("select", [])):
            filters = urllib.parse.unquote_plus(" ".join(query.get("filter", [])))
            if "title_and_abstract.search:" in filters:
                term = filters.split("title_and_abstract.search:", 1)[1]
                term = term.strip().strip('"').strip().lower()
                works = self.works_for.get(term, [])
                results = [w if "display_name" in w or "id" in w
                           or "keywords" not in w else {
                               "id": "https://openalex.org/W1",
                               "keywords": [{"display_name": n}
                                            for n in w["keywords"]],
                               "topics": [{"display_name": n}
                                          for n in w.get("topics", [])]}
                           for w in works]
                return FakeResponse({"meta": {"count": len(results)},
                                     "results": results})
        return super()._openalex(request, parsed, query)


def run_command(args, world=None, **options):
    clock = FakeClock()
    services = ScriptedServices(world or build_world(), clock=clock, **options)
    code, out, err = run_terms(args, services, clock)
    return {"code": code, "out": out, "err": err, "services": services}


def parse_payload(run):
    assert run["code"] == 0, run["err"]
    return json.loads(run["out"])


def read_groups(payload):
    """`{normalised term: group}` for the records of a `check` payload."""
    return {normalise_name(r["term"]): r["group"] for r in records_in(payload)}


def list_filter_values(services):
    """The `filter` value of every OpenAlex works request that has one."""
    values = []
    for call in services.calls_to("openalex"):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(call["url"]).query)
        values += query.get("filter", [])
    return values


def list_grow_searches(services):
    """The phrase of every request that asked works for their keywords."""
    phrases = []
    for call in services.calls_to("openalex"):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(call["url"]).query)
        if "keywords" in " ".join(query.get("select", [])) and query.get(
                "filter"):
            phrases.append(
                query["filter"][0].split("title_and_abstract.search:", 1)[1]
                .strip('"').lower())
    return phrases


# --- a reply that is not an answer is not "no keyword" ----------------------

@pytest.mark.parametrize("reply", [
    {"error": "rate limit exceeded"},
    {"message": "try again later"},
    {"results": None},
    {"results": "none"},
])
def test_check_reads_a_keyword_reply_without_a_results_list_as_unchecked(reply):
    """Adversarial where: a 200 reply to the keyword lookup that holds no
    `results` list (an error body, a null list) reads as "no such keyword",
    so a term with zero hits is declared `not found` on no evidence."""
    run = run_command(["check", "invented nonsense term", "--json"],
                      keyword_reply=reply)
    groups = read_groups(parse_payload(run))
    assert groups["invented nonsense term"] != "not found", groups


@pytest.mark.parametrize("mode,status", [
    ("status", 429), ("status", 500), ("oserror", None), ("junk", None)])
def test_check_never_reads_a_lookup_that_died_midway_as_not_found(
        mode, status):
    """Adversarial where: the count answers 0, then the keyword lookup fails
    (429, 500, a dropped connection, an HTML page); the term keeps its
    answered zero and reads `not found`, or the failure is retried for every
    later term."""
    terms = ["invented nonsense term", "rules in layers", "twelve hit phrase"]
    run = run_command(["check", *terms, "--json"], fail_mode=mode,
                      fail_after=1, fail_status=status or 500)
    groups = read_groups(parse_payload(run))
    assert "not found" not in groups.values(), groups
    assert groups["invented nonsense term"] == "unchecked", groups
    assert len(run["services"].calls_to("openalex")) == 2


# --- the call budget counts real requests -----------------------------------

def test_check_budget_ending_between_count_and_keyword_lookup_is_unchecked():
    """Adversarial where: the budget ends after the count of a zero-hit term
    answered but before its keyword lookup, and the term reads `not found`
    because the count alone said 0."""
    run = run_command(["check", "invented nonsense term", "--max-calls", "1",
                       "--json"])
    groups = read_groups(parse_payload(run))
    assert groups["invented nonsense term"] == "unchecked", groups
    assert len(run["services"].calls) == 1


def test_check_budget_spends_two_calls_on_a_zero_hit_term_and_one_on_a_hit():
    """Adversarial where: the budget is counted per term instead of per
    request, so a run of `--max-calls 3` answers the wrong number of terms."""
    run = run_command(["check", "invented nonsense term",
                       "context engineering", "rules in layers",
                       "--max-calls", "3", "--json"])
    groups = read_groups(parse_payload(run))
    assert len(run["services"].calls) == 3
    assert groups == {"invented nonsense term": "not found",
                      "context engineering": "use",
                      "rules in layers": "unchecked"}, groups


@pytest.mark.parametrize("term,calls", [
    ("twenty hit phrase", 1),
    ("single hit phrase", 1),
    ("invented nonsense term", 2),
])
def test_check_asks_the_keyword_service_only_for_a_term_with_no_hits(
        term, calls):
    """Adversarial where: a term with 1 or 20 hits is also sent to the
    keyword lookup, spending a call that cannot change its group."""
    run = run_command(["check", term])
    assert len(run["services"].calls) == calls


@pytest.mark.parametrize("limit", [1, 2, 3, 5, 7])
def test_grow_makes_exactly_max_calls_requests_when_there_is_more_to_ask(
        limit):
    """Adversarial where: a request is made without being counted, or a
    stop is declared early, so the run makes more or fewer requests than
    `--max-calls` allows when more work remains."""
    run = run_command(grow_args("--rounds", "3", "--max-calls", str(limit)))
    assert run["code"] == 0, run["err"]
    assert len(run["services"].calls) == limit, run["out"]


def test_grow_lists_every_seed_it_never_reached_when_the_budget_ends():
    """Adversarial where: the budget ends partway through the seeds and the
    unreached seeds are in neither `seeds_read` nor `unread`, so the run
    reports fewer seeds than it was given."""
    run = run_command(grow_args("--rounds", "1", "--max-calls", "3",
                                "--json"))
    payload = parse_payload(run)
    assert payload["seeds_read"] + len(payload["unread"]) == len(SEED_DOIS), (
        payload["seeds_read"], payload["unread"])


def test_grow_keeps_the_terms_of_a_seed_whose_second_request_hit_the_budget():
    """Adversarial where: OpenAlex answered for a seed, the budget ended
    before its Semantic Scholar request, and the seed's paid-for OpenAlex
    terms are thrown away (`rules in layers` belongs to seed two)."""
    run = run_command(grow_args("--rounds", "1", "--max-calls", "3",
                                "--json"))
    terms = {normalise_name(r["term"]) for r in records_in(parse_payload(run))}
    assert "rules in layers" in terms, terms


def test_count_leaves_terms_the_budget_never_reached_without_a_number():
    """Adversarial where: terms the budget never reached print 0 hits, or
    are left out of the output."""
    run = run_command(["count", "context engineering", "rules in layers",
                       "contextual retrieval", "--max-calls", "1", "--json"])
    payload = parse_payload(run)
    hits = {normalise_name(r["term"]): r["hits"] for r in payload["terms"]}
    assert hits == {"context engineering": 695, "rules in layers": None,
                    "contextual retrieval": None}, hits
    assert payload["budget_exhausted"] is True


# --- what reaches the service ------------------------------------------------

@pytest.mark.parametrize("junk", [",", '""', "|", ' , | " ', "\\"])
def test_check_sends_no_request_for_a_term_that_is_only_punctuation(junk):
    """Adversarial where: a term made only of characters the filter builder
    strips becomes an empty phrase and is sent anyway; a service that
    refuses it stops the run, so the real term after it reads `unchecked`."""
    run = run_command(["check", junk, "context engineering", "--json"])
    payload = parse_payload(run)
    for call in run["services"].calls:
        rest = call["expression"].replace("title_and_abstract.search:", "")
        assert re.sub(r"[\W_]", "", rest), call["url"]
    groups = read_groups(payload)
    assert groups["context engineering"] == "use", groups
    assert groups.get(normalise_name(junk)) not in ("use", "doubtful"), groups


HOSTILE_TERMS = [
    'context engineering", publication_year:2020, "x',
    "a|b",
    "left,right",
    "colon: inside",
    "100% sure",
    "rock & roll #1",
    "per-page=200&select=id",
    "ünïcode café",
]


@pytest.mark.parametrize("term", HOSTILE_TERMS)
def test_a_hostile_term_stays_one_quoted_phrase_in_one_filter(term):
    """Adversarial where: a quote, comma, pipe or ampersand in a term closes
    the phrase, adds a second filter clause or an extra query parameter, or
    a percent sign is decoded twice; the user's word steers the query."""
    run = run_command(["check", term])
    assert run["code"] == 0, run["err"]
    filters = list_filter_values(run["services"])
    assert filters
    for value in filters:
        assert re.fullmatch(r'title_and_abstract\.search:"[^",|]+"', value), (
            value)
    for call in run["services"].calls_to("openalex"):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(call["url"]).query)
        assert set(query) <= {"filter", "search", "per-page", "select",
                              "api_key"}, call["url"]
        assert query.get("per-page") in (["1"], ["25"], None), call["url"]
        for text in query.get("search", []):
            assert text == term, call["url"]


def test_a_term_ending_in_a_backslash_does_not_escape_the_closing_quote():
    """Adversarial where: a trailing backslash in the term sits right before
    the closing quote of the phrase and can read as an escaped quote,
    swallowing the rest of the filter."""
    run = run_command(["check", "trailing backslash\\"])
    for value in list_filter_values(run["services"]):
        assert not value.endswith('\\"'), value


def test_a_term_over_two_thousand_characters_does_not_stop_the_terms_after_it():
    """Adversarial where: an oversized term makes a URL the service refuses
    (HTTP 414), which stops the whole run and leaves the next term
    `unchecked`. Refusing the term before any request, or checking it and
    the next term, both pass."""
    run = run_command(["check", "x" * 2500, "context engineering", "--json"])
    if run["code"] == 1:
        assert run["services"].calls == []
        return
    groups = read_groups(parse_payload(run))
    assert groups["context engineering"] == "use", groups


@pytest.mark.parametrize("term", ["context engineering practice",
                                  "context engineer", "context engineerings",
                                  "engineering", "context"])
def test_check_does_not_pass_a_term_that_only_resembles_a_held_keyword(term):
    """Adversarial where: the keyword lookup returns every held keyword
    (`context engineering` among them) and a prefix, a plural, a substring
    or an extension of it is accepted as the keyword."""
    run = run_command(["check", term, "--json"], keyword_all=True)
    assert read_groups(parse_payload(run))[normalise_name(term)] == "not found"


def test_check_matches_a_keyword_whatever_its_spacing_and_case():
    """Adversarial where: the keyword comparison is exact-bytes, so
    `Keyword   Only Phrase` misses the held keyword `keyword only phrase`."""
    run = run_command(["check", "Keyword   Only Phrase", "--json"],
                      keyword_all=True)
    assert read_groups(parse_payload(run))["keyword only phrase"] == "doubtful"


def test_check_matches_a_decomposed_accent_to_the_composed_keyword():
    """Adversarial where: a term typed with a combining accent (`cafe` plus
    U+0301) is compared byte-wise with the composed keyword `caf\u00e9`, so
    a keyword OpenAlex holds reads `not found`."""
    world = TermWorld(hits={}, keywords=["caf\u00e9"])
    run = run_command(["check", "cafe\u0301", "--json"], world=world,
                      keyword_all=True)
    groups = read_groups(parse_payload(run))
    assert list(groups.values()) == ["doubtful"], groups


def test_check_runs_terms_that_differ_only_in_case_or_spacing_once():
    """Adversarial where: `AI ethics`, `ai ethics` and `  AI   ethics ` are
    three terms, so each costs its own requests and prints three rows."""
    world = TermWorld(hits={"ai ethics": 50}, keywords=[])
    run = run_command(["check", "AI ethics", "ai ethics", "  AI   ethics ",
                       "--json"], world=world)
    payload = parse_payload(run)
    assert len(payload["terms"]) == 1, payload["terms"]
    assert len(run["services"].calls) == 1


def test_a_one_character_term_is_counted_and_grouped_like_any_other():
    """Adversarial where: a one-character term is dropped as blank, makes a
    request with no phrase, or shares the group of the term before it."""
    world = TermWorld(hits={"r": 30000, "q": 3}, keywords=[])
    run = run_command(["check", "r", "q", "--json"], world=world)
    assert read_groups(parse_payload(run)) == {"r": "use", "q": "doubtful"}


def test_non_ascii_terms_get_their_own_counts_in_plain_and_json_output():
    """Adversarial where: a non-ASCII term is mangled by the query encoding
    so its hits are not found, or two such terms collapse into one."""
    world = TermWorld(hits={"\u65e5\u672c\u8a9e": 25, "na\u00efve bayes": 4},
                      keywords=[])
    run = run_command(["count", "\u65e5\u672c\u8a9e", "na\u00efve bayes",
                       "--json"], world=world)
    hits = {r["term"]: r["hits"] for r in parse_payload(run)["terms"]}
    assert hits == {"\u65e5\u672c\u8a9e": 25, "na\u00efve bayes": 4}


DRIVER = r'''
import sys
cli, fixtures, *argv = sys.argv[1:]
sys.path.insert(0, cli)
sys.path.insert(0, fixtures)
from fake_term_services import FakeClock, FakeTermServices, TermWorld
import commands.terms as terms
import maincli

world = TermWorld(hits={"\u65e5\u672c\u8a9e": 25, "na\u00efve bayes": 4},
                  keywords=[])
clock = FakeClock()
services = FakeTermServices(world, clock=clock)
original = terms.run


def patched(args):
    return original(args, opener=services, clock=clock)


terms.run = patched
raise SystemExit(maincli.main(argv))
'''


@pytest.mark.parametrize("name", ["count", "check"])
def test_non_ascii_output_to_a_pipe_does_not_crash(tmp_path, name):
    """Adversarial where: printing a term the pipe's code page lacks (a
    Windows pipe is not UTF-8) raises UnicodeEncodeError and the run exits
    with a traceback instead of the counts."""
    env = {k: v for k, v in os.environ.items()
           if k not in (OPENALEX_ENV, SEMANTIC_ENV, "PYTHONUTF8",
                        "PYTHONIOENCODING")}
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, "-c", DRIVER, CLI_DIR, FIXTURES_DIR, "terms", name,
         "\u65e5\u672c\u8a9e", "na\u00efve bayes"],
        cwd=str(tmp_path), env=env, capture_output=True, timeout=60)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert b"Traceback" not in result.stderr
    assert result.stdout


# --- keys never surface ------------------------------------------------------

@pytest.mark.parametrize("mode", ["status", "oserror", "junk"])
@pytest.mark.parametrize("name", ["grow", "count", "check"])
def test_no_key_reaches_output_when_a_call_fails_midway(
        monkeypatch, name, mode):
    """Adversarial where: an exception text that quotes the keyed request URL
    (a dropped connection, a refused request) is echoed into stdout, stderr
    or the JSON, in either output mode."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    args = {"grow": grow_args(),
            "count": ["count", "context engineering", "rules in layers"],
            "check": ["check", "invented nonsense term",
                      "context engineering"]}[name]
    for extra in ([], ["--json"]):
        run = run_command(args + extra, fail_mode=mode, fail_after=2,
                          s2_status=500, leak_in_errors=True)
        assert run["services"].calls
        for text in (run["out"], run["err"]):
            assert OPENALEX_SENTINEL not in text
            assert SEMANTIC_SENTINEL not in text
            assert "api_key" not in text


# --- seeds ------------------------------------------------------------------

@pytest.mark.parametrize("repeat", [
    SEED_DOIS[0],
    SEED_DOIS[0].upper(),
    "https://doi.org/" + SEED_DOIS[0],
])
def test_grow_counts_a_seed_given_twice_once(repeat):
    """Adversarial where: the same paper named twice (same DOI, other case,
    resolver URL) is two seeds, so a term only that paper carries reads as
    carried by 2 seeds and lands in `use` instead of `doubtful`."""
    run = run_command(["grow", "--seed", SEED_DOIS[0], "--seed", repeat,
                       "--rounds", "1", "--json"])
    payload = parse_payload(run)
    row = next(r for r in payload["terms"]
               if normalise_name(r["term"]) == "retrieval augmented generation")
    assert row["seeds"] == 1, row
    assert row["group"] == "doubtful", row


def test_grow_counts_one_paper_named_by_doi_and_by_openalex_id_once():
    """Adversarial where: the same paper named once by DOI and once by its
    OpenAlex id reads as two seeds, promoting its own keywords to `use`."""
    run = run_command(["grow", "--seed", SEED_DOIS[0], "--seed", "W7001",
                       "--rounds", "1", "--json"])
    payload = parse_payload(run)
    row = next(r for r in payload["terms"]
               if normalise_name(r["term"]) == "retrieval augmented generation")
    assert row["seeds"] == 1, row


def test_grow_lists_a_seed_no_service_knows_and_reads_the_rest():
    """Adversarial where: an unknown seed aborts the run, counts as read, or
    drops the next seed's terms."""
    run = run_command(["grow", "--seed", "10.9999/unknown-paper", "--seed",
                       SEED_DOIS[1], "--rounds", "1", "--json"])
    payload = parse_payload(run)
    assert payload["unread"] == ["10.9999/unknown-paper"]
    assert payload["seeds_read"] == 1
    assert "rules in layers" in {normalise_name(r["term"])
                                 for r in payload["terms"]}


def test_grow_reads_a_seed_whose_doi_holds_query_characters_as_one_path():
    """Adversarial where: a DOI containing `?`, `&` or `#` is placed in the
    seed URL raw, adding a query parameter or cutting the path."""
    seed = "10.9999/a?select=id&per-page=200#frag"
    run = run_command(["grow", "--seed", seed, "--rounds", "1", "--json"])
    assert run["code"] == 0, run["err"]
    for call in run["services"].calls:
        parsed = urllib.parse.urlparse(call["url"])
        assert not parsed.fragment, call["url"]
        query = urllib.parse.parse_qs(parsed.query)
        assert query.get("per-page") != ["200"], call["url"]
        assert query.get("select") != ["id"], call["url"]


# --- round two of grow -------------------------------------------------------

def make_work(*keywords, topics=()):
    return {"keywords": list(keywords), "topics": list(topics)}


def test_grow_with_one_round_makes_no_search_for_works():
    """Adversarial where: `--rounds 1` still runs a growing search."""
    run = run_command(grow_args("--rounds", "1"))
    assert list_grow_searches(run["services"]) == []


def test_grow_default_rounds_make_five_searches_and_list_what_they_found():
    """Adversarial where: round two searches more than five terms, searches
    none, or loses the new terms it found."""
    works = {"context engineering": [make_work("agent memory")]}
    run = run_command(grow_args("--json"), works_for=works)
    payload = parse_payload(run)
    assert len(list_grow_searches(run["services"])) == 5
    grown = {normalise_name(r["term"]): r for r in payload["grown"]}
    assert "agent memory" in grown, payload["grown"]
    assert grown["agent memory"]["works"] == 1


def test_grow_searches_the_most_widely_carried_term_first():
    """Adversarial where: round two searches terms in input order, so the
    term carried by 3 seeds is not among the searches made."""
    run = run_command(grow_args("--json"))
    assert list_grow_searches(run["services"])[0] == "context engineering"


def test_grow_lists_no_term_the_seeds_already_carry():
    """Adversarial where: a term a seed carries (in other case or with
    doubled spacing) comes back as a newly grown term."""
    works = {"context engineering": [
        make_work("CONTEXT   ENGINEERING", "Prompt  Design",
                  "retrieval augmented generation", "agent memory")]}
    run = run_command(grow_args("--json"), works_for=works)
    grown = [normalise_name(r["term"]) for r in parse_payload(run)["grown"]]
    assert grown == ["agent memory"], grown


def test_grow_sums_the_works_carrying_a_term_across_all_searches():
    """Adversarial where: a term found by two searches keeps only the first
    search's works count, so `works` understates how many matching works
    carry it (3 from one search and 2 from another is 5)."""
    works = {
        "context engineering": [make_work("agent memory")] * 3,
        "natural language processing": [make_work("agent memory")] * 2}
    run = run_command(grow_args("--json"), works_for=works)
    grown = {normalise_name(r["term"]): r for r in parse_payload(run)["grown"]}
    assert grown["agent memory"]["works"] == 5, grown


def test_grow_names_the_search_that_found_each_grown_term():
    """Adversarial where: a grown term is listed with no search, or with the
    last search instead of the one whose works carried it."""
    works = {"rules in layers": [make_work("layered rules")],
             "context engineering": [make_work("agent memory")]}
    run = run_command(grow_args("--json"), works_for=works)
    grown = {normalise_name(r["term"]): normalise_name(r["query"])
             for r in parse_payload(run)["grown"]}
    assert grown == {"layered rules": "rules in layers",
                     "agent memory": "context engineering"}, grown


def test_grow_does_not_search_one_term_twice_across_many_rounds():
    """Adversarial where: many rounds loop on the same terms, repeating
    searches and spending the budget, or never end."""
    works = {"context engineering": [make_work("agent memory")],
             "agent memory": [make_work("context engineering",
                                        "context engineering")]}
    run = run_command(grow_args("--rounds", "50"), works_for=works)
    assert run["code"] == 0, run["err"]
    searches = list_grow_searches(run["services"])
    assert len(searches) == len(set(searches)), searches
    assert len(run["services"].calls) <= 200


def test_grow_searches_a_grown_term_in_a_later_round():
    """Adversarial where: terms found in round two are never searched in
    round three, so extra rounds add nothing once the seed terms are used."""
    works = {"context engineering": [make_work("agent memory")]}
    run = run_command(grow_args("--rounds", "4"), works_for=works)
    searches = list_grow_searches(run["services"])
    assert "agent memory" in searches, searches


def test_grow_keeps_its_terms_when_openalex_stops_during_round_two():
    """Adversarial where: a 429 on a growing search discards the seed terms
    already counted, retries each of the remaining searches, or exits
    nonzero."""
    run = run_command(grow_args("--json"), fail_mode="status", fail_after=4,
                      fail_status=429)
    payload = parse_payload(run)
    assert any(r["term"] == "context engineering" for r in payload["terms"])
    assert payload["grown"] == []
    assert len(run["services"].calls_to("openalex")) == 5
    assert payload["incomplete"], payload


def test_grow_survives_works_with_missing_or_malformed_term_lists():
    """Adversarial where: a works result with null `keywords`, a number as a
    name, or a non-object entry raises and aborts round two."""
    messy = [{"id": "W9", "keywords": None, "topics": [{"display_name": 7}]},
             {"id": "W10", "keywords": [None, "text", {"display_name": ""}]},
             {"id": "W11"},
             {"id": "W12", "keywords": [{"display_name": "valid new term"}]}]
    run = run_command(grow_args("--json"),
                      works_for={"context engineering": messy})
    grown = [normalise_name(r["term"]) for r in parse_payload(run)["grown"]]
    assert grown == ["valid new term"], grown


def test_grow_round_two_never_sends_a_key_in_its_output(monkeypatch):
    """Adversarial where: the growing search URL, which carries the key as a
    parameter, is echoed as the `query` that found a term."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    works = {"context engineering": [make_work("agent memory")]}
    run = run_command(grow_args("--json"), works_for=works)
    sent = [c["url"] for c in run["services"].calls_to("openalex")]
    assert all(OPENALEX_SENTINEL in url for url in sent)
    assert OPENALEX_SENTINEL not in run["out"] + run["err"]


def test_grow_grown_terms_are_not_listed_among_the_seed_terms():
    """Adversarial where: a grown term is mixed into `terms`, so it is given
    a seed count and a group it never earned."""
    works = {"context engineering": [make_work("agent memory")]}
    run = run_command(grow_args("--json"), works_for=works)
    seed_terms = {normalise_name(r["term"])
                  for r in parse_payload(run)["terms"]}
    assert "agent memory" not in seed_terms
