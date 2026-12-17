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

`lookup_title` matches a paper named by its full title through Semantic
Scholar's title match, then arXiv's title search, then OpenAlex's search; only
an equal normalised title is a match, and every id it reports is one a
service returned. `verify_sources` checks the numbered source lines of a
document against the record retrieved for each DOI or arXiv id (Crossref or
arXiv first, Semantic Scholar second) and caches those records under the
vault's `tmp/` folder.

Keys come from the environment through `sourceslib.api_key` and go only into
the request. No exception text and no request URL is written to the ledger or
printed. Tests inject the opener and the clock; a call made through them
never touches the network.
"""

import datetime
import email.utils
import functools
import hashlib
import html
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
from xml.etree import ElementTree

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
ARXIV = "arxiv"
CROSSREF = "crossref"
SERVICES = (OPENALEX, SEMANTIC)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"

DIRECTIONS = ("backward", "forward", "both")
DEFAULT_LIMIT = 25
DEFAULT_MAX_CALLS = 200
SEMANTIC_INTERVAL = 1.0
ARXIV_INTERVAL = 3.0
START_SET = (5, 10)

OPENALEX_ROOT = "https://api.openalex.org/works"
SEMANTIC_ROOT = "https://api.semanticscholar.org/graph/v1/paper"
SEMANTIC_RECOMMEND_ROOT = (
    "https://api.semanticscholar.org/recommendations/v1/papers/forpaper")
ARXIV_ROOT = "https://export.arxiv.org/api/query"
CROSSREF_ROOT = "https://api.crossref.org/works"
TITLE_RESULTS = 5
MAX_CANDIDATES = 3
TITLE_CHAIN = (SEMANTIC, ARXIV, OPENALEX)
RETRIEVAL_ORDER = {"doi": (CROSSREF, SEMANTIC), "arxiv": (ARXIV, SEMANTIC)}
RECORD_SEMANTIC_FIELDS = "paperId,externalIds,title,year,venue,authors"
RECORD_OPENALEX_FIELDS = (
    "id,doi,title,display_name,publication_year,authorships,primary_location")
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


def _fold(value):
    """`value` lower-cased, with accents removed from Latin letters, reduced
    to letters and digits of any script with single spaces."""
    kept, base = [], ""
    for ch in unicodedata.normalize("NFKD", value or ""):
        if unicodedata.combining(ch) and base.isascii():
            continue
        if not unicodedata.combining(ch):
            base = ch
        kept.append(ch)
    return re.sub(r"[\W_]+", " ", "".join(kept).lower()).strip()


def normalise_title(value):
    """A title lower-cased, with accents removed from Latin letters, reduced
    to letters and digits of any script with single spaces, and without a
    trailing arXiv version token (`v2`)."""
    return re.sub(r"\s+v\d+$", "", _fold(value))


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
        self._last_arxiv = None
        self._neighbors = {}

    # -- transport

    def _json(self, service, request):
        return self._request(service, request, json.loads)

    def _atom(self, service, request):
        return self._request(service, request, parse_atom_feed)

    def _request(self, service, request, decode):
        if service in self.stopped:
            return None
        if self.calls >= self.max_calls:
            raise BudgetExhausted()
        if service == SEMANTIC and self._last_semantic is not None:
            wait = SEMANTIC_INTERVAL - (
                self.clock.monotonic() - self._last_semantic)
            if wait > 0:
                self.clock.sleep(wait)
        if service == ARXIV and self._last_arxiv is not None:
            wait = ARXIV_INTERVAL - (self.clock.monotonic() - self._last_arxiv)
            if wait > 0:
                self.clock.sleep(wait)
        self.calls += 1
        if service == SEMANTIC:
            self._last_semantic = self.clock.monotonic()
        if service == ARXIV:
            self._last_arxiv = self.clock.monotonic()
        try:
            with self.opener(request) as response:
                raw = response.read()
            return decode(raw)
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

    # -- title search and record retrieval

    def search_title(self, service, title, limit=TITLE_RESULTS):
        """Up to `limit` records the service lists for a title search, in its
        order; `[]` when it lists none or has stopped."""
        if service == SEMANTIC:
            request = self._semantic_request("/search/match", {
                "query": title, "fields": RECORD_SEMANTIC_FIELDS})
            body = self._json(SEMANTIC, request)
            items = body.get("data") if isinstance(body, dict) else None
            records = [record_from_semantic(o) for o in items or []]
        elif service == ARXIV:
            query = 'ti:"' + title.replace('"', " ") + '"'
            request = sourceslib._get_request(ARXIV_ROOT, params={
                "search_query": query, "max_results": str(limit)})
            records = self._atom(ARXIV, request) or []
        else:
            request = self._openalex_request("", {
                "search": title, "per-page": str(limit),
                "select": RECORD_OPENALEX_FIELDS})
            body = self._json(OPENALEX, request)
            items = body.get("results") if isinstance(body, dict) else None
            records = [record_from_openalex(o) for o in items or []]
        return [r for r in records if r][:limit]

    def retrieve(self, service, kind, ident):
        """The record `service` holds for a DOI (`kind` `doi`) or an arXiv id
        (`kind` `arxiv`); `None` when it holds none or has stopped."""
        if service == CROSSREF:
            request = sourceslib._get_request(
                CROSSREF_ROOT + "/" + urllib.parse.quote(ident, safe="/"))
            body = self._json(CROSSREF, request)
            message = body.get("message") if isinstance(body, dict) else None
            return record_from_crossref(message)
        if service == ARXIV:
            request = sourceslib._get_request(ARXIV_ROOT, params={
                "id_list": ident, "max_results": "1"})
            records = self._atom(ARXIV, request) or []
            return records[0] if records else None
        prefix = "DOI:" if kind == "doi" else "ARXIV:"
        request = self._semantic_request(
            "/" + urllib.parse.quote(prefix + ident, safe=":/"),
            {"fields": RECORD_SEMANTIC_FIELDS})
        return record_from_semantic(self._json(SEMANTIC, request))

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


# --- bibliographic records -------------------------------------------------

def _year_of(value):
    """A four-digit year from an int or a string, else `None`."""
    if isinstance(value, bool):
        return None
    if isinstance(value, str) and value.strip().isdigit():
        value = int(value.strip())
    if isinstance(value, int) and 1000 <= value <= 2999:
        return value
    return None


def _author(given="", family="", name=""):
    given = given if isinstance(given, str) else ""
    family = family if isinstance(family, str) else ""
    name = name if isinstance(name, str) else ""
    return {"given": given.strip(), "family": family.strip(),
            "name": (name or f"{given} {family}").strip()}


_DOI_SHAPE = re.compile(r"^10\.\d{4,9}/\S+$")
_ARXIV_SHAPE = re.compile(
    r"^(?:\d{4}\.\d{4,5}|[a-z][a-z\-]*(?:\.[a-z]{2})?/\d{7})$")
_MARKUP_TAG = re.compile(r"</?[A-Za-z][\w:.\-]*(?:\s[^<>]*)?/?>")


def _strip_markup(value):
    """`value` without HTML or XML tags and with character entities decoded."""
    return html.unescape(_MARKUP_TAG.sub("", value or ""))


def _record(title, authors, year, venue, doi="", arxiv="", service="",
            years=()):
    """A bibliographic record: the fields lookup and verify compare. A DOI or
    arXiv id that is not shaped like one becomes `""`. `years` holds the
    other years the service dates the work to (online, print)."""
    doi = normalise_doi(doi)
    arxiv = normalise_arxiv(arxiv) or extract_arxiv_from_doi(doi)
    return {"title": " ".join(_strip_markup(title).split()),
            "authors": [a for a in authors if a["name"]],
            "year": _year_of(year),
            "years": sorted({y for y in map(_year_of, years)
                             if y and y != _year_of(year)}),
            "venue": " ".join(_strip_markup(venue).split()),
            "doi": doi if _DOI_SHAPE.match(doi) else "",
            "arxiv": arxiv if _ARXIV_SHAPE.match(arxiv) else "",
            "service": service}


def record_from_semantic(obj):
    """A record from one Semantic Scholar paper object; `None` when `obj` is
    not an object."""
    if not isinstance(obj, dict):
        return None
    external = obj.get("externalIds")
    external = external if isinstance(external, dict) else {}
    authors = [_author(name=a.get("name")) for a in obj.get("authors") or []
               if isinstance(a, dict)]
    venue = obj.get("venue")
    return _record(obj.get("title") if isinstance(obj.get("title"), str)
                   else "", authors, obj.get("year"),
                   venue if isinstance(venue, str) else "",
                   external.get("DOI"), external.get("ArXiv"), SEMANTIC)


def record_from_openalex(obj):
    """A record from one OpenAlex work object; `None` when `obj` is not an
    object."""
    if not isinstance(obj, dict):
        return None
    title = obj.get("display_name") or obj.get("title")
    authors = []
    for entry in obj.get("authorships") or []:
        person = entry.get("author") if isinstance(entry, dict) else None
        if isinstance(person, dict):
            authors.append(_author(name=person.get("display_name")))
    location = obj.get("primary_location")
    source = location.get("source") if isinstance(location, dict) else None
    venue = source.get("display_name") if isinstance(source, dict) else ""
    return _record(title if isinstance(title, str) else "", authors,
                   obj.get("publication_year"),
                   venue if isinstance(venue, str) else "", obj.get("doi"),
                   "", OPENALEX)


def record_from_crossref(message):
    """A record from the `message` object of one Crossref work; `None` when
    it is not an object."""
    if not isinstance(message, dict):
        return None
    titles = message.get("title")
    subtitles = message.get("subtitle")
    if (isinstance(titles, list) and titles and isinstance(titles[0], str)
            and isinstance(subtitles, list) and subtitles
            and isinstance(subtitles[0], str) and subtitles[0].strip()):
        titles = [titles[0].rstrip(" :") + ": " + subtitles[0]]
    venues = message.get("container-title")
    entries = [e for e in message.get("author") or [] if isinstance(e, dict)]
    entries.sort(key=lambda e: e.get("sequence") != "first")
    authors = [_author(e.get("given"), e.get("family"), e.get("name"))
               for e in entries]
    year = None
    years = []
    for field in ("issued", "published-print", "published-online"):
        parts = message.get(field)
        parts = parts.get("date-parts") if isinstance(parts, dict) else None
        if parts and isinstance(parts[0], list) and parts[0]:
            dated = _year_of(parts[0][0])
            if dated:
                year = year or dated
                years.append(dated)
    return _record(titles[0] if isinstance(titles, list) and titles and
                   isinstance(titles[0], str) else "", authors, year,
                   venues[0] if isinstance(venues, list) and venues and
                   isinstance(venues[0], str) else "", message.get("DOI"),
                   "", CROSSREF, years)


_ATOM = "{http://www.w3.org/2005/Atom}"
_ARXIV_NS = "{http://arxiv.org/schemas/atom}"


def parse_atom_feed(raw):
    """The records of an arXiv Atom feed, in feed order. An entry's year is
    its first posting (`published`); the year of its latest version
    (`updated`) is one of its `years`. An entry without an `/abs/` id
    (the one-entry feed arXiv sends as an error) is skipped.
    Raises `ValueError` for text that is not an Atom feed."""
    try:
        root = ElementTree.fromstring(raw)
    except ElementTree.ParseError as exc:
        raise ValueError("unreadable Atom feed") from exc
    records = []
    for entry in root.iter(_ATOM + "entry"):
        ident = (entry.findtext(_ATOM + "id") or "").strip()
        if "/abs/" not in ident:
            continue
        authors = [_author(name=a.findtext(_ATOM + "name"))
                   for a in entry.findall(_ATOM + "author")]
        published = entry.findtext(_ATOM + "published") or ""
        updated = entry.findtext(_ATOM + "updated") or ""
        records.append(_record(
            entry.findtext(_ATOM + "title") or "", authors, published[:4], "",
            entry.findtext(_ARXIV_NS + "doi") or "",
            ident.split("/abs/", 1)[1], ARXIV, [updated.strip()[:4]]))
    return records


def _first_author_text(record):
    """The full name of a record's first author; `""` when it lists none."""
    authors = record.get("authors") or []
    return authors[0].get("name") or "" if authors else ""


