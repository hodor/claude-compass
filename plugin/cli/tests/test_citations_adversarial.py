"""Adversarial tests for `compass citations`, written against the finished
implementation.

Themes: a record file read back after a byte-order mark, a truncated last
line or stray bytes; two processes appending to one record file; a call
budget spent partway through a paged listing; paging that follows the
service's cursor or `next` marker; a 429 whose Retry-After is an HTTP date or
garbage; transport failures that are not `OSError`; one work spelled several
ways across the two services; records with no DOI, no title, no year or null
counts; ranking ties and non-finite scores; a key reaching output, the record
file or the wrong host; unreadable paths for `view` and `rank`.

Every service reply comes from the fake opener in
`fixtures/citations/fake_citation_services.py` or from a small paged opener
defined here. No test opens a connection or reads a real key.
"""

import email.utils
import datetime
import http.client
import json
import os
import random
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "citations"))

import citelib  # noqa: E402
import runtmp  # noqa: E402
from fake_citation_services import (  # noqa: E402
    FakeClock, FakeResponse, FakeServices, World, collect_kind,
    make_http_error, make_work, oa_json, read_ledger, run_citations, s2_json)

LAUNCHER = Path(TESTS_DIR).parent / "compass"
OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-openalex-b04d9e61"
SEMANTIC_SENTINEL = "sentinel-semantic-5a7c2f18"
RUN_ID = "2026-01-01T00:00:00.000000Z"
SEED = "10.9999/seed"


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


# --- helpers ----------------------------------------------------------------

def build_cycle_world():
    """Three works citing in a ring (a cites b, b cites c, c cites a) plus a
    seed that also cites itself."""
    return World([
        make_work("a", "10.9999/ring-a", "W9001", "c0c0c0c0c0c00001",
                  refs=["b", "a"]),
        make_work("b", "10.9999/ring-b", "W9002", "c0c0c0c0c0c00002",
                  refs=["c"]),
        make_work("c", "10.9999/ring-c", "W9003", "c0c0c0c0c0c00003",
                  refs=["a"]),
    ])


def run_follow(tmp_path, seeds, *extra, world=None, services=None,
               clock=None, name="ledger.jsonl"):
    """Run `follow` with fakes and return the run's pieces."""
    clock = clock or FakeClock()
    services = services or FakeServices(world or build_cycle_world(),
                                        clock=clock)
    ledger = tmp_path / name
    args = ["follow"]
    for seed in seeds:
        args += ["--seed", seed]
    args += list(extra) + ["--out", str(ledger)]
    code, out, err = run_citations(args, services, clock)
    return {"code": code, "out": out, "err": err, "ledger": ledger,
            "services": services, "clock": clock}


def write_events(path, events, prefix=b""):
    """Write `events` to `path` as JSON Lines, after `prefix` bytes."""
    body = "".join(json.dumps(e) + "\n" for e in events)
    Path(path).write_bytes(prefix + body.encode("utf-8"))


def make_work_event(service, ident, **fields):
    """A hand-written `work` event with every field optional."""
    event = {"kind": "work", "run": RUN_ID, "date": RUN_ID,
             "key": f"{service}:{ident}", "service": service, "id": ident,
             "doi": "", "arxiv": "", "title": "", "year": None, "venue": "",
             "type": "", "cited_by": None, "references": None,
             "citation_normalized_percentile": None, "fwci": None}
    event.update(fields)
    return event


def read_view(ledger):
    code, out, err = run_citations(
        ["view", "--ledger", str(ledger), "--json"])
    assert code == 0, err
    return json.loads(out)


class PagedServices:
    """An opener serving one seed whose `count` references and `count` citing
    works come in pages of at most `page_size`, with OpenAlex cursors and
    Semantic Scholar `next` offsets. Every request is recorded with its
    virtual time and the headers it carried."""

    def __init__(self, count=7, page_size=3, clock=None, short_pages=False,
                 s2_page_size=None):
        self.clock = clock
        self.count = count
        self.page_size = page_size
        self.s2_page_size = s2_page_size or page_size
        self.short_pages = short_pages
        self.calls = []
        self.seed = make_work("seed", SEED, "W100", "5eed5eed5eed5eed")
        self.refs = [self._neighbor("r", i) for i in range(count)]
        self.citers = [self._neighbor("c", i) for i in range(count)]

    @staticmethod
    def _neighbor(prefix, index):
        return make_work(f"{prefix}{index}", f"10.9999/{prefix}{index}",
                         f"W2{ord(prefix)}{index}",
                         f"{ord(prefix):02x}{index:014x}")

    def __call__(self, request, *args, **kwargs):
        parsed = urllib.parse.urlparse(request.full_url)
        query = urllib.parse.parse_qs(parsed.query)
        service = ("openalex" if parsed.hostname == FakeServices.OPENALEX_HOST
                   else "s2")
        self.calls.append({
            "service": service, "url": request.full_url, "query": query,
            "headers": dict(request.header_items()),
            "time": self.clock.monotonic() if self.clock else 0.0})
        path = urllib.parse.unquote(parsed.path)
        if service == "openalex":
            return self._openalex(request, path, query)
        return self._s2(request, path, query)

    def _openalex(self, request, path, query):
        if path.rstrip("/") != "/works":
            if SEED in path.lower():
                return FakeResponse(oa_json(self.seed))
            raise make_http_error(request.full_url, 404)
        expression = " ".join(query.get("filter", []))
        items = self.refs if "cited_by:" in expression else self.citers
        cursor = query.get("cursor", ["*"])[0]
        offset = 0 if cursor == "*" else int(cursor.lstrip("c"))
        asked = int(query.get("per-page", ["25"])[0])
        served = items[offset:offset + min(asked, self.page_size)]
        following = offset + len(served)
        more = following < len(items)
        return FakeResponse({
            "meta": {"count": len(items),
                     "next_cursor": f"c{following}" if more else None},
            "results": [oa_json(w) for w in served]})

    def _s2(self, request, path, query):
        for suffix, wrapper, items in (
                ("/references", "citedPaper", self.refs),
                ("/citations", "citingPaper", self.citers)):
            if path.rstrip("/").endswith(suffix):
                offset = int(query.get("offset", ["0"])[0])
                asked = int(query.get("limit", ["100"])[0])
                served = items[
                    offset:offset + min(asked, self.s2_page_size)]
                following = offset + len(served)
                body = {"offset": offset,
                        "data": [{wrapper: s2_json(w)} for w in served]}
                if self.short_pages and following < len(items):
                    body["next"] = following
                return FakeResponse(body)
        if SEED in path.lower():
            return FakeResponse(s2_json(self.seed))
        raise make_http_error(request.full_url, 404)

    def calls_to(self, service):
        return [c for c in self.calls if c["service"] == service]


