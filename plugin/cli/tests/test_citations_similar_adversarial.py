"""Adversarial tests for `compass citations similar` aimed at what the
implementation does between the lines: how a stopped run reports itself, how
paths are recorded when several seeds share works, how strengths are counted
across services and duplicate listings, and how failures of single calls are
shown.

Every reply comes from `SimilarServices` in
`fixtures/citations/fake_similar_services.py` (or a small subclass of it);
no test opens a connection, reads a real key, or waits on a real clock.
"""

import json
import os
import subprocess
import sys
import textwrap
import urllib.parse

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
FIXTURES_DIR = os.path.join(TESTS_DIR, "fixtures", "citations")
CLI_DIR = os.path.dirname(TESTS_DIR)
sys.path.insert(0, CLI_DIR)
sys.path.insert(0, FIXTURES_DIR)
sys.path.insert(0, TESTS_DIR)

from fake_citation_services import (  # noqa: E402
    FakeClock, FakeResponse, World, collect_kind, make_work, normalise_doi,
    read_ledger, run_citations)
from fake_similar_services import SimilarServices  # noqa: E402
from test_citations_similar import (  # noqa: E402
    PAIR_M, RELATED_ONLY, SEED, TEXT_ONLY, block_network_and_keys,
    build_similar_world, find_candidate, names_work, run_json, run_similar)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-oa-91d4c7e2"
SEMANTIC_SENTINEL = "sentinel-s2-3be80f15"

SEED_ONE = "10.9999/sim-31"
SEED_TWO = "10.9999/sim-32"
SHARED_A = "10.9999/sim-33"
SHARED_B = "10.9999/sim-34"
PAIR = "10.9999/sim-35"
CITER = "10.9999/sim-36"
BESIDE = "10.9999/sim-37"

LEAF_SEED = "10.9999/sim-41"
LEAF_CITER_A = "10.9999/sim-42"
LEAF_CITER_B = "10.9999/sim-43"
LEAF_BESIDE = "10.9999/sim-44"

UNION_SEED = "10.9999/sim-51"
UNION_PAIR = "10.9999/sim-55"

CYCLE_SEED = "10.9999/sim-61"
CYCLE_PEER = "10.9999/sim-62"

__all__ = ["block_network_and_keys"]


def build_two_seed_world(second_cites_first=False):
    """Two seeds that cite the same two works. PAIR cites those two works
    too, and CITER cites both seeds and BESIDE."""
    second_refs = ["ref_a", "ref_b"] + (["one"] if second_cites_first else [])
    return World([
        make_work("one", SEED_ONE, "W7001", "c1c2d3e4f5a70001", year=2022,
                  refs=["ref_a", "ref_b"]),
        make_work("two", SEED_TWO, "W7002", "c1c2d3e4f5a70002", year=2022,
                  refs=second_refs),
        make_work("ref_a", SHARED_A, "W7003", "c1c2d3e4f5a70003", year=2010),
        make_work("ref_b", SHARED_B, "W7004", "c1c2d3e4f5a70004", year=2011),
        make_work("pair", PAIR, "W7005", "c1c2d3e4f5a70005", year=2021,
                  refs=["ref_a", "ref_b"]),
        make_work("citer", CITER, "W7006", "c1c2d3e4f5a70006", year=2023,
                  refs=["one", "two", "beside"]),
        make_work("beside", BESIDE, "W7007", "c1c2d3e4f5a70007", year=2018),
    ])


def build_leaf_world():
    """A seed that lists no references and is cited by two works that also
    cite the same other work."""
    return World([
        make_work("leaf", LEAF_SEED, "W7101", "c1c2d3e4f5a71001", year=2015),
        make_work("citer_a", LEAF_CITER_A, "W7102", "c1c2d3e4f5a71002",
                  year=2020, refs=["leaf", "beside"]),
        make_work("citer_b", LEAF_CITER_B, "W7103", "c1c2d3e4f5a71003",
                  year=2021, refs=["leaf", "beside"]),
        make_work("beside", LEAF_BESIDE, "W7104", "c1c2d3e4f5a71004",
                  year=2012),
    ])