_LETTER_SPELLINGS = (
    {"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "ł": "l", "đ": "d",
     "ð": "d", "þ": "th", "ı": "i"},
    {"ß": "ss", "æ": "ae", "œ": "oe", "ø": "oe", "ł": "l", "đ": "d",
     "ð": "d", "þ": "th", "ı": "i", "ä": "ae", "ö": "oe", "ü": "ue",
     "å": "aa"},
)
_WORD_SYMBOLS = {"&": " and ", "+": " plus ", "#": " sharp ", "*": " star "}
_BOOK_SERIES = ("lecture notes in", "communications in computer",
                "advances in intelligent systems", "ifip advances in")
_ORGANISATIONS = frozenset((
    "ieee", "acm", "ifip", "ifac", "siam", "usenix", "aaai", "springer",
    "elsevier", "wiley", "cvf"))
_VENUE_FILLER = frozenset((
    "of", "the", "on", "and", "in", "for", "a", "an", "to", "de", "des",
    "du", "la", "le", "et"))
_NAME_CONNECTORS = frozenset((
    "and", "et", "al", "van", "von", "der", "den", "de", "del", "della",
    "di", "da", "do", "dos", "das", "du", "la", "le", "el", "bin", "ibn",
    "ben", "ter", "ten", "zu", "y", "e", "d", "l", "st"))


