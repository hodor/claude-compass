"""Citation following over OpenAlex and Semantic Scholar.

`follow` walks a seed's references (backward) and citing works (forward) on
both services and appends what each service says to an append-only JSON Lines
ledger. Three kinds of event are written:

- `work`: one service's record of one work (ids, year, venue, type, `cited_by`
  and `references` counts, OpenAlex's `citation_normalized_percentile` and
  `fwci` where returned).
- `path`: how a work was reached (`work`, `seed`, `direction`, `steps`,
  `parent`, `service`, `date`).
- `status`: a service stopped answering (`incomplete`, `service`,
  `retry_after`).

Every event carries the `run` that wrote it. `build_view` derives one row per
work from the events, merging the two services' records of one work by DOI,
then arXiv id, then normalised title. `rank_rows` orders those rows by
relevance score, then OpenAlex's normalised percentile, then year; a raw
citation count never decides an order.

`find_similar` finds, for one seed, the works related to it by four
relationships: direct citation, bibliographic coupling, co-citation and text
similarity. Candidates join the ledger as `work` events and `path` events
whose `direction` is `backward`, `forward`, `coupling`, `cocitation` or
`text`.

Keys come from the environment through `sourceslib.api_key` and go only into
the request. No exception text and no request URL is written to the ledger or
printed. Tests inject the opener and the clock; a call made through them
never touches the network.
"""

import datetime
import email.utils
import http.client
import json
import math
import os
import re
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request

import sourceslib

try:
    import msvcrt
except ImportError:
    msvcrt = None
try:
    import fcntl
except ImportError:
    fcntl = None

OPENALEX = "openalex"
SEMANTIC = "semantic_scholar"
SERVICES = (OPENALEX, SEMANTIC)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"

DIRECTIONS = ("backward", "forward", "both")
DEFAULT_LIMIT = 25
DEFAULT_MAX_CALLS = 200
SEMANTIC_INTERVAL = 1.0
START_SET = (5, 10)

OPENALEX_ROOT = "https://api.openalex.org/works"
SEMANTIC_ROOT = "https://api.semanticscholar.org/graph/v1/paper"
SEMANTIC_RECOMMEND_ROOT = (
    "https://api.semanticscholar.org/recommendations/v1/papers/forpaper")
OPENALEX_PAGE_MAX = 200
SEMANTIC_PAGE_MAX = 1000
OPENALEX_FIELDS = ",".join((
    "id", "doi", "title", "display_name", "publication_year", "type",
    "cited_by_count", "referenced_works_count", "primary_location",
    "citation_normalized_percentile", "fwci"))
SEMANTIC_FIELDS = ",".join((
    "paperId", "externalIds", "title", "year", "venue", "publicationTypes",
    "citationCount", "referenceCount"))

_DOI_PREFIXES = ("https://doi.org/", "http://doi.org/",
                 "https://dx.doi.org/", "http://dx.doi.org/", "doi:")
_ARXIV_PREFIXES = ("https://arxiv.org/abs/", "http://arxiv.org/abs/",
                   "arxiv.org/abs/", "arxiv:")


class BudgetExhausted(Exception):
    """The run's `--max-calls` is spent. `partial` holds what the interrupted
    step had already fetched: a `{service: record}` dict for a seed lookup, a
    list of records for a listing."""

    def __init__(self, partial=None):
        super().__init__()
        self.partial = partial


class SeedError(ValueError):
    """A seed is not a DOI, arXiv id, OpenAlex id or Semantic Scholar id."""


# --- identifiers -----------------------------------------------------------

def normalise_doi(value):
    """A DOI in lower case with no resolver prefix; `""` when absent."""
    text = (value or "").strip().lower() if isinstance(value, str) else ""
    for prefix in _DOI_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):]
    return text.strip()


def normalise_arxiv(value):
    """An arXiv id in lower case with no prefix and no version suffix."""
    text = (value or "").strip().lower() if isinstance(value, str) else ""
    for prefix in _ARXIV_PREFIXES:
        if text.startswith(prefix):
            text = text[len(prefix):]
    return re.sub(r"v\d+$", "", text).strip()


def normalise_title(value):
    """A title lower-cased, with accents removed from Latin letters, reduced
    to letters and digits of any script with single spaces, and without a
    trailing arXiv version token (`v2`)."""
    kept, base = [], ""
    for ch in unicodedata.normalize("NFKD", value or ""):
        if unicodedata.combining(ch) and base.isascii():
            continue
        if not unicodedata.combining(ch):
            base = ch
        kept.append(ch)
    text = re.sub(r"[\W_]+", " ", "".join(kept).lower()).strip()
    return re.sub(r"\s+v\d+$", "", text)


_ARXIV_DOI_PREFIX = "10.48550/arxiv."


def extract_arxiv_from_doi(doi):
    """The arXiv id an arXiv-issued DOI (`10.48550/arXiv.<id>`) names; `""`
    for any other DOI."""
    text = normalise_doi(doi)
    if text.startswith(_ARXIV_DOI_PREFIX):
        return normalise_arxiv(text[len(_ARXIV_DOI_PREFIX):])
    return ""