def build_union_world():
    """The seed and PAIR share three references, but each service knows only
    two of them: OpenAlex lacks the third, Semantic Scholar the first."""
    return World([
        make_work("seed", UNION_SEED, "W7201", "c1c2d3e4f5a72001", year=2022,
                  refs=["ref_a", "ref_b", "ref_c"]),
        make_work("ref_a", "10.9999/sim-52", "W7202", "c1c2d3e4f5a72002",
                  year=2010, no_s2=True),
        make_work("ref_b", "10.9999/sim-53", "W7203", "c1c2d3e4f5a72003",
                  year=2011),
        make_work("ref_c", "10.9999/sim-54", "W7204", "c1c2d3e4f5a72004",
                  year=2012, no_oa=True),
        make_work("pair", UNION_PAIR, "W7205", "c1c2d3e4f5a72005", year=2021,
                  refs=["ref_a", "ref_b", "ref_c"]),
    ])


def build_cycle_world():
    """The seed cites a work that also cites the seed."""
    return World([
        make_work("seed", CYCLE_SEED, "W7301", "c1c2d3e4f5a73001", year=2022,
                  refs=["peer"]),
        make_work("peer", CYCLE_PEER, "W7302", "c1c2d3e4f5a73002", year=2022,
                  refs=["seed"]),
    ])


class DuplicatingServices(SimilarServices):
    """Semantic Scholar lists every reference and citation twice, as
    overlapping pages of the live service can."""

    def _s2(self, request, parsed):
        response = super()._s2(request, parsed)
        path = urllib.parse.unquote(parsed.path)
        if not path.rstrip("/").endswith(("/references", "/citations")):
            return response
        payload = json.loads(response.getvalue().decode("utf-8"))
        payload["data"] = payload["data"] * 2
        return FakeResponse(payload)


class DroppingServices(SimilarServices):
    """The connection resets on every request whose URL contains
    `fail_marker`."""

    def __init__(self, world, fail_marker, **options):
        super().__init__(world, **options)
        self.fail_marker = fail_marker

    def __call__(self, request, *args, **kwargs):
        url = getattr(request, "full_url", request)
        if self.fail_marker in url:
            self.calls.append({"url": url})
            raise ConnectionResetError(f"reset while fetching {url}")
        return super().__call__(request, *args, **kwargs)


def run_with(tmp_path, services_class, world, seeds, *extra,
             name="ledger.jsonl", **options):
    """Run `similar --json` over `seeds` with `services_class` serving
    `world`; return the payload, the plain output and the ledger path."""
    clock = FakeClock()
    services = services_class(
        world, clock=clock, recommendations=options.pop("recommendations", {}),
        related=options.pop("related", {}), **options)
    ledger = tmp_path / name
    args = ["similar"]
    for seed in seeds:
        args += ["--seed", seed]
    code, out, err = run_citations(
        args + list(extra) + ["--json", "--out", str(ledger)], services,
        clock)
    assert code == 0, err
    return {"payload": json.loads(out), "ledger": ledger, "err": err,
            "services": services, "clock": clock}


def list_candidate_dois(payload, seed_key=None):
    return [normalise_doi(c["doi"]) for c in payload["candidates"]
            if seed_key is None or c["seed"] == seed_key]


def test_similar_reports_a_call_cap_reached_in_the_middle_of_the_search(
        tmp_path):
    """Adversarial where: the cap runs out after the seed resolved and some
    neighbours were fetched, and the run ends as if it had finished: no
    stopped line, `stopped` false in the JSON, a ledger the reader takes for
    the whole result."""
    for cap in (5, 11, 17, 20):
        run = run_similar(tmp_path, [SEED], "--max-calls", str(cap),
                          name=f"cap-{cap}.jsonl")
        assert run["code"] == 0, run["err"]
        assert len(run["services"].calls) <= cap, cap
        assert "stopped: --max-calls" in run["out"], cap
        read_ledger(run["ledger"])

        payload = run_json(tmp_path, [SEED], "--max-calls", str(cap),
                           name=f"cap-json-{cap}.jsonl")["payload"]
        assert payload["stopped"] is True, cap


def test_similar_keeps_what_it_fetched_when_the_call_cap_ends_the_search(
        tmp_path):
    """Adversarial where: a cap reached after the seed's neighbours were
    fetched discards the candidates found so far, leaving a ledger with the
    seed and nothing else."""
    payload = run_json(tmp_path, [SEED], "--max-calls", "7")["payload"]
    assert payload["candidates"], payload
    assert any(normalise_doi(c["doi"]) == normalise_doi("10.9999/sim-02")
               for c in payload["candidates"])
    events = read_ledger(tmp_path / "ledger.jsonl")
    assert any(names_work(e.get("doi"), "10.9999/sim-02")
               for e in collect_kind(events, "work"))