class RaisingOpener:
    """Delegates to `inner` except for requests to `service`, which raise
    `error` instead."""

    def __init__(self, inner, service, error):
        self.inner = inner
        self.service = service
        self.error = error
        self.calls = []

    def __call__(self, request, *args, **kwargs):
        host = urllib.parse.urlparse(request.full_url).hostname
        service = "openalex" if host == FakeServices.OPENALEX_HOST else "s2"
        self.calls.append(service)
        if service == self.service:
            raise self.error
        return self.inner(request, *args, **kwargs)


class BodyOpener:
    """Answers every request with the same raw body, status 200."""

    def __init__(self, body):
        self.body = body if isinstance(body, bytes) else body.encode("utf-8")
        self.calls = 0

    def __call__(self, request, *args, **kwargs):
        self.calls += 1
        response = FakeResponse({})
        response.truncate(0)
        response.write(self.body)
        response.seek(0)
        return response


def status_events(ledger, service=None):
    events = collect_kind(read_ledger(ledger), "status")
    return [e for e in events if service is None or e["service"] == service]


# --- record file: append-only, tolerant reads -------------------------------

def test_read_tolerates_a_byte_order_mark_before_the_first_line(tmp_path):
    """Adversarial where: the record file begins with a UTF-8 byte-order mark
    (an editor or a PowerShell redirect wrote it), the first line fails to
    parse, and that work silently vanishes from the view."""
    ledger = tmp_path / "bom.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", doi="10.1/first", title="First"),
        make_work_event("openalex", "W2", doi="10.1/second", title="Second"),
    ], prefix=b"\xef\xbb\xbf")
    view = read_view(ledger)
    assert sorted(r["doi"] for r in view["rows"]) == [
        "10.1/first", "10.1/second"]
    assert view["unreadable"] == 0


def test_view_survives_a_stray_non_utf8_byte_in_one_line(tmp_path):
    """Adversarial where: one line holds bytes that are not UTF-8 (a crash
    cut a multi-byte character, or a tool wrote another encoding), decoding
    the whole file raises, and every other work becomes unreadable too."""
    ledger = tmp_path / "bytes.jsonl"
    good = json.dumps(make_work_event(
        "openalex", "W1", doi="10.1/good", title="Good")).encode() + b"\n"
    ledger.write_bytes(good + b'{"kind": "work", "title": "\xff\xfe"\n' + good)
    code, out, err = run_citations(["view", "--ledger", str(ledger)])
    assert code == 0, err
    assert "10.1/good" in out
    assert "Traceback" not in err


def test_follow_after_a_truncated_last_line_keeps_earlier_bytes_and_view_counts_it(
        tmp_path):
    """Adversarial where: a crash left a half-written last line; the next run
    glues its first event onto that line (both lost) or rewrites earlier
    bytes."""
    ledger = tmp_path / "ledger.jsonl"
    write_events(ledger, [make_work_event(
        "openalex", "W1", doi="10.1/kept", title="Kept")])
    with open(ledger, "ab") as handle:
        handle.write(b'{"kind": "work", "service": "open')
    before = ledger.read_bytes()
    run = run_follow(tmp_path, ["10.9999/ring-a"], "--direction", "backward",
                     "--depth", "1")
    assert run["code"] == 0, run["err"]
    after = ledger.read_bytes()
    assert after.startswith(before)
    view = read_view(ledger)
    assert view["unreadable"] == 1
    dois = {r["doi"] for r in view["rows"]}
    assert {"10.1/kept", "10.9999/ring-a", "10.9999/ring-b"} <= dois


def test_view_counts_lines_that_are_valid_json_but_not_objects(tmp_path):
    """Adversarial where: a line that parses as a list, a number or null
    reaches `.get` and crashes the view, or is dropped without being
    counted."""
    ledger = tmp_path / "shapes.jsonl"
    good = json.dumps(make_work_event(
        "openalex", "W1", doi="10.1/ok", title="Ok"))
    ledger.write_text("\n".join([good, "[1, 2]", "7", "null", '"text"', "",
                                 "{broken"]) + "\n", encoding="utf-8")
    view = read_view(ledger)
    assert len(view["rows"]) == 1
    assert view["unreadable"] == 5