_ARXIV_ID = re.compile(r"^\d{4}\.\d{4,5}(v\d+)?$")
_OPENALEX_ID = re.compile(r"^w\d+$", re.I)
_SEMANTIC_ID = re.compile(r"^[0-9a-f]{16,40}$", re.I)


def classify_seed(value):
    """`(kind, identifier)` for a seed: kind is `doi`, `arxiv`, `openalex` or
    `semantic`. Raises `SeedError` for anything else."""
    text = (value or "").strip()
    lowered = text.lower()
    if lowered.startswith("https://openalex.org/") or \
            lowered.startswith("http://openalex.org/"):
        text = text.rstrip("/").rsplit("/", 1)[-1]
        lowered = text.lower()
    if _OPENALEX_ID.match(text):
        return "openalex", text.upper()
    if lowered.startswith(_ARXIV_PREFIXES) or _ARXIV_ID.match(lowered):
        arxiv = normalise_arxiv(text)
        if arxiv:
            return "arxiv", arxiv
    doi = normalise_doi(text)
    if doi.startswith("10.") and "/" in doi:
        return "doi", doi
    if _SEMANTIC_ID.match(text):
        return "semantic", lowered
    raise SeedError(f"not a DOI, arXiv id, OpenAlex id or Semantic Scholar "
                    f"id: {value!r}")


def record_key(rec):
    """The key of a service record: its DOI, else arXiv id, else normalised
    title, else the service's own id."""
    if rec.get("doi"):
        return "doi:" + rec["doi"]
    if rec.get("arxiv"):
        return "arxiv:" + rec["arxiv"]
    title = normalise_title(rec.get("title"))
    if title:
        return "title:" + title
    return f"{rec.get('service')}:{rec.get('id')}"


# --- service replies -------------------------------------------------------

def _short_openalex_id(value):
    if not isinstance(value, str) or not value:
        return ""
    return value.rstrip("/").rsplit("/", 1)[-1]


def parse_openalex(obj):
    """A record from one OpenAlex work object; `None` when it has no id."""
    if not isinstance(obj, dict):
        return None
    short = _short_openalex_id(obj.get("id"))
    if not short:
        return None
    percentile = obj.get("citation_normalized_percentile")
    value = percentile.get("value") if isinstance(percentile, dict) else None
    location = obj.get("primary_location") or {}
    source = location.get("source") or {} if isinstance(location, dict) else {}
    references = obj.get("referenced_works_count")
    if references is None and isinstance(obj.get("referenced_works"), list):
        references = len(obj["referenced_works"])
    return {
        "service": OPENALEX, "id": short,
        "doi": normalise_doi(obj.get("doi")), "arxiv": "",
        "title": obj.get("display_name") or obj.get("title") or "",
        "year": obj.get("publication_year"),
        "venue": source.get("display_name") or "",
        "type": obj.get("type") or "",
        "cited_by": obj.get("cited_by_count"), "references": references,
        "citation_normalized_percentile": value, "fwci": obj.get("fwci"),
    }


def parse_semantic(obj):
    """A record from one Semantic Scholar paper object; `None` without id."""
    if not isinstance(obj, dict) or not obj.get("paperId"):
        return None
    external = obj.get("externalIds") or {}
    kinds = obj.get("publicationTypes") or []
    return {
        "service": SEMANTIC, "id": obj["paperId"],
        "doi": normalise_doi(external.get("DOI")),
        "arxiv": normalise_arxiv(external.get("ArXiv")),
        "title": obj.get("title") or "", "year": obj.get("year"),
        "venue": obj.get("venue") or "",
        "type": kinds[0] if kinds else "",
        "cited_by": obj.get("citationCount"),
        "references": obj.get("referenceCount"),
        "citation_normalized_percentile": None, "fwci": None,
    }


# --- service client --------------------------------------------------------

def parse_retry_after(header, now=None):
    """Whole seconds to wait from a `Retry-After` value, given as a number of
    seconds or an HTTP date; `None` when the value is absent, unreadable,
    not finite, negative or a date already past."""
    if not isinstance(header, str) or not header.strip():
        return None
    text = header.strip()
    try:
        seconds = float(text)
    except ValueError:
        try:
            moment = email.utils.parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError, OverflowError):
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=datetime.timezone.utc)
        now = now or datetime.datetime.now(datetime.timezone.utc)
        try:
            seconds = math.ceil((moment - now).total_seconds())
        except OverflowError:
            return None
    if not math.isfinite(seconds) or seconds < 0:
        return None
    return int(seconds)


def _default_opener(request):
    return urllib.request.urlopen(request, timeout=30)