def test_similar_records_a_path_for_every_seed_that_reaches_a_shared_candidate(
        tmp_path):
    """Adversarial where: two seeds that cite the same work (or are cited by
    the same work) reach the same candidate through the same parent, and the
    second seed's `path` event is dropped as a repeat of the first seed's, so
    the ledger says only one seed found the candidate."""
    run = run_with(tmp_path, SimilarServices, build_two_seed_world(),
                   [SEED_ONE, SEED_TWO])
    events = read_ledger(run["ledger"])
    for direction, doi in (("coupling", PAIR), ("cocitation", BESIDE)):
        seeds = {e["seed"] for e in collect_kind(events, "path")
                 if e.get("direction") == direction
                 and names_work(e.get("work"), doi)}
        assert seeds == {f"doi:{SEED_ONE}", f"doi:{SEED_TWO}"}, direction


def test_similar_does_not_offer_another_seed_as_a_candidate(tmp_path):
    """Adversarial where: the second seed cites the first, so the first
    seed's direct and co-citation candidates include a work the user already
    named as a seed."""
    run = run_with(tmp_path, SimilarServices,
                   build_two_seed_world(second_cites_first=True),
                   [SEED_ONE, SEED_TWO])
    payload = run["payload"]
    for seed_doi, other in ((SEED_ONE, SEED_TWO), (SEED_TWO, SEED_ONE)):
        listed = list_candidate_dois(payload, f"doi:{seed_doi}")
        assert normalise_doi(other) not in listed, (seed_doi, listed)
        assert normalise_doi(seed_doi) not in listed


def test_similar_never_returns_the_seed_among_its_own_text_candidates(
        tmp_path):
    """Adversarial where: both recommendation sources list the seed itself
    (Semantic Scholar without a DOI on its record) and the seed comes back as
    a text candidate, or a path event names it as its own text neighbour."""
    world = build_similar_world()
    world.by_key["seed"]["s2_doi"] = None
    run = run_with(
        tmp_path, SimilarServices, world, [SEED],
        recommendations={"seed": ["seed", "text_only"]},
        related={"seed": ["seed", "related_only"]})
    payload = run["payload"]
    assert normalise_doi(SEED) not in list_candidate_dois(payload)
    paths = collect_kind(read_ledger(run["ledger"]), "path")
    assert not [p for p in paths if names_work(p.get("work"), SEED)]
    assert set(find_candidate(payload, TEXT_ONLY)["relationships"]) == {
        "text"}
    assert set(find_candidate(payload, RELATED_ONLY)["relationships"]) == {
        "text"}


def test_similar_counts_a_work_listed_twice_by_a_service_once(tmp_path):
    """Adversarial where: a service lists the same reference or citing work
    twice (overlapping pages), and the coupling and co-citation strengths
    count each listing, so a work sharing 3 references reads 12."""
    clean = run_with(tmp_path, SimilarServices, build_similar_world(),
                     [SEED], recommendations={}, name="clean.jsonl")
    doubled = run_with(tmp_path, DuplicatingServices, build_similar_world(),
                       [SEED], recommendations={}, name="doubled.jsonl")

    def strengths(run):
        return {normalise_doi(c["doi"]): {
            name: value for name, value in c["relationships"].items()
            if name in ("coupling", "cocitation")}
            for c in run["payload"]["candidates"]}

    assert strengths(doubled) == strengths(clean)


def test_similar_counts_a_shared_reference_known_to_one_service_in_the_strength(
        tmp_path):
    """Adversarial where: each service knows a different two of the three
    references the seed and a candidate share, and the strength is the larger
    of the two per-service counts (2) instead of the number of distinct
    shared works (3)."""
    run = run_with(tmp_path, SimilarServices, build_union_world(),
                   [UNION_SEED])
    pair = find_candidate(run["payload"], UNION_PAIR)
    assert pair["relationships"]["coupling"] == 3


def test_similar_records_both_directions_for_a_work_the_seed_cites_and_is_cited_by(
        tmp_path):
    """Adversarial where: a work that cites the seed and is cited by it
    keeps only the first direction's `path` event, so the ledger says the
    seed only cites it (or is only cited by it)."""
    run = run_with(tmp_path, SimilarServices, build_cycle_world(),
                   [CYCLE_SEED])
    directions = {e["direction"] for e in collect_kind(
        read_ledger(run["ledger"]), "path")
        if names_work(e.get("work"), CYCLE_PEER)}
    assert directions == {"backward", "forward"}