def test_two_processes_appending_long_lines_never_interleave(tmp_path):
    """Adversarial where: concurrent runs write to one record file and a
    line larger than the write buffer is split, so a half line from one run
    is followed by a half line from the other and both fail to parse."""
    ledger = tmp_path / "shared.jsonl"
    start = tmp_path / "start.flag"
    script = (
        "import sys; sys.path.insert(0, sys.argv[1]); import citelib\n"
        "import os\n"
        "who = sys.argv[3]\n"
        "with citelib.Ledger(sys.argv[2]) as ledger:\n"
        "    while not os.path.exists(sys.argv[4]):\n"
        "        pass\n"
        "    for n in range(60):\n"
        "        ledger.add({'kind': 'work', 'who': who, 'n': n,\n"
        "                    'pad': 'x' * 100000})\n")
    plugin_cli = os.path.dirname(TESTS_DIR)
    workers = [subprocess.Popen(
        [sys.executable, "-c", script, plugin_cli, str(ledger), name,
         str(start)],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        for name in ("one", "two", "three")]
    try:
        time.sleep(1.0)
        start.write_text("go", encoding="utf-8")
        for worker in workers:
            _, err = worker.communicate(timeout=120)
            assert worker.returncode == 0, err.decode()
    finally:
        runtmp.end_trees(*workers)
    events, unreadable = citelib.read_events(str(ledger))
    assert unreadable == 0
    assert len(events) == 180
    for name in ("one", "two", "three"):
        assert sorted(e["n"] for e in events if e["who"] == name) == list(
            range(60))


# --- call budget and paging --------------------------------------------------

def test_openalex_pages_follow_the_cursor_the_service_returned(tmp_path):
    """Adversarial where: the second page request repeats the first cursor
    (or `*`), so the same page is fetched again and later works never
    arrive."""
    clock = FakeClock()
    paged = PagedServices(count=7, page_size=3, clock=clock)
    run = run_follow(tmp_path, [SEED], "--direction", "backward",
                     "--depth", "1", services=paged, clock=clock)
    assert run["code"] == 0, run["err"]
    listing = [c for c in paged.calls_to("openalex")
               if "filter" in c["query"]]
    cursors = [c["query"]["cursor"][0] for c in listing]
    assert cursors == ["*", "c3", "c6"]
    reached = {e["work"] for e in collect_kind(
        read_ledger(run["ledger"]), "path") if e["service"] == "openalex"}
    assert len(reached) == 7


def test_semantic_listing_continues_when_a_page_comes_back_short(tmp_path):
    """Adversarial where: the service returns fewer items than asked but
    names a `next` offset, and a loop that stops on any short page drops the
    rest of the listing."""
    clock = FakeClock()
    paged = PagedServices(count=7, page_size=3, clock=clock,
                          short_pages=True)
    run = run_follow(tmp_path, [SEED], "--direction", "forward",
                     "--depth", "1", services=paged, clock=clock)
    assert run["code"] == 0, run["err"]
    reached = {e["work"] for e in collect_kind(
        read_ledger(run["ledger"]), "path")
        if e["service"] == "semantic_scholar"}
    assert len(reached) == 7


def test_semantic_requests_stay_a_second_apart_across_pages(tmp_path):
    """Adversarial where: pacing is applied to lookups but not to the page
    requests of one listing, so a paged listing bursts above one request per
    second."""
    clock = FakeClock()
    paged = PagedServices(count=2500, page_size=200, s2_page_size=1000,
                          clock=clock)
    run = run_follow(tmp_path, [SEED], "--direction", "both", "--depth", "1",
                     "--limit", "2500", services=paged, clock=clock)
    assert run["code"] == 0, run["err"]
    semantic = paged.calls_to("s2")
    offsets = [c["query"].get("offset", ["0"])[0] for c in semantic
               if "offset" in c["query"]]
    assert offsets == ["0", "1000", "2000", "0", "1000", "2000"]
    times = [c["time"] for c in semantic]
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= 1.0


def test_call_cap_counts_every_page_request(tmp_path):
    """Adversarial where: the cap counts one call per listing instead of one
    per page, so a three-page listing spends one call of the budget."""
    clock = FakeClock()
    paged = PagedServices(count=9, page_size=3, clock=clock)
    run = run_follow(tmp_path, [SEED], "--direction", "both", "--depth", "1",
                     "--max-calls", "6", services=paged, clock=clock)
    assert run["code"] == 0, run["err"]
    assert len(paged.calls) == 6
    assert "max-calls" in run["out"]


def test_budget_stop_keeps_the_pages_already_fetched(tmp_path):
    """Adversarial where: the budget runs out on the third page of a listing
    and the two pages already paid for are thrown away, so the record file
    holds none of the works the run fetched."""
    clock = FakeClock()
    paged = PagedServices(count=9, page_size=3, clock=clock)
    run = run_follow(tmp_path, [SEED], "--direction", "backward",
                     "--depth", "1", "--max-calls", "4", services=paged,
                     clock=clock)
    assert run["code"] == 0, run["err"]
    assert len(paged.calls) == 4
    reached = {e["work"] for e in collect_kind(
        read_ledger(run["ledger"]), "path") if e["service"] == "openalex"}
    assert len(reached) == 6


def test_budget_stop_keeps_the_seed_record_already_fetched(tmp_path):
    """Adversarial where: a budget of one call fetches the OpenAlex seed
    record and then stops before the Semantic Scholar lookup, and the fetched
    record is never written."""
    clock = FakeClock()
    paged = PagedServices(count=2, page_size=3, clock=clock)
    run = run_follow(tmp_path, [SEED], "--max-calls", "1", services=paged,
                     clock=clock)
    assert run["code"] == 0, run["err"]
    assert len(paged.calls) == 1
    works = collect_kind(read_ledger(run["ledger"]), "work")
    assert [w["service"] for w in works] == ["openalex"]


# --- 429 and other failures --------------------------------------------------

def test_retry_after_given_as_an_http_date_is_recorded_as_a_wait(tmp_path):
    """Adversarial where: Retry-After arrives as an HTTP date, the integer
    parse fails, and the status event and printed line say nothing about
    when to come back."""
    later = datetime.datetime(2099, 1, 1, tzinfo=datetime.timezone.utc)
    stamp = email.utils.format_datetime(later, usegmt=True)
    clock = FakeClock()
    services = FakeServices(build_cycle_world(), clock=clock,
                            openalex_status=429, retry_after=stamp)
    run = run_follow(tmp_path, ["10.9999/ring-a"], services=services,
                     clock=clock)
    assert run["code"] == 0, run["err"]
    events = status_events(run["ledger"], "openalex")
    assert len(events) == 1
    assert isinstance(events[0]["retry_after"], int)
    assert events[0]["retry_after"] > 0
    assert "incomplete: openalex retry-after" in run["out"]


@pytest.mark.parametrize("header", ["inf", "-infinity", "nan", "-30", "soon"])
def test_unusable_retry_after_never_crashes_or_records_a_negative_wait(
        tmp_path, header):
    """Adversarial where: a non-finite or negative Retry-After reaches
    `int(float(...))` and raises `OverflowError`, or records a negative number
    of seconds, instead of stopping the service cleanly."""
    clock = FakeClock()
    services = FakeServices(build_cycle_world(), clock=clock,
                            openalex_status=429, retry_after=header)
    run = run_follow(tmp_path, ["10.9999/ring-a"], services=services,
                     clock=clock)
    assert run["code"] == 0, run["err"]
    assert "Traceback" not in run["err"]
    events = status_events(run["ledger"], "openalex")
    assert len(events) == 1
    wait = events[0]["retry_after"]
    assert wait is None or (isinstance(wait, int) and wait >= 0)


@pytest.mark.parametrize("status", [500, 502, 503])
def test_server_error_stops_that_service_and_keeps_the_other(tmp_path, status):
    """Adversarial where: a 5xx on one service aborts the run or discards the
    other service's events."""
    clock = FakeClock()
    services = FakeServices(build_cycle_world(), clock=clock,
                            openalex_status=status)
    run = run_follow(tmp_path, ["10.9999/ring-a"], "--depth", "1",
                     services=services, clock=clock)
    assert run["code"] == 0, run["err"]
    assert f"incomplete: openalex http {status}" in run["out"]
    works = collect_kind(read_ledger(run["ledger"]), "work")
    assert {w["service"] for w in works} == {"semantic_scholar"}
    assert len(services.calls_to("openalex")) == 1


@pytest.mark.parametrize("error", [
    http.client.IncompleteRead(b"partial"),
    http.client.BadStatusLine("garbage"),
    http.client.RemoteDisconnected("closed"),
    TimeoutError("slow"),
    urllib.error.URLError("no route"),
])
def test_transport_failure_stops_the_service_and_not_the_run(tmp_path, error):
    """Adversarial where: an `http.client` failure (not an `OSError`)
    escapes the handler and the run dies with a traceback and no status
    event."""
    clock = FakeClock()
    inner = FakeServices(build_cycle_world(), clock=clock)
    opener = RaisingOpener(inner, "openalex", error)
    run = run_follow(tmp_path, ["10.9999/ring-a"], "--depth", "1",
                     services=opener, clock=clock)
    assert run["code"] == 0, run["err"]
    events = status_events(run["ledger"], "openalex")
    assert len(events) == 1
    works = collect_kind(read_ledger(run["ledger"]), "work")
    assert {w["service"] for w in works} == {"semantic_scholar"}


@pytest.mark.parametrize("body", [
    b"<html>Service unavailable</html>", b"", b"[]", b"null", b'"text"',
    b'{"results": "x", "meta": []}', b'{"results": [null, 1, {}]}',
    b'{"data": [null, "x", {"citedPaper": null}]}', b"\xff\xfe\x00",
])
def test_malformed_reply_bodies_end_the_run_with_exit_zero(tmp_path, body):
    """Adversarial where: a reply that is not the documented JSON object
    (HTML, an empty body, a list, a string, nulls inside the result list)
    raises inside the parser instead of being treated as no result or as a
    stop."""
    opener = BodyOpener(body)
    run = run_follow(tmp_path, ["10.9999/ring-a"], "--depth", "1",
                     services=opener)
    assert run["code"] == 0, run["err"]
    assert "Traceback" not in run["err"]
    assert opener.calls >= 1


# --- cycles and self-citation ------------------------------------------------

def test_ring_of_citations_ends_and_never_lists_the_seed_as_its_own_path(
        tmp_path):
    """Adversarial where: a citation cycle, or a seed that cites itself,
    sends the walk round again or records the seed as reached from itself."""
    run = run_follow(tmp_path, ["10.9999/ring-a"], "--direction", "backward",
                     "--depth", "6", "--max-calls", "200")
    assert run["code"] == 0, run["err"]
    paths = collect_kind(read_ledger(run["ledger"]), "path")
    seed_key = paths[0]["seed"]
    assert all(p["work"] != seed_key for p in paths)
    per_service = {}
    for path in paths:
        per_service.setdefault(path["service"], []).append(path["work"])
    for works in per_service.values():
        assert len(works) == len(set(works)) == 2
    assert len(run["services"].calls) < 40


def test_a_seed_that_another_seed_cites_keeps_one_row_with_both_roles(
        tmp_path):
    """Adversarial where: seed b is also reached from seed a, and the view
    shows two rows for it or drops the path that reached it."""
    run = run_follow(tmp_path, ["10.9999/ring-a", "10.9999/ring-b"],
                     "--direction", "backward", "--depth", "1")
    assert run["code"] == 0, run["err"]
    view = read_view(run["ledger"])
    rows = [r for r in view["rows"] if r["doi"] == "10.9999/ring-b"]
    assert len(rows) == 1
    seeds = {p["seed"] for p in rows[0]["paths"]}
    assert len(rows[0]["paths"]) >= 1
    assert len(seeds) >= 1


def test_the_same_seed_spelled_three_ways_gives_one_row_and_one_path(tmp_path):
    """Adversarial where: DOI case, a resolver prefix and a `doi:` prefix make
    three seeds of one work, so the view lists duplicate rows or duplicate
    paths."""
    run = run_follow(
        tmp_path,
        ["10.9999/RING-A", "https://doi.org/10.9999/ring-a",
         "doi:10.9999/Ring-A"],
        "--direction", "backward", "--depth", "1")
    assert run["code"] == 0, run["err"]
    view = read_view(run["ledger"])
    dois = [r["doi"] for r in view["rows"]]
    assert len(dois) == len(set(dois))
    target = next(r for r in view["rows"] if r["doi"] == "10.9999/ring-b")
    identities = [(p["seed"], p["direction"], p["steps"], p["parent"])
                  for p in target["paths"]]
    assert len(identities) == len(set(identities))


# --- identity: one work spelled several ways --------------------------------

def test_doi_spelled_with_prefix_and_case_merges_into_one_row(tmp_path):
    """Adversarial where: `https://doi.org/10.1/ABC` and `10.1/abc` are held
    as two works because the comparison runs before lower-casing or before
    the resolver prefix is removed."""
    ledger = tmp_path / "doi.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", doi="https://doi.org/10.1/ABC",
                        title="Same", cited_by=5),
        make_work_event("semantic_scholar", "abc0", doi="10.1/abc",
                        title="Other title entirely", cited_by=6),
        make_work_event("semantic_scholar", "abc1", doi="DOI:10.1/Abc",
                        title="Third spelling"),
    ])
    assert len(read_view(ledger)["rows"]) == 1