def _fold_title(value):
    """`value` folded for comparing titles and venues: markup and character
    entities removed, `&` read as `and`, and the symbols that name a thing
    (`+`, `#`, `*`) read as words, so `C++` and `C` stay different."""
    text = "".join(_WORD_SYMBOLS.get(ch, ch) for ch in _strip_markup(value))
    return _fold(text)


def _is_initial(word, all_capitals):
    """True for a word that is a name's initial or initials: `I`, `I.`,
    `R.E.`, or two undotted capitals in text that is not all capitals."""
    letters = word.replace(".", "")
    if not letters or not letters.isalpha() or not letters.isupper():
        return False
    if "." in word:
        return len(letters) <= 3
    return len(letters) == 1 or (len(letters) == 2 and not all_capitals)


_NAME_SUFFIXES = frozenset(("jr", "sr", "ii", "iii", "iv"))


def _surname_word(text):
    """The surname in a name written `Given Surname` or `Surname I`: the last
    word once trailing initials and a generational suffix (`Jr`, `II`) are
    set aside."""
    words = text.split()
    all_capitals = text.isupper()
    while len(words) > 1 and (
            _is_initial(words[-1], all_capitals)
            or words[-1].strip(".").lower() in _NAME_SUFFIXES):
        words.pop()
    return words[-1] if words else ""


def _surname_forms(text):
    """The folded spellings of the surname in `text`: with accents removed
    and with the digraphs that stand for a letter (`ü` as `ue`, `ø` as `oe`)
    written out. Two names agree when their forms share one."""
    word = _surname_word(text).lower()
    forms = set()
    for table in _LETTER_SPELLINGS:
        folded = _fold("".join(table.get(ch, ch) for ch in word))
        if folded:
            forms.add(folded.split()[-1])
    return forms


def _line_surname_forms(text):
    """`_surname_forms` of a name a line lists, which also holds the spelling
    of its first word when the name is two words with no initial (`Surname
    Given`)."""
    forms = _surname_forms(text)
    words = text.split()
    if len(words) == 2 and not any(_is_initial(w, False) for w in words):
        forms |= _surname_forms(words[0])
    return forms


# --- title lookup ----------------------------------------------------------

def _merge_candidate(pool, record):
    """Add `record` to `pool`. A record of the same work (one title, year and
    first-author surname, and no id that differs) fills the ids the pooled
    one lacks; any other record is a new entry."""
    key = _fold_title(record["title"])
    forms = _surname_forms(_first_author_text(record))
    for entry in pool:
        pooled = entry["candidate"]
        if (entry["key"] == key and pooled["year"] == record["year"]
                and (not forms or not entry["forms"]
                     or forms & entry["forms"])
                and all(not pooled[f] or not record[f]
                        or pooled[f] == record[f]
                        for f in ("doi", "arxiv"))):
            for field in ("doi", "arxiv"):
                pooled[field] = pooled[field] or record[field]
            return
    pool.append({"key": key, "forms": forms, "candidate": {
        "doi": record["doi"], "arxiv": record["arxiv"],
        "title": record["title"], "year": record["year"]}})


def lookup_title(client, title, year=None):
    """Match a paper by its full title. Services are asked in `TITLE_CHAIN`
    order and the chain ends at the first record that has a DOI or arXiv id,
    whose title equals `title` once case, accents, markup, punctuation and
    spacing are ignored and, when `year` is given, whose year equals it. A
    service listing two such works of different years, with no `year` to tell
    them apart, ends the chain with no match and both as candidates.
    Returns `{"match": record or None, "candidates": [...], "stopped": bool,
    "skipped": [...]}`; candidates are up to `MAX_CANDIDATES` other records the
    services listed, the best of each service first. `stopped` is true when
    the call budget ended the chain. `skipped` names each service that gave
    no answer, `{"service", "reason"}`: asked and stopped answering, or not
    asked because the call budget ended."""
    wanted = _fold_title(title)
    listed = []
    skipped = []
    for index, service in enumerate(TITLE_CHAIN):
        try:
            records = client.search_title(service, title)
        except BudgetExhausted:
            skipped.extend(
                {"service": name, "reason": "not asked, call budget spent"}
                for name in TITLE_CHAIN[index:])
            return {"match": None, "candidates": _pick(listed),
                    "stopped": True, "skipped": skipped}
        if service in client.stopped:
            skipped.append({"service": service,
                            "reason": "asked, stopped answering"})
        named = [r for r in records
                 if wanted and _fold_title(r["title"]) == wanted
                 and (r["doi"] or r["arxiv"])
                 and (year is None or r["year"] == year)]
        if named:
            if len({r["year"] for r in named if r["year"]}) > 1:
                return {"match": None, "candidates": _pick([named], listed),
                        "stopped": False, "skipped": skipped}
            return {"match": named[0], "candidates": [], "stopped": False,
                    "skipped": skipped}
        listed.append([r for r in records if _fold_title(r["title"])])
    return {"match": None, "candidates": _pick(listed), "stopped": False,
            "skipped": skipped}


