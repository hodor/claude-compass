"""Tests for `compass citations follow`: following seeds backward and forward
on OpenAlex and Semantic Scholar into an append-only ledger.

Adversarial themes: one service's record silently replacing the other's, a
work reached from two seeds collapsing to one path, a 429 retried or taking
down the healthy service, a call cap exceeded, requests faster than one per
second to Semantic Scholar, a seed count at the edge of the 5 to 10 start
set, a rerun rewriting earlier ledger lines, and a key reaching the ledger or
the terminal.

Every service reply comes from the fake opener in
`fixtures/citations/fake_citation_services.py`; no test opens a connection or
reads a real key.
"""

import json
import os
import re
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "citations"))

from fake_citation_services import (  # noqa: E402
    FakeClock, FakeServices, World, collect_kind, make_work, normalise_doi,
    read_ledger, run_citations)

LAUNCHER = Path(TESTS_DIR).parent / "compass"
OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-openalex-71c0de55"
SEMANTIC_SENTINEL = "sentinel-semantic-3e9b41aa"

SEED_ONE = "10.9999/seed-one"
SEED_TWO = "10.9999/seed-two"
REF_ONE = "10.9999/ref-one"
REF_TWO = "10.9999/ref-two"
REF_ZERO = "10.9999/ref-zero"
CITER_ONE = "10.9999/citer-one"
CITER_TWO = "10.9999/citer-two"


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def build_standard_world():
    """Two seeds, shared and unshared references, a depth-2 reference, and
    citing works. OpenAlex and Semantic Scholar disagree on seed one's
    citation count (40 against 37) and agree on reference one's (12)."""
    return World([
        make_work("seed1", SEED_ONE, "W5001", "a1b2c3d4e5f60001", year=2014,
                  refs=["ref1", "ref2"], oa_cited=40, s2_cited=37,
                  percentile=0.97, fwci=2.5),
        make_work("seed2", SEED_TWO, "W5002", "a1b2c3d4e5f60002", year=2016,
                  refs=["ref1"], oa_cited=15, s2_cited=15, percentile=0.6),
        make_work("ref1", REF_ONE, "W5011", "a1b2c3d4e5f60011", year=2009,
                  refs=["ref0"], oa_cited=12, s2_cited=12, percentile=0.5),
        make_work("ref2", REF_TWO, "W5012", "a1b2c3d4e5f60012", year=2010,
                  oa_cited=9, s2_cited=8, percentile=0.4),
        make_work("ref0", REF_ZERO, "W5010", "a1b2c3d4e5f60010", year=2001,
                  oa_cited=300, s2_cited=290, percentile=0.8),
        make_work("citer1", CITER_ONE, "W5021", "a1b2c3d4e5f60021", year=2020,
                  refs=["seed1"], oa_cited=3, s2_cited=3, percentile=0.7),
        make_work("citer2", CITER_TWO, "W5022", "a1b2c3d4e5f60022", year=2022,
                  refs=["seed1", "seed2"], oa_cited=1, s2_cited=1,
                  percentile=0.3),
    ])


def follow(tmp_path, seeds, *extra, world=None, name="ledger.jsonl",
           **service_options):
    """Run `follow` over `seeds` with fakes; return the run's pieces."""
    clock = FakeClock()
    services = FakeServices(world or build_standard_world(), clock=clock,
                            **service_options)
    ledger = tmp_path / name
    args = ["follow"]
    for seed in seeds:
        args += ["--seed", seed]
    args += list(extra) + ["--out", str(ledger)]
    code, out, err = run_citations(args, services, clock)
    return {"code": code, "out": out, "err": err, "ledger": ledger,
            "services": services, "clock": clock}


def view_rows(ledger, services=None, clock=None):
    code, out, err = run_citations(
        ["view", "--ledger", str(ledger), "--json"], services, clock)
    assert code == 0, err
    return json.loads(out)


def row_for(view, doi):
    wanted = normalise_doi(doi)
    rows = [r for r in view["rows"] if normalise_doi(r.get("doi")) == wanted]
    assert len(rows) == 1, (doi, [r.get("doi") for r in view["rows"]])
    return rows[0]