class Client:
    """Budgeted, paced access to the two services.

    `opener(request)` returns a context-manager response; `clock` offers
    `monotonic()` and `sleep(seconds)`. A 429, another HTTP failure (404
    aside) or a network failure stops that service for the rest of the run
    and calls `on_incomplete(service, retry_after, http_status, error)`; the
    other service goes on. Nothing is retried. Semantic Scholar requests are
    spaced at least `SEMANTIC_INTERVAL` seconds apart. `BudgetExhausted`
    rises before the request that would pass `max_calls`.
    """

    def __init__(self, opener=None, clock=None, max_calls=DEFAULT_MAX_CALLS,
                 on_incomplete=None):
        self.opener = opener or _default_opener
        self.clock = clock or time
        self.max_calls = max_calls
        self.on_incomplete = on_incomplete or (lambda *a, **k: None)
        self.calls = 0
        self.stopped = set()
        self._last_semantic = None
        self._neighbors = {}

    # -- transport

    def _json(self, service, request):
        if service in self.stopped:
            return None
        if self.calls >= self.max_calls:
            raise BudgetExhausted()
        if service == SEMANTIC and self._last_semantic is not None:
            wait = SEMANTIC_INTERVAL - (
                self.clock.monotonic() - self._last_semantic)
            if wait > 0:
                self.clock.sleep(wait)
        self.calls += 1
        if service == SEMANTIC:
            self._last_semantic = self.clock.monotonic()
        try:
            with self.opener(request) as response:
                raw = response.read()
            return json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            retry = None
            if exc.code == 429:
                header = exc.headers.get("Retry-After") if exc.headers else None
                retry = parse_retry_after(header)
            return self._stop(service, retry, exc.code, None)
        except ValueError:
            return self._stop(service, None, None, "UnreadableReply")
        except (OSError, TimeoutError, http.client.HTTPException) as exc:
            return self._stop(service, None, None, type(exc).__name__)

    def _stop(self, service, retry_after, http_status, error):
        self.stopped.add(service)
        self.on_incomplete(service, retry_after, http_status, error)
        return None

    # -- requests

    def _openalex_request(self, path, params):
        params = dict(params)
        key = sourceslib.api_key(OPENALEX_ENV)
        if key:
            params["api_key"] = key
        return sourceslib._get_request(OPENALEX_ROOT + path, params=params)

    def _semantic_request(self, path, params):
        key = sourceslib.api_key(SEMANTIC_ENV)
        private = {"x-api-key": key} if key else None
        return sourceslib._get_request(
            SEMANTIC_ROOT + path, params=params, private_headers=private)

    # -- lookups

    def lookup(self, service, ident):
        """The service's record of one work, or `None`."""
        quoted = urllib.parse.quote(ident, safe=":/.")
        if service == OPENALEX:
            request = self._openalex_request(
                "/" + quoted, {"select": OPENALEX_FIELDS})
            return parse_openalex(self._json(OPENALEX, request))
        request = self._semantic_request(
            "/" + quoted, {"fields": SEMANTIC_FIELDS})
        return parse_semantic(self._json(SEMANTIC, request))

    def neighbors(self, service, rec, direction, limit):
        """Up to `limit` records the work cites (`backward`) or is cited by
        (`forward`) on `service`; one fetch per work and direction."""
        cache_key = (service, rec["id"], direction)
        if cache_key not in self._neighbors:
            fetch = (self._openalex_neighbors if service == OPENALEX
                     else self._semantic_neighbors)
            found = []
            try:
                fetch(rec, direction, limit, found)
            except BudgetExhausted as exc:
                exc.partial = found[:limit]
                raise
            self._neighbors[cache_key] = found[:limit]
        return self._neighbors[cache_key]

    # -- text similarity

    def recommendations(self, rec, limit):
        """Semantic Scholar's recommended works for one of its records, in
        the order the service lists them; the reply carries no similarity
        strength."""
        key = sourceslib.api_key(SEMANTIC_ENV)
        private = {"x-api-key": key} if key else None
        request = sourceslib._get_request(
            SEMANTIC_RECOMMEND_ROOT + "/" + urllib.parse.quote(
                rec["id"], safe=""),
            params={"fields": SEMANTIC_FIELDS, "limit": str(limit)},
            private_headers=private)
        body = self._json(SEMANTIC, request)
        items = body.get("recommendedPapers") if isinstance(body, dict) else None
        found = [r for r in map(parse_semantic, items or []) if r]
        return found[:limit]

    def related_works(self, rec, limit):
        """OpenAlex's `related_works` of one of its records, in the order the
        service lists them, as full records (one call for the list, one for
        the records)."""
        request = self._openalex_request(
            "/" + urllib.parse.quote(rec["id"], safe=""),
            {"select": "id,related_works"})
        body = self._json(OPENALEX, request)
        urls = body.get("related_works") if isinstance(body, dict) else None
        ids = [_short_openalex_id(u) for u in urls or []
               if isinstance(u, str)]
        ids = [i for i in ids if i][:limit]
        if not ids:
            return []
        request = self._openalex_request("", {
            "filter": "openalex:" + "|".join(ids),
            "per-page": str(min(len(ids), OPENALEX_PAGE_MAX)),
            "select": OPENALEX_FIELDS})
        body = self._json(OPENALEX, request)
        results = body.get("results") if isinstance(body, dict) else None
        by_id = {r["id"]: r for r in map(parse_openalex, results or []) if r}
        return [by_id[i] for i in ids if i in by_id]

    def _openalex_neighbors(self, rec, direction, limit, found):
        relation = "cited_by" if direction == "backward" else "cites"
        cursor = "*"
        while len(found) < limit:
            request = self._openalex_request("", {
                "filter": f"{relation}:{rec['id']}",
                "per-page": str(min(limit - len(found), OPENALEX_PAGE_MAX)),
                "cursor": cursor, "select": OPENALEX_FIELDS})
            body = self._json(OPENALEX, request)
            if not isinstance(body, dict):
                break
            page = [r for r in map(parse_openalex, body.get("results") or [])
                    if r]
            found.extend(page)
            meta = body.get("meta")
            cursor = meta.get("next_cursor") if isinstance(meta, dict) else None
            if not page or not cursor:
                break

    def _semantic_neighbors(self, rec, direction, limit, found):
        suffix, wrapper = (("references", "citedPaper")
                           if direction == "backward"
                           else ("citations", "citingPaper"))
        path = "/" + urllib.parse.quote(rec["id"], safe="") + "/" + suffix
        offset = 0
        while len(found) < limit:
            size = min(limit - len(found), SEMANTIC_PAGE_MAX)
            request = self._semantic_request(path, {
                "fields": SEMANTIC_FIELDS, "limit": str(size),
                "offset": str(offset)})
            body = self._json(SEMANTIC, request)
            data = body.get("data") if isinstance(body, dict) else None
            if not isinstance(data, list):
                break
            for item in data:
                parsed = parse_semantic(
                    item.get(wrapper) if isinstance(item, dict) else None)
                if parsed:
                    found.append(parsed)
            following = body.get("next")
            if isinstance(following, int) and not isinstance(following, bool):
                if following <= offset:
                    break
                offset = following
            elif data and len(data) == size:
                offset += len(data)
            else:
                break