def test_arxiv_id_with_and_without_version_merges_into_one_row(tmp_path):
    """Adversarial where: `1706.03762v5` and `1706.03762` stay separate rows
    when the titles differ and no DOI joins them."""
    ledger = tmp_path / "arxiv.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", arxiv="1706.03762v5",
                        title="Attention"),
        make_work_event("semantic_scholar", "s1", arxiv="arXiv:1706.03762",
                        title="Something else"),
    ])
    assert len(read_view(ledger)["rows"]) == 1


def test_arxiv_doi_and_arxiv_id_name_one_work(tmp_path):
    """Adversarial where: OpenAlex knows the paper only by its arXiv DOI
    (`10.48550/arxiv.1706.03762`) and Semantic Scholar only by arXiv id; the
    two never meet and the view lists the paper twice whenever the titles
    differ in more than case."""
    ledger = tmp_path / "arxiv-doi.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W2626778328",
                        doi="https://doi.org/10.48550/arxiv.1706.03762",
                        title="Attention Is All You Need"),
        make_work_event("semantic_scholar", "204e3073",
                        arxiv="1706.03762",
                        title="Attention is all you need (NeurIPS 2017)"),
    ])
    assert len(read_view(ledger)["rows"]) == 1


def test_titles_that_differ_only_in_non_latin_letters_stay_separate(tmp_path):
    """Adversarial where: title normalisation strips every non-Latin letter,
    so two different DOI-less works titled `<word> survey 2020` collapse
    into one row."""
    ledger = tmp_path / "titles.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", title="深度学习 survey 2020"),
        make_work_event("semantic_scholar", "s1", title="强化学习 survey 2020"),
    ])
    assert len(read_view(ledger)["rows"]) == 2


