"""Fake title-search and record-retrieval services for `compass citations
lookup` and `verify`.

`LookupServices` is an injected opener. It answers by host and path:

- Semantic Scholar: `/graph/v1/paper/search/match` and `/graph/v1/paper/search`
  (title search; the query comes from the `query` parameter) and
  `/graph/v1/paper/DOI:<doi>`, `/graph/v1/paper/ARXIV:<id>` or a paper id
  (record retrieval). A title match with no result answers HTTP 404, as the
  service does.
- arXiv (`export.arxiv.org/api/query`): an Atom feed. `search_query` runs a
  title search; `id_list` retrieves records, and an id it does not hold
  answers the one-entry feed titled "Error" the real API sends.
- OpenAlex (`api.openalex.org/works`): a search by the `search` parameter or a
  `title.search:` style `filter`, with a `results` list of work objects.
- Crossref (`api.crossref.org/works/<doi>`): `{"message": {...}}`; a DOI it
  does not hold answers HTTP 404.

A title search asks the `searches` mapping for a function from the query text
to the papers the service lists, whatever their titles, which is how a fuzzy
engine returns a derivative or an unrelated paper for a short query. The
helpers `search_exact_titles`, `serve_papers` and `find_nothing` build those
functions. The fake ignores any year the request carries; a client that wants
a year-restricted match has to check the year itself.

Record retrieval answers from the same `papers`, limited to the services a
paper is `on`. `served_ids` collects every DOI and arXiv id the fake put into
any reply, so a test can prove a printed id was retrieved, not invented.
`calls` holds one dict per request: `service`, `host`, `url`, `path`, `query`,
`headers` (lower-cased names) and the virtual `time`.

No real key and no network connection is involved.
"""

import hashlib
import io
import json
import re
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

from fake_citation_services import make_http_error

SERVICES = ("crossref", "arxiv", "s2", "openalex")
HOST_SERVICE = {
    "api.semanticscholar.org": "s2",
    "export.arxiv.org": "arxiv",
    "arxiv.org": "arxiv",
    "api.openalex.org": "openalex",
    "api.crossref.org": "crossref",
}

DOI_PATTERN = re.compile(r"10\.\d{4,9}/[^\s\"'\\<>|,;]+")
ARXIV_PATTERN = re.compile(r"(?<![\d.])\d{4}\.\d{4,5}(?![\d])")


def make_paper(title, *, doi=None, arxiv=None, year=2020,
               authors=(("Ingrid", "Halvorsen"),), venue="",
               on=SERVICES, wrap_arxiv_title=True):
    """One paper. `authors` holds `(given, family)` tuples or a plain string
    for an organisation. `on` names the services that retrieve it by id."""
    return {"title": title, "doi": doi, "arxiv": arxiv, "year": year,
            "authors": list(authors), "venue": venue, "on": tuple(on),
            "wrap_arxiv_title": wrap_arxiv_title,
            "s2_id": hashlib.sha1(title.encode("utf-8")).hexdigest()}


def normalise_text(text):
    return re.sub(r"[\W_]+", " ", (text or "").lower()).strip()


def search_exact_titles(papers):
    """A search function: the papers whose title equals the query once case,
    punctuation and spacing are ignored."""
    def search(query):
        return [p for p in papers
                if normalise_text(p["title"]) == normalise_text(query)]
    return search


def serve_papers(papers):
    """A search function that lists `papers` whatever the query."""
    return lambda query: list(papers)


def find_nothing(query):
    return []


def join_full_name(author):
    if isinstance(author, str):
        return author
    given, family = author
    return f"{given} {family}".strip()


def build_s2_json(paper):
    external = {}
    if paper["doi"]:
        external["DOI"] = paper["doi"]
    if paper["arxiv"]:
        external["ArXiv"] = paper["arxiv"]
    return {"paperId": paper["s2_id"], "externalIds": external,
            "title": paper["title"], "year": paper["year"],
            "venue": paper["venue"],
            "authors": [{"authorId": str(i), "name": join_full_name(a)}
                        for i, a in enumerate(paper["authors"])]}


