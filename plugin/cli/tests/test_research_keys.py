"""Tests for the free keys the research sources read from the environment.

Covers `sourceslib.api_key`, the `key_env` and key wording of the shipped
catalog, the request each retriever builds when a key is set, and what
`compass sources` prints about a key.

Adversarial themes: a blank value read as a key, a key read from anywhere but
the environment, one service's key sent to the other service or to an
unrelated host, a request that never carries the key, a key value reaching
stdout, stderr or a written file, a bare `--check` that opens a connection
once keys are set, and a catalog that still reads as keyless-and-sufficient.

No test reads a real key from this machine: an autouse fixture clears both
variables before every test, and sentinel values stand in for keys. No test
opens a connection.
"""

import io
import json
import os
import re
import socket
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sourceslib  # noqa: E402
from commands import sources  # noqa: E402

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-openalex-4f9c1d7e"
SEMANTIC_SENTINEL = "sentinel-semantic-8b2a6e03"
LAUNCHER = Path(__file__).resolve().parents[1] / "compass"


@pytest.fixture(autouse=True)
def no_real_keys(monkeypatch):
    """Both key variables start unset, whatever this machine holds."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)


def request_text(request):
    """Everything a request carries that a key could ride in: the URL, every
    header name and value, and the body."""
    parts = [request.full_url]
    for name, value in request.header_items():
        parts.append(f"{name}: {value}")
    if request.data:
        parts.append(
            request.data.decode("utf-8", "replace")
            if isinstance(request.data, bytes) else str(request.data))
    return "\n".join(parts)


def request_shape(request):
    """URL plus sorted headers, to compare two requests for equality."""
    return (request.full_url, sorted(request.header_items()))


def listing():
    """The plain `compass sources` output, with its exit code."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sources.run([])
    return code, out.getvalue(), err.getvalue()


def entries_by_name():
    return {entry["name"]: entry
            for entry in sourceslib.load_sources()["sources"]}


def fake_response(body='{"results": []}'):
    response = mock.MagicMock()
    response.status = 200
    response.getcode.return_value = 200
    response.headers = {"Content-Type": "application/json"}
    response.read.return_value = body.encode("utf-8")
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


# ---------------------------------------------------------------------------
# sourceslib.api_key
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name,value", [
    (OPENALEX_ENV, OPENALEX_SENTINEL),
    (SEMANTIC_ENV, SEMANTIC_SENTINEL),
])
def test_api_key_returns_the_value_of_a_set_variable(name, value, monkeypatch):
    """Adversarial where: the lookup is hard-wired to one service or never
    reads the environment, so a set key is reported missing."""
    monkeypatch.setenv(name, value)
    assert sourceslib.api_key(name) == value


@pytest.mark.parametrize("blank", ["", " ", "   ", "\t", "\n", " \t\n "])
def test_api_key_treats_a_blank_value_as_missing(blank, monkeypatch):
    """Adversarial where: an empty or whitespace-only variable is returned
    as a key, so a request goes out carrying an empty credential and the
    listing claims `key: set`."""
    monkeypatch.setenv(OPENALEX_ENV, blank)
    assert not sourceslib.api_key(OPENALEX_ENV)


def test_api_key_is_falsy_for_an_unset_variable():
    """Adversarial where: an unset variable raises KeyError instead of
    reading as missing."""
    assert not sourceslib.api_key(OPENALEX_ENV)
    assert not sourceslib.api_key(SEMANTIC_ENV)


def test_api_key_does_not_return_the_other_services_key(monkeypatch):
    """Adversarial where: both names resolve to one shared variable, so
    setting one service's key makes the other read as set."""
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    assert not sourceslib.api_key(OPENALEX_ENV)
    monkeypatch.delenv(SEMANTIC_ENV)
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    assert not sourceslib.api_key(SEMANTIC_ENV)


