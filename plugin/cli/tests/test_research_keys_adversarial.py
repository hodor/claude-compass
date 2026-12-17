"""Adversarial tests for the research-source keys, written against the
finished implementation.

Themes: a key value containing line breaks reaching a header and then an
error row, a key header surviving a redirect to another host, a failed probe
echoing the keyed URL, a researcher child's own output persisting the key
into the vault, variable-name casing in the child environment, and the
shipped OpenAlex entry staying a scripted source.

Every key is a sentinel set with monkeypatch over a cleared environment. No
connection is made: the opener is a fake, and header validation is done by a
real `http.client` connection that never opens a socket.
"""

import http.client
import io
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dispatchlib  # noqa: E402
import sourceslib  # noqa: E402
from commands import sources  # noqa: E402
from test_dispatch_isolation import (  # noqa: E402
    invoke, make_project, work_root,  # noqa: F401
)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-openalex-4f9c1d7e"
SEMANTIC_SENTINEL = "sentinel-semantic-8b2a6e03"


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch):
    """Whatever credentials this machine holds never reach a test."""
    for name in list(os.environ):
        upper = name.upper()
        if any(word in upper for word in ("KEY", "TOKEN", "SECRET",
                                          "PASSWORD")):
            monkeypatch.delenv(name, raising=False)


def fake_response(body='{"results": []}'):
    response = mock.MagicMock()
    response.status = 200
    response.getcode.return_value = 200
    response.headers = {"Content-Type": "application/json"}
    response.read.return_value = body.encode("utf-8")
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


def run_live_check(opener):
    """`compass sources --check --live` with `opener` standing in for the
    network; returns what it printed."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(urllib.request, "urlopen", side_effect=opener), \
            redirect_stdout(out), redirect_stderr(err):
        code = sources.run(["--check", "--live"])
    assert code == 0
    return out.getvalue() + err.getvalue()


def header_validating_opener(request, *args, **kwargs):
    """An opener that pushes every header of the request through a real
    `http.client` connection's header validation, as a real send does,
    without opening a socket."""
    connection = http.client.HTTPConnection("localhost")
    connection.putrequest("GET", "/")
    for name, value in request.header_items():
        connection.putheader(name, value)
    return fake_response()


# ---------------------------------------------------------------------------
# Keys with line breaks
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("separator", ["\n", "\r\n", "\r"])
def test_a_semantic_key_with_an_embedded_line_break_adds_no_header_line(
        separator, monkeypatch):
    """Adversarial where: only the ends of the value are stripped, so a
    line break inside the key becomes a second header line (header
    injection) in the built request."""
    monkeypatch.setenv(
        SEMANTIC_ENV, f"{SEMANTIC_SENTINEL}{separator}X-Injected: 1")
    try:
        request = sourceslib.fetch_semantic_scholar()
    except ValueError as exc:
        assert SEMANTIC_SENTINEL not in str(exc)
        return
    for name, value in request.header_items():
        assert "\n" not in value and "\r" not in value, (name, value)


@pytest.mark.parametrize("separator", ["\n", "\r\n"])
def test_a_rejected_header_value_does_not_put_the_key_in_the_error_row(
        separator, monkeypatch):
    """Adversarial where: the live probe prints the exception text of a
    failed send, and the header-validation error quotes the whole header
    value, so a key holding a line break is printed in the verdict row."""
    monkeypatch.setenv(
        SEMANTIC_ENV, f"{SEMANTIC_SENTINEL}{separator}X-Injected: 1")
    printed = run_live_check(header_validating_opener)
    assert SEMANTIC_SENTINEL not in printed


def test_an_openalex_key_with_url_metacharacters_stays_one_parameter(
        monkeypatch):
    """Adversarial where: a key holding `&`, `#` or a space is pasted into
    the query string unencoded, adding a parameter or truncating the URL."""
    monkeypatch.setenv(OPENALEX_ENV, "ab&filter=x#frag y")
    request = sourceslib.fetch_openalex()
    parts = urllib.parse.urlparse(request.full_url)
    assert parts.fragment == ""
    query = urllib.parse.parse_qs(parts.query)
    assert query["api_key"] == ["ab&filter=x#frag y"]
    assert "filter" not in query


# ---------------------------------------------------------------------------
# Redirects and echoed URLs
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("retriever,env,sentinel", [
    (sourceslib.fetch_semantic_scholar, SEMANTIC_ENV, SEMANTIC_SENTINEL),
    (sourceslib.fetch_openalex, OPENALEX_ENV, OPENALEX_SENTINEL),
])
def test_a_redirect_to_another_host_does_not_carry_the_key(
        retriever, env, sentinel, monkeypatch):
    """Adversarial where: the key rides in a header the standard redirect
    handler copies onto the follow-up request, so a service answering with a
    redirect to another host receives the key."""
    monkeypatch.setenv(env, sentinel)
    request = retriever()
    follow_up = urllib.request.HTTPRedirectHandler().redirect_request(
        request, io.BytesIO(), 302, "Found", Message(),
        "https://elsewhere.example.net/landing")
    assert follow_up is not None
    carried = "\n".join(
        [follow_up.full_url]
        + [f"{name}: {value}" for name, value in follow_up.header_items()])
    assert sentinel not in carried


def test_a_failed_probe_that_names_the_url_does_not_print_the_key(
        monkeypatch):
    """Adversarial where: the error row prints the raw exception text, and
    an exception that quotes the request URL carries the OpenAlex key,
    which sits in the query string."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)

    def failing(request, *args, **kwargs):
        raise OSError(f"cannot reach {request.full_url}")

    printed = run_live_check(failing)
    assert OPENALEX_SENTINEL not in printed
    assert SEMANTIC_SENTINEL not in printed