def test_similar_for_a_paper_with_no_references_gives_cocitation_and_says_coupling_cannot_apply(
        tmp_path):
    """Adversarial where: a seed without references makes the run fail,
    returns nothing, names coupling unavailable (a fault) instead of
    inapplicable, or says co-citation cannot apply."""
    run = run_with(tmp_path, SimilarServices, build_leaf_world(),
                   [LEAF_SEED])
    payload = run["payload"]
    assert find_candidate(payload, LEAF_BESIDE)["relationships"] == {
        "cocitation": 2}
    assert [e["relationship"] for e in payload["not_applicable"]] == [
        "coupling"]
    assert "coupling" not in {e["relationship"]
                              for e in payload["unavailable"]}

    plain = run_similar(tmp_path, [LEAF_SEED], world=build_leaf_world(),
                        recommendations={}, related={}, name="plain.jsonl")
    assert plain["code"] == 0, plain["err"]
    assert "coupling cannot apply" in plain["out"]
    assert "cannot apply" in plain["out"]
    assert "co-citation cannot apply" not in plain["out"]


def test_similar_says_once_that_cocitation_cannot_apply_to_a_paper_nobody_cites(
        tmp_path):
    """Adversarial where: the not-applicable note is added once per service,
    so a paper nobody cites reads the same line twice."""
    world = World([
        make_work("new", "10.9999/sim-71", "W7401", "c1c2d3e4f5a74001",
                  year=2026, refs=["ref_a"]),
        make_work("ref_a", "10.9999/sim-72", "W7402", "c1c2d3e4f5a74002",
                  year=2010),
        make_work("pair", "10.9999/sim-73", "W7403", "c1c2d3e4f5a74003",
                  year=2021, refs=["ref_a"]),
    ])
    run = run_with(tmp_path, SimilarServices, world, ["10.9999/sim-71"])
    assert [e["relationship"] for e in run["payload"]["not_applicable"]] == [
        "cocitation"]
    plain = run_similar(tmp_path, ["10.9999/sim-71"], world=world,
                        recommendations={}, related={}, name="plain.jsonl")
    assert plain["out"].count("cannot apply") == 1


@pytest.mark.parametrize("status, expected_line", [
    (500, "incomplete: semantic_scholar http 500"),
    (429, "incomplete: semantic_scholar retry-after 78085"),
], ids=["server error", "rate limited"])
def test_similar_shows_a_failed_recommendation_call_as_incomplete_and_keeps_the_rest(
        tmp_path, status, expected_line):
    """Adversarial where: a recommendation call that fails with a status
    leaves no `status` event or printed line (so it reads like an empty
    list), is retried, or discards the candidates the other calls found."""
    run = run_similar(tmp_path, [SEED], recommend_status=status)
    assert run["code"] == 0, run["err"]
    assert expected_line in run["out"]
    recommend_calls = [c for c in run["services"].calls
                       if "/recommendations/" in c["path"]]
    assert len(recommend_calls) == 1
    statuses = collect_kind(read_ledger(run["ledger"]), "status")
    assert [s["service"] for s in statuses] == ["semantic_scholar"]

    payload = run_json(tmp_path, [SEED], recommend_status=status)["payload"]
    assert find_candidate(payload, PAIR_M)["relationships"]["coupling"] == 2
    assert set(find_candidate(payload, RELATED_ONLY)["relationships"]) == {
        "text"}


def test_similar_does_not_report_an_empty_recommendation_list_as_a_failed_call(
        tmp_path):
    """Adversarial where: a service that answers with an empty list is
    reported through an `incomplete` line or a `status` event as though the
    call had failed."""
    run = run_similar(tmp_path, [SEED], recommendations={}, related={})
    assert run["code"] == 0, run["err"]
    assert "incomplete" not in run["out"]
    assert collect_kind(read_ledger(run["ledger"]), "status") == []
    assert "unavailable: text" in run["out"]