def test_api_key_reads_the_environment_at_call_time(monkeypatch):
    """Adversarial where: the key is read once at import and cached, so a
    variable set or cleared afterwards is ignored."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    assert sourceslib.api_key(OPENALEX_ENV) == OPENALEX_SENTINEL
    monkeypatch.setenv(OPENALEX_ENV, "second-value")
    assert sourceslib.api_key(OPENALEX_ENV) == "second-value"
    monkeypatch.delenv(OPENALEX_ENV)
    assert not sourceslib.api_key(OPENALEX_ENV)


def test_api_key_reads_nothing_from_a_dotenv_file(tmp_path, monkeypatch):
    """Adversarial where: the lookup falls back to a `.env` file or another
    file in the working folder when the variable is unset, so a key
    committed to disk is used."""
    (tmp_path / ".env").write_text(
        f"{OPENALEX_ENV}={OPENALEX_SENTINEL}\n"
        f"{SEMANTIC_ENV}={SEMANTIC_SENTINEL}\n", encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert not sourceslib.api_key(OPENALEX_ENV)
    assert not sourceslib.api_key(SEMANTIC_ENV)


# ---------------------------------------------------------------------------
# Catalog
# ---------------------------------------------------------------------------


def test_both_keyed_entries_name_their_environment_variable():
    """Adversarial where: `key_env` is added to one entry only, or with a
    different variable name than the one the lookup reads."""
    by_name = entries_by_name()
    assert by_name["OpenAlex"].get("key_env") == OPENALEX_ENV
    assert by_name["Semantic Scholar"].get("key_env") == SEMANTIC_ENV


def test_keyless_entries_carry_no_key_env():
    """Adversarial where: `key_env` is stamped on every entry, so the
    listing prints a key line for sources that take no key."""
    keyed = {name for name, entry in entries_by_name().items()
             if entry.get("key_env")}
    assert keyed == {"OpenAlex", "Semantic Scholar"}


def test_openalex_key_requirement_records_the_shared_budget():
    """Adversarial where: the key requirement stays empty, or states that a
    key helps without saying the keyless budget is shared, so a reader
    cannot tell why a key is needed."""
    text = entries_by_name()["OpenAlex"].get("key_requirement", "")
    assert text.strip()
    lowered = text.lower()
    assert "shared" in lowered
    assert "budget" in lowered
    assert "key" in lowered


def test_openalex_access_line_no_longer_reads_as_keyless_and_sufficient():
    """Adversarial where: the access line keeps its old wording, so the
    catalog still says keyless calls are allowed with no mention that a key
    is needed."""
    access = entries_by_name()["OpenAlex"].get("access", "")
    assert access.strip()
    assert access != "REST, JSON, keyless calls allowed but credit-metered per call"
    assert "key" in access.lower()


def test_semantic_scholar_still_records_what_its_key_lifts():
    """Adversarial where: adding `key_env` to the entry drops or blanks the
    existing statement of what the free key raises."""
    text = entries_by_name()["Semantic Scholar"].get("key_requirement", "")
    assert "rate limit" in text.lower()


# ---------------------------------------------------------------------------
# Requests built by the retrievers
# ---------------------------------------------------------------------------


def test_openalex_request_carries_a_set_key(monkeypatch):
    """Adversarial where: the retriever never reads the environment, so the
    key set for the process does not reach the request."""
    unkeyed = sourceslib.fetch_openalex("test")
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    keyed = sourceslib.fetch_openalex("test")
    assert OPENALEX_SENTINEL in request_text(keyed)
    assert OPENALEX_SENTINEL not in request_text(unkeyed)
    assert request_shape(keyed) != request_shape(unkeyed)


def test_semantic_scholar_request_carries_a_set_key_without_an_argument(
        monkeypatch):
    """Adversarial where: only an explicit `api_key` argument attaches the
    key, so a call that relies on the environment goes out anonymous."""
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    keyed = sourceslib.fetch_semantic_scholar("test")
    assert SEMANTIC_SENTINEL in request_text(keyed)


@pytest.mark.parametrize("retriever", ["fetch_openalex",
                                       "fetch_semantic_scholar"])
@pytest.mark.parametrize("blank", ["", "   ", "\t"])
def test_a_blank_variable_leaves_the_request_identical_to_an_unset_one(
        retriever, blank, monkeypatch):
    """Adversarial where: a blank variable attaches an empty key parameter
    or header, so the request differs from the keyless one and the service
    sees a malformed credential."""
    fetch = getattr(sourceslib, retriever)
    unset = request_shape(fetch("test"))
    monkeypatch.setenv(OPENALEX_ENV, blank)
    monkeypatch.setenv(SEMANTIC_ENV, blank)
    assert request_shape(fetch("test")) == unset


def test_each_request_carries_only_its_own_services_key(monkeypatch):
    """Adversarial where: both keys are attached to both services, so each
    provider receives the other's credential."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    openalex = request_text(sourceslib.fetch_openalex("test"))
    semantic = request_text(sourceslib.fetch_semantic_scholar("test"))
    assert OPENALEX_SENTINEL in openalex
    assert SEMANTIC_SENTINEL not in openalex
    assert SEMANTIC_SENTINEL in semantic
    assert OPENALEX_SENTINEL not in semantic