def _service_ident(service, kind, value):
    """The identifier string `service` accepts for a seed of `kind`, or
    `None` when the service cannot take that kind directly."""
    if service == OPENALEX:
        if kind == "doi":
            return "doi:" + value
        if kind == "arxiv":
            return "doi:10.48550/arXiv." + value
        if kind == "openalex":
            return value
        return None
    if kind == "doi":
        return "DOI:" + value
    if kind == "arxiv":
        return "ARXIV:" + value
    if kind == "semantic":
        return value
    return None


def resolve_seed(client, kind, value):
    """`{service: record}` for a seed on both services. A seed in one
    service's own id form is asked there first; the other service is then
    asked by the DOI or arXiv id the first record carries."""
    records = {}
    try:
        for service in SERVICES:
            ident = _service_ident(service, kind, value)
            if ident is not None:
                rec = client.lookup(service, ident)
                if rec:
                    records[service] = rec
        known = next(iter(records.values()), None)
        for service in SERVICES:
            if service in records or known is None:
                continue
            if _service_ident(service, kind, value) is not None:
                continue
            if known["doi"]:
                ident = _service_ident(service, "doi", known["doi"])
            elif known["arxiv"]:
                ident = _service_ident(service, "arxiv", known["arxiv"])
            else:
                continue
            rec = client.lookup(service, ident)
            if rec:
                records[service] = rec
    except BudgetExhausted as exc:
        exc.partial = records
        raise
    return records


# --- ledger ----------------------------------------------------------------

def utc_stamp():
    return datetime.datetime.now(datetime.timezone.utc).strftime(
        "%Y-%m-%dT%H:%M:%S.%fZ")


_LOCK_OFFSET = 1 << 40


def _lock_region(fd):
    """Take the cross-process write lock: an exclusive byte-range lock on
    one byte far beyond the end of the file, which no reader or writer
    touches. Waits until the lock is free."""
    os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
    while True:
        try:
            if msvcrt is not None:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                fcntl.lockf(fd, fcntl.LOCK_EX | fcntl.LOCK_NB, 1,
                            _LOCK_OFFSET, os.SEEK_SET)
            return
        except OSError:
            time.sleep(0.002)


def _unlock_region(fd):
    os.lseek(fd, _LOCK_OFFSET, os.SEEK_SET)
    if msvcrt is not None:
        msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
    else:
        fcntl.lockf(fd, fcntl.LOCK_UN, 1, _LOCK_OFFSET, os.SEEK_SET)


class Ledger:
    """Append-only JSON Lines file. Opening creates it and, when the last
    line has no newline, ends that line first so no line is glued. Each
    event is written as one whole line while holding a byte-range lock on the
    file, so processes appending to one ledger never interleave their
    lines."""

    def __init__(self, path):
        self.path = path
        parent = os.path.dirname(os.path.abspath(path))
        os.makedirs(parent, exist_ok=True)
        self._handle = open(path, "ab")
        self._lock_fd = os.open(
            path, os.O_RDWR | getattr(os, "O_BINARY", 0))
        _lock_region(self._lock_fd)
        try:
            size = os.fstat(self._lock_fd).st_size
            if size > 0:
                os.lseek(self._lock_fd, size - 1, os.SEEK_SET)
                if os.read(self._lock_fd, 1) != b"\n":
                    self._handle.write(b"\n")
                    self._handle.flush()
        finally:
            _unlock_region(self._lock_fd)

    def add(self, event):
        line = (json.dumps(event, sort_keys=True) + "\n").encode("utf-8")
        _lock_region(self._lock_fd)
        try:
            self._handle.write(line)
            self._handle.flush()
        finally:
            _unlock_region(self._lock_fd)

    def close(self):
        self._handle.close()
        os.close(self._lock_fd)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False


