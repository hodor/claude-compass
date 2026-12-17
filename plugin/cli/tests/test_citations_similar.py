"""Tests for `compass citations similar`: candidate works found by four
relationships (direct citation, bibliographic coupling, co-citation, text
similarity) and joined to the ledger.

Adversarial themes: a relationship's strength summed across both services or
copied from another relationship, a candidate reported once per relationship
instead of once, an order that follows strength instead of the number of
relationships, a relationship whose services returned nothing dropped without
a word, a never-cited paper losing its coupling and text candidates, a
recommendation call that escapes the call cap, the one-second pacing or the
key rules, and a rerun rewriting earlier ledger lines.

Every reply comes from `SimilarServices` in
`fixtures/citations/fake_similar_services.py`; no test opens a connection or
reads a real key.

Output contract the tests pin. `similar --json` prints one object:
`candidates` (one entry per work, each with `doi`, `title` and
`relationships`, a mapping of relationship name to numeric strength, the names
being `direct`, `coupling`, `cocitation` and `text`) and `unavailable` (one
entry per relationship no service answered, each with `relationship`).
Candidates join the ledger as `work` events and `path` events whose
`direction` is `coupling`, `cocitation` or `text`.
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

from fake_citation_services import (  # noqa: E402
    FakeClock, World, collect_kind, make_work, normalise_doi, read_ledger,
    run_citations)
from fake_similar_services import SimilarServices  # noqa: E402

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-oa-b83f2d10"
SEMANTIC_SENTINEL = "sentinel-s2-5ac91e77"

SEED = "10.9999/sim-01"
REF_A = "10.9999/sim-02"
REF_B = "10.9999/sim-03"
REF_C = "10.9999/sim-04"
PAIR_P = "10.9999/sim-05"
PAIR_M = "10.9999/sim-06"
PAIR_Q = "10.9999/sim-07"
CITER_1 = "10.9999/sim-08"
CITER_2 = "10.9999/sim-09"
CITER_3 = "10.9999/sim-10"
BESIDE_Y = "10.9999/sim-11"
TEXT_ONLY = "10.9999/sim-12"
RELATED_ONLY = "10.9999/sim-13"

NEW_ARXIV_SEED = "arXiv:2501.10120"
NEW_PAIR_P = "10.9999/sim-22"
NEW_PAIR_Q = "10.9999/sim-23"
NEW_TEXT = "10.9999/sim-24"

STANDARD_RECOMMENDATIONS = {"seed": ["citer1", "pair_m", "text_only"]}
STANDARD_RELATED = {"seed": ["related_only"]}
NEW_RECOMMENDATIONS = {"new": ["new_text"]}


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def build_similar_world():
    """A seed with three references and three citing works.

    Coupling with the seed: P shares 3 references, M 2, Q 1. Co-citation:
    M is cited beside the seed by 3 citing works, Y by 1. The recommendation
    list for the seed is [citer1, pair_m, text_only]; OpenAlex's related
    works for it are [related_only]. M is therefore found by coupling,
    co-citation and text; citer1 by direct citation and text."""
    return World([
        make_work("seed", SEED, "W6001", "b1c2d3e4f5a60001", year=2022,
                  refs=["ref_a", "ref_b", "ref_c"]),
        make_work("ref_a", REF_A, "W6002", "b1c2d3e4f5a60002", year=2010),
        make_work("ref_b", REF_B, "W6003", "b1c2d3e4f5a60003", year=2011),
        make_work("ref_c", REF_C, "W6004", "b1c2d3e4f5a60004", year=2012),
        make_work("pair_p", PAIR_P, "W6005", "b1c2d3e4f5a60005", year=2021,
                  refs=["ref_a", "ref_b", "ref_c"]),
        make_work("pair_m", PAIR_M, "W6006", "b1c2d3e4f5a60006", year=2020,
                  refs=["ref_a", "ref_b"]),
        make_work("pair_q", PAIR_Q, "W6007", "b1c2d3e4f5a60007", year=2019,
                  refs=["ref_a"]),
        make_work("citer1", CITER_1, "W6008", "b1c2d3e4f5a60008", year=2023,
                  refs=["seed", "pair_m", "beside_y"]),
        make_work("citer2", CITER_2, "W6009", "b1c2d3e4f5a60009", year=2023,
                  refs=["seed", "pair_m"]),
        make_work("citer3", CITER_3, "W6010", "b1c2d3e4f5a60010", year=2024,
                  refs=["seed", "pair_m"]),
        make_work("beside_y", BESIDE_Y, "W6011", "b1c2d3e4f5a60011",
                  year=2018),
        make_work("text_only", TEXT_ONLY, "W6012", "b1c2d3e4f5a60012",
                  year=2021),
        make_work("related_only", RELATED_ONLY, "W6013", "b1c2d3e4f5a60013",
                  year=2022),
    ])


def build_new_paper_world():
    """A 2026 arXiv paper nobody cites yet. It cites two references that two
    other works also cite (P both, Q one), and has one recommendation."""
    return World([
        make_work("new", "10.9999/sim-20", "W6020", "b1c2d3e4f5a60020",
                  year=2026, arxiv="2501.10120", refs=["ref_a", "ref_b"]),
        make_work("ref_a", "10.9999/sim-02", "W6002", "b1c2d3e4f5a60002",
                  year=2010),
        make_work("ref_b", "10.9999/sim-03", "W6003", "b1c2d3e4f5a60003",
                  year=2011),
        make_work("new_p", NEW_PAIR_P, "W6022", "b1c2d3e4f5a60022", year=2021,
                  refs=["ref_a", "ref_b"]),
        make_work("new_q", NEW_PAIR_Q, "W6023", "b1c2d3e4f5a60023", year=2019,
                  refs=["ref_a"]),
        make_work("new_text", NEW_TEXT, "W6024", "b1c2d3e4f5a60024",
                  year=2024),
    ])


def run_similar(tmp_path, seeds, *extra, world=None, recommendations=None,
                related=None, name="ledger.jsonl", **service_options):
    """Run `similar` over `seeds` with fakes; return the run's pieces.
    With no `world`, the standard world and its recommendation and related
    lists are used; pass `{}` to give a service nothing to list."""
    clock = FakeClock()
    if world is None:
        world = build_similar_world()
        if recommendations is None:
            recommendations = STANDARD_RECOMMENDATIONS
        if related is None:
            related = STANDARD_RELATED
    services = SimilarServices(
        world, clock=clock, recommendations=recommendations, related=related,
        **service_options)
    ledger = tmp_path / name
    args = ["similar"]
    for seed in seeds:
        args += ["--seed", seed]
    args += list(extra) + ["--out", str(ledger)]
    code, out, err = run_citations(args, services, clock)
    return {"code": code, "out": out, "err": err, "ledger": ledger,
            "services": services, "clock": clock}


def run_json(tmp_path, seeds, *extra, **options):
    run = run_similar(tmp_path, seeds, "--json", *extra, **options)
    assert run["code"] == 0, run["err"]
    run["payload"] = json.loads(run["out"])
    return run


def find_candidate(payload, doi):
    wanted = normalise_doi(doi)
    found = [c for c in payload["candidates"]
             if normalise_doi(c.get("doi")) == wanted]
    assert len(found) == 1, (doi, [c.get("doi") for c in payload["candidates"]])
    return found[0]


def names_work(value, doi):
    return normalise_doi(doi) in str(value).lower()


def test_similar_tags_each_candidate_once_with_every_relationship_and_its_strength(
        tmp_path):
    """Adversarial where: a candidate is listed once per relationship or per
    service instead of once, coupling is summed across the two services
    (4 for a work sharing 2 references), co-citation takes coupling's number,
    or a direct citation neighbour loses its tag."""
    payload = run_json(tmp_path, [SEED])["payload"]
    dois = [normalise_doi(c.get("doi")) for c in payload["candidates"]]
    assert len(dois) == len(set(dois))
    assert normalise_doi(SEED) not in dois

    expected = {
        PAIR_P: {"coupling": 3},
        PAIR_M: {"coupling": 2, "cocitation": 3, "text": None},
        PAIR_Q: {"coupling": 1},
        BESIDE_Y: {"cocitation": 1},
        CITER_1: {"direct": None, "text": None},
        CITER_2: {"direct": None},
        REF_A: {"direct": None},
        TEXT_ONLY: {"text": None},
        RELATED_ONLY: {"text": None},
    }
    for doi, strengths in expected.items():
        relationships = find_candidate(payload, doi)["relationships"]
        assert set(relationships) == set(strengths), doi
        for name, strength in strengths.items():
            value = relationships[name]
            assert isinstance(value, (int, float)) and value > 0, (doi, name)
            if strength is not None:
                assert value == strength, (doi, name)


def test_similar_lists_candidates_found_by_more_relationships_first(tmp_path):
    """Adversarial where: the order follows the largest single strength, so
    P (coupling 3, one relationship) lists above M (three relationships), or
    a two-relationship candidate lists below a one-relationship one."""
    payload = run_json(tmp_path, [SEED])["payload"]
    order = [normalise_doi(c["doi"]) for c in payload["candidates"]]
    counts = [len(c["relationships"]) for c in payload["candidates"]]
    assert counts == sorted(counts, reverse=True)
    assert order[0] == normalise_doi(PAIR_M)
    assert order.index(normalise_doi(CITER_1)) < order.index(
        normalise_doi(PAIR_P))


def test_similar_gives_text_candidates_their_rank_position_when_the_service_sends_no_strength(
        tmp_path):
    """Adversarial where: a recommendation reply that carries no similarity
    strength gives every text candidate the same number, an invented score,
    or none, so the list order the service sent is lost."""
    payload = run_json(tmp_path, [SEED], related={})["payload"]
    listed = [CITER_1, PAIR_M, TEXT_ONLY]
    strengths = [find_candidate(payload, doi)["relationships"]["text"]
                 for doi in listed]
    assert all(isinstance(s, (int, float)) for s in strengths)
    assert len(set(strengths)) == 3
    assert strengths == sorted(strengths) or strengths == sorted(
        strengths, reverse=True)


def test_similar_for_a_paper_nobody_cites_keeps_coupling_and_text_and_says_cocitation_cannot_apply(
        tmp_path):
    """Adversarial where: a brand new paper returns nothing because its
    citing works are empty, or the output stays silent about co-citation, or
    says it for a paper that does have citing works."""
    world = build_new_paper_world
    run = run_json(tmp_path, [NEW_ARXIV_SEED], world=world(),
                   recommendations=NEW_RECOMMENDATIONS, related={})
    payload = run["payload"]
    assert find_candidate(payload, NEW_PAIR_P)["relationships"] == {
        "coupling": 2}
    assert find_candidate(payload, NEW_PAIR_Q)["relationships"] == {
        "coupling": 1}
    assert set(find_candidate(payload, NEW_TEXT)["relationships"]) == {"text"}
    assert not any("cocitation" in c["relationships"]
                   for c in payload["candidates"])

    pattern = re.compile(r"co-?citation[^\n]*cannot apply", re.I)
    plain = run_similar(tmp_path, [NEW_ARXIV_SEED], world=world(),
                        recommendations=NEW_RECOMMENDATIONS, related={},
                        name="plain-new.jsonl")
    assert plain["code"] == 0, plain["err"]
    assert pattern.search(plain["out"] + plain["err"])

    cited = run_similar(tmp_path, [SEED], name="plain-cited.jsonl")
    assert cited["code"] == 0, cited["err"]
    assert not pattern.search(cited["out"] + cited["err"])


@pytest.mark.parametrize("options", [
    {"recommend_status": 404},
    {"recommendations": {}},
], ids=["recommendation call fails", "recommendation list empty"])
def test_similar_names_text_unavailable_when_no_service_returns_any(
        tmp_path, options):
    """Adversarial where: both text sources return nothing and the run
    drops the relationship without a word, names the wrong relationship, or
    loses the coupling and co-citation candidates the healthy calls found."""
    payload = run_json(tmp_path, [SEED], related={}, **options)["payload"]
    named = {entry["relationship"] for entry in payload["unavailable"]}
    assert named == {"text"}
    assert not any("text" in c["relationships"] for c in payload["candidates"])
    assert find_candidate(payload, PAIR_M)["relationships"] == {
        "coupling": 2, "cocitation": 3}

    plain = run_similar(tmp_path, [SEED], related={}, name="plain.jsonl",
                        **options)
    assert plain["code"] == 0, plain["err"]
    lines = (plain["out"] + plain["err"]).lower().splitlines()
    assert any("unavailable" in line and "text" in line for line in lines)


def test_similar_says_nothing_is_unavailable_when_every_relationship_answers(
        tmp_path):
    """Adversarial where: the unavailable list or line appears for a run in
    which every relationship found candidates."""
    payload = run_json(tmp_path, [SEED])["payload"]
    assert payload["unavailable"] == []
    plain = run_similar(tmp_path, [SEED], name="plain.jsonl")
    assert "unavailable" not in (plain["out"] + plain["err"]).lower()


def test_similar_keeps_the_open_service_and_never_retries_a_rate_limited_one(
        tmp_path):
    """Adversarial where: a 429 from Semantic Scholar is retried, ends the
    run with an error, or drops the candidates OpenAlex still returned."""
    plain = run_similar(tmp_path, [SEED], s2_status=429, name="plain.jsonl")
    assert plain["code"] == 0, plain["err"]
    assert "incomplete: semantic_scholar retry-after 78085" in plain["out"]
    assert len(plain["services"].calls_to("s2")) == 1
    statuses = collect_kind(read_ledger(plain["ledger"]), "status")
    assert [s["service"] for s in statuses] == ["semantic_scholar"]

    payload = run_json(tmp_path, [SEED], s2_status=429)["payload"]
    assert find_candidate(payload, PAIR_P)["relationships"]["coupling"] == 3
    assert set(find_candidate(payload, RELATED_ONLY)["relationships"]) == {
        "text"}


def test_similar_appends_candidates_to_the_ledger_and_leaves_earlier_lines_untouched(
        tmp_path):
    """Adversarial where: a candidate has a work event but no path event of
    its relationship, a path names the wrong seed, or a rerun rewrites the
    ledger or adds a second view row for a work."""
    first = run_similar(tmp_path, [SEED])
    assert first["code"] == 0, first["err"]
    before = first["ledger"].read_bytes()
    events = read_ledger(first["ledger"])

    for direction in ("coupling", "cocitation", "text"):
        reached = [e for e in collect_kind(events, "path")
                   if e.get("direction") == direction
                   and names_work(e.get("work"), PAIR_M)]
        assert reached, direction
        assert all(names_work(e.get("seed"), SEED) for e in reached)
    assert any(names_work(e.get("doi"), PAIR_M)
               for e in collect_kind(events, "work"))

    second = run_similar(tmp_path, [SEED])
    assert second["code"] == 0, second["err"]
    after = first["ledger"].read_bytes()
    assert after.startswith(before)
    assert len(after) > len(before)

    code, out, err = run_citations(
        ["view", "--ledger", str(first["ledger"]), "--json"])
    assert code == 0, err
    dois = [normalise_doi(r["doi"]) for r in json.loads(out)["rows"]
            if r.get("doi")]
    assert len(dois) == len(set(dois))
    assert dois.count(normalise_doi(PAIR_M)) == 1


def test_similar_stays_within_max_calls_including_recommendation_calls(
        tmp_path):
    """Adversarial where: recommendation or related-work calls bypass the
    call cap, a cap equal to the calls the run needs loses candidates, or a
    cap below it ends with an error or an unreadable ledger."""
    full = run_similar(tmp_path, [SEED], name="full.jsonl")
    assert full["code"] == 0, full["err"]
    needed = len(full["services"].calls)
    assert needed > 4
    full_works = {
        normalise_doi(e.get("doi"))
        for e in collect_kind(read_ledger(full["ledger"]), "work")}

    for cap in (needed, needed - 1, 3):
        run = run_similar(tmp_path, [SEED], "--max-calls", str(cap),
                          name=f"cap-{cap}.jsonl")
        assert run["code"] == 0, (cap, run["err"])
        assert len(run["services"].calls) <= cap, cap
        works = {normalise_doi(e.get("doi"))
                 for e in collect_kind(read_ledger(run["ledger"]), "work")}
        if cap == needed:
            assert works == full_works
        else:
            assert "max-calls" in (run["out"] + run["err"]).lower(), cap


def test_similar_spaces_semantic_scholar_calls_a_second_apart_including_recommendations(
        tmp_path):
    """Adversarial where: the recommendation call skips the pacing the other
    Semantic Scholar calls follow, so two requests arrive under a second
    apart on the injected clock."""
    run = run_similar(tmp_path, [SEED])
    assert run["code"] == 0, run["err"]
    times = [c["time"] for c in run["services"].calls_to("s2")]
    assert len(times) >= 3
    assert any("/recommendations/" in c["path"]
               for c in run["services"].calls_to("s2"))
    gaps = [later - earlier for earlier, later in zip(times, times[1:])]
    assert min(gaps) >= 1.0 - 1e-9


@pytest.mark.parametrize("options", [
    {},
    {"recommend_status": 500, "leak_in_errors": True},
    {"openalex_status": 500, "leak_in_errors": True},
], ids=["healthy", "recommendation error text carries the request",
        "openalex error text carries the request"])
def test_similar_sends_the_keys_with_its_calls_and_never_prints_or_writes_them(
        tmp_path, monkeypatch, options):
    """Adversarial where: the recommendation request is built without the
    Semantic Scholar key, or a key reaches stdout, stderr or the ledger
    through an error message that echoes the request."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    run = run_similar(tmp_path, [SEED], **options)
    assert run["code"] == 0, run["err"]
    if not options:
        headers = run["services"].recommendation_headers
        assert headers
        assert all(h.get("x-api-key") == SEMANTIC_SENTINEL for h in headers)
    written = run["ledger"].read_text(encoding="utf-8")
    for sentinel in (OPENALEX_SENTINEL, SEMANTIC_SENTINEL):
        assert sentinel not in run["out"]
        assert sentinel not in run["err"]
        assert sentinel not in written