def _pick(*groups):
    """Up to `MAX_CANDIDATES` distinct works from groups of per-service
    lists, a group after the one before it, taking within a group each
    service's first record, then each one's second, and so on."""
    pool = []
    for listed in groups:
        depth = max((len(records) for records in listed), default=0)
        for rank in range(depth):
            for records in listed:
                if rank < len(records):
                    _merge_candidate(pool, records[rank])
    return [entry["candidate"] for entry in pool][:MAX_CANDIDATES]


# --- source lines of a document --------------------------------------------

_SOURCE_LINE = re.compile(r"^\s*(\d+)\.\s+\*\*(.+?)\*\*\s*(.*)$")
_NUMBERED_LINE = re.compile(r"^\s*(\d+)\.\s+(.+)$")
_DOI_AT = re.compile(r"10\.\d{4,9}/[^\s\"<>|*`]+", re.I)
_ARXIV_AT = re.compile(
    r"arxiv(?:\.org/(?:abs|pdf)/|:|\s+)\s*(\d{4}\.\d{4,5})(?:v\d+)?", re.I)
_URL_AT = re.compile(r"https?://[^\s\"<>]+", re.I)
_UUID = re.compile(r"^([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-"
                   r"[0-9a-f]{12})(?:\.[0-9a-z]{1,8})?$", re.I)
_MONTH = r"(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*"
_YEAR_AT = re.compile(
    r"(?<![\d.])(?:19|20)\d{2}(?!\d)(?=\s*(?:[.,;:()\]]|$)|\s+" + _MONTH +
    r"\b)")
_LABEL = re.compile(
    r"\b(follow-on|see\s+also|extended\s+version|erratum|correction|"
    r"replication)\s*:", re.I)
_DISOWNED = re.compile(
    r"\b(?:not\s+resolv\w*|wrong|incorrect|superseded|earlier|retracted|"
    r"corrected)\b", re.I)


def _find_year(text):
    """The first year of `text` written outside parentheses, else the first
    one anywhere; `None` when it holds none."""
    found = list(_YEAR_AT.finditer(text))
    return next((m for m in found if _count_open_parens(text, m.start()) == 0),
                found[0] if found else None)


def _count_open_parens(text, position):
    """How many parentheses are open at `position` in `text`."""
    before = text[:position]
    return max(before.count("(") - before.count(")"), 0)


_NOTE = re.compile(r"\(([^()]*)\)")
_REGISTRY_WORDS = re.compile(
    r"\bcrossref\b|\bdoi\s+record\b|\bpublisher(?:'s|\u2019s)?\s+record\b"
    r"|\bonline\s+year\b|\bregistry\b", re.I)
_BARE_YEAR = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")


def _states_record_year(notes, year):
    """True when a clause (the text between semicolons) of one of the
    parenthetical `notes` names a registry or record (Crossref, the DOI
    record, the publisher record, the online year) and holds exactly the one
    year `year`."""
    for note in notes:
        for clause in note.split(";"):
            years = set(_BARE_YEAR.findall(clause))
            if years == {str(year)} and _REGISTRY_WORDS.search(clause):
                return True
    return False


def _find_disowned_spans(text):
    """The `(start, end)` span of each parenthetical of `text` whose words
    say that an id in it is not a cited one (see `_DISOWNED`)."""
    spans, opened = [], []
    for position, char in enumerate(text):
        if char == "(":
            opened.append(position)
        elif char == ")" and opened:
            start = opened.pop()
            if _DISOWNED.search(text[start:position]):
                spans.append((start, position))
    return spans


def _clean_doi(text):
    text = text.strip()
    while text:
        if text[-1] in ".,;:'":
            text = text[:-1]
        elif text[-1] == ")" and text.count("(") < text.count(")"):
            text = text[:-1]
        elif text[-1] == "]" and text.count("[") < text.count("]"):
            text = text[:-1]
        else:
            break
    return text


def _find_identifiers(text):
    """The `(kind, id)` pairs `text` names: its DOIs in order, then its
    arXiv ids. A DOI inside a URL path ends at the query or fragment. An id
    inside a parenthetical that calls it wrong, earlier, superseded,
    retracted, corrected or not resolving is not one the text cites. A DOI
    written as the text of a Markdown link ends where the link's URL begins."""
    found = []
    disowned = _find_disowned_spans(text)

    def is_cited(match):
        return not any(start < match.start() < end for start, end in disowned)

    for match in _DOI_AT.finditer(text):
        if not is_cited(match):
            continue
        raw = match.group(0).split("](", 1)[0]
        if match.start() and text[match.start() - 1] == "/":
            raw = re.split(r"[?#]", raw, maxsplit=1)[0]
        doi = normalise_doi(_clean_doi(raw))
        if doi and ("doi", doi) not in found:
            found.append(("doi", doi))
    for match in _ARXIV_AT.finditer(text):
        if is_cited(match) and ("arxiv", match.group(1)) not in found:
            found.append(("arxiv", match.group(1)))
    return found


def _split_labelled(body):
    """`(main, labelled)` for the text of a source line: `main` is the text
    before the first label (`Follow-on:`, `See also:`, `Extended version:`,
    `Erratum:`, `Correction:`, `Replication:`); `labelled` holds a
    `(label, kind, id)` triple for each id after a label, in order, up to the
    next label. An id after a label names a second work."""
    marks = list(_LABEL.finditer(body))
    if not marks:
        return body, []
    labelled = []
    for position, mark in enumerate(marks):
        end = (marks[position + 1].start() if position + 1 < len(marks)
               else len(body))
        label = " ".join(mark.group(1).split())
        for kind, ident in _find_identifiers(body[mark.end():end]):
            if (label, kind, ident) not in labelled:
                labelled.append((label, kind, ident))
    return body[:marks[0].start()], labelled