@pytest.mark.parametrize("retriever,args", [
    ("fetch_crossref", ("test",)),
    ("fetch_unpaywall", ("10.1145/3411764.3445518",)),
    ("fetch_arxiv", ("test",)),
    ("fetch_openreview_v2", ("test",)),
    ("fetch_github", ("test",)),
    ("fetch_acm_digital_library", ("10.1145/3411764.3445518",)),
    ("fetch_dblp", ("test",)),
    ("fetch_internet_archive_scholar", ("test",)),
])
def test_no_other_source_request_carries_either_key(retriever, args,
                                                    monkeypatch):
    """Adversarial where: the key is attached inside the shared request
    builder, so every source's request, including a browser-only host,
    carries it."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    text = request_text(getattr(sourceslib, retriever)(*args))
    assert OPENALEX_SENTINEL not in text
    assert SEMANTIC_SENTINEL not in text


# ---------------------------------------------------------------------------
# compass sources listing
# ---------------------------------------------------------------------------


def key_states(text):
    """The `key: set` / `key: missing` tokens in output order."""
    return re.findall(r"key: (set|missing)\b", text)


def test_listing_shows_missing_for_both_when_no_key_is_set():
    """Adversarial where: the listing hard-codes `set`, or prints nothing
    for an entry that carries `key_env`."""
    code, out, _err = listing()
    assert code == 0
    assert key_states(out) == ["missing", "missing"]


def test_listing_shows_set_for_both_when_both_keys_are_set(monkeypatch):
    """Adversarial where: the listing never consults the environment, so a
    set key still reads `missing`."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    _code, out, _err = listing()
    assert key_states(out) == ["set", "set"]


def test_listing_reports_each_entry_on_its_own_key(monkeypatch):
    """Adversarial where: one variable decides both lines, so a single set
    key flips both entries. OpenAlex precedes Semantic Scholar in the
    catalog, so the first token is OpenAlex's."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    _code, out, _err = listing()
    assert key_states(out) == ["set", "missing"]
    monkeypatch.delenv(OPENALEX_ENV)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    _code, out, _err = listing()
    assert key_states(out) == ["missing", "set"]


def test_listing_reports_a_blank_variable_as_missing(monkeypatch):
    """Adversarial where: the listing tests for presence of the variable
    instead of a non-blank value, so an empty variable reads `set`."""
    monkeypatch.setenv(OPENALEX_ENV, "")
    monkeypatch.setenv(SEMANTIC_ENV, "   ")
    _code, out, _err = listing()
    assert key_states(out) == ["missing", "missing"]


def test_listing_prints_a_free_key_page_for_each_keyed_entry(monkeypatch):
    """Adversarial where: the key line says only set or missing, so a user
    with no key is not told where to get one."""
    _code, out, _err = listing()
    segments = re.split(r"key: (?:set|missing)\b", out)[1:]
    assert len(segments) == 2
    for segment in segments:
        assert re.search(r"https?://\S+", segment), out


def test_listing_never_prints_a_key_value(monkeypatch):
    """Adversarial where: the listing echoes the value in place of, or next
    to, the set marker."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    _code, out, err = listing()
    for text in (out, err):
        assert OPENALEX_SENTINEL not in text
        assert SEMANTIC_SENTINEL not in text