def flatten_numbers(value):
    if isinstance(value, bool):
        return []
    if isinstance(value, (int, float)):
        return [value]
    if isinstance(value, dict):
        return [n for v in value.values() for n in flatten_numbers(v)]
    if isinstance(value, list):
        return [n for v in value for n in flatten_numbers(v)]
    return []


def work_spellings(world, doi):
    """Every identifier the fake services know for the work with `doi`."""
    wanted = normalise_doi(doi)
    for work in world.works:
        if work["doi"].lower() == wanted:
            return {wanted, work["oa_id"].lower(), work["s2_id"].lower()}
    raise KeyError(doi)


def mentions(value, spellings):
    text = str(value).lower()
    return any(spelling in text for spelling in spellings)


def paths_to(events, doi, world=None):
    spellings = work_spellings(world or build_standard_world(), doi)
    return [e for e in collect_kind(events, "path")
            if mentions(e.get("work", ""), spellings)]


def service_of(event):
    """The service an event came from: its `service` field."""
    return str(event.get("service") or "").lower()


def test_follow_asks_both_services_and_keeps_both_counts_per_work(tmp_path):
    """Adversarial where: the second service's record overwrites or is
    dropped in favour of the first, so one view row carries one count, or
    `disagree` is true for equal counts or false for unequal ones."""
    run = follow(tmp_path, [SEED_ONE], "--direction", "both", "--depth", "1")
    assert run["code"] == 0, run["err"]
    events = read_ledger(run["ledger"])
    hosts = {c["service"] for c in run["services"].calls}
    assert {"openalex", "s2"} <= hosts

    seed_works = [e for e in collect_kind(events, "work")
                  if SEED_ONE in json.dumps(e).lower()]
    assert len(seed_works) >= 2
    assert {e["cited_by"] for e in seed_works} == {40, 37}

    view = view_rows(run["ledger"])
    disputed = row_for(view, SEED_ONE)
    assert disputed["disagree"] is True
    assert {40, 37} <= set(flatten_numbers(disputed["counts"]))
    agreed = row_for(view, REF_ONE)
    assert agreed["disagree"] is False
    found_by = " ".join(str(name).lower() for name in agreed["found_by"])
    assert "openalex" in found_by
    assert "semantic" in found_by


def test_follow_work_events_carry_normalised_measure_and_year(tmp_path):
    """Adversarial where: the work event drops OpenAlex's normalised
    percentile and fwci, or writes them as strings, so `rank` has nothing to
    order by."""
    run = follow(tmp_path, [SEED_ONE], "--direction", "backward",
                 "--depth", "1")
    events = read_ledger(run["ledger"])
    openalex_seed = [
        e for e in collect_kind(events, "work")
        if SEED_ONE in json.dumps(e).lower()
        and "openalex" in service_of(e)]
    assert len(openalex_seed) == 1
    event = openalex_seed[0]
    assert event["citation_normalized_percentile"] == pytest.approx(0.97)
    assert event["fwci"] == pytest.approx(2.5)
    assert event["year"] == 2014
    assert event["references"] == 2


def test_follow_records_one_path_per_seed_that_reaches_a_work(tmp_path):
    """Adversarial where: a work reached from two seeds keeps only the
    first path, or `steps` counts from the wrong origin so a direct
    reference reads 0 or 2."""
    run = follow(tmp_path, [SEED_ONE, SEED_TWO], "--direction", "backward",
                 "--depth", "1")
    events = read_ledger(run["ledger"])
    reached = paths_to(events, REF_ONE)
    world = build_standard_world()
    seeds = [e["seed"] for e in reached]
    assert any(mentions(s, work_spellings(world, SEED_ONE)) for s in seeds)
    assert any(mentions(s, work_spellings(world, SEED_TWO)) for s in seeds)
    assert {e["steps"] for e in reached} == {1}
    assert {e["direction"] for e in reached} == {"backward"}
    assert all(str(e.get("date", "")).strip() for e in reached)

    view = row_for(view_rows(run["ledger"]), REF_ONE)
    assert len(view["paths"]) >= 2
    others = row_for(view_rows(run["ledger"]), REF_TWO)
    assert len(others["paths"]) >= 1