def _sentence_end(text, limit):
    """The index of the first full stop that ends a sentence: followed by
    space or the end. The stop after a one-letter initial ends the sentence
    only when it is the last stop before `limit` and text follows it, as when
    a list of authors written `Surname I., Surname J.` ends in an initial."""
    stops = [m.start() for m in re.finditer(r"\.(?=\s|$)", text)]
    for position, stop in enumerate(stops):
        word = re.search(r"([^\W\d_]+)$", text[:stop])
        if word and len(word.group(1)) == 1:
            later = any(other < limit for other in stops[position + 1:])
            if later or not text[stop + 1:].strip():
                continue
        return stop
    return None


def _looks_like_names(text):
    """True when every word of `text` can belong to a list of people: it
    starts with a capital or no-case letter, or is a particle such as `van`
    or `de`, or a hyphenated or apostrophed run of those."""
    for word in re.split(r"[\s,;&()]+", re.sub(r"\([^)]*\)", " ", text)):
        word = word.strip(".")
        if not word or word.lower() in _NAME_CONNECTORS:
            continue
        for part in re.split(r"[-'\u2019]", word):
            if part and part.lower() not in _NAME_CONNECTORS and (
                    part[0].islower()):
                return False
    return True


def parse_source_line(line):
    """`None` for a line that is not `N. **Title.** rest` and not a numbered
    line carrying a DOI or arXiv id; else a dict with `number`, `title`,
    `ident` (the first `(kind, id)` or `None`), `idents` (every one the line
    names before its relevance note and before a label such as `Follow-on:`),
    `labelled` (a `(label, kind, id)` triple for each id after such a label),
    `notes` (the text of each closed parenthetical of the line), `unparsed` (true for a numbered line
    with no bold title, whose `title` is the start of the line), `uuids`,
    `doi_in_line` (the DOI the line carries, else `""`), and the line's
    `author` (first author's text), `authors` (every author's text, in
    order, ending before an `et al.`), `year` and `venue` where they can be
    read."""
    match = _SOURCE_LINE.match(line)
    unparsed = False
    if match:
        number, rest = int(match.group(1)), match.group(3)
        title = match.group(2).strip().rstrip(".").strip()
    else:
        match = _NUMBERED_LINE.match(line)
        if not match:
            return None
        number, rest = int(match.group(1)), match.group(2)
        if not _find_identifiers(_split_labelled(
                re.split(r"\bRelevance\b", rest)[0])[0]):
            return None
        title = " ".join(rest.split())[:60]
        unparsed = True
    body, labelled = _split_labelled(re.split(r"\bRelevance\b", rest)[0])
    urls = [u.rstrip(".,;)") for u in _URL_AT.findall(rest)]
    uuids = []
    for url in urls:
        for segment in urllib.parse.urlsplit(url).path.split("/"):
            found = _UUID.match(segment)
            if found:
                uuids.append(found.group(1).lower())
    idents = _find_identifiers(body)
    ident = idents[0] if idents else None
    source = {"number": number, "title": title, "ident": ident,
              "idents": idents, "labelled": labelled,
              "notes": _NOTE.findall(body), "unparsed": unparsed,
              "uuids": uuids,
              "doi_in_line": ident[1] if ident and ident[0] == "doi" else "",
              "author": "", "authors": [], "year": None, "venue": ""}
    if unparsed:
        return source
    text = _URL_AT.sub(" ", body)
    text = _DOI_AT.sub(" ", text)
    text = _ARXIV_AT.sub(" ", text).strip()
    year = _find_year(text)
    end = _sentence_end(text, year.start() if year else len(text))
    head = text[:end] if end is not None else text
    if (head.strip() and not re.search(r"\d", head)
            and _looks_like_names(head)):
        source["author"] = _first_author_of(head)
        source["authors"] = _authors_of(head)
        text = text[end + 1:] if end is not None else ""
        year = _find_year(text)
    if year:
        source["year"] = int(year.group(0))
        source["venue"] = _venue_name(_venue_chunk(text[:year.start()]))
    return source


def _venue_chunk(before):
    """The last sentence of `before`, joined to the one-word abbreviations
    before it (`Int. J. Human-Computer Studies`)."""
    pieces = re.split(r"(?<=\w)\.\s+", before.strip())
    chunk = pieces[-1]
    for prior in reversed(pieces[:-1]):
        if not (prior.isalpha() and len(prior) <= 6):
            break
        chunk = prior + ". " + chunk
    return chunk


_LOCATOR_AT_END = re.compile(
    r"[\s,;:]+(?:(?:pp?\.?|pages?|article|art\.?|no\.?|vol\.?|volume|issue)"
    r"\s*)?(?:\d+\s*[-\u2013\u2014]\s*\d+|[eE]?\d+)\s*$", re.I)


def _venue_name(chunk):
    """`chunk` without a parenthetical (closed or left open), the volume,
    issue, page range or article number that ends it, or edge punctuation."""
    name = re.sub(r"\s*\([^)]*\)", "", chunk)
    name = re.sub(r"\s*\([^)]*$", "", name).strip(" ,;:")
    while True:
        trimmed = _LOCATOR_AT_END.sub("", name).strip(" ,;:")
        if trimmed == name:
            return name.strip(" ,;:()")
        name = trimmed


def _first_author_of(authors_text):
    first = re.split(r"\s*(?:,|;|&|\band\b|\bet al\b)\s*", authors_text)[0]
    return re.sub(r"\(.*?\)", " ", first).strip(" .")


def _authors_of(authors_text):
    """The names of a list of authors in the order written, each with its own
    initials; a name after `et al.` is not part of the list."""
    text = re.sub(r"\(.*?\)", " ", authors_text)
    text = re.split(r"\bet\.?\s+al\b", text)[0]
    names = []
    for piece in re.split(r"\s*(?:,|;|&|\band\b)\s*", text):
        piece = piece.strip(" .")
        if not piece:
            continue
        if names and all(_is_initial(word, False) for word in piece.split()):
            names[-1] += " " + piece
        else:
            names.append(piece)
    return names