@pytest.mark.parametrize("args", [
    ["--out", "ledger.jsonl"],
    ["--seed", SEED],
    ["--seed", "not a paper id", "--out", "ledger.jsonl"],
    ["--seed", SEED, "--out", "ledger.jsonl", "--max-calls", "0"],
], ids=["no seed", "no ledger", "unreadable seed", "zero call cap"])
def test_similar_rejects_bad_input_with_exit_1_before_any_request(
        tmp_path, args):
    """Adversarial where: input that cannot work still opens a connection or
    exits 0, so a typo costs service calls or reads as a clean run; the
    message names the input fault, not an unknown subcommand."""
    clock = FakeClock()
    services = SimilarServices(
        build_similar_world(), clock=clock,
        recommendations=STANDARD_RECOMMENDATIONS, related=STANDARD_RELATED)
    resolved = [str(tmp_path / a) if a == "ledger.jsonl" else a for a in args]
    code, out, err = run_citations(["similar"] + resolved, services, clock)
    assert code == 1, out
    assert err.strip()
    assert "subcommand must be one of" not in err
    assert services.calls == []


def test_citations_unknown_subcommand_message_lists_similar():
    """Adversarial where: `similar` works when named but the usage message
    for a wrong subcommand leaves it out, so a user never learns it exists."""
    code, out, err = run_citations(["frobnicate"])
    assert code == 1
    assert "similar" in err