def test_follow_depth_two_counts_steps_and_names_the_parent(tmp_path):
    """Adversarial where: a second-level work gets `steps: 1`, or its
    parent names the seed instead of the work it was reached through."""
    run = follow(tmp_path, [SEED_ONE], "--direction", "backward",
                 "--depth", "2")
    events = read_ledger(run["ledger"])
    deep = paths_to(events, REF_ZERO)
    assert deep, "reference zero is two backward steps from seed one"
    assert {e["steps"] for e in deep} == {2}
    spellings = work_spellings(build_standard_world(), REF_ONE)
    assert all(mentions(e["parent"], spellings) for e in deep)
    shallow = paths_to(events, REF_ONE)
    assert {e["steps"] for e in shallow} == {1}


@pytest.mark.parametrize("direction,expected,absent", [
    ("backward", {"backward"}, {"forward"}),
    ("forward", {"forward"}, {"backward"}),
    ("both", {"backward", "forward"}, set()),
])
def test_follow_direction_selects_which_paths_are_recorded(
        tmp_path, direction, expected, absent):
    """Adversarial where: `--direction forward` also walks references (or
    the reverse), or `both` stops after one direction."""
    run = follow(tmp_path, [SEED_ONE], "--direction", direction,
                 "--depth", "1")
    assert run["code"] == 0, run["err"]
    seen = {e["direction"] for e in collect_kind(
        read_ledger(run["ledger"]), "path")}
    assert seen == expected
    assert not (seen & absent)


@pytest.mark.parametrize("limit,expected_count", [(2, 2), (5, 5)])
def test_follow_limit_caps_works_per_direction(tmp_path, limit, expected_count):
    """Adversarial where: `--limit` is ignored, or off by one at the exact
    number of available works (5 citing works, limit 5 must return all 5)."""
    citers = [
        make_work(f"c{i}", f"10.9999/limit-{i}", f"W70{i}0", f"b1b2c3d4e5f6007{i}",
                  refs=["seed"], year=2020 + (i % 3))
        for i in range(5)]
    world = World([make_work("seed", SEED_ONE, "W5001", "a1b2c3d4e5f60001")]
                  + citers)
    run = follow(tmp_path, [SEED_ONE], "--direction", "forward", "--depth",
                 "1", "--limit", str(limit), world=world)
    assert run["code"] == 0, run["err"]
    forward = [e for e in collect_kind(read_ledger(run["ledger"]), "path")
               if e["direction"] == "forward"]
    reached = {
        work["key"] for e in forward for work in world.works
        if mentions(e["work"], {work["doi"].lower(), work["oa_id"].lower(),
                                work["s2_id"].lower()})}
    assert len(reached) == expected_count


@pytest.mark.parametrize("form", ["doi", "arxiv", "openalex", "semantic"])
def test_follow_resolves_each_seed_spelling_on_both_services(tmp_path, form):
    """Adversarial where: only a DOI seed reaches both services; an arXiv
    id, OpenAlex id or Semantic Scholar id is sent to one service and the
    other never answers for that seed."""
    seed_work = make_work("s", SEED_ONE, "W5001", "a1b2c3d4e5f60001",
                          arxiv="2101.00001", refs=["r"], oa_cited=40,
                          s2_cited=37)
    world = World([seed_work, make_work("r", REF_ONE, "W5011",
                                        "a1b2c3d4e5f60011")])
    spelling = {"doi": SEED_ONE, "arxiv": "arXiv:2101.00001",
                "openalex": "W5001", "semantic": "a1b2c3d4e5f60001"}[form]
    run = follow(tmp_path, [spelling], "--direction", "backward", "--depth",
                 "1", world=world)
    assert run["code"] == 0, run["err"]
    seed_events = [e for e in collect_kind(read_ledger(run["ledger"]), "work")
                   if SEED_ONE in json.dumps(e).lower()]
    services = {service_of(e) for e in seed_events}
    assert any("openalex" in s for s in services), services
    assert any("semantic" in s for s in services), services