def read_events(path):
    """`(events, unreadable)`: the ledger's parsed lines and how many lines
    did not parse or decode. A leading UTF-8 byte-order mark is ignored.
    Raises `FileNotFoundError` for a missing ledger."""
    events, unreadable = [], 0
    with open(path, "rb") as handle:
        for number, raw in enumerate(handle):
            if number == 0 and raw.startswith(b"\xef\xbb\xbf"):
                raw = raw[3:]
            if not raw.strip():
                continue
            try:
                event = json.loads(raw.decode("utf-8"))
            except ValueError:
                unreadable += 1
                continue
            if isinstance(event, dict):
                events.append(event)
            else:
                unreadable += 1
    return events, unreadable


# --- following -------------------------------------------------------------

def _identity(rec):
    """What makes two records of one service the same work: the service's id
    and the record's key."""
    return (rec["service"], rec["id"], record_key(rec))


def _seed_key(records):
    ranked = sorted(records.values(), key=lambda r: (
        0 if r["doi"] else 1 if r["arxiv"] else 2))
    return record_key(ranked[0])


def follow(client, ledger, seeds, direction, depth, limit, run, say):
    """Follow each `(kind, value)` seed on both services, `depth` steps in
    `direction`, appending `work` and `path` events to `ledger`. Returns the
    counts `{"seeds", "works", "paths", "missing"}`."""
    directions = ("backward", "forward") if direction == "both" else (
        direction,)
    date = utc_stamp()
    emitted = set()
    counts = {"seeds": 0, "works": 0, "paths": 0, "missing": 0}

    def emit_work(rec):
        mark = _identity(rec)
        if mark in emitted:
            return
        emitted.add(mark)
        ledger.add({"kind": "work", "run": run, "date": date,
                    "key": record_key(rec), **rec})
        counts["works"] += 1

    for kind, value in seeds:
        try:
            found = resolve_seed(client, kind, value)
        except BudgetExhausted as exc:
            for rec in (exc.partial or {}).values():
                emit_work(rec)
            raise
        if not found:
            counts["missing"] += 1
            say(f"not found: {value}")
            continue
        counts["seeds"] += 1
        for rec in found.values():
            emit_work(rec)
        seed_key = _seed_key(found)
        for way in directions:
            for service, seed_rec in found.items():
                visited = {_identity(seed_rec)}
                frontier = [seed_rec]
                for step in range(1, depth + 1):
                    reached = []
                    for node in frontier:
                        parent = seed_key if step == 1 else record_key(node)
                        stop = None
                        try:
                            listed = client.neighbors(
                                service, node, way, limit)
                        except BudgetExhausted as exc:
                            listed, stop = exc.partial or [], exc
                        for rec in listed:
                            if _identity(rec) in visited:
                                continue
                            visited.add(_identity(rec))
                            emit_work(rec)
                            ledger.add({
                                "kind": "path", "run": run, "date": date,
                                "work": record_key(rec), "seed": seed_key,
                                "direction": way, "steps": step,
                                "parent": parent, "service": service})
                            counts["paths"] += 1
                            reached.append(rec)
                        if stop is not None:
                            raise stop
                    frontier = reached
    return counts


# --- view and rank ---------------------------------------------------------

def _latest_run(events):
    runs = [e["run"] for e in events if isinstance(e.get("run"), str)]
    return max(runs) if runs else None


