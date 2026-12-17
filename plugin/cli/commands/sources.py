"""`compass sources` - the curated research-source catalog.

A plain call prints one row per shipped entry from `sourceslib.load_sources()`'s
`sources` section - name, reachability class, key requirement, and access
mechanics - and never the `do_not_try` record, which stays a dead-source note
rather than something a research run reaches.

`--check` probes each `script`-reachable entry through its own dedicated
retriever in `sourceslib.RETRIEVERS` and classifies the response by the shape
of its body via `classify_response`, never by status code or the declared
content-type header alone: a walled source can answer 200 status with a bot
challenge page in place of data. A `browser` entry is reported browser-only
without probing, and a `do_not_try` entry is never checked. Without `--live`,
`--check` opens no network connection at all, so the test suite stays
hermetic.

`--practitioners [--field F]` prints the practitioner source list from
`practitioners.yaml` merged with the project's
`.compass/meta/practitioners.yaml`. With `--check` it prints one row per
machine-readable URL, probed only when `--live` is also given: `reachable`
for a 2xx answer on the same host, `redirected to <host>` for one that
landed on another host, `unreachable: ...` otherwise; only http and https
URLs are probed, any other scheme reads `not probed`. A project file line the
parser cannot use is named on stderr with its line number. An unknown field
exits 1 naming the known fields.
"""

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

import sourceslib

# Passed to a retriever that requires a subject DOI (Unpaywall, ACM Digital
# Library) when no specific paper is being checked - a real, resolvable DOI
# that every DOI-aware source in this catalog resolves.
PROBE_DOI = "10.1145/3411764.3445518"

KEY_PAGE = re.compile(r"https?://[^\s;,)]*[^\s;,).]")

HTML_MARKERS = ("<html", "<!doctype html")


def classify_response(status, content_type, body):
    """Classify a probed response by the shape of its body alone. `status`
    and `content_type` are accepted but never consulted: a walled source can
    answer a 200 status, or a header declaring JSON, while serving an HTML
    challenge page in place of data. A body that parses as JSON, or that
    opens with `{`, `[`, or `<?xml` once leading whitespace is stripped, is
    the shape a curated source's own API actually returns and is reachable.
    A body carrying an HTML marker anywhere, with no parseable JSON, is a
    challenge or interstitial page and is unreachable. An empty body is
    unreachable."""
    text = (body or "").strip()
    if not text:
        return "unreachable"
    try:
        json.loads(text)
        return "reachable"
    except ValueError:
        pass
    if text.startswith(("{", "[", "<?xml")):
        return "reachable"
    if any(marker in text.lower() for marker in HTML_MARKERS):
        return "unreachable"
    return "reachable"


def _keyed_verdict(entry, status):
    """The verdict a status code alone decides for an entry carrying a key
    (`key_env`): `rate limited` for HTTP 429, and `key rejected` for HTTP
    401 or 403 when a usable key was sent. None leaves the verdict to the
    body's shape."""
    env_name = entry.get("key_env")
    if not env_name:
        return None
    if status == 429:
        return "rate limited"
    if status in (401, 403) and sourceslib.read_key_state(env_name) == "set":
        return "key rejected"
    return None


def _probe(entry):
    """Call the entry's dedicated retriever for a request, issue it, and
    classify the response body. A retriever that requires a subject
    argument (Unpaywall's DOI) is retried with `PROBE_DOI` once a bare call
    raises `TypeError` for a missing positional. Any failure along the way -
    a network error, a timeout, a second `TypeError` from a retriever needing
    more than one argument - becomes this entry's own error row rather than
    aborting the rows for every other entry still to print. An error text
    passes through `sourceslib.redact_keys` before it is returned."""
    retriever = sourceslib.RETRIEVERS.get(entry.get("retriever"))
    if retriever is None:
        return "error: no retriever registered"
    try:
        try:
            request = retriever()
        except TypeError:
            request = retriever(PROBE_DOI)
        try:
            with urllib.request.urlopen(request) as response:
                status = response.getcode()
                content_type = response.headers.get("Content-Type", "")
                body = response.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:
            # `urlopen` raises for any non-2xx status instead of returning a
            # response, but the raised error is itself a response: its body
            # is read the same way to be classified the same way, so a
            # throttled or forbidden status carrying a real payload (Semantic
            # Scholar's 429, an ACM-style 403) is judged on that payload
            # rather than reported as a bare error.
            status = exc.code
            content_type = exc.headers.get("Content-Type", "") if exc.headers else ""
            body = exc.read().decode("utf-8", errors="replace")
    except Exception as exc:
        return sourceslib.redact_keys(f"error: {exc}")
    return _keyed_verdict(entry, status) or classify_response(
        status, content_type, body)