def test_similar_survives_a_dropped_connection_on_one_call_and_keeps_the_rest(
        tmp_path, monkeypatch):
    """Adversarial where: a connection reset on one call raises out of the
    run, writes the request URL or a key into the output or ledger, drops
    the candidates already found, or is retried."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    for marker in ("filter=openalex%3A", "/recommendations/"):
        run = run_with(
            tmp_path, DroppingServices, build_similar_world(), [SEED],
            fail_marker=marker, recommendations={"seed": ["text_only"]},
            related={"seed": ["related_only"]}, name=f"drop-{len(marker)}")
        payload = run["payload"]
        assert find_candidate(payload, PAIR_M)["relationships"][
            "coupling"] == 2
        dropped = [c for c in run["services"].calls
                   if marker in c["url"]]
        assert len(dropped) == 1, marker
        text = run["ledger"].read_text(encoding="utf-8") + json.dumps(
            payload) + run["err"]
        assert "ConnectionResetError" in text
        assert "reset while fetching" not in text
        for sentinel in (OPENALEX_SENTINEL, SEMANTIC_SENTINEL):
            assert sentinel not in text
        for line in run["ledger"].read_text(encoding="utf-8").splitlines():
            json.loads(line)


def test_similar_orders_candidates_the_same_whatever_order_the_services_list_them(
        tmp_path):
    """Adversarial where: candidates tied on relationship count and strength
    come out in the order the service happened to list them, so the same
    search gives a different list when the services reorder their pages."""
    plain = run_with(tmp_path, SimilarServices, build_similar_world(),
                     [SEED], recommendations={}, name="plain.jsonl")
    world = build_similar_world()
    world.works.reverse()
    reversed_run = run_with(tmp_path, SimilarServices, world, [SEED],
                            recommendations={}, name="reversed.jsonl")
    assert list_candidate_dois(plain["payload"]) == list_candidate_dois(
        reversed_run["payload"])


def test_view_and_rank_read_a_ledger_written_by_similar(tmp_path):
    """Adversarial where: the `similar` events (directions `coupling`,
    `cocitation`, `text`, two-step paths, a status event) break `view` or
    `rank`, split a candidate over several rows, or lose the paths that name
    how it was found."""
    run = run_similar(tmp_path, [SEED], recommend_status=429)
    assert run["code"] == 0, run["err"]

    code, out, err = run_citations(
        ["view", "--ledger", str(run["ledger"]), "--json"])
    assert code == 0, err
    view = json.loads(out)
    rows = [r for r in view["rows"] if normalise_doi(r.get("doi")) ==
            normalise_doi(PAIR_M)]
    assert len(rows) == 1
    paths = {(p["direction"], p["steps"]) for p in rows[0]["paths"]}
    assert paths >= {("coupling", 2), ("cocitation", 2)}
    assert any(i["service"] == "semantic_scholar"
               for i in view["incomplete"])

    code, out, err = run_citations(
        ["rank", "--ledger", str(run["ledger"])])
    assert code == 0, err
    assert normalise_doi(PAIR_M) in out.lower()

    code, out, err = run_citations(["view", "--ledger", str(run["ledger"])])
    assert code == 0, err
    assert "incomplete: semantic_scholar" in out


def test_similar_prints_non_ascii_titles_to_a_pipe_on_the_console_code_page(
        tmp_path):
    """Adversarial where: a candidate title with CJK or accented letters is
    printed to a pipe whose encoding is the Windows ANSI code page, and the
    run dies with `UnicodeEncodeError` after the first candidate."""
    driver = tmp_path / "drive_similar.py"
    driver.write_text(textwrap.dedent("""
        import sys
        tests_dir, fixtures_dir, cli_dir, ledger = sys.argv[1:5]
        sys.path[:0] = [tests_dir, fixtures_dir, cli_dir]
        import citelib
        import maincli
        import test_citations_similar as base
        from fake_citation_services import FakeClock
        from fake_similar_services import SimilarServices

        world = base.build_similar_world()
        for key in ("text_only", "pair_p"):
            world.by_key[key]["title"] = "Über 深度学习 " + key
            world.by_key[key]["s2_title"] = "Über 深度学习 " + key
        clock = FakeClock()
        services = SimilarServices(
            world, clock=clock,
            recommendations=base.STANDARD_RECOMMENDATIONS,
            related=base.STANDARD_RELATED)
        citelib._default_opener = services
        citelib.time = clock
        raise SystemExit(maincli.main(
            ["citations", "similar", "--seed", base.SEED, "--out", ledger]))
    """), encoding="utf-8")
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING", OPENALEX_ENV,
                        SEMANTIC_ENV)}
    env["PYTHONUTF8"] = "0"
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, str(driver), TESTS_DIR, FIXTURES_DIR, CLI_DIR,
         str(tmp_path / "ledger.jsonl")],
        cwd=str(tmp_path), env=env, capture_output=True,
        stdin=subprocess.DEVNULL, timeout=120)
    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    out = result.stdout.decode("cp1252", "replace")
    assert "10.9999/sim-12" in out
    assert "10.9999/sim-05" in out
    assert "candidates," in out
