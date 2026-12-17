"""In-memory stand-ins for the OpenAlex and Semantic Scholar replies that
`compass terms` reads.

`FakeTermServices` is an injected opener: called with a
`urllib.request.Request`, it answers from a `TermWorld` with JSON shaped like
the services' documented replies and records every call with the virtual time
it arrived at. No real key and no network connection is involved.

OpenAlex answers:

- a title-and-abstract search (a `filter` of `title_and_abstract.search:<term>`
  or a `search` parameter) with `meta.count` taken from `TermWorld.hits`;
- a keyword lookup (`/keywords` with `search`, or a works filter on
  `keywords.*`) from `TermWorld.keywords`; the `/keywords` search is fuzzy, so
  it also returns near-miss keywords that share a word with the query;
- a seed lookup (a path under `/works/` or an identifier filter) with the
  seed's `keywords` and `topics`.

Semantic Scholar answers a seed lookup with its `fieldsOfStudy` only when the
world is built with `s2_fields=True`.
"""

import json
import os
import sys
import urllib.parse
import urllib.request

_CITATION_FIXTURES = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "citations")
if _CITATION_FIXTURES not in sys.path:
    sys.path.insert(0, _CITATION_FIXTURES)

from fake_citation_services import (  # noqa: E402
    FakeClock, FakeResponse, make_http_error)

__all__ = ["FakeClock", "FakeTermServices", "TermWorld", "make_seed",
           "run_terms"]


def make_seed(doi, oa_id, s2_id, keywords=(), topics=(), fields=()):
    """One seed paper with the terms OpenAlex lists for it (`keywords`,
    `topics`) and the fields of study Semantic Scholar lists for it."""
    return {"doi": doi, "oa_id": oa_id, "s2_id": s2_id,
            "keywords": list(keywords), "topics": list(topics),
            "fields": list(fields)}


class TermWorld:
    """`seeds` are `make_seed` dicts, `hits` maps a lower-case term to its
    OpenAlex title-and-abstract match count, `keywords` lists the terms
    OpenAlex holds as keywords, and `s2_fields` says whether Semantic Scholar
    replies carry `fieldsOfStudy`."""

    def __init__(self, seeds=(), hits=None, keywords=(), s2_fields=False):
        self.seeds = list(seeds)
        self.hits = {k.lower(): v for k, v in (hits or {}).items()}
        self.keywords = [k.lower() for k in keywords]
        self.s2_fields = s2_fields

    def find_seeds(self, text, service):
        text = urllib.parse.unquote(text).lower()
        found = []
        for seed in self.seeds:
            ids = [seed["doi"].lower(),
                   (seed["oa_id"] if service == "openalex"
                    else seed["s2_id"]).lower()]
            if any(i and i in text for i in ids):
                found.append(seed)
        return found


def _strip(text):
    return urllib.parse.unquote_plus(text).strip().strip('"').strip().lower()


def _oa_seed_json(seed):
    return {
        "id": f"https://openalex.org/{seed['oa_id']}",
        "doi": f"https://doi.org/{seed['doi']}",
        "title": f"Title of {seed['doi']}",
        "display_name": f"Title of {seed['doi']}",
        "publication_year": 2020,
        "keywords": [
            {"id": f"https://openalex.org/keywords/{i}", "display_name": name,
             "score": 0.5} for i, name in enumerate(seed["keywords"])],
        "topics": [
            {"id": f"https://openalex.org/T{i}", "display_name": name,
             "score": 0.9} for i, name in enumerate(seed["topics"])],
        "primary_topic": (
            {"id": "https://openalex.org/T0",
             "display_name": seed["topics"][0], "score": 0.9}
            if seed["topics"] else None),
    }


def _s2_seed_json(seed, with_fields):
    payload = {"paperId": seed["s2_id"],
               "externalIds": {"DOI": seed["doi"]},
               "title": f"Title of {seed['doi']}", "year": 2020}
    if with_fields:
        payload["fieldsOfStudy"] = list(seed["fields"])
        payload["s2FieldsOfStudy"] = [
            {"category": name, "source": "external"} for name in seed["fields"]]
    return payload


