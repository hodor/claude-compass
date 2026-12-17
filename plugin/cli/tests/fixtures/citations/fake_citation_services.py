"""In-memory stand-ins for the OpenAlex and Semantic Scholar APIs.

`FakeServices` is an injected opener: called with a `urllib.request.Request`,
it answers from a small `World` of works with JSON shaped like the two
services' documented replies, and records every call with the virtual time it
arrived at. `FakeClock` is the injected clock: `sleep` advances virtual time and
nothing waits. No real key and no network connection is involved.

Identifier matching is by substring over the unquoted request URL, so the
fake answers whichever URL spelling a client chooses (a path lookup, a filter,
a batch body).
"""

import email.message
import io
import json
import urllib.error
import urllib.parse
import urllib.request


class FakeClock:
    """Virtual time. `sleep(seconds)` moves `now` forward without waiting."""

    def __init__(self, start=1000.0):
        self.now = float(start)
        self.slept = []

    def monotonic(self):
        return self.now

    def time(self):
        return self.now

    def perf_counter(self):
        return self.now

    def sleep(self, seconds):
        seconds = max(0.0, float(seconds))
        self.slept.append(seconds)
        self.now += seconds


def make_work(key, doi, oa_id, s2_id, *, year=2020, title=None, refs=(),
              oa_cited=10, s2_cited=None, percentile=None, fwci=None,
              arxiv=None, venue="Journal of Fixtures", kind="article",
              s2_doi=None, s2_title=None, no_oa=False, no_s2=False):
    """One work. `refs` names the keys of the works it cites. `percentile`
    is OpenAlex's `citation_normalized_percentile` value (None for a null).
    `s2_doi` and `s2_title` override how Semantic Scholar spells them."""
    return {
        "key": key, "doi": doi, "oa_id": oa_id, "s2_id": s2_id,
        "year": year, "title": title or f"Title of {key}",
        "refs": list(refs), "oa_cited": oa_cited,
        "s2_cited": oa_cited if s2_cited is None else s2_cited,
        "percentile": percentile, "fwci": fwci, "arxiv": arxiv,
        "venue": venue, "kind": kind, "s2_doi": s2_doi or doi,
        "s2_title": s2_title or title or f"Title of {key}",
        "no_oa": no_oa, "no_s2": no_s2,
    }


class World:
    def __init__(self, works):
        self.works = list(works)
        self.by_key = {w["key"]: w for w in self.works}

    def citers(self, key):
        return [w for w in self.works if key in w["refs"]]

    def references(self, key):
        return [self.by_key[k] for k in self.by_key[key]["refs"]]

    def identifiers(self, work, service):
        ids = [work["oa_id"].lower()] if service == "openalex" else [
            work["s2_id"].lower()]
        ids.append(work["doi"].lower())
        if work["arxiv"]:
            ids.append(work["arxiv"].lower())
        return ids

    def find_all(self, text, service):
        text = urllib.parse.unquote(text).lower()
        found = []
        for work in self.works:
            if service == "openalex" and work["no_oa"]:
                continue
            if service == "s2" and work["no_s2"]:
                continue
            ids = self.identifiers(work, service)
            if any(i and i in text for i in ids):
                found.append(work)
        return found


def oa_json(work):
    percentile = work["percentile"]
    return {
        "id": f"https://openalex.org/{work['oa_id']}",
        "doi": f"https://doi.org/{work['doi']}" if work["doi"] else None,
        "title": work["title"],
        "display_name": work["title"],
        "publication_year": work["year"],
        "type": work["kind"],
        "cited_by_count": work["oa_cited"],
        "referenced_works": [
            f"https://openalex.org/{ref}" for ref in work.get("ref_oa_ids", [])],
        "referenced_works_count": len(work["refs"]),
        "primary_location": {"source": {"display_name": work["venue"]}},
        "citation_normalized_percentile": (
            None if percentile is None else {
                "value": percentile, "is_in_top_1_percent": False,
                "is_in_top_10_percent": False}),
        "fwci": work["fwci"],
        "ids": {"openalex": f"https://openalex.org/{work['oa_id']}",
                **({"doi": f"https://doi.org/{work['doi']}"}
                   if work["doi"] else {})},
    }


def s2_json(work):
    external = {"DOI": work["s2_doi"]} if work["s2_doi"] else {}
    if work["arxiv"]:
        external["ArXiv"] = work["arxiv"]
    return {
        "paperId": work["s2_id"],
        "externalIds": external,
        "title": work["s2_title"],
        "year": work["year"],
        "venue": work["venue"],
        "publicationTypes": ["JournalArticle"],
        "citationCount": work["s2_cited"],
        "referenceCount": len(work["refs"]),
    }


class FakeResponse(io.BytesIO):
    def __init__(self, payload):
        super().__init__(json.dumps(payload).encode("utf-8"))
        self.status = 200
        self.code = 200
        self.headers = {"Content-Type": "application/json"}

    def getcode(self):
        return 200

    def info(self):
        return self.headers

    def geturl(self):
        return ""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def make_http_error(url, code, retry_after=None, message=None):
    headers = email.message.Message()
    if retry_after is not None:
        headers["Retry-After"] = str(retry_after)
    return urllib.error.HTTPError(
        url, code, message or f"HTTP {code}", headers, io.BytesIO(b""))


