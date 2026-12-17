"""Curated research-source catalog and per-source retrievers.

Reads `sources.yaml`, the row-based catalog next to this module, in the same
hand-rolled style `lessonslib.py:parse_catalog` and
`modelslib.py:parse_models_yaml` use for their own YAML-shaped files. The
file holds two sections: `sources`, the curated starting list a research
run reaches first, and `do_not_try`, sources tested and found dead or
closed rather than dropped from the record. Each active entry names a
`retriever`, a key into the module-level `RETRIEVERS` dict of callables
that build the request a source-checking command executes and classifies
by response content, not status code alone.
"""

import os
import json
import re
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path

import vaultlib

# A section header sits at zero indent (`sources:` or `do_not_try:`); each
# row starts `  - name: "..."` two spaces in, and every other field of that
# row is `    key: value` four spaces in - one section, one row, one field
# per line, the same nesting `lessonslib.py`'s `ROW_START`/`FIELD` read for
# the lessons catalog.
SECTION = re.compile(r'^([A-Za-z_]+):\s*$')
ROW_START = re.compile(r'^  - name:\s*(.*)$')
FIELD = re.compile(r'^    ([A-Za-z0-9_]+):\s*(.*)$')

SECTIONS = ("sources", "do_not_try")

USER_AGENT = "Mozilla/5.0 (compass-research)"


def _unquote(value):
    """Strip a trailing `#` comment sitting outside any quoted span, then
    strip one layer of matching quotes from what remains. A comment starts
    at a `#` that opens the value or follows whitespace; a `#` reached while
    inside a quoted span, or glued to the text before it (a URL fragment),
    is part of the value."""
    value = value.strip()
    in_quotes = False
    quote_char = None
    comment_at = None
    for i, ch in enumerate(value):
        if in_quotes:
            if ch == quote_char:
                in_quotes = False
        elif ch in "\"'":
            in_quotes = True
            quote_char = ch
        elif ch == "#" and (i == 0 or value[i - 1].isspace()):
            comment_at = i
            break
    if comment_at is not None:
        value = value[:comment_at].rstrip()
    if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
        return value[1:-1]
    return value


def parse_sources(text):
    """Parse the `sources.yaml` catalog shape.

    Returns `{"sources": [...], "do_not_try": [...]}`, one dict per row in
    file order, holding whatever fields that row's lines carried. A row
    missing a field simply omits that key rather than defaulting it, so a
    gap on one row can never read as present.
    """
    result = {name: [] for name in SECTIONS}
    section = None
    entry = None

    def flush():
        nonlocal entry
        if entry is not None and section in result:
            result[section].append(entry)
        entry = None

    for line in text.splitlines():
        if not line.strip():
            continue
        section_match = SECTION.match(line)
        if section_match and section_match.group(1) in SECTIONS:
            flush()
            section = section_match.group(1)
            continue
        row_match = ROW_START.match(line)
        if row_match and section is not None:
            flush()
            entry = {"name": _unquote(row_match.group(1))}
            continue
        field_match = FIELD.match(line)
        if field_match and entry is not None:
            entry[field_match.group(1)] = _unquote(field_match.group(2))
            continue
    flush()
    return result


def load_sources():
    """Load the shipped `sources.yaml` next to this module."""
    path = Path(__file__).resolve().parent / "sources.yaml"
    text = path.read_text(encoding="utf-8")
    return parse_sources(text)


FIELD_HEADER = re.compile(r'^([A-Za-z0-9][A-Za-z0-9_-]*):[ \t]*(?:#.*)?$')

PRACTITIONER_KEYS = (
    "name", "kinds", "home", "forms", "machine", "tested", "note", "remove",
)