class _Union:
    def __init__(self, size):
        self.parent = list(range(size))

    def find(self, i):
        while self.parent[i] != i:
            self.parent[i] = self.parent[self.parent[i]]
            i = self.parent[i]
        return i

    def join(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[max(ra, rb)] = min(ra, rb)


def find_arxiv_id(event):
    """The arXiv id an event carries, given directly or by an arXiv DOI."""
    return (normalise_arxiv(event.get("arxiv"))
            or extract_arxiv_from_doi(event.get("doi")))


def _cluster_works(works):
    """Group indexes of `works` that are one work: same DOI, same arXiv id,
    or the same normalised title when no DOI separates them. A title that
    two different DOIs share leaves the DOI-less records out of both."""
    union = _Union(len(works))
    seen_doi, seen_arxiv = {}, {}
    for i, event in enumerate(works):
        doi = normalise_doi(event.get("doi"))
        if doi:
            union.join(i, seen_doi.setdefault(doi, i))
        arxiv = find_arxiv_id(event)
        if arxiv:
            union.join(i, seen_arxiv.setdefault(arxiv, i))
    root_has_doi = {}
    for i, event in enumerate(works):
        if normalise_doi(event.get("doi")):
            root_has_doi[union.find(i)] = True
    initial = [union.find(i) for i in range(len(works))]
    titled = {}
    for i, event in enumerate(works):
        title = normalise_title(event.get("title"))
        if title:
            titled.setdefault(title, []).append(i)
    for indexes in titled.values():
        with_doi = {initial[i] for i in indexes if root_has_doi.get(initial[i])}
        without = [i for i in indexes if not root_has_doi.get(initial[i])]
        for i in without[1:]:
            union.join(without[0], i)
        if len(with_doi) == 1 and without:
            union.join(without[0], next(iter(with_doi)))
    return union


def _disagree(counts):
    if len(counts) < 2:
        return False
    for name in ("cited_by", "references"):
        values = {c.get(name) for c in counts.values()
                  if c.get(name) is not None}
        if len(values) > 1:
            return True
    return False


def build_view(events, unreadable=0):
    """`{"rows", "incomplete", "unreadable"}`: one row per work, derived from
    the ledger's events. `incomplete` holds the `status` events of the
    latest run."""
    works = [e for e in events if e.get("kind") == "work"]
    union = _cluster_works(works)
    clusters = {}
    for i, event in enumerate(works):
        clusters.setdefault(union.find(i), []).append(event)

    rows, key_row = [], {}
    for members in clusters.values():
        row = {"title": "", "year": None, "venue": "", "doi": None,
               "arxiv": None, "ids": {}, "counts": {}, "found_by": [],
               "citation_normalized_percentile": None, "fwci": None}
        for event in members:
            service = event.get("service")
            if not isinstance(service, str) or not service:
                service = "unknown"
            row["title"] = row["title"] or event.get("title") or ""
            if row["year"] is None:
                row["year"] = event.get("year")
            row["venue"] = row["venue"] or event.get("venue") or ""
            row["doi"] = row["doi"] or normalise_doi(event.get("doi")) or None
            row["arxiv"] = row["arxiv"] or find_arxiv_id(event) or None
            row["ids"][service] = event.get("id")
            row["counts"][service] = {"cited_by": event.get("cited_by"),
                                      "references": event.get("references")}
            if service not in row["found_by"]:
                row["found_by"].append(service)
            percentile = event.get("citation_normalized_percentile")
            if percentile is not None:
                row["citation_normalized_percentile"] = percentile
            if event.get("fwci") is not None:
                row["fwci"] = event["fwci"]
        row["found_by"].sort(key=lambda name: (
            SERVICES.index(name) if name in SERVICES else len(SERVICES),
            name))
        row["disagree"] = _disagree(row["counts"])
        row["key"] = record_key({"doi": row["doi"], "arxiv": row["arxiv"],
                                 "title": row["title"], "service": "work",
                                 "id": ""})
        row["paths"] = []
        for event in members:
            key_row[event.get("key")] = row
        key_row[row["key"]] = row
        rows.append(row)

    grouped = {}
    for event in events:
        if event.get("kind") != "path":
            continue
        target = key_row.get(event.get("work"))
        if target is None:
            continue
        seed = key_row.get(event.get("seed"))
        parent = key_row.get(event.get("parent"))
        ident = (id(target), seed["key"] if seed else event.get("seed"),
                 event.get("direction"), event.get("steps"),
                 parent["key"] if parent else event.get("parent"))
        path = grouped.get(ident)
        if path is None:
            path = {"seed": ident[1], "direction": ident[2],
                    "steps": ident[3], "parent": ident[4], "found_by": [],
                    "date": event.get("date")}
            grouped[ident] = path
            target["paths"].append(path)
        service = event.get("service")
        if service and service not in path["found_by"]:
            path["found_by"].append(service)

    latest = _latest_run(events)
    incomplete = [
        {"service": e.get("service"), "retry_after": e.get("retry_after"),
         "http_status": e.get("http_status"), "error": e.get("error"),
         "date": e.get("date")}
        for e in events if e.get("kind") == "status" and e.get("incomplete")
        and (latest is None or e.get("run") == latest)]
    return {"rows": rows, "incomplete": incomplete, "unreadable": unreadable}


def incomplete_line(entry):
    """`incomplete: <service> retry-after <seconds>` (or the HTTP status or
    error name when there was no Retry-After)."""
    if entry.get("retry_after") is not None:
        tail = f"retry-after {entry['retry_after']}"
    elif entry.get("http_status") is not None:
        tail = f"http {entry['http_status']}"
    elif entry.get("error"):
        tail = f"error {entry['error']}"
    else:
        tail = "stopped"
    return f"incomplete: {entry.get('service')} {tail}"


def _lookup_score(row, scores):
    candidates = [row.get("key"), row.get("doi"), row.get("arxiv"),
                  "doi:" + row["doi"] if row.get("doi") else None,
                  "arxiv:" + row["arxiv"] if row.get("arxiv") else None,
                  normalise_title(row.get("title"))]
    for name in candidates:
        if name and name in scores:
            return scores[name]
    return None


def normalise_scores(raw):
    """Score keys reduced to the forms a row is matched by: a DOI without
    prefix, `arxiv:<id>`, `doi:<doi>`, or a normalised title."""
    if not isinstance(raw, dict):
        raise ValueError("scores file must be a JSON object")
    scores = {}
    for name, score in raw.items():
        if isinstance(score, bool) or not isinstance(score, (int, float)):
            raise ValueError(f"score for {name!r} is not a number")
        try:
            finite = math.isfinite(score)
        except OverflowError:
            finite = False
        if not finite:
            raise ValueError(f"score for {name!r} is not a finite number")
        text = str(name).strip()
        forms = {text.lower(), normalise_doi(text), normalise_title(text)}
        if text.lower().startswith(_ARXIV_PREFIXES) or \
                _ARXIV_ID.match(text.lower()):
            forms.add(normalise_arxiv(text))
            forms.add("arxiv:" + normalise_arxiv(text))
        if normalise_doi(text).startswith("10."):
            forms.add("doi:" + normalise_doi(text))
        for form in forms:
            if form:
                scores[form] = score
    return scores


def rank_rows(rows, scores=None):
    """The rows ordered by relevance score (when `scores` is given; a row
    with none follows the scored rows), then normalised percentile (a row
    without one follows rows that have one; 0 counts as a value), then year,
    newest first. Returns `(ordered, lacking)` with `lacking` the number of
    rows without a percentile. Each ordered row gains `score`."""
    def key(row):
        percentile = row.get("citation_normalized_percentile")
        year = row.get("year")
        parts = []
        if scores is not None:
            score = row["score"]
            parts += [0 if score is not None else 1,
                      -score if score is not None else 0]
        parts += [0 if percentile is not None else 1,
                  -percentile if percentile is not None else 0,
                  -year if isinstance(year, (int, float)) else 0,
                  1 if not isinstance(year, (int, float)) else 0]
        return tuple(parts)

    ranked = []
    for row in rows:
        entry = dict(row)
        entry["score"] = (_lookup_score(row, scores)
                          if scores is not None else None)
        ranked.append(entry)
    ranked.sort(key=key)
    lacking = sum(1 for r in rows
                  if r.get("citation_normalized_percentile") is None)
    return ranked, lacking


# --- similar works ---------------------------------------------------------

RELATIONSHIPS = ("direct", "coupling", "cocitation", "text")


class _Candidates:
    """The records each relationship found for one seed. `strength` keeps the
    best value one service gave a work under one relationship; `parents`
    holds the distinct shared works behind a coupling or co-citation count,
    so the merge can count them across both services."""

    def __init__(self):
        self.entries = {}

    def _slot(self, relationship, service, rec, direction, parent):
        return self.entries.setdefault(
            (relationship, service, (rec["id"], direction)),
            {"rec": rec, "strength": 0, "direction": direction,
             "parent": parent, "parents": set()})

    def add(self, relationship, service, rec, strength, direction, parent):
        slot = self._slot(relationship, service, rec, direction, parent)
        if strength > slot["strength"]:
            slot["strength"] = strength

    def bump(self, relationship, service, rec, direction, parent):
        slot = self._slot(relationship, service, rec, direction, parent)
        if parent not in slot["parents"]:
            slot["parents"].add(parent)
            slot["strength"] += 1

    def found(self, relationship):
        return any(key[0] == relationship for key in self.entries)


def _is_seed(rec, seed_recs):
    for seed in seed_recs:
        if rec["service"] == seed["service"] and rec["id"] == seed["id"]:
            return True
        if rec["doi"] and rec["doi"] == seed["doi"]:
            return True
        if find_arxiv_id(rec) and find_arxiv_id(rec) == find_arxiv_id(seed):
            return True
        if not rec["doi"] and not seed["doi"] and rec["title"] and \
                normalise_title(rec["title"]) == normalise_title(seed["title"]):
            return True
    return False


def _gather(client, found, seed_recs, limit, tally, state):
    """Fill `tally` with the candidates of the four relationships, calling
    services through `client`. `seed_recs` holds the records of every seed of
    the run, none of which is a candidate. `state` records which
    relationships cannot apply to this seed."""
    seed_key = _seed_key(found)
    citing_seen = False
    cites_seen = False

    for service, seed_rec in found.items():
        for way in ("backward", "forward"):
            for rec in client.neighbors(service, seed_rec, way, limit):
                if _is_seed(rec, seed_recs):
                    continue
                tally.add("direct", service, rec, 1, way, seed_key)
                if way == "forward":
                    citing_seen = True
                else:
                    cites_seen = True

    for service, seed_rec in found.items():
        for ref in client.neighbors(service, seed_rec, "backward", limit):
            for rec in client.neighbors(service, ref, "forward", limit):
                if _is_seed(rec, seed_recs):
                    continue
                tally.bump("coupling", service, rec, "coupling",
                           record_key(ref))
    if not cites_seen and not client.stopped:
        state["not_applicable"].append(
            {"relationship": "coupling",
             "reason": "the seed lists no references"})

    for service, seed_rec in found.items():
        for citer in client.neighbors(service, seed_rec, "forward", limit):
            for rec in client.neighbors(service, citer, "backward", limit):
                if _is_seed(rec, seed_recs):
                    continue
                tally.bump("cocitation", service, rec, "cocitation",
                           record_key(citer))
    if not citing_seen and not client.stopped:
        state["not_applicable"].append(
            {"relationship": "cocitation",
             "reason": "nothing cites the seed"})

    for service, listing in ((SEMANTIC, client.recommendations),
                             (OPENALEX, client.related_works)):
        if service not in found:
            continue
        for position, rec in enumerate(listing(found[service], limit), 1):
            if not _is_seed(rec, seed_recs):
                tally.add("text", service, rec, 1 / position, "text",
                          seed_key)


def _merge_candidates(tally):
    """One candidate per work: the services' records of a work are merged by
    the view's identity rules, each relationship keeps its best service's
    strength, and candidates found by more relationships list first."""
    entries = list(tally.entries.items())
    recs = [slot["rec"] for _, slot in entries]
    union = _cluster_works(recs)
    clusters = {}
    for index, (key, slot) in enumerate(entries):
        clusters.setdefault(union.find(index), []).append((key, slot))

    counted = []
    best = {name: 0 for name in RELATIONSHIPS}
    for members in clusters.values():
        relationships, services = {}, []
        shared = {}
        for (relationship, service, _), slot in members:
            relationships[relationship] = max(
                relationships.get(relationship, 0), slot["strength"])
            shared.setdefault(relationship, set()).update(slot["parents"])
            if service not in services:
                services.append(service)
        for relationship in ("coupling", "cocitation"):
            if relationship in relationships:
                relationships[relationship] = max(
                    relationships[relationship], len(shared[relationship]))
        for relationship, value in relationships.items():
            best[relationship] = max(best[relationship], value)
        counted.append((members, relationships, services))

    merged = []
    for members, relationships, services in counted:
        first = members[0][1]["rec"]
        rec = {"doi": None, "arxiv": None, "title": "", "year": None,
               "venue": ""}
        for _, slot in members:
            other = slot["rec"]
            rec["doi"] = rec["doi"] or other["doi"] or None
            rec["arxiv"] = rec["arxiv"] or find_arxiv_id(other) or None
            rec["title"] = rec["title"] or other["title"]
            rec["year"] = rec["year"] if rec["year"] is not None else \
                other["year"]
            rec["venue"] = rec["venue"] or other["venue"]
        key = record_key({"doi": rec["doi"], "arxiv": rec["arxiv"],
                          "title": rec["title"], "service": first["service"],
                          "id": first["id"]})
        weight = sum(value / best[name] for name, value in
                     relationships.items() if best[name])
        services.sort(key=lambda n: SERVICES.index(n) if n in SERVICES
                      else len(SERVICES))
        merged.append({
            "key": key, "doi": rec["doi"], "arxiv": rec["arxiv"],
            "title": rec["title"], "year": rec["year"], "venue": rec["venue"],
            "relationships": {name: relationships[name]
                              for name in RELATIONSHIPS
                              if name in relationships},
            "found_by": services, "_weight": weight,
            "_members": [slot for _, slot in members],
            "_keys": [key for key, _ in members]})
    merged.sort(key=lambda c: (-len(c["relationships"]), -c["_weight"],
                               c["key"]))
    return merged


def find_similar(client, ledger, seeds, limit, run, say):
    """Find, for each `(kind, value)` seed, the works related to it by direct
    citation, bibliographic coupling, co-citation and text similarity, and
    append them to `ledger` as `work` and `path` events. Returns
    `{"results": [...], "missing", "stopped"}`; each result holds the seed's
    key, its merged `candidates`, the relationships that `unavailable` (no
    service returned any candidate) and those that cannot apply."""
    date = utc_stamp()
    emitted_works, emitted_paths = set(), set()
    results, missing, stopped = [], 0, False

    def emit_work(rec):
        mark = _identity(rec)
        if mark in emitted_works:
            return
        emitted_works.add(mark)
        ledger.add({"kind": "work", "run": run, "date": date,
                    "key": record_key(rec), **rec})

    resolved = []
    for kind, value in seeds:
        try:
            found = resolve_seed(client, kind, value)
        except BudgetExhausted as exc:
            for rec in (exc.partial or {}).values():
                emit_work(rec)
            stopped = True
            break
        if not found:
            missing += 1
            say(f"not found: {value}")
            continue
        for rec in found.values():
            emit_work(rec)
        resolved.append(found)
    seed_recs = [rec for found in resolved for rec in found.values()]

    for found in resolved:
        if stopped:
            break
        seed_key = _seed_key(found)
        tally = _Candidates()
        state = {"not_applicable": []}
        reached = True
        try:
            _gather(client, found, seed_recs, limit, tally, state)
        except BudgetExhausted:
            stopped, reached = True, False

        candidates = _merge_candidates(tally)
        for candidate in candidates:
            for (relationship, service, _), slot in zip(
                    candidate["_keys"], candidate["_members"]):
                rec = slot["rec"]
                emit_work(rec)
                mark = (seed_key, record_key(rec), slot["direction"],
                        service, slot["parent"])
                if mark in emitted_paths:
                    continue
                emitted_paths.add(mark)
                steps = 1 if relationship in ("direct", "text") else 2
                ledger.add({
                    "kind": "path", "run": run, "date": date,
                    "work": record_key(rec), "seed": seed_key,
                    "direction": slot["direction"], "steps": steps,
                    "parent": slot["parent"], "service": service})
        for candidate in candidates:
            for name in ("_weight", "_members", "_keys"):
                del candidate[name]
            candidate["seed"] = seed_key

        inapplicable = {e["relationship"] for e in state["not_applicable"]}
        unavailable = [
            {"relationship": name, "seed": seed_key,
             "reason": ("the call budget ran out before it answered"
                        if not reached else
                        "no service returned any candidate")}
            for name in RELATIONSHIPS
            if not tally.found(name) and name not in inapplicable]
        not_applicable = [dict(e, seed=seed_key)
                          for e in state["not_applicable"]
                          if not tally.found(e["relationship"])]
        results.append({"seed": seed_key, "candidates": candidates,
                        "unavailable": unavailable,
                        "not_applicable": not_applicable})
    return {"results": results, "missing": missing, "stopped": stopped}