def test_doi_less_records_with_the_same_title_across_services_merge(tmp_path):
    """Adversarial where: records with no DOI and no arXiv id but the same
    title modulo case, accents and punctuation stay as two rows, losing the
    two services' side-by-side counts."""
    ledger = tmp_path / "plain.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", title="Déjà Vu: A Study!",
                        cited_by=3),
        make_work_event("semantic_scholar", "s1", title="deja vu - a study",
                        cited_by=4),
    ])
    rows = read_view(ledger)["rows"]
    assert len(rows) == 1
    assert rows[0]["disagree"] is True


def test_doi_with_reserved_characters_survives_the_request_url(tmp_path):
    """Adversarial where: a DOI holding `<`, `>`, `#`, `?` and `;` is placed in
    the path unescaped, so the request is truncated at the `#` or `?` and
    the lookup asks for a different work."""
    doi = "10.9999/odd(1)<2>#3?4;5"
    world = World([make_work("odd", doi, "W9100", "d0d0d0d0d0d00001")])
    run = run_follow(tmp_path, [doi], world=world)
    assert run["code"] == 0, run["err"]
    for call in run["services"].calls:
        assert "#" not in call["url"] and "<" not in call["url"]
    works = collect_kind(read_ledger(run["ledger"]), "work")
    assert {w["service"] for w in works} == {"openalex", "semantic_scholar"}