def build_openalex_json(paper):
    return {
        "id": "https://openalex.org/W" + str(
            int(hashlib.sha1(paper["title"].encode("utf-8")).hexdigest()[:8],
                16)),
        "doi": f"https://doi.org/{paper['doi']}" if paper["doi"] else None,
        "title": paper["title"], "display_name": paper["title"],
        "publication_year": paper["year"], "type": "article",
        "authorships": [{"author": {"display_name": join_full_name(a)}}
                        for a in paper["authors"]],
        "primary_location": {"source": (
            {"display_name": paper["venue"]} if paper["venue"] else None)},
        "ids": {**({"doi": f"https://doi.org/{paper['doi']}"}
                   if paper["doi"] else {})},
    }


def build_crossref_json(paper):
    authors = []
    for author in paper["authors"]:
        if isinstance(author, str):
            authors.append({"name": author, "sequence": "additional"})
        else:
            authors.append({"given": author[0], "family": author[1],
                            "sequence": "additional"})
    if authors:
        authors[0]["sequence"] = "first"
    date = {"date-parts": [[paper["year"]]]}
    return {"status": "ok", "message-type": "work", "message": {
        "DOI": paper["doi"], "title": [paper["title"]],
        "container-title": [paper["venue"]] if paper["venue"] else [],
        "author": authors, "issued": date, "published": date,
        "type": "journal-article"}}


def build_arxiv_entry(paper):
    title = paper["title"]
    if paper["wrap_arxiv_title"] and " " in title:
        title = title.replace(" ", "\n  ", 1)
    authors = "".join(f"<author><name>{escape(join_full_name(a))}</name></author>"
                      for a in paper["authors"])
    doi = (f"<arxiv:doi>{escape(paper['doi'])}</arxiv:doi>"
           if paper["doi"] else "")
    return (f"<entry><id>http://arxiv.org/abs/{paper['arxiv']}v2</id>"
            f"<published>{paper['year']}-01-15T10:00:00Z</published>"
            f"<title>{escape(title)}</title>{authors}{doi}</entry>")


ARXIV_ERROR_ENTRY = (
    "<entry><id>http://arxiv.org/api/errors#incorrect_id_format</id>"
    "<title>Error</title><summary>incorrect id format</summary>"
    "<author><name>arXiv api core</name></author></entry>")


def build_arxiv_feed(entries):
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            '<feed xmlns="http://www.w3.org/2005/Atom" '
            'xmlns:arxiv="http://arxiv.org/schemas/atom">'
            + "".join(entries) + "</feed>")


class Reply(io.BytesIO):
    def __init__(self, body, content_type="application/json"):
        if not isinstance(body, bytes):
            body = (json.dumps(body) if not isinstance(body, str)
                    else body).encode("utf-8")
        super().__init__(body)
        self.status = 200
        self.code = 200
        self.headers = {"Content-Type": content_type}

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


def strip_version(arxiv_id):
    return re.sub(r"v\d+$", "", arxiv_id.strip().lower())