def _titles_agree(line_title, record_title):
    a, b = _fold_title(line_title), _fold_title(record_title)
    if a == b or a.replace(" ", "") == b.replace(" ", ""):
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short.split()) >= 3 and long_.startswith(short + " ")


_EVENT_KINDS = frozenset((
    "proceedings", "international", "annual", "joint", "symposium",
    "conference", "workshop", "congress", "meeting", "first", "second",
    "third", "fourth", "fifth", "sixth", "seventh", "eighth", "ninth",
    "tenth", "eleventh", "twelfth", "thirteenth", "fourteenth", "fifteenth",
    "sixteenth", "seventeenth", "eighteenth", "nineteenth", "twentieth",
    "twenty", "thirty", "forty", "fifty", "thirtieth", "fortieth",
    "fiftieth"))


_LEAD_WORDS = frozenset(("proceedings", "proc", "in", "of", "the"))
_ORDINAL = re.compile(r"^\d+(?:st|nd|rd|th)?$")


def build_venue_table(rows):
    """The venue table of `rows`, as `sourceslib.load_venue_names` returns
    them: short name folded to one word, to `{"words": [word tuple, ...],
    "kind": str}`. A row's `words` holds alternative word groups separated by
    `|`; a row with no words is left out."""
    table = {}
    for row in rows.get("venues", []):
        groups = [tuple(_fold(group).split())
                  for group in (row.get("words") or "").split("|")]
        key = _fold(row.get("name") or "").replace(" ", "")
        if key and any(groups):
            table[key] = {"words": [g for g in groups if g],
                          "kind": (row.get("kind") or "").strip().lower()}
    return table


def load_venue_table(project_file=None):
    """The venue table: the shipped `venue_names.yaml` with the project's
    `.compass/meta/venue_names.yaml` applied (see `sourceslib`)."""
    return build_venue_table(sourceslib.load_venue_names(project_file))


@functools.lru_cache(maxsize=None)
def _load_shipped_venue_table():
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        "venue_names.yaml")
    with open(path, encoding="utf-8") as handle:
        return build_venue_table(sourceslib.parse_practitioners(
            handle.read(), keys=sourceslib.VENUE_KEYS))


def _strip_venue_lead(value):
    """`value` without the words that lead a venue written in running text
    (`Proceedings of`, `Proc.`, `In`, `the`) and without an edition ordinal
    or a year before the name."""
    words = _strip_markup(value).split()
    while words and (_fold(words[0]) in _LEAD_WORDS
                     or _ORDINAL.match(_fold(words[0]))):
        words.pop(0)
    return " ".join(words)


def _find_venue_entry(value, table):
    """The table row of a venue written as one short name, once leading
    words, a publisher or society name and numbers are set aside; else
    `None`."""
    words = [w for w in _fold_title(_strip_venue_lead(value)).split()
             if w not in _ORGANISATIONS and not w[0].isdigit()]
    return table.get(words[0]) if len(words) == 1 else None


def _has_run(words, group):
    """True when `group` is a run of consecutive items of `words`."""
    size = len(group)
    return any(tuple(words[start:start + size]) == group
               for start in range(len(words) - size + 1))


def _entry_matches(entry, full):
    """True when the words of a table row, in order and adjoining, make up
    part of the venue name `full`."""
    words = _venue_words(full)[0]
    return any(_has_run(words, group) for group in entry["words"])


def _venue_words(value):
    """`(words, cuts)` for a venue name: its folded words that tell it apart,
    without a parenthetical, function words, a publisher or society name, and
    numbers, and the indices in `words` where a trailing qualifier opens (a
    word that follows `of`, as in `of the United States of America`)."""
    words, cuts, after_of = [], [], False
    for word in _fold_title(re.sub(r"\([^)]*\)", " ", value)).split():
        if word == "of":
            after_of = True
        elif word in _VENUE_FILLER:
            continue
        elif word in _ORGANISATIONS or word[0].isdigit():
            continue
        else:
            if after_of and len(words) >= 2:
                cuts.append(len(words))
            words.append(word)
            after_of = False
    return words, cuts


def _significant_words(value):
    """The words of `value` that tell a venue apart; see `_venue_words`."""
    return _venue_words(value)[0]


def _spells(acronym, words):
    """True when `acronym` splits into pieces that each start one word of
    `words`, one piece per word, in order, none left out (`vissoft` from
    `visualizing software`). Words that name the kind of event may open the
    name without a letter (`esem` from `international symposium empirical
    software engineering measurement`). A piece `o` may stand for an `on` or
    `of` the words lack."""
    @functools.lru_cache(maxsize=None)
    def fits(letter, index):
        if index == len(words):
            return letter == len(acronym)
        if letter == len(acronym):
            return False
        if acronym[letter] == "o" and fits(letter + 1, index):
            return True
        word = words[index]
        return any(
            acronym.startswith(word[:size], letter)
            and fits(letter + size, index + 1)
            for size in range(1, len(word) + 1))
    skipped = 0
    while skipped < len(words):
        if fits(0, skipped):
            return True
        if words[skipped] not in _EVENT_KINDS:
            return False
        skipped += 1
    return False


def _names_venue(acronym, full):
    """True when `acronym` is a word of the venue `full` or the word with
    `sig` before it (`chi`, `sigchi`)."""
    words, _ = _venue_words(full)
    return any(word == acronym or word == "sig" + acronym for word in words)


def _abbreviates(short, full, table):
    """True when `short` is a short name the venue table knows and `full`
    holds the words the table gives for it, or `short` is made of capitalised
    abbreviations (an organisation such as `IEEE` aside) whose letters, taken
    together, spell every significant word of `full`, a trailing qualifier
    such as `of the United States of America` aside, or that name the venue
    by its short name. A short name the table knows is compared only through
    the table."""
    entry = _find_venue_entry(short, table)
    if entry:
        return _entry_matches(entry, full)
    acronyms = []
    for word in _strip_markup(short).split():
        letters = re.sub(r"[\W\d_]+", "", word)
        if not letters or letters.lower() in _ORGANISATIONS:
            continue
        if len(letters) < 3 or not letters.isupper():
            return False
        acronyms.append(letters.lower())
    if not acronyms:
        return False
    words, cuts = _venue_words(full)
    joined = "".join(acronyms)
    return (_names_venue(joined, full)
            or any(_spells(joined, tuple(words[:end]))
                   for end in (len(words), *cuts)))