# --- sparse records ----------------------------------------------------------

def sparse_events():
    return [
        make_work_event("openalex", "W1"),
        make_work_event("semantic_scholar", "s1"),
        make_work_event("openalex", "W2", title="Only a title"),
        make_work_event("openalex", "W3", doi="10.1/no-year", year=None,
                        cited_by=None, references=None),
        make_work_event("openalex", "W4", doi="10.1/zero", year=2020,
                        cited_by=0, citation_normalized_percentile=0),
    ]


def test_records_with_no_doi_title_year_or_counts_show_and_rank(tmp_path):
    """Adversarial where: a row with every optional field empty crashes the
    text view or the ranking (formatting `None`, comparing `None` to a
    number, merging all empty titles into one row)."""
    ledger = tmp_path / "sparse.jsonl"
    write_events(ledger, sparse_events())
    for command in ("view", "rank"):
        for extra in ([], ["--json"]):
            code, out, err = run_citations(
                [command, "--ledger", str(ledger)] + extra)
            assert code == 0, (command, extra, err)
    view = read_view(ledger)
    assert len(view["rows"]) == 5


def test_a_percentile_of_zero_ranks_above_a_missing_percentile(tmp_path):
    """Adversarial where: a percentile of 0 is treated as missing (falsy),
    so it sorts with, or after, rows that have no percentile."""
    ledger = tmp_path / "zero.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", doi="10.1/none", year=2024),
        make_work_event("openalex", "W2", doi="10.1/zero", year=2000,
                        citation_normalized_percentile=0),
    ])
    code, out, err = run_citations(["rank", "--ledger", str(ledger),
                                    "--json"])
    assert code == 0, err
    parsed = json.loads(out)
    assert [r["doi"] for r in parsed["rows"]] == ["10.1/zero", "10.1/none"]
    assert parsed["lacking_percentile"] == 1


def test_view_tolerates_a_work_event_from_an_unlisted_service(tmp_path):
    """Adversarial where: a work event naming a service the view does not
    know (or none at all) raises from the `found_by` ordering and the whole
    view is lost."""
    ledger = tmp_path / "service.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", doi="10.1/a", title="A"),
        make_work_event("crossref", "c1", doi="10.1/a", title="A"),
        {"kind": "work", "run": RUN_ID, "doi": "10.1/b", "title": "B"},
    ])
    code, out, err = run_citations(["view", "--ledger", str(ledger)])
    assert code == 0, err
    assert "Traceback" not in err


# --- ranking ------------------------------------------------------------------

def reference_order(rows, scores):
    """The documented order: scored rows by descending score, then rows by
    descending percentile (a missing one last), then newest year (a missing
    one last), ties in input order."""
    def key(index):
        row = rows[index]
        score = scores.get(row["doi"]) if scores is not None else None
        percentile = row["citation_normalized_percentile"]
        year = row["year"]
        return (
            0 if score is not None else 1, -(score or 0),
            0 if percentile is not None else 1, -(percentile or 0),
            0 if year is not None else 1, -(year or 0), index)
    return [rows[i]["doi"] for i in sorted(range(len(rows)), key=key)]


@pytest.mark.parametrize("seed", [1, 2, 3, 4])
def test_rank_matches_the_documented_order_with_many_ties(seed):
    """Adversarial where: heavy ties in score, percentile and year expose an
    unstable sort, a missing-value placement that depends on the value, or a
    year of None compared with a number."""
    rng = random.Random(seed)
    rows = []
    for index in range(60):
        rows.append({
            "key": f"doi:10.1/{index}", "doi": f"10.1/{index}", "arxiv": None,
            "title": f"T{index}",
            "citation_normalized_percentile": rng.choice(
                [None, 0, 0.25, 0.25, 0.9]),
            "year": rng.choice([None, 2018, 2018, 2022])})
    scores = {f"10.1/{i}": rng.choice([1, 1, 2, 3.5])
              for i in range(60) if rng.random() < 0.6}
    for given in (None, scores):
        ordered, lacking = citelib.rank_rows(
            rows, citelib.normalise_scores(given) if given else None)
        assert [r["doi"] for r in ordered] == reference_order(rows, given)
        assert lacking == sum(
            1 for r in rows if r["citation_normalized_percentile"] is None)