class FakeTermServices:
    """The injected opener. `calls` holds one dict per request: host, url,
    path, the unquoted `expression` (the search filter or search text, `""`
    for other requests), headers, the virtual time and a `service` tag
    (`openalex` or `s2`)."""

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

    def now(self):
        return self.clock.monotonic() if self.clock else 0.0

    def open(self, request, *args, **kwargs):
        return self(request, *args, **kwargs)

    def calls_to(self, service):
        return [c for c in self.calls if c["service"] == service]

    def __call__(self, request, *args, **kwargs):
        if isinstance(request, str):
            request = urllib.request.Request(request)
        parsed = urllib.parse.urlparse(request.full_url)
        host = parsed.hostname
        service = "openalex" if host == self.OPENALEX_HOST else (
            "s2" if host == self.S2_HOST else "other")
        query = urllib.parse.parse_qs(parsed.query)
        expression = ""
        if service == "openalex" and parsed.path.rstrip("/").endswith("/works"):
            expression = " ".join(query.get("filter", []) + query.get(
                "search", []))
        elif service == "openalex" and parsed.path.rstrip("/").endswith(
                "/keywords"):
            expression = " ".join(query.get("search", []))
        self.calls.append({
            "host": host, "url": request.full_url, "path": parsed.path,
            "expression": expression, "time": self.now(),
            "headers": dict(request.header_items()), "service": service})
        if service == "other":
            raise make_http_error(request.full_url, 404)
        status = self.openalex_status if service == "openalex" else (
            self.s2_status)
        if status:
            raise self._error(request, status)
        if service == "openalex":
            return self._openalex(request, parsed, query)
        return self._s2(request, parsed)

    def _error(self, request, status):
        retry = self.retry_after if status == 429 else None
        message = f"HTTP {status}"
        if self.leak_in_errors:
            message = (f"HTTP {status} for {request.full_url} "
                       f"{dict(request.header_items())}")
        return make_http_error(request.full_url, status, retry, message)

    def _openalex(self, request, parsed, query):
        world = self.world
        path = urllib.parse.unquote(parsed.path).rstrip("/")
        if path.endswith("/keywords"):
            return self._keyword_search(" ".join(query.get("search", [])))
        if path.endswith("/works"):
            filters = " ".join(query.get("filter", []))
            lowered = urllib.parse.unquote_plus(filters).lower()
            if "title_and_abstract.search:" in lowered:
                term = _strip(lowered.split("title_and_abstract.search:", 1)[1])
                return self._count(world.hits.get(term, 0))
            if "search" in query and "filter" not in query:
                return self._count(world.hits.get(_strip(query["search"][0]), 0))
            if "keyword" in lowered:
                value = _strip(lowered.rsplit(":", 1)[-1])
                return self._count(1 if value in world.keywords else 0)
            seeds = world.find_seeds(filters, "openalex")
            return FakeResponse({
                "meta": {"count": len(seeds), "next_cursor": None},
                "results": [_oa_seed_json(s) for s in seeds]})
        found = world.find_seeds(path, "openalex")
        if not found:
            raise make_http_error(request.full_url, 404)
        return FakeResponse(_oa_seed_json(found[0]))

    @staticmethod
    def _count(count):
        return FakeResponse({"meta": {"count": count, "next_cursor": None},
                             "results": []})

    def _keyword_search(self, text):
        words = set(_strip(text).split())
        results = [
            {"id": f"https://openalex.org/keywords/{name.replace(' ', '-')}",
             "display_name": name, "works_count": 10}
            for name in self.world.keywords if words & set(name.split())]
        return FakeResponse({
            "meta": {"count": len(results), "next_cursor": None},
            "results": results})

    def _s2(self, request, parsed):
        world = self.world
        if parsed.path.rstrip("/").endswith("/paper/batch"):
            body = json.loads(request.data.decode("utf-8")) if request.data else {}
            seeds = world.find_seeds(" ".join(body.get("ids", [])), "s2")
            return FakeResponse([_s2_seed_json(s, world.s2_fields)
                                 for s in seeds])
        found = world.find_seeds(parsed.path, "s2")
        if not found:
            raise make_http_error(request.full_url, 404)
        return FakeResponse(_s2_seed_json(found[0], world.s2_fields))


def run_terms(args, services=None, clock=None):
    """Run `compass terms <args>` in process with the fake opener and clock
    injected. Returns (exit code, stdout, stderr)."""
    import contextlib
    import importlib
    import io

    terms = importlib.import_module("commands.terms")
    out, err = io.StringIO(), io.StringIO()
    kwargs = {}
    if services is not None:
        kwargs["opener"] = services
    if clock is not None:
        kwargs["clock"] = clock
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = terms.run(list(args), **kwargs)
    return code, out.getvalue(), err.getvalue()