def _key_cell(entry):
    """The key column of an entry's row: `key: set`, `key: missing` or
    `key: malformed` (a value holding a control character, which is never
    sent) followed by the free-key page named in `key_requirement`, for an
    entry carrying `key_env`; empty for any other entry. Only the state of
    the variable is printed, never the value."""
    env_name = entry.get("key_env")
    if not env_name:
        return ""
    state = sourceslib.read_key_state(env_name)
    page = KEY_PAGE.search(entry.get("key_requirement", ""))
    return f"key: {state} {page.group(0)}" if page else f"key: {state}"


def _print_rows(rows):
    if not rows:
        return
    widths = [max(len(row[col]) for row in rows) for col in range(len(rows[0]))]
    for row in rows:
        line = "  ".join(cell.ljust(width) for cell, width in zip(row, widths))
        sys.stdout.write(line.rstrip() + "\n")


PRACTITIONER_FIELDS = ("kinds", "home", "forms", "machine", "tested", "note")


def _read_field_option(args):
    """The value of `--field F` or `--field=F`; None when absent, and `""`
    when the flag has no value."""
    for i, arg in enumerate(args):
        if arg == "--field":
            return args[i + 1] if i + 1 < len(args) else ""
        if arg.startswith("--field="):
            return arg.split("=", 1)[1]
    return None


def _probe_practitioner_url(url):
    """Verdict for one machine-readable URL: `reachable`, `redirected to
    <host>`, or `unreachable: ...`. Any failure is this URL's own verdict."""
    scheme = urllib.parse.urlsplit(url).scheme.lower()
    if scheme not in ("http", "https"):
        return f"not probed: {scheme or 'no'} scheme"
    try:
        request = urllib.request.Request(url, headers={"User-Agent": sourceslib.USER_AGENT})
        with urllib.request.urlopen(request, timeout=30) as response:
            return sourceslib.classify_practitioner_probe(
                url, response.geturl(), response.getcode())
    except urllib.error.HTTPError as exc:
        return f"unreachable: HTTP {exc.code}"
    except Exception as exc:
        return f"unreachable: {exc}"


def _run_practitioners(args):
    """Print the merged practitioner list; with `--check`, one row per
    machine-readable URL, probed only when `--live` is also given."""
    problems = []
    try:
        practitioners = sourceslib.load_practitioners(problems=problems)
    except (OSError, UnicodeDecodeError) as exc:
        sys.stderr.write(f"cannot read the practitioner list: {exc}\n")
        return 1
    for problem in problems:
        sys.stderr.write(f"project practitioners.yaml {problem}\n")
    wanted = _read_field_option(args)
    if wanted is None:
        fields = list(practitioners)
    elif wanted in practitioners:
        fields = [wanted]
    else:
        known = ", ".join(practitioners) or "none"
        sys.stderr.write(f"unknown field '{wanted}'; known fields: {known}\n")
        return 1

    if "--check" not in args:
        for field in fields:
            sys.stdout.write(f"{field}\n")
            for entry in practitioners[field]:
                sys.stdout.write(f"  {entry['name']}\n")
                for key in PRACTITIONER_FIELDS:
                    if entry.get(key):
                        sys.stdout.write(f"    {key}: {entry[key]}\n")
        return 0

    live = "--live" in args
    rows = [("source", "url", "verdict")]
    for field in fields:
        for entry in practitioners[field]:
            for url in entry.get("machine", "").split():
                verdict = (_probe_practitioner_url(url) if live
                           else "unchecked (pass --live to probe)")
                rows.append((entry["name"], url, verdict))
    _print_rows(rows)
    return 0


def run(args):
    if "--practitioners" in args:
        return _run_practitioners(args)
    check = "--check" in args
    live = "--live" in args
    catalog = sourceslib.load_sources()
    entries = catalog.get("sources", [])

    if not check:
        rows = [("name", "reachable", "key_requirement", "access", "api key")]
        for entry in entries:
            rows.append((
                entry.get("name", ""),
                entry.get("reachable", ""),
                entry.get("key_requirement", ""),
                entry.get("access", ""),
                _key_cell(entry),
            ))
        _print_rows(rows)
        return 0

    rows = [("name", "verdict")]
    for entry in entries:
        name = entry.get("name", "")
        if entry.get("reachable") == "browser":
            rows.append((name, "browser-only"))
            continue
        if not live:
            rows.append((name, "unchecked (pass --live to probe)"))
            continue
        rows.append((name, _probe(entry)))
    _print_rows(rows)
    return 0