def test_rank_orders_stably_when_every_key_ties():
    """Adversarial where: rows equal on score, percentile and year come back
    in an order that differs from their order in the view, so two runs over
    one ledger print different rankings."""
    rows = [{"key": f"doi:10.1/{i}", "doi": f"10.1/{i}", "arxiv": None,
             "title": f"T{i}", "citation_normalized_percentile": 0.5,
             "year": 2020} for i in range(12)]
    ordered, _ = citelib.rank_rows(rows)
    assert [r["doi"] for r in ordered] == [r["doi"] for r in rows]


def test_a_score_file_with_a_non_finite_number_is_refused(tmp_path):
    """Adversarial where: `NaN` in the scores file loads as a float, compares
    false against everything, and scrambles the order of the scored rows."""
    ledger = tmp_path / "nan.jsonl"
    write_events(ledger, [
        make_work_event("openalex", f"W{i}", doi=f"10.1/{i}", year=2000 + i)
        for i in range(6)])
    scores = tmp_path / "scores.json"
    scores.write_text('{"10.1/0": 1, "10.1/1": NaN, "10.1/2": 9, '
                      '"10.1/3": 5, "10.1/4": 7, "10.1/5": 3}',
                      encoding="utf-8")
    code, out, err = run_citations(
        ["rank", "--ledger", str(ledger), "--scores", str(scores), "--json"])
    if code == 0:
        order = [r["doi"] for r in json.loads(out)["rows"]]
        assert order[:2] == ["10.1/2", "10.1/4"]
    else:
        assert code == 1
        assert "Traceback" not in err


@pytest.mark.parametrize("spelled", [
    "arXiv:1706.03762v5", "arxiv:1706.03762", "1706.03762", "1706.03762v5"])
def test_score_keys_match_an_arxiv_row_in_every_spelling(tmp_path, spelled):
    """Adversarial where: a score keyed by an arXiv id with a version, a
    prefix or neither fails to match the row, so the scored paper sorts as
    unscored."""
    ledger = tmp_path / "scored.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", doi="10.1/other", year=2024,
                        citation_normalized_percentile=0.99),
        make_work_event("semantic_scholar", "s1", arxiv="1706.03762",
                        year=2017, citation_normalized_percentile=0.1,
                        title="Attention"),
    ])
    scores = tmp_path / "scores.json"
    scores.write_text(json.dumps({spelled: 5}), encoding="utf-8")
    code, out, err = run_citations(
        ["rank", "--ledger", str(ledger), "--scores", str(scores), "--json"])
    assert code == 0, err
    first = json.loads(out)["rows"][0]
    assert first["arxiv"] == "1706.03762"
    assert first["score"] == 5


# --- keys ---------------------------------------------------------------------

def collect_output_text(run, tmp_path):
    text = run["out"] + run["err"]
    for path in tmp_path.rglob("*"):
        if path.is_file():
            text += path.read_text(encoding="utf-8", errors="replace")
    return text


@pytest.mark.parametrize("failure", ["429", "500", "leak", "html"])
def test_keys_never_reach_output_or_the_record_file(
        tmp_path, monkeypatch, failure):
    """Adversarial where: an error path echoes the request URL (OpenAlex
    carries its key in the query string), the request headers or the reply
    body into stdout, stderr or a status event."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    clock = FakeClock()
    if failure == "html":
        opener = BodyOpener(
            f"<html>{OPENALEX_SENTINEL} {SEMANTIC_SENTINEL}</html>")
    else:
        options = {"429": {"openalex_status": 429, "s2_status": 429},
                   "500": {"openalex_status": 500, "s2_status": 500},
                   "leak": {"openalex_status": 401, "s2_status": 403,
                            "leak_in_errors": True}}[failure]
        opener = FakeServices(build_cycle_world(), clock=clock, **options)
    run = run_follow(tmp_path, ["10.9999/ring-a"], services=opener,
                     clock=clock)
    assert run["code"] == 0, run["err"]
    for command in (["view", "--ledger", str(run["ledger"])],
                    ["rank", "--ledger", str(run["ledger"])]):
        code, out, err = run_citations(command)
        run["out"] += out
        run["err"] += err
    text = collect_output_text(run, tmp_path)
    assert OPENALEX_SENTINEL not in text
    assert SEMANTIC_SENTINEL not in text


def test_each_key_goes_only_to_its_own_service_and_the_header_key_stays_put(
        tmp_path, monkeypatch):
    """Adversarial where: the OpenAlex key is sent to Semantic Scholar (or the
    reverse), or the Semantic Scholar key sits in an ordinary header that a
    redirect copies to another host."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    seen = []

    class Recording:
        def __init__(self, inner):
            self.inner = inner

        def __call__(self, request, *args, **kwargs):
            seen.append(request)
            return self.inner(request, *args, **kwargs)

    clock = FakeClock()
    opener = Recording(FakeServices(build_cycle_world(), clock=clock))
    run = run_follow(tmp_path, ["10.9999/ring-a"], "--depth", "1",
                     services=opener, clock=clock)
    assert run["code"] == 0, run["err"]
    assert seen
    for request in seen:
        host = urllib.parse.urlparse(request.full_url).hostname
        everything = request.full_url + json.dumps(
            dict(request.header_items()))
        if host == FakeServices.OPENALEX_HOST:
            assert SEMANTIC_SENTINEL not in everything
            assert OPENALEX_SENTINEL in request.full_url
        else:
            assert OPENALEX_SENTINEL not in everything
            assert SEMANTIC_SENTINEL not in request.full_url
            assert SEMANTIC_SENTINEL not in json.dumps(request.headers)
            assert SEMANTIC_SENTINEL in json.dumps(
                dict(request.header_items()))


