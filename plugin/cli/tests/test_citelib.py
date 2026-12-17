"""Tests for the ledger view and `compass citations rank`.

Adversarial themes: one work split into two rows because two services spell
its DOI, title or arXiv id differently, two different works merged because
their titles match, a raw citation count sorting first, a normalised value of
exactly 0 treated as absent, relevance scores losing to the percentile, and a
rank output that does not say how many works lacked the normalised measure.

Every service reply comes from the fake opener in
`fixtures/citations/fake_citation_services.py`; no test opens a connection or
reads a real key.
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
    FakeClock, FakeServices, World, make_work, run_citations)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
SEED_DOI = "10.9999/rank-seed"


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def follow_into(tmp_path, world, seed, direction):
    clock = FakeClock()
    services = FakeServices(world, clock=clock)
    ledger = tmp_path / "ledger.jsonl"
    code, _out, err = run_citations(
        ["follow", "--seed", seed, "--direction", direction, "--depth", "1",
         "--out", str(ledger)], services, clock)
    assert code == 0, err
    return ledger


def squash(title):
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def load_view(ledger):
    code, out, err = run_citations(["view", "--ledger", str(ledger), "--json"])
    assert code == 0, err
    return json.loads(out)


def build_merge_world():
    """A seed citing seven works whose two services' records spell the
    identifiers differently, or carry no DOI at all."""
    refs = ["case", "arx", "title", "near1", "near2", "twin1", "twin2"]
    return World([
        make_work("seed", SEED_DOI, "W8000", "d1b2c3d4e5f60000", refs=refs,
                  title="Seed paper for merging"),
        make_work("case", "10.9999/case-one", "W8001", "d1b2c3d4e5f60001",
                  s2_doi="10.9999/CASE-ONE", title="Case of the DOI"),
        make_work("arx", "", "W8002", "d1b2c3d4e5f60002", arxiv="2201.00002",
                  title="Arxiv Only Paper",
                  s2_title="Arxiv only paper (v2)"),
        make_work("title", "", "W8003", "d1b2c3d4e5f60003",
                  title="Deep Fixtures: A Survey of Tests!",
                  s2_title="deep fixtures a survey of tests"),
        make_work("near1", "", "W8004", "d1b2c3d4e5f60004",
                  title="Gradient Methods"),
        make_work("near2", "", "W8005", "d1b2c3d4e5f60005",
                  title="Gradient Method"),
        make_work("twin1", "10.9999/twin-one", "W8006", "d1b2c3d4e5f60006",
                  title="Introduction to Fixtures"),
        make_work("twin2", "10.9999/twin-two", "W8007", "d1b2c3d4e5f60007",
                  title="Introduction to Fixtures"),
    ])


def test_view_merges_one_work_across_services_and_keeps_distinct_works_apart(
        tmp_path):
    """Adversarial where: the row key ignores DOI case, the arXiv id or the
    title's case and punctuation, so one work becomes two rows; or the key
    uses the title ahead of the DOI, so two works that share a title merge,
    or one-letter title differences ('Method' and 'Methods') merge."""
    ledger = follow_into(tmp_path, build_merge_world(), SEED_DOI, "backward")
    rows = load_view(ledger)["rows"]

    def rows_with(*titles):
        wanted = {squash(t) for t in titles}
        return [r for r in rows if squash(r.get("title")) in wanted]

    assert len(rows_with("Case of the DOI")) == 1
    assert len(rows_with("Arxiv Only Paper", "Arxiv only paper (v2)")) == 1
    assert len(rows_with("Deep Fixtures: A Survey of Tests!")) == 1
    assert len(rows_with("Gradient Methods")) == 1
    assert len(rows_with("Gradient Method")) == 1
    assert len(rows_with("Introduction to Fixtures")) == 2
    assert len(rows) == 8
    for row in rows_with("Case of the DOI", "Arxiv Only Paper",
                         "Deep Fixtures: A Survey of Tests!"):
        found = " ".join(str(n).lower() for n in row["found_by"])
        assert "openalex" in found and "semantic" in found, row


def build_rank_world():
    """Six citing works of one seed. Percentile, year and raw count are
    chosen so each ordering rule decides at least one pair: `b` and `a` tie
    on percentile (year decides), `d` has a normalised value of exactly 0,
    `e` and `f` have none, `c` and `e` carry the largest raw counts."""
    specs = [
        ("a", 0.95, 2019, 3), ("b", 0.95, 2023, 1), ("c", 0.20, 2010, 9000),
        ("d", 0.0, 2021, 7), ("e", None, 2024, 90000), ("f", None, 2018, 5)]
    citers = [
        make_work(key, f"10.9999/rank-{key}", f"W81{i}0",
                  f"e1b2c3d4e5f6008{i}", year=year, refs=["seed"],
                  oa_cited=cited, percentile=percentile,
                  title=f"Ranked paper token-{key}")
        for i, (key, percentile, year, cited) in enumerate(specs)]
    seed = make_work("seed", SEED_DOI, "W8100", "e1b2c3d4e5f60000",
                     year=2012, percentile=0.97, oa_cited=500,
                     title="Ranked seed token-seed")
    return World([seed] + citers)


def ranked_order(output, keys):
    """The order the keys first appear in `output`, by DOI or title token."""
    text = output.lower()
    positions = {}
    for key in keys:
        found = [text.find(f"10.9999/rank-{key}"),
                 text.find(f"token-{key}")]
        found = [p for p in found if p >= 0]
        assert found, (key, output)
        positions[key] = min(found)
    return sorted(keys, key=positions.get)


def rank_output(tmp_path, scores=None):
    ledger = follow_into(tmp_path, build_rank_world(), SEED_DOI, "forward")
    args = ["rank", "--ledger", str(ledger)]
    if scores is not None:
        score_file = tmp_path / "scores.json"
        score_file.write_text(json.dumps(scores), encoding="utf-8")
        args += ["--scores", str(score_file)]
    code, out, err = run_citations(args)
    assert code == 0, err
    return out


def test_rank_without_scores_orders_percentile_then_year_never_raw_count(
        tmp_path):
    """Adversarial where: a raw citation count sorts first (c, 9000, or e,
    90000, ahead of b), a percentile of exactly 0 is treated as absent so
    `d` falls behind `e`, equal percentiles fall back to oldest first, or
    works lacking the measure are not named and counted."""
    out = rank_output(tmp_path)
    assert ranked_order(out, "abcdef") == list("bacdef")
    lacking = [line for line in out.splitlines()
               if re.search(r"percentile|normali[sz]ed", line, re.I)
               and re.search(r"\b2\b", line)]
    assert lacking, out


def test_rank_with_scores_puts_relevance_first_then_percentile_then_year(
        tmp_path):
    """Adversarial where: the percentile outranks the relevance score (a
    high-percentile, low-score work first), a tie in score is not broken by
    the percentile (`c` before `e`, `d` before `f`), or a tie in both is not
    broken by year (`b` before `a`)."""
    scores = {f"10.9999/rank-{key}": score for key, score in
              [("a", 0.2), ("b", 0.2), ("c", 0.9), ("d", 0.5), ("e", 0.9),
               ("f", 0.5)]}
    out = rank_output(tmp_path, scores)
    assert ranked_order(out, "abcdef") == list("cedfba")


@pytest.mark.parametrize("args", [
    ["rank"],
    ["rank", "--ledger", "missing-ledger.jsonl"],
    ["view"],
    ["view", "--ledger", "missing-ledger.jsonl"],
])
def test_rank_and_view_reject_a_missing_ledger_with_exit_one(tmp_path, args):
    """Adversarial where: a missing `--ledger` or a path that does not exist
    prints an empty ranking and exits 0, or exits 2, which blocks a hook."""
    resolved = [str(tmp_path / a) if a.endswith(".jsonl") else a for a in args]
    code, _out, _err = run_citations(resolved)
    assert code == 1