def test_a_429_stops_only_that_service_and_is_recorded(tmp_path):
    """Adversarial where: a 429 from Semantic Scholar is retried, aborts the
    run with a nonzero exit, discards OpenAlex's events, or leaves no
    status event naming the service and its Retry-After."""
    run = follow(tmp_path, [SEED_ONE], "--direction", "both", "--depth", "1",
                 s2_status=429, retry_after=78085)
    assert run["code"] == 0, run["err"]
    events = read_ledger(run["ledger"])
    statuses = collect_kind(events, "status")
    assert len(statuses) == 1
    assert statuses[0]["incomplete"]
    assert "semantic" in str(statuses[0]["service"]).lower()
    assert int(statuses[0]["retry_after"]) == 78085
    assert len(run["services"].calls_to("s2")) == 1
    openalex_works = [e for e in collect_kind(events, "work")
                      if "openalex" in service_of(e)]
    assert openalex_works
    printed = run["out"] + run["err"]
    assert re.search(r"incomplete: \S*semantic\S* retry-after 78085", printed,
                     re.I), printed

    view = view_rows(run["ledger"])
    assert "78085" in json.dumps(view["incomplete"])
    plain_code, plain_out, _ = run_citations(
        ["view", "--ledger", str(run["ledger"])])
    assert plain_code == 0
    assert re.search(r"incomplete.*semantic|semantic.*incomplete", plain_out,
                     re.I | re.S)


def test_a_429_from_openalex_leaves_semantic_scholar_running(tmp_path):
    """Adversarial where: the stop is global rather than per service, so a
    rate-limited OpenAlex also silences Semantic Scholar."""
    run = follow(tmp_path, [SEED_ONE], "--direction", "both", "--depth", "1",
                 openalex_status=429, retry_after=120)
    assert run["code"] == 0, run["err"]
    events = read_ledger(run["ledger"])
    status = collect_kind(events, "status")
    assert len(status) == 1
    assert "openalex" in str(status[0]["service"]).lower()
    assert len(run["services"].calls_to("openalex")) == 1
    semantic = [e for e in collect_kind(events, "work")
                if "semantic" in service_of(e)]
    assert semantic


@pytest.mark.parametrize("cap", [1, 3, 4])
def test_max_calls_bounds_the_requests_made(tmp_path, cap):
    """Adversarial where: the cap is checked after the request or counts
    only one service, so a run makes cap+1 calls; at 1 the run would still
    touch both services."""
    uncapped = follow(tmp_path, [SEED_ONE, SEED_TWO], "--direction", "both",
                      "--depth", "2", name="uncapped.jsonl")
    assert len(uncapped["services"].calls) > 4
    run = follow(tmp_path, [SEED_ONE, SEED_TWO], "--direction", "both",
                 "--depth", "2", "--max-calls", str(cap))
    assert run["code"] == 0, run["err"]
    assert len(run["services"].calls) <= cap
    assert len(run["services"].calls) >= 1
    for event in read_ledger(run["ledger"]):
        assert event.get("kind") or event.get("event")


def test_semantic_scholar_requests_are_at_least_one_second_apart(tmp_path):
    """Adversarial where: pacing is skipped between calls to Semantic
    Scholar (a gap under 1.0 on the injected clock) or applied through the
    wall clock instead of the injected one."""
    run = follow(tmp_path, [SEED_ONE, SEED_TWO], "--direction", "both",
                 "--depth", "1")
    times = [c["time"] for c in run["services"].calls_to("s2")]
    assert len(times) >= 3
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= 1.0 - 1e-9, gaps


def build_bulk_world(count):
    return World([
        make_work(f"bulk{i}", f"10.9999/bulk-{i:02d}", f"W61{i:02d}",
                  f"c1b2c3d4e5f600{i:02d}") for i in range(count)])


@pytest.mark.parametrize("count,warns", [
    (4, True), (5, False), (10, False), (11, True)])
def test_start_set_warning_fires_outside_five_to_ten_seeds(
        tmp_path, count, warns):
    """Adversarial where: the warning boundary is off by one (4 or 11 seeds
    silent, 5 or 10 noisy), or the warning stops the run instead of
    letting it proceed."""
    world = build_bulk_world(count)
    seeds = [f"10.9999/bulk-{i:02d}" for i in range(count)]
    run = follow(tmp_path, seeds, "--direction", "backward", "--depth", "1",
                 world=world)
    assert run["code"] == 0, run["err"]
    printed = run["out"] + run["err"]
    hits = re.findall(r"\b5\s*(?:to|-|and)\s*10\b", printed, re.I)
    assert len(hits) == (1 if warns else 0), printed
    work_text = [json.dumps(e).lower()
                 for e in collect_kind(read_ledger(run["ledger"]), "work")]
    for seed in seeds:
        assert any(seed in text for text in work_text), seed