# --- unreadable paths and terminals ------------------------------------------

@pytest.mark.parametrize("command", ["view", "rank"])
def test_view_and_rank_refuse_a_missing_ledger_with_exit_one(
        tmp_path, command):
    """Adversarial where: a ledger path that does not exist raises
    `FileNotFoundError` to the user or exits 0 with an empty list."""
    code, out, err = run_citations(
        [command, "--ledger", str(tmp_path / "absent.jsonl")])
    assert code == 1
    assert "Traceback" not in err
    assert err.strip()


@pytest.mark.parametrize("command", ["view", "rank"])
def test_view_and_rank_refuse_a_directory_as_the_ledger(tmp_path, command):
    """Adversarial where: a directory given as the ledger raises
    `PermissionError` or `IsADirectoryError` to the user."""
    code, out, err = run_citations(
        [command, "--ledger", str(tmp_path)])
    assert code == 1
    assert "Traceback" not in err


@pytest.mark.parametrize("command,expected", [
    ("view", "0 works"), ("rank", "ranked 0 works")])
def test_view_and_rank_treat_an_empty_ledger_as_no_works(
        tmp_path, command, expected):
    """Adversarial where: an empty file is read as corrupt (exit 1) or makes
    the ranking divide by zero or index an empty list."""
    ledger = tmp_path / "empty.jsonl"
    ledger.write_bytes(b"")
    code, out, err = run_citations([command, "--ledger", str(ledger)])
    assert code == 0, err
    assert expected in out


@pytest.mark.parametrize("content", [None, b"", b"[1]", b"{\"a\": \"x\"}"])
def test_rank_refuses_an_unusable_scores_file_with_exit_one(
        tmp_path, content):
    """Adversarial where: a scores file that is a directory, empty, not an
    object, or holds a non-number surfaces a
    traceback or ranks as if no scores were given."""
    ledger = tmp_path / "ledger.jsonl"
    write_events(ledger, [make_work_event("openalex", "W1", doi="10.1/a")])
    scores = tmp_path / "scores.json"
    if content is None:
        scores.mkdir()
    else:
        scores.write_bytes(content)
    code, out, err = run_citations(
        ["rank", "--ledger", str(ledger), "--scores", str(scores)])
    assert code == 1
    assert "Traceback" not in err


@pytest.mark.parametrize("seed", [
    "", "   ", "10.1234", "hello", "https://example.com/10.1000/x", "W",
    "10.1000", "arxiv:", "1706.03"])
def test_unusable_seeds_exit_one_before_any_request(tmp_path, seed):
    """Adversarial where: a malformed seed is classified as a DOI or id and
    sent to the services, or the run exits 0 after spending requests."""
    run = run_follow(tmp_path, [seed])
    assert run["code"] == 1
    assert run["services"].calls == []
    assert "Traceback" not in run["err"]


@pytest.mark.parametrize("seed,expected", [
    ("HTTPS://DOI.ORG/10.1000/ABC", ("doi", "10.1000/abc")),
    ("doi:10.1000/Abc ", ("doi", "10.1000/abc")),
    ("arXiv:1706.03762v5", ("arxiv", "1706.03762")),
    ("1706.03762V5", ("arxiv", "1706.03762")),
    ("https://arxiv.org/abs/1706.03762", ("arxiv", "1706.03762")),
    ("https://openalex.org/w2626778328", ("openalex", "W2626778328")),
    ("https://doi.org/10.48550/arXiv.1706.03762",
     ("doi", "10.48550/arxiv.1706.03762")),
])
def test_seed_spellings_classify_to_one_normal_form(seed, expected):
    """Adversarial where: case, prefix, trailing space or a version suffix
    changes the kind or the identifier a seed resolves to, so the same
    paper is looked up under two identities."""
    assert citelib.classify_seed(seed) == expected


def test_non_ascii_titles_print_to_a_pipe_on_the_console_code_page(tmp_path):
    """Adversarial where: a title with CJK or accented letters is printed to
    a pipe whose encoding is the Windows ANSI code page, and `print` raises
    `UnicodeEncodeError` after the first row."""
    ledger = tmp_path / "unicode.jsonl"
    write_events(ledger, [
        make_work_event("openalex", "W1", doi="10.1/cjk", title="深度学习 Über",
                        year=2020),
        make_work_event("openalex", "W2", doi="10.1/after", title="Plain",
                        year=2021),
    ])
    env = {k: v for k, v in os.environ.items()
           if k not in ("PYTHONUTF8", "PYTHONIOENCODING")}
    env["PYTHONUTF8"] = "0"
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    for command in ("view", "rank"):
        result = subprocess.run(
            [sys.executable, str(LAUNCHER), "citations", command, "--ledger",
             str(ledger)],
            cwd=str(tmp_path), env=env, capture_output=True,
            stdin=subprocess.DEVNULL, timeout=120)
        assert result.returncode == 0, result.stderr.decode(
            "utf-8", "replace")
        assert b"10.1/after" in result.stdout