class FakeServices:
    """The injected opener. `calls` holds one dict per request: host, url,
    path, the virtual time and a `service` tag (`openalex` or `s2`)."""

    OPENALEX_HOST = "api.openalex.org"
    S2_HOST = "api.semanticscholar.org"

    def __init__(self, world, clock=None, openalex_status=None,
                 s2_status=None, retry_after=78085, leak_in_errors=False):
        self.world = world
        self.clock = clock
        self.openalex_status = openalex_status
        self.s2_status = s2_status
        self.retry_after = retry_after
        self.leak_in_errors = leak_in_errors
        self.calls = []
        self._link_references()

    def _link_references(self):
        for work in self.world.works:
            work["ref_oa_ids"] = [
                self.world.by_key[k]["oa_id"] for k in work["refs"]]

    def now(self):
        return self.clock.monotonic() if self.clock else 0.0

    def open(self, request, *args, **kwargs):
        return self(request, *args, **kwargs)

    def __call__(self, request, *args, **kwargs):
        if isinstance(request, str):
            request = urllib.request.Request(request)
        parsed = urllib.parse.urlparse(request.full_url)
        host = parsed.hostname
        service = "openalex" if host == self.OPENALEX_HOST else (
            "s2" if host == self.S2_HOST else "other")
        self.calls.append({"host": host, "url": request.full_url,
                           "path": parsed.path, "time": self.now(),
                           "service": service})
        if service == "other":
            raise make_http_error(request.full_url, 404)
        status = self.openalex_status if service == "openalex" else self.s2_status
        if status:
            raise self._error(request, status)
        if service == "openalex":
            return self._openalex(request, parsed)
        return self._s2(request, parsed)

    def _error(self, request, status):
        retry = self.retry_after if status == 429 else None
        message = f"HTTP {status}"
        if self.leak_in_errors:
            message = (f"HTTP {status} for {request.full_url} "
                       f"{dict(request.header_items())}")
        return make_http_error(request.full_url, status, retry, message)

    def calls_to(self, service):
        return [c for c in self.calls if c["service"] == service]

    @staticmethod
    def _limit(query, names, default=1000):
        for name in names:
            if name in query:
                try:
                    return int(query[name][0])
                except ValueError:
                    return default
        return default

    def _openalex(self, request, parsed):
        query = urllib.parse.parse_qs(parsed.query)
        path = urllib.parse.unquote(parsed.path)
        world = self.world
        if path.rstrip("/") == "/works":
            expression = " ".join(query.get("filter", []))
            lowered = expression.lower()
            if "cites:" in lowered:
                target = world.find_all(lowered.split("cites:", 1)[1], "openalex")
                works = world.citers(target[0]["key"]) if target else []
            elif "cited_by:" in lowered:
                target = world.find_all(
                    lowered.split("cited_by:", 1)[1], "openalex")
                works = world.references(target[0]["key"]) if target else []
            else:
                works = world.find_all(expression, "openalex")
            works = [w for w in works if not w["no_oa"]]
            cursor = query.get("cursor", ["*"])[0]
            page = int(query.get("page", ["1"])[0])
            if cursor != "*" or page > 1:
                works = []
            limit = self._limit(query, ("per-page", "per_page"))
            works = works[:limit]
            return FakeResponse({
                "meta": {"count": len(works), "next_cursor": None,
                         "per_page": limit, "page": page},
                "results": [oa_json(w) for w in works]})
        found = world.find_all(path, "openalex")
        if not found:
            raise make_http_error(request.full_url, 404)
        return FakeResponse(oa_json(found[0]))

    def _s2(self, request, parsed):
        query = urllib.parse.parse_qs(parsed.query)
        path = urllib.parse.unquote(parsed.path)
        world = self.world
        if path.rstrip("/").endswith("/paper/batch"):
            body = json.loads(request.data.decode("utf-8")) if request.data else {}
            works = world.find_all(" ".join(body.get("ids", [])), "s2")
            return FakeResponse([s2_json(w) for w in works])
        for suffix, key in (("/references", "citedPaper"),
                            ("/citations", "citingPaper")):
            if path.rstrip("/").endswith(suffix):
                head = path.rsplit(suffix, 1)[0]
                target = world.find_all(head, "s2")
                if not target:
                    raise make_http_error(request.full_url, 404)
                works = (world.references(target[0]["key"])
                         if suffix == "/references"
                         else world.citers(target[0]["key"]))
                works = [w for w in works if not w["no_s2"]]
                offset = int(query.get("offset", ["0"])[0])
                limit = self._limit(query, ("limit",))
                page = works[offset:offset + limit]
                return FakeResponse({
                    "offset": offset,
                    "data": [{key: s2_json(w)} for w in page]})
        found = world.find_all(path, "s2")
        if not found:
            raise make_http_error(request.full_url, 404)
        payload = s2_json(found[0])
        fields = ",".join(query.get("fields", []))
        if "references" in fields:
            payload["references"] = [s2_json(w) for w in world.references(
                found[0]["key"]) if not w["no_s2"]]
        if "citations" in fields:
            payload["citations"] = [s2_json(w) for w in world.citers(
                found[0]["key"]) if not w["no_s2"]]
        return FakeResponse(payload)


def run_citations(args, services=None, clock=None):
    """Run `compass citations <args>` in process with the fake opener and
    clock injected. Returns (exit code, stdout, stderr)."""
    import contextlib
    import importlib

    citations = importlib.import_module("commands.citations")
    out, err = io.StringIO(), io.StringIO()
    kwargs = {}
    if services is not None:
        kwargs["opener"] = services
    if clock is not None:
        kwargs["clock"] = clock
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = citations.run(list(args), **kwargs)
    return code, out.getvalue(), err.getvalue()


def read_ledger(path):
    """The ledger's events, one parsed object per JSON line."""
    text = open(path, encoding="utf-8").read()
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def event_kind(event):
    return event.get("kind") or event.get("event")


def collect_kind(events, kind):
    return [e for e in events if event_kind(e) == kind]


def normalise_doi(value):
    value = (value or "").strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if value.startswith(prefix):
            value = value[len(prefix):]
    return value