def _is_event_word(word):
    """True for a word that names the kind or the number of an event, or
    abbreviates one (`proc`, `int`)."""
    return word in _EVENT_KINDS or (
        len(word) >= 3 and any(kind.startswith(word) for kind in _EVENT_KINDS))


def _words_abbreviate(a, b):
    """True when the significant word lists `a` and `b` are as long as each
    other, once the longer one's leading words that name an event (`ninth
    international conference`) are set aside, and each word of one is the
    start of the word of the other (`hum factors`, `human factors`)."""
    a, b = sorted((list(a), list(b)), key=len)
    while len(b) > len(a) and _is_event_word(b[0]):
        b.pop(0)
    return bool(a) and len(a) == len(b) and all(
        x.startswith(y) or y.startswith(x) for x, y in zip(a, b))


def _venue_names(value):
    """The names a venue goes by: the whole name, the part before a colon
    when what follows describes the journal (`Human Factors: The Journal of
    the Human Factors and Ergonomics Society`), and the name without the
    words that lead it in running text (`Proceedings of`, `In`)."""
    names = [value]
    head, colon, tail = value.partition(":")
    if colon and _fold_title(tail).startswith("the "):
        names.append(head)
    stripped = _strip_venue_lead(value)
    if stripped and stripped != value:
        names.append(stripped)
    return names


def _venues_agree(line_venue, record_venue, table):
    """True when the two names can be one venue: they are the same name, they
    abbreviate each other word for word, or the record names the book series
    that holds the proceedings, which says nothing of the conference. A name
    that is only part of the other's words, apart from the words that name an
    event, is a different venue."""
    return any(
        _fold_title(a) == _fold_title(b)
        or _fold_title(b).startswith(_BOOK_SERIES)
        or _words_abbreviate(_significant_words(a), _significant_words(b))
        or _abbreviates(a, b, table) or _abbreviates(b, a, table)
        for a in _venue_names(line_venue) for b in _venue_names(record_venue))


def _years_agree(year, record, published=()):
    """True when `year` is one the record is dated to. A preprint record dates
    only the preprint, so a different year agrees only with a year that a
    record of the published version (`published`) is dated to."""
    return any(year == entry["year"] or year in entry.get("years", ())
               for entry in (record, *published))


def _list_author_mismatches(source, record):
    """`(line name, record name, position)` for each author the line lists,
    the first included, whose surname differs from the surname of the
    record's author at the same position. A line that lists fewer authors
    than the record, or ends in `et al.`, is compared as far as it goes."""
    found = []
    authors = record.get("authors") or []
    names = source["authors"] or ([source["author"]] if source["author"]
                                  else [])
    for position, name in enumerate(names):
        if position >= len(authors):
            break
        record_name = (_first_author_text(record) if position == 0
                       else authors[position].get("name") or "")
        line_forms, record_forms = (
            _line_surname_forms(name), _surname_forms(record_name))
        if line_forms and record_forms and not line_forms & record_forms:
            found.append((name, record_name, position + 1))
    return found


def _is_conference(line_venue, record_venue, table):
    """True when the venue is a conference: the table says so of the line's
    short name, else of the record's venue, else the record's venue names
    proceedings. A venue the table marks a journal is not one."""
    entry = _find_venue_entry(line_venue, table)
    if entry:
        return entry["kind"] == "conference"
    kinds = {e["kind"] for e in table.values() if _entry_matches(e, record_venue)}
    if "journal" in kinds:
        return False
    return "conference" in kinds or (
        "proceedings" in _venue_words(record_venue)[0])


def _is_next_year_of_conference(source, record, table):
    """True when the line names a conference with its year and the record of
    the proceedings is dated the year after it: a record that is not a
    preprint, whose year is the line's year plus one, and whose venue, when it
    names one, is the line's venue."""
    if record.get("service") == ARXIV or not source["venue"]:
        return False
    if record["year"] != source["year"] + 1:
        return False
    if record["venue"] and not _venues_agree(
            source["venue"], record["venue"], table):
        return False
    return _is_conference(source["venue"], record["venue"], table)


def check_source(source, record, fields=None, published=(), table=None):
    """The details of `source` that differ from `record`, as
    `(field, line value, record value, position)` tuples in the order author,
    year, venue, title; `position` is the 1-based place of the author a
    surname differs at, else `None`. A detail either side lacks is not
    compared. `fields` limits the comparison to the names it holds.
    `published` holds the records of the published version of a preprint
    record; the line's year is compared with them too. A conference year one
    before the record's year is reported as `conference_year` and not as a
    `year` difference, and one a parenthetical of the line states as the
    record's year (`year_stated`) is reported as such. `table` is the venue table (`load_venue_table`); the
    shipped one when `None`."""
    table = _load_shipped_venue_table() if table is None else table
    found = []
    if fields is None or "author" in fields:
        for name, record_name, position in _list_author_mismatches(
                source, record):
            found.append(("author", name, record_name, position))
    if (fields is None or "year" in fields) and (
            source["year"] and record["year"]
            and not _years_agree(source["year"], record, published)):
        dated = next((p["year"] for p in published if p["year"]),
                     record["year"])
        if (not published
                and _is_next_year_of_conference(source, record, table)):
            kind = "conference_year"
        elif _states_record_year(source["notes"], dated):
            kind = "year_stated"
        else:
            kind = "year"
        found.append((kind, str(source["year"]), str(dated), None))
    if (fields is None or "venue" in fields) and (
            source["venue"] and record["venue"]
            and not _venues_agree(source["venue"], record["venue"], table)):
        found.append(("venue", source["venue"], record["venue"], None))
    if (fields is None or "title" in fields) and (
            source["title"] and record["title"]
            and not _titles_agree(source["title"], record["title"])):
        found.append(("title", source["title"], record["title"], None))
    return found


# --- retrieved-record cache ------------------------------------------------

CACHE_FORMAT = "records-3:"


