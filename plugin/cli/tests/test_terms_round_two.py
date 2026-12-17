"""Tests for the search terms round two of `compass terms grow` picks.

Round two searches the works matching the most widely carried terms. A broad
Semantic Scholar field of study such as `Computer Science` matches works of
every subject, so it is not a search term.

Every reply comes from the fake opener built on `fixtures/terms/`; no test
opens a connection or reads a real key.
"""

import os
import socket
import sys
import urllib.parse
import urllib.request

import pytest

TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, TESTS_DIR)
sys.path.insert(0, os.path.join(TESTS_DIR, "fixtures", "terms"))

from fake_term_services import (  # noqa: E402
    FakeClock, FakeTermServices, run_terms)
from test_terms import (  # noqa: E402
    OPENALEX_ENV, SEMANTIC_ENV, build_world, grow_args)


@pytest.fixture(autouse=True)
def block_network_and_keys(monkeypatch):
    """No key from this machine and no connection from any test."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def list_round_two_searches(services):
    """The phrase of every request that asked works for their keywords."""
    phrases = []
    for call in services.calls_to("openalex"):
        query = urllib.parse.parse_qs(urllib.parse.urlparse(call["url"]).query)
        if "keywords" in " ".join(query.get("select", [])) and query.get(
                "filter"):
            phrases.append(
                query["filter"][0].split("title_and_abstract.search:", 1)[1]
                .strip('"').lower())
    return phrases


def run_grow(*extra, s2_fields):
    clock = FakeClock()
    services = FakeTermServices(build_world(s2_fields=s2_fields), clock=clock)
    code, out, err = run_terms(grow_args(*extra), services, clock)
    assert code == 0, err
    return services


def test_round_two_never_searches_a_field_of_study_a_seed_lists():
    """Adversarial where: `computer science`, listed as a field of study by
    two seeds, ties for second place by seed count and is searched, pulling
    the growing search toward every computing paper."""
    searches = list_round_two_searches(run_grow(s2_fields=True))
    assert "computer science" not in searches, searches


def test_round_two_still_makes_five_searches_when_a_field_is_left_out():
    """Adversarial where: leaving a field of study out shortens round two, or
    the search it freed is not given to the next most widely carried term."""
    searches = list_round_two_searches(run_grow(s2_fields=True))
    assert len(searches) == 5, searches
    assert searches[0] == "context engineering", searches


def test_round_two_searches_the_same_terms_when_no_field_is_listed():
    """Adversarial where: the field exclusion removes a keyword or topic term
    too, so a run without Semantic Scholar fields searches fewer terms."""
    searches = list_round_two_searches(run_grow(s2_fields=False))
    assert searches[:2] == ["context engineering",
                            "natural language processing"], searches
    assert len(searches) == 5, searches