def test_listing_keeps_one_row_per_entry_beside_the_key_lines(monkeypatch):
    """Adversarial where: the key lines replace or duplicate catalog rows,
    so an entry name appears twice or not at all."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    _code, out, _err = listing()
    lines = out.splitlines()
    for name in entries_by_name():
        starting = [line for line in lines if line.startswith(name)]
        assert len(starting) == 1, (name, out)


def test_check_without_live_opens_no_connection_with_keys_set(monkeypatch):
    """Adversarial where: `--check` builds and sends the keyed request
    before the `--live` gate, so a CI run with keys exported touches the
    network."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)

    def touched(*args, **kwargs):
        raise AssertionError("a connection was opened without --live")

    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(urllib.request, "urlopen", side_effect=touched), \
            mock.patch.object(socket, "create_connection",
                              side_effect=touched), \
            redirect_stdout(out), redirect_stderr(err):
        code = sources.run(["--check"])
    assert code == 0
    assert OPENALEX_SENTINEL not in out.getvalue() + err.getvalue()
    assert SEMANTIC_SENTINEL not in out.getvalue() + err.getvalue()


def test_live_check_sends_each_key_to_its_own_host_only(monkeypatch):
    """Adversarial where: the live probe sends the key to the wrong host or
    to every host, and prints it in the verdict rows."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    sent = []

    def record(request, *args, **kwargs):
        sent.append(request)
        return fake_response()

    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(urllib.request, "urlopen", side_effect=record), \
            redirect_stdout(out), redirect_stderr(err):
        code = sources.run(["--check", "--live"])
    assert code == 0
    assert sent
    by_host = {urllib.parse.urlparse(r.full_url).hostname: request_text(r)
               for r in sent}
    assert OPENALEX_SENTINEL in by_host["api.openalex.org"]
    assert SEMANTIC_SENTINEL not in by_host["api.openalex.org"]
    assert SEMANTIC_SENTINEL in by_host["api.semanticscholar.org"]
    assert OPENALEX_SENTINEL not in by_host["api.semanticscholar.org"]
    for host, text in by_host.items():
        if host not in ("api.openalex.org", "api.semanticscholar.org"):
            assert OPENALEX_SENTINEL not in text, host
            assert SEMANTIC_SENTINEL not in text, host
    printed = out.getvalue() + err.getvalue()
    assert OPENALEX_SENTINEL not in printed
    assert SEMANTIC_SENTINEL not in printed


def test_a_failing_live_probe_does_not_print_the_key(monkeypatch):
    """Adversarial where: an error row echoes the failed request, URL
    included, so a keyed query string reaches the terminal."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)

    def fail(request, *args, **kwargs):
        raise urllib.error.URLError("fixture failure")

    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(urllib.request, "urlopen", side_effect=fail), \
            redirect_stdout(out), redirect_stderr(err):
        code = sources.run(["--check", "--live"])
    assert code == 0
    printed = out.getvalue() + err.getvalue()
    assert OPENALEX_SENTINEL not in printed
    assert SEMANTIC_SENTINEL not in printed


def test_the_launcher_prints_state_and_leaks_and_writes_no_key(
        tmp_path, monkeypatch):
    """Adversarial where: the real command path writes the key to stdout,
    stderr, a log or a ledger file, which an in-process call on a mocked
    catalog never exercises."""
    env = dict(os.environ)
    for name in (OPENALEX_ENV, SEMANTIC_ENV):
        env.pop(name, None)
    env[OPENALEX_ENV] = OPENALEX_SENTINEL
    env[SEMANTIC_ENV] = SEMANTIC_SENTINEL
    env["CLAUDE_PROJECT_DIR"] = str(tmp_path)
    result = subprocess.run(
        [sys.executable, str(LAUNCHER), "sources"],
        cwd=str(tmp_path), env=env, capture_output=True, text=True,
        stdin=subprocess.DEVNULL, timeout=120)
    assert result.returncode == 0, result.stderr
    assert key_states(result.stdout) == ["set", "set"]
    for text in (result.stdout, result.stderr):
        assert OPENALEX_SENTINEL not in text
        assert SEMANTIC_SENTINEL not in text
    for path in tmp_path.rglob("*"):
        if path.is_file():
            content = path.read_bytes().decode("utf-8", "replace")
            assert OPENALEX_SENTINEL not in content, path
            assert SEMANTIC_SENTINEL not in content, path


def test_the_shipped_catalog_file_holds_no_key_value():
    """Adversarial where: a key value is typed into the catalog while
    trying the feature."""
    text = (Path(sourceslib.__file__).resolve().parent
            / "sources.yaml").read_text(encoding="utf-8")
    assert OPENALEX_SENTINEL not in text
    assert SEMANTIC_SENTINEL not in text
    assert json.dumps(sourceslib.load_sources()).count("sentinel-") == 0