class RecordCache:
    """Records stored one file per identifier under `directory`; `None` for
    `directory` turns storing off. The file name is a hash of the
    identifier, so no identifier needs to be a legal file name. A file that
    is unreadable or not a record is ignored."""

    def __init__(self, directory):
        self.directory = directory

    def _path(self, key):
        digest = hashlib.sha256(
            (CACHE_FORMAT + key).encode("utf-8")).hexdigest()[:40]
        return os.path.join(self.directory, digest + ".json")

    def get(self, key):
        if not self.directory:
            return None
        try:
            with open(self._path(key), encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError):
            return None
        record = data.get("record") if isinstance(data, dict) else None
        if (not isinstance(record, dict) or data.get("key") != key
                or not isinstance(record.get("title"), str)
                or not isinstance(record.get("venue"), str)
                or not isinstance(record.get("authors"), list)
                or not isinstance(record.get("years"), list)
                or not all(isinstance(a, dict)
                           and isinstance(a.get("name"), str)
                           for a in record["authors"])
                or _year_of(record.get("year")) != record.get("year")):
            return None
        return record

    def put(self, key, record):
        if not self.directory:
            return
        try:
            os.makedirs(self.directory, exist_ok=True)
            path = self._path(key)
            temporary = path + ".part"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump({"key": key, "record": record}, handle)
            os.replace(temporary, path)
        except OSError:
            pass


def _is_published(record):
    """True when `record` names the published version of a work: a DOI that
    is not an arXiv one, or a venue that is not arXiv."""
    return bool(
        (record["doi"] and not record["doi"].startswith(_ARXIV_DOI_PREFIX))
        or (record["venue"] and "arxiv" not in _fold_title(record["venue"])))


def verify_sources(client, cache, sources, table=None):
    """Check each source against the record retrieved for each identifier it
    names. A second identifier on a line (an arXiv id beside a DOI) is checked
    for author and title only, as a preprint and its journal version differ in
    year and venue. A line whose year differs from a preprint record's is
    compared with the published version: Semantic Scholar's record of the
    same arXiv id and the Crossref record of each DOI either names. Returns
    `{"events": [...], "stopped": bool}`; an event is one of `uuid` (a URL
    path segment shaped like a UUID, with the line's DOI), `no_identifier`,
    `unparsed` (a numbered line with an identifier and no bold title),
    `unretrieved` (no service returned a record, or the call budget ended
    first), `year_unchecked` (the year differs from a preprint record's and
    the services that could name the published version did not answer) and
    `mismatch` (`field`, `line`, `record`, `position`), `conference_year` (the
    line's conference year is the year before the record's; `line`, `record`)
    `year_stated` (a parenthetical of the line states the record's year;
    `line`, `record`) and `labelled` (an id after a label such as `Follow-on:` was retrieved:
    `label`, `id`, `record_title`, `record_year`; its record is not compared
    with the line, and one not retrieved is an `unretrieved` event with the
    `label`). A record in the cache is used after the call budget ends.
    `table` is the venue table (`load_venue_table`); the shipped one when
    `None`."""
    table = _load_shipped_venue_table() if table is None else table
    events = []
    memo = {}
    stopped = False

    def fetch(key, asks):
        nonlocal stopped
        if key not in memo:
            record = cache.get(key)
            if record is None and not stopped:
                try:
                    for service, kind, ident in asks:
                        found = client.retrieve(service, kind, ident)
                        if found and (found["title"] or found["authors"]):
                            cache.put(key, found)
                            record = found
                            break
                except BudgetExhausted:
                    stopped = True
            memo[key] = record
        return memo[key]

    def retrieve(kind, ident):
        return fetch(f"{kind}:{ident}", [
            (service, kind, ident) for service in RETRIEVAL_ORDER[kind]])

    def retrieve_published(record, ident):
        """The records of the published version of the preprint `record`
        with arXiv id `ident`."""
        found = []
        listed = fetch(f"published:{ident}", [(SEMANTIC, "arxiv", ident)])
        if listed and _is_published(listed):
            found.append(listed)
        dois = []
        for entry in (record, listed):
            doi = entry["doi"] if entry else ""
            if doi and not doi.startswith(_ARXIV_DOI_PREFIX) and (
                    doi not in dois):
                dois.append(doi)
        for doi in dois:
            registered = retrieve("doi", doi)
            if registered:
                found.append(registered)
        return found

    for source in sources:
        base = {"number": source["number"], "title": source["title"]}
        for uuid in source["uuids"]:
            events.append({**base, "kind": "uuid", "uuid": uuid,
                           "doi": source["doi_in_line"]})
        if source["unparsed"]:
            events.append({**base, "kind": "unparsed"})
            continue
        if not source["idents"]:
            events.append({**base, "kind": "no_identifier"})
        for position, (kind, ident) in enumerate(source["idents"]):
            record = retrieve(kind, ident)
            if record is None:
                events.append({**base, "kind": "unretrieved", "id": ident,
                               "budget": stopped})
                continue
            fields = None if position == 0 else ("author", "title")
            published = []
            if (fields is None and record.get("service") == ARXIV
                    and source["year"] and record["year"]
                    and not _years_agree(source["year"], record)):
                published = retrieve_published(record, ident)
                if not published and (stopped or SEMANTIC in client.stopped):
                    events.append({**base, "kind": "year_unchecked"})
                    fields = ("author", "venue", "title")
            for field, line_value, record_value, place in check_source(
                    source, record, fields, published, table):
                if field in ("conference_year", "year_stated"):
                    events.append({**base, "kind": field,
                                   "line": line_value, "record": record_value})
                    continue
                events.append({**base, "kind": "mismatch", "field": field,
                               "line": line_value, "record": record_value,
                               "position": place})
        for label, kind, ident in source["labelled"]:
            record = retrieve(kind, ident)
            if record is None:
                events.append({**base, "kind": "unretrieved", "id": ident,
                               "label": label, "budget": stopped})
            else:
                events.append({**base, "kind": "labelled", "label": label,
                               "id": ident, "record_title": record["title"],
                               "record_year": record["year"]})
    return {"events": events, "stopped": stopped}
