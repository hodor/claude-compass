"""Tests for how `compass sources --check --live` reports an HTTP status
from a keyed source: a key the service rejects (401, 403), a rate limit
(429), and the unchanged verdicts of an unset key and of a keyless source.

Every key is a sentinel set with monkeypatch over a cleared environment. No
connection is made: the opener is a fake.
"""

import io
import os
import sys
import urllib.error
import urllib.request
from contextlib import redirect_stderr, redirect_stdout
from email.message import Message
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sourceslib  # noqa: E402
from commands import sources  # noqa: E402

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_SENTINEL = "sentinel-openalex-1a2b3c4d"
SEMANTIC_SENTINEL = "sentinel-semantic-5e6f7a8b"
JSON_BODY = b'{"message": "denied"}'


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch):
    """Whatever credentials this machine holds never reach a test."""
    for name in list(os.environ):
        upper = name.upper()
        if any(word in upper for word in ("KEY", "TOKEN", "SECRET",
                                          "PASSWORD")):
            monkeypatch.delenv(name, raising=False)


def answering(status, body=JSON_BODY):
    """An opener that answers every request with HTTP `status`."""
    def opener(request, *args, **kwargs):
        if status == 200:
            response = mock.MagicMock()
            response.getcode.return_value = 200
            response.headers = {"Content-Type": "application/json"}
            response.read.return_value = body
            response.__enter__.return_value = response
            response.__exit__.return_value = False
            return response
        raise urllib.error.HTTPError(
            request.full_url, status, "Answer", Message(), io.BytesIO(body))
    return opener


def verdicts(opener):
    """Row name to verdict for `compass sources --check --live` run with
    `opener` standing in for the network."""
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(urllib.request, "urlopen", side_effect=opener), \
            redirect_stdout(out), redirect_stderr(err):
        code = sources.run(["--check", "--live"])
    assert code == 0
    rows = {}
    for line in out.getvalue().splitlines()[1:]:
        for name in ("OpenAlex", "Semantic Scholar", "Crossref"):
            if line.startswith(name):
                rows[name] = line[len(name):].strip()
    return rows


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("name,env,sentinel", [
    ("OpenAlex", OPENALEX_ENV, OPENALEX_SENTINEL),
    ("Semantic Scholar", SEMANTIC_ENV, SEMANTIC_SENTINEL),
])
def test_a_set_key_the_service_rejects_reports_key_rejected(
        status, name, env, sentinel, monkeypatch):
    """Adversarial where: the verdict is judged on the JSON body alone, so
    a rejected key reads `reachable`."""
    monkeypatch.setenv(env, sentinel)
    assert verdicts(answering(status))[name] == "key rejected"


@pytest.mark.parametrize("status", [401, 403])
@pytest.mark.parametrize("name", ["OpenAlex", "Semantic Scholar"])
def test_an_unset_key_is_never_reported_as_rejected(status, name):
    """Adversarial where: any 401 or 403 from a keyed source reads as a
    rejected key, though no key was sent."""
    assert verdicts(answering(status))[name] != "key rejected"


@pytest.mark.parametrize("name,env,sentinel", [
    ("OpenAlex", OPENALEX_ENV, OPENALEX_SENTINEL),
    ("Semantic Scholar", SEMANTIC_ENV, SEMANTIC_SENTINEL),
])
def test_a_429_from_a_keyed_source_reports_rate_limited(
        name, env, sentinel, monkeypatch):
    """Adversarial where: a throttled answer carrying a JSON body reads
    `reachable`, hiding the limit."""
    assert verdicts(answering(429))[name] == "rate limited"
    monkeypatch.setenv(env, sentinel)
    assert verdicts(answering(429))[name] == "rate limited"


@pytest.mark.parametrize("name,env,sentinel", [
    ("OpenAlex", OPENALEX_ENV, OPENALEX_SENTINEL),
    ("Semantic Scholar", SEMANTIC_ENV, SEMANTIC_SENTINEL),
])
def test_a_set_key_the_service_accepts_reports_reachable(
        name, env, sentinel, monkeypatch):
    """Adversarial where: any set key reads as rejected, so an accepted
    key is flagged."""
    monkeypatch.setenv(env, sentinel)
    assert verdicts(answering(200))[name] == "reachable"


def test_a_rejected_key_in_one_service_leaves_the_other_alone(monkeypatch):
    """Adversarial where: one rejection is applied to every keyed row, so
    the service that accepted its key reads rejected."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)

    def split(request, *args, **kwargs):
        if "openalex" in request.full_url:
            return answering(401)(request)
        return answering(200)(request)

    found = verdicts(split)
    assert found["OpenAlex"] == "key rejected"
    assert found["Semantic Scholar"] == "reachable"


def test_a_keyless_source_answering_403_keeps_its_body_verdict(monkeypatch):
    """Adversarial where: the rejected-key rule applies to every source, so
    a keyless source's 403 with a JSON body stops reading `reachable`."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    assert verdicts(answering(403))["Crossref"] == "reachable"


def test_a_rejection_row_never_prints_either_key(monkeypatch):
    """Adversarial where: the rejection row quotes the keyed request."""
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_SENTINEL)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_SENTINEL)
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(urllib.request, "urlopen",
                           side_effect=answering(401)), \
            redirect_stdout(out), redirect_stderr(err):
        sources.run(["--check", "--live"])
    printed = out.getvalue() + err.getvalue()
    assert OPENALEX_SENTINEL not in printed
    assert SEMANTIC_SENTINEL not in printed


def test_a_malformed_key_is_listed_as_malformed_and_sent_nowhere(
        monkeypatch):
    """Adversarial where: a key holding a line break lists as `set` and
    reaches the request."""
    monkeypatch.setenv(SEMANTIC_ENV, f"{SEMANTIC_SENTINEL}\nX-Injected: 1")
    out = io.StringIO()
    with redirect_stdout(out):
        sources.run([])
    assert "key: malformed" in out.getvalue()
    assert SEMANTIC_SENTINEL not in out.getvalue()
    request = sourceslib.fetch_semantic_scholar()
    assert SEMANTIC_SENTINEL not in "\n".join(
        f"{n}: {v}" for n, v in request.header_items())