def test_a_rerun_appends_and_leaves_earlier_lines_byte_identical(tmp_path):
    """Adversarial where: a second run rewrites the ledger (so earlier
    bytes change), or duplicates a work in the view instead of keeping one
    row per work."""
    first = follow(tmp_path, [SEED_ONE], "--direction", "both", "--depth", "1")
    before = first["ledger"].read_bytes()
    rows_before = len(view_rows(first["ledger"])["rows"])
    second = follow(tmp_path, [SEED_ONE], "--direction", "both", "--depth", "1")
    after = second["ledger"].read_bytes()
    assert after.startswith(before)
    view = view_rows(second["ledger"])
    assert len(view["rows"]) == rows_before
    dois = [normalise_doi(r["doi"]) for r in view["rows"]]
    assert len(dois) == len(set(dois))


def test_follow_appends_after_an_unterminated_last_line(tmp_path):
    """Adversarial where: the existing ledger's last line has no newline,
    so the first appended event is glued to it and a line stops parsing."""
    ledger = tmp_path / "ledger.jsonl"
    old = ('{"kind": "status", "incomplete": true, "service": '
           '"semantic_scholar", "retry_after": 5, "date": "2026-12-01"}')
    ledger.write_bytes(old.encode("utf-8"))
    run = follow(tmp_path, [SEED_ONE], "--direction", "backward", "--depth", "1")
    assert run["code"] == 0, run["err"]
    data = ledger.read_bytes()
    assert data.startswith(old.encode("utf-8"))
    for line in data.decode("utf-8").splitlines():
        if line.strip():
            json.loads(line)


@pytest.mark.parametrize("failure", ["success", "error"])
def test_no_key_reaches_the_ledger_or_the_terminal(
        tmp_path, monkeypatch, failure):
    """Adversarial where: a request URL or header, quoted in an error or
    stored as a source field, puts the key in stdout, stderr or any file
    the run wrote."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    options = {}
    if failure == "error":
        options = {"openalex_status": 500, "s2_status": 503,
                   "leak_in_errors": True}
    run = follow(tmp_path, [SEED_ONE], "--direction", "both", "--depth", "1",
                 **options)
    assert run["services"].calls
    for text in (run["out"], run["err"]):
        assert OPENALEX_SENTINEL not in text
        assert SEMANTIC_SENTINEL not in text
    for path in tmp_path.rglob("*"):
        if path.is_file():
            content = path.read_bytes().decode("utf-8", "replace")
            assert OPENALEX_SENTINEL not in content, path
            assert SEMANTIC_SENTINEL not in content, path


@pytest.mark.parametrize("args", [
    ["follow", "--direction", "both"],
    ["follow", "--seed", SEED_ONE, "--direction", "sideways"],
    ["follow", "--seed", SEED_ONE, "--max-calls", "many"],
    ["follow", "--seed", SEED_ONE, "--depth", "deep"],
])
def test_bad_input_exits_one_and_makes_no_request(tmp_path, args):
    """Adversarial where: a missing seed, an unknown direction or a
    non-numeric count is accepted (exit 0), exits 2 (which blocks a hook),
    or reaches the network before validation."""
    clock = FakeClock()
    services = FakeServices(build_standard_world(), clock=clock)
    code, _out, _err = run_citations(
        args + ["--out", str(tmp_path / "ledger.jsonl")], services, clock)
    assert code == 1
    assert services.calls == []


def test_citations_is_registered_and_dispatches_from_the_launcher(tmp_path):
    """Adversarial where: the command is missing from `maincli`, so the
    launcher answers `not implemented yet` instead of running it, or a
    missing seed exits 0."""
    import maincli

    names = dict(maincli.COMMAND_SPECS)
    assert names.get("citations", "").strip()
    assert names.get("terms", "").strip()
    env = dict(os.environ)
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "citations", "follow", "--out",
         str(tmp_path / "l.jsonl")],
        cwd=str(tmp_path), env=env, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=120)
    assert result.returncode == 1, result.stderr
    assert "not implemented" not in result.stderr.lower()