@pytest.mark.parametrize("status", [401, 403, 429])
def test_a_rejected_key_response_does_not_print_the_key(status, monkeypatch):
    """Adversarial where: an HTTP error row built from the rejection
    response echoes the request URL or headers, which hold the key."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)

    def rejecting(request, *args, **kwargs):
        raise urllib.error.HTTPError(
            request.full_url, status, "Rejected", Message(),
            io.BytesIO(b'{"error": "invalid key"}'))

    printed = run_live_check(rejecting)
    assert OPENALEX_SENTINEL not in printed
    assert SEMANTIC_SENTINEL not in printed


# ---------------------------------------------------------------------------
# Child environment
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", [
    "openalex_api_key", "OpenAlex_Api_Key", "Semantic_Scholar_Api_Key"])
def test_a_differently_cased_key_name_is_dropped_for_a_builder_child(name):
    """Adversarial where: the sensitive-name test is case sensitive, so a
    lower- or mixed-case spelling of a research key passes to a child that
    is not the researcher (variable names are case-insensitive on
    Windows)."""
    base = {"PATH": "x", name: "sentinel-cased"}
    for agent in (None, "builder", "researcher-lite"):
        environment = dispatchlib.build_environment(
            "deepseek", base=base, agent=agent)
        assert name not in environment, agent
        assert "sentinel-cased" not in environment.values(), agent


@pytest.mark.parametrize("agent", ["Researcher", "RESEARCHER", "researcher "])
def test_only_the_exact_researcher_name_receives_the_keys(agent):
    """Adversarial where: the agent comparison is case-folded or trimmed, so
    a differently written agent name receives the keys."""
    base = {"PATH": "x", OPENALEX_ENV: OPENALEX_SENTINEL,
            SEMANTIC_ENV: SEMANTIC_SENTINEL}
    environment = dispatchlib.build_environment(
        "claude", base=base, agent=agent)
    assert OPENALEX_ENV not in environment
    assert SEMANTIC_ENV not in environment


def test_a_researcher_child_does_not_get_a_key_under_a_compass_prefix():
    """Adversarial where: the COMPASS_ prefix rule is checked before the
    sensitive-name rule, so a prefixed copy of a research key reaches the
    child."""
    base = {"PATH": "x", "COMPASS_OPENALEX_API_KEY": OPENALEX_SENTINEL}
    environment = dispatchlib.build_environment(
        "deepseek", base=base, agent="researcher")
    assert "COMPASS_OPENALEX_API_KEY" not in environment


def test_a_researcher_child_output_holding_the_key_is_not_written_to_disk(
        work_root, monkeypatch):
    """Adversarial where: the child's final message is written verbatim to
    the vault and the terminal, so a researcher that quotes its keyed
    request URL or header in its report persists the key."""
    root, vault, plan, _envfile, _head = make_project(
        work_root, monkeypatch, repo=True, clis=("dsh",),
        routing=(["deepseek"], ["deepseek"]))
    (root / ".claude" / "agents" / "researcher.md").write_text(
        "---\nname: researcher\ntools: Read, Grep\n---\n\nBody.\n",
        encoding="utf-8")
    (root / "bin" / "stub_dsh_body.py").write_text(
        "import os\n"
        "key = os.environ.get('OPENALEX_API_KEY', '')\n"
        "other = os.environ.get('SEMANTIC_SCHOLAR_API_KEY', '')\n"
        "print('fetched https://api.openalex.org/works?api_key=' + key)\n"
        "print('x-api-key: ' + other)\n",
        encoding="utf-8")
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    code, out, err = invoke(
        ["researcher", "--task", "TASK-2", "--plan", str(plan)])
    assert code == 0, err
    assert OPENALEX_SENTINEL not in out + err
    assert SEMANTIC_SENTINEL not in out + err
    for path in vault.rglob("*"):
        if path.is_file():
            content = path.read_bytes().decode("utf-8", "replace")
            assert OPENALEX_SENTINEL not in content, path
            assert SEMANTIC_SENTINEL not in content, path


# ---------------------------------------------------------------------------
# Shipped catalog
# ---------------------------------------------------------------------------


def test_openalex_stays_a_scripted_source_with_a_registered_retriever():
    """Adversarial where: dropping OpenAlex from the keyless-source
    contract (it now needs a key) also drops the guarantees that it is
    shipped, reachable by script and backed by a registered retriever, so a
    deleted or browser-only OpenAlex entry passes."""
    by_name = {e["name"]: e for e in sourceslib.load_sources()["sources"]}
    assert "OpenAlex" in by_name
    entry = by_name["OpenAlex"]
    assert entry["reachable"] == "script"
    assert entry["retriever"] in sourceslib.RETRIEVERS
    assert entry["key_env"] == OPENALEX_ENV
    assert entry["key_requirement"].strip()
    request = sourceslib.RETRIEVERS[entry["retriever"]]()
    assert urllib.parse.urlparse(request.full_url).hostname == (
        "api.openalex.org")
