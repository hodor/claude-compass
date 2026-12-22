"""Tests for the `at` part of the `obsidian://compass-review` link: a link that
carries `at=first-question` opens the review at its first open question, and
the link of a send carries no `at`. Nothing is handed to the OS."""

from unittest import mock
from urllib.parse import parse_qs, urlsplit

import pytest

from review_surfaces import obsidian


def read_delivered_link(tmp_path, **options):
    """The link `deliver` hands over for a request in the vault at `tmp_path`."""
    context = {"root": tmp_path, "vault_id": "abc123"}
    request = tmp_path / ".compass" / "tmp" / "review" / "r 1&2.request.json"
    with mock.patch.object(obsidian, "open_uri") as handed:
        obsidian.deliver(context, request, **options)
    (link,), _ = handed.call_args
    return urlsplit(link)


@pytest.mark.parametrize("options, at", [
    ({}, None),
    ({"at": "first-question"}, ["first-question"]),
], ids=["a send", "at the first question"])
def test_the_link_names_where_the_review_opens(tmp_path, options, at):
    """Adversarial where: every link lands on a question, `at` is dropped, or it
    runs into the request path."""
    link = read_delivered_link(tmp_path, **options)
    query = parse_qs(link.query)
    assert (link.scheme, link.netloc) == ("obsidian", "compass-review")
    assert query.pop("at", None) == at
    assert query == {"vault": ["abc123"], "request": [".compass/tmp/review/r 1&2.request.json"]}