class LookupServices:
    def __init__(self, papers=(), searches=None, clock=None, status=None,
                 search_status=None, raw=None, retry_after=78085,
                 leak_in_errors=False):
        self.papers = list(papers)
        self.searches = dict(searches or {})
        self.clock = clock
        self.status = dict(status or {})
        self.search_status = dict(search_status or {})
        self.raw = dict(raw or {})
        self.retry_after = retry_after
        self.leak_in_errors = leak_in_errors
        self.calls = []
        self.served_ids = set()

    def open(self, request, *args, **kwargs):
        return self(request, *args, **kwargs)

    def list_calls_to(self, service):
        return [c for c in self.calls if c["service"] == service]

    def __call__(self, request, *args, **kwargs):
        if isinstance(request, str):
            request = urllib.request.Request(request)
        parsed = urllib.parse.urlsplit(request.full_url)
        service = HOST_SERVICE.get(parsed.hostname, "other")
        query = urllib.parse.parse_qs(parsed.query)
        path = urllib.parse.unquote(parsed.path)
        self.calls.append({
            "service": service, "host": parsed.hostname,
            "url": request.full_url, "path": path, "query": query,
            "headers": {k.lower(): v for k, v in request.header_items()},
            "time": self.clock.monotonic() if self.clock else 0.0})
        if service == "other":
            raise make_http_error(request.full_url, 404)
        kind = "search" if self._is_search(service, path, query) else "id"
        status = self.status.get(service)
        if kind == "search" and self.search_status.get(service):
            status = self.search_status[service]
        if status:
            raise self._build_error(request, status)
        if (service, kind) in self.raw:
            return Reply(self.raw[(service, kind)],
                         "application/atom+xml" if service == "arxiv"
                         else "application/json")
        handler = getattr(self, f"_answer_{service}")
        return handler(request, path, query, kind)

    @staticmethod
    def _is_search(service, path, query):
        if service == "s2":
            return "/paper/search" in path
        if service == "arxiv":
            return "id_list" not in query
        if service == "openalex":
            return True
        return False

    def _build_error(self, request, status):
        retry = self.retry_after if status == 429 else None
        message = f"HTTP {status}"
        if self.leak_in_errors:
            message = (f"HTTP {status} for {request.full_url} "
                       f"{dict(request.header_items())}")
        return make_http_error(request.full_url, status, retry, message)

    def _serve(self, papers):
        for paper in papers:
            if paper["doi"]:
                self.served_ids.add(paper["doi"].lower())
            if paper["arxiv"]:
                self.served_ids.add(strip_version(paper["arxiv"]))
        return papers

    def _search(self, service, query_text):
        function = self.searches.get(service, find_nothing)
        return self._serve(list(function(query_text)))

    def _answer_s2(self, request, path, query, kind):
        if kind == "search":
            found = self._search("s2", (query.get("query") or [""])[0])
            if path.rstrip("/").endswith("/search/match"):
                if not found:
                    raise make_http_error(request.full_url, 404)
                return Reply({"data": [build_s2_json(found[0])]})
            return Reply({"total": len(found), "offset": 0,
                          "data": [build_s2_json(p) for p in found]})
        ident = path.split("/paper/", 1)[-1].strip("/")
        lowered = ident.lower()
        found = None
        for paper in self.papers:
            if "s2" not in paper["on"]:
                continue
            if paper["doi"] and lowered == "doi:" + paper["doi"].lower():
                found = paper
            elif paper["arxiv"] and lowered.startswith("arxiv:") and (
                    strip_version(lowered[6:]) == strip_version(
                        paper["arxiv"])):
                found = paper
            elif lowered == paper["s2_id"]:
                found = paper
        if not found:
            raise make_http_error(request.full_url, 404)
        self._serve([found])
        return Reply(build_s2_json(found))

    def _answer_arxiv(self, request, path, query, kind):
        if kind == "search":
            text = (query.get("search_query") or [""])[0]
            text = re.sub(r"\b(ti|all|abs|title):", " ", text)
            text = re.sub(r"\s+AND\s+", " ", text).replace('"', " ")
            found = self._search("arxiv", text.strip())
            return Reply(build_arxiv_feed(build_arxiv_entry(p) for p in found),
                         "application/atom+xml")
        entries = []
        for wanted in (query.get("id_list") or [""])[0].split(","):
            match = [p for p in self.papers
                     if "arxiv" in p["on"] and p["arxiv"]
                     and strip_version(p["arxiv"]) == strip_version(wanted)]
            entries.extend(build_arxiv_entry(p) for p in self._serve(match))
            if not match:
                entries.append(ARXIV_ERROR_ENTRY)
        return Reply(build_arxiv_feed(entries), "application/atom+xml")

    def _answer_openalex(self, request, path, query, kind):
        if path.rstrip("/") != "/works":
            raise make_http_error(request.full_url, 404)
        text = (query.get("search") or [""])[0]
        if not text:
            expression = " ".join(query.get("filter", []))
            match = re.search(r"search:(.*?)(?:,[a-z_.]+:|$)", expression)
            text = match.group(1) if match else ""
        found = self._search("openalex", text)
        return Reply({"meta": {"count": len(found)},
                      "results": [build_openalex_json(p) for p in found]})

    def _answer_crossref(self, request, path, query, kind):
        if not path.startswith("/works/"):
            return Reply({"status": "ok", "message": {"items": []}})
        doi = path[len("/works/"):].lower()
        for paper in self.papers:
            if "crossref" in paper["on"] and paper["doi"] and (
                    paper["doi"].lower() == doi):
                self._serve([paper])
                return Reply(build_crossref_json(paper))
        raise make_http_error(request.full_url, 404)


def extract_ids(text):
    """Every DOI and arXiv id in `text`, lower-cased, with no trailing
    punctuation and no arXiv version."""
    found = set()
    for doi in DOI_PATTERN.findall(text):
        found.add(doi.rstrip(".:)>]").lower())
    for arxiv in ARXIV_PATTERN.findall(text):
        found.add(arxiv)
    return found