def parse_practitioners(text, problems=None, keys=PRACTITIONER_KEYS):
    """Parse the `practitioners.yaml` shape: one list per field.

    Returns `{field: [row, ...]}` in file order, each row a dict of its
    `name` and whatever fields its lines carried. A field header sits at zero
    indent (an optional `# comment` may follow the colon), a row starts
    `  - name: "..."`, and every other field is `    key: value` four spaces
    in. A `remove` value is read as a boolean: only the text `true` (any
    case) is true, so `remove: false` keeps the row. A leading byte-order
    mark is ignored.

    A line the parser cannot use never reaches another field or row: when
    `problems` is a list, each such line appends `(line number, reason)` to
    it, and the lines under a rejected header or row line are skipped. A key
    outside `keys` is reported and kept on its row.
    """
    result = {}
    field = None
    entry = None
    discarding = False

    def report(number, reason):
        if problems is not None:
            problems.append((number, reason))

    def flush():
        nonlocal entry
        if entry is not None and field is not None:
            result[field].append(entry)
        entry = None

    for number, line in enumerate(text.lstrip("\ufeff").splitlines(), start=1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        header = FIELD_HEADER.match(line)
        if header:
            flush()
            field = header.group(1)
            result.setdefault(field, [])
            discarding = False
            continue
        if not line[0].isspace():
            flush()
            field = None
            discarding = True
            report(number, f"not a field header: {line.strip()}")
            continue
        row = ROW_START.match(line)
        if row:
            flush()
            if field is None:
                discarding = True
                report(number, "row outside any field")
                continue
            discarding = False
            entry = {"name": _unquote(row.group(1))}
            continue
        pair = FIELD.match(line)
        if pair:
            if discarding:
                continue
            if entry is None:
                report(number, "key outside any row")
                continue
            key = pair.group(1)
            value = _unquote(pair.group(2))
            if key == "remove":
                value = value.lower() == "true"
            elif key not in keys:
                report(number, f"unknown key '{key}'")
            entry[key] = value
            continue
        reason = ("indented with a tab" if "\t" in line[:len(line) - len(line.lstrip())]
                  else "line not recognised")
        if line.lstrip().lstrip("\t").startswith("- "):
            flush()
            discarding = True
        report(number, f"{reason}: {line.strip()}")
    flush()
    return result


def merge_practitioners(shipped, project):
    """The shipped lists with a project's changes applied, as new objects.
    A project row naming a shipped source with `remove: true` drops it, and
    one naming no shipped source drops nothing. Any other project row adds
    its source, or sets its fields on the shipped source of that name. A
    field only the project adds a source to becomes a field of its own; a
    field the project only removes from is not created."""
    merged = {name: [dict(row) for row in rows] for name, rows in shipped.items()}
    for field, rows in project.items():
        for row in rows:
            target = merged.get(field)
            existing = None
            if target is not None:
                existing = next((r for r in target if r["name"] == row["name"]), None)
            if row.get("remove") is True:
                if existing is not None:
                    target.remove(existing)
                continue
            fields = {k: v for k, v in row.items() if k != "remove"}
            if existing is not None:
                existing.update(fields)
            else:
                merged.setdefault(field, []).append(fields)
    return merged


VENUE_KEYS = ("name", "words", "kind", "remove")


def load_venue_names(project_file=None, problems=None):
    """The shipped `venue_names.yaml` next to this module, merged with the
    project's `.compass/meta/venue_names.yaml` when one exists, in the shape
    `load_practitioners` returns (one `venues` list). A project file that
    cannot be read leaves the shipped table whole. When `problems` is a list,
    each project-file line the parser cannot use appends a `line N: reason`
    string to it."""
    shipped_path = Path(__file__).resolve().parent / "venue_names.yaml"
    shipped = parse_practitioners(
        shipped_path.read_text(encoding="utf-8"), keys=VENUE_KEYS)
    if project_file is None:
        try:
            project_file = vaultlib.find_vault_root() / "meta" / "venue_names.yaml"
        except FileNotFoundError:
            project_file = None
    if project_file is None or not Path(project_file).is_file():
        return shipped
    found = []
    try:
        project = parse_practitioners(
            Path(project_file).read_text(encoding="utf-8"), found,
            keys=VENUE_KEYS)
    except (OSError, ValueError):
        if problems is not None:
            problems.append("the project file could not be read")
        return shipped
    if problems is not None:
        problems.extend(f"line {number}: {reason}" for number, reason in found)
    return merge_practitioners(shipped, project)


def load_practitioners(project_file=None, problems=None):
    """The shipped `practitioners.yaml` next to this module, merged with the
    project's `.compass/meta/practitioners.yaml` when one exists. The files
    are read on every call, and the shipped file is never written. When
    `problems` is a list, each project-file line the parser cannot use
    appends a `line N: reason` string to it."""
    shipped_path = Path(__file__).resolve().parent / "practitioners.yaml"
    shipped = parse_practitioners(shipped_path.read_text(encoding="utf-8"))
    if project_file is None:
        try:
            project_file = vaultlib.find_vault_root() / "meta" / "practitioners.yaml"
        except FileNotFoundError:
            project_file = None
    if project_file is None or not Path(project_file).is_file():
        return shipped
    found = []
    project = parse_practitioners(
        Path(project_file).read_text(encoding="utf-8"), found)
    if problems is not None:
        problems.extend(f"line {number}: {reason}" for number, reason in found)
    return merge_practitioners(shipped, project)


def _comparable_host(url):
    """The host of `url`, lower case and without a leading `www.`."""
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def classify_practitioner_probe(requested_url, final_url, status):
    """`reachable` for a 2xx answer that stayed on the requested host,
    `redirected to <host>` for a 2xx answer that landed on another host, and
    `unreachable: HTTP <status>` for any other status."""
    if not 200 <= status < 300:
        return f"unreachable: HTTP {status}"
    if _comparable_host(final_url) != _comparable_host(requested_url):
        return f"redirected to {urllib.parse.urlsplit(final_url).hostname}"
    return "reachable"


REDACTION_MARK = "[redacted]"

# A key shorter than this is not redacted piece by piece when it holds a
# control character, so a stray fragment cannot blank ordinary words.
_MIN_PIECE = 4


def _has_control_character(value):
    """True when `value` holds a control character (a line break, a NUL,
    DEL, a C1 control), which a header or query string cannot carry."""
    return any(unicodedata.category(ch) == "Cc" for ch in value)


def read_key_state(name):
    """`set`, `missing` or `malformed` for the free API key held in the
    environment variable `name`. A blank or whitespace-only value is
    `missing`; a value holding a control character is `malformed` and is
    never used in a request."""
    value = os.environ.get(name, "").strip()
    if not value:
        return "missing"
    if _has_control_character(value):
        return "malformed"
    return "set"


def api_key(name):
    """The usable free API key held in the environment variable `name`,
    read at call time from the process environment and nowhere else. A
    blank, whitespace-only or malformed (control-character) value counts as
    missing and returns `""`."""
    if read_key_state(name) != "set":
        return ""
    return os.environ.get(name, "").strip()


_environment_key = api_key


def list_key_env_names():
    """The environment variable names the catalog's `key_env` fields
    declare, in catalog order."""
    try:
        entries = load_sources().get("sources", [])
    except Exception:
        return ()
    return tuple(e["key_env"] for e in entries if e.get("key_env"))


def _redaction_forms(value):
    """Every spelling of `value` an error text can quote: as is, as a
    Python or JSON string body, percent-encoded, and, for a value holding a
    control character, each piece between the control characters."""
    forms = {
        value,
        repr(value)[1:-1],
        json.dumps(value)[1:-1],
        urllib.parse.quote(value, safe=""),
        urllib.parse.quote_plus(value),
    }
    if _has_control_character(value):
        for piece in re.split(r"[\x00-\x1f\x7f-\x9f]+", value):
            piece = piece.strip()
            if len(piece) >= _MIN_PIECE:
                forms.add(piece)
    return forms


def redact_keys(text, environ=None, names=None):
    """`text` with every set key value replaced by `REDACTION_MARK`. The
    values come from `environ` (the process environment when omitted) under
    `names` (the catalog's `key_env` names when omitted). Every error text
    this module's callers print or write goes through here."""
    text = text if isinstance(text, str) else str(text)
    source = environ if isinstance(environ, dict) else os.environ
    forms = set()
    for name in (names if names is not None else list_key_env_names()):
        raw = source.get(name, "")
        if not isinstance(raw, str):
            continue
        for value in (raw, raw.strip()):
            if value:
                forms |= _redaction_forms(value)
    for form in sorted(forms, key=len, reverse=True):
        if form:
            text = text.replace(form, REDACTION_MARK)
    return text


def _get_request(url, params=None, headers=None, private_headers=None):
    """Build a GET `Request` for `url`, with `params` URL-encoded and a
    Compass user agent attached. `private_headers` ride on this request
    only: a redirect to another URL does not carry them. Building the
    request is this module's job; issuing it and classifying the response
    belongs to `compass sources --check`."""
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    merged_headers = {"User-Agent": USER_AGENT}
    if headers:
        merged_headers.update(headers)
    request = urllib.request.Request(url, headers=merged_headers)
    for name, value in (private_headers or {}).items():
        request.add_unredirected_header(name, value)
    return request


def fetch_crossref(query="test", mailto=None):
    """Crossref bibliographic works search - DOI-registration metadata,
    no auth required; an optional `mailto` joins the polite pool for
    higher, prioritized limits."""
    params = {"query.bibliographic": query, "rows": "1"}
    if mailto:
        params["mailto"] = mailto
    return _get_request("https://api.crossref.org/works", params=params)


def fetch_openalex(query="test"):
    """OpenAlex works search - CC0 metadata graph. A key set in
    `OPENALEX_API_KEY` is sent as the `api_key` query parameter, as
    https://docs.openalex.org/api/authentication/ documents."""
    params = {"search": query, "per-page": "1"}
    key = _environment_key("OPENALEX_API_KEY")
    if key:
        params["api_key"] = key
    return _get_request("https://api.openalex.org/works", params=params)


def fetch_unpaywall(doi, email="compass-research@example.org"):
    """Unpaywall OA-location lookup for one DOI - auth is only an email
    query parameter, no key."""
    return _get_request(
        f"https://api.unpaywall.org/v2/{doi}", params={"email": email}
    )


def fetch_arxiv(query="test"):
    """arXiv API search - preprint metadata and full text, no auth."""
    return _get_request(
        "http://export.arxiv.org/api/query",
        params={"search_query": f"all:{query}", "max_results": "1"},
    )


def fetch_openreview_v2(term="test"):
    """OpenReview v2 notes search - the reachable host; the legacy v1
    host answers 403 and is not used here."""
    return _get_request(
        "https://api2.openreview.net/notes/search",
        params={"term": term, "limit": "1"},
    )


def fetch_github(query="test"):
    """GitHub repository search over the general REST API, which works
    unauthenticated; code search and GraphQL require a token and are not
    what this retriever calls."""
    return _get_request(
        "https://api.github.com/search/repositories",
        params={"q": query, "per_page": "1"},
    )


def fetch_semantic_scholar(query="test", api_key=None):
    """Semantic Scholar paper search - keyless calls work but are
    throttled after the first. A key, from the `api_key` argument or else
    `SEMANTIC_SCHOLAR_API_KEY`, is sent in the `x-api-key` header of that
    request alone, never on a redirect, as
    https://www.semanticscholar.org/product/api documents, and raises the
    floor to a guaranteed 1 req/sec. A key holding a control character is
    not sent."""
    explicit = api_key.strip() if isinstance(api_key, str) else ""
    key = explicit or _environment_key("SEMANTIC_SCHOLAR_API_KEY")
    if _has_control_character(key):
        key = ""
    private = {"x-api-key": key} if key else None
    return _get_request(
        "https://api.semanticscholar.org/graph/v1/paper/search",
        params={"query": query, "limit": "1"},
        private_headers=private,
    )


def fetch_acm_digital_library(doi):
    """ACM Digital Library DOI landing page - Cloudflare-walled to every
    non-browser client regardless of open-access status, so this request
    only ever completes through a real browser."""
    return _get_request(f"https://dl.acm.org/doi/{doi}")


def fetch_dblp(query="test"):
    """DBLP publication search - answers HTTP 200 with a bot-challenge
    page rather than JSON to a scripted call."""
    return _get_request(
        "https://dblp.org/search/publ/api",
        params={"q": query, "format": "json"},
    )


def fetch_internet_archive_scholar(query="test"):
    """Internet Archive Scholar search - answers HTTP 200 with a
    session-verification challenge page rather than results to a scripted
    call."""
    return _get_request(
        "https://scholar.archive.org/search",
        params={"q": query, "format": "json"},
    )


# One dedicated retriever per curated source (D-09) - never a generic call
# shared across sources with a similar access shape.
RETRIEVERS = {
    "fetch_crossref": fetch_crossref,
    "fetch_openalex": fetch_openalex,
    "fetch_unpaywall": fetch_unpaywall,
    "fetch_arxiv": fetch_arxiv,
    "fetch_openreview_v2": fetch_openreview_v2,
    "fetch_github": fetch_github,
    "fetch_semantic_scholar": fetch_semantic_scholar,
    "fetch_acm_digital_library": fetch_acm_digital_library,
    "fetch_dblp": fetch_dblp,
    "fetch_internet_archive_scholar": fetch_internet_archive_scholar,
}
