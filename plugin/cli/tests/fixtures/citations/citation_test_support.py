"""Shared helpers for the adversarial `lookup` and `verify` tests.

The helpers build services from `fake_lookup_services`, run `compass
citations` in process, and read the ids a run printed without relying on a
text pattern that a closing quote or a backslash could confuse.
"""

import json
import os
import re
import socket
import sys
import urllib.request


TESTS_DIR = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(TESTS_DIR))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_citation_services import FakeClock, run_citations  # noqa: E402
from fake_lookup_services import LookupServices  # noqa: E402

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"

DOI_TEXT = re.compile(r"10\.\d{4,9}/[^\s\"'\\<>|,;]+")
ARXIV_TEXT = re.compile(r"(?<![\d.])\d{4}\.\d{4,5}(?![\d])")


def isolate_environment(monkeypatch, tmp_path, vault=False):
    """No key from this machine, no connection, a working directory with
    nothing of the repository (and its own empty vault when `vault`)."""
    monkeypatch.delenv(OPENALEX_ENV, raising=False)
    monkeypatch.delenv(SEMANTIC_ENV, raising=False)
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    if vault:
        (tmp_path / ".compass").mkdir()
    monkeypatch.chdir(tmp_path)

    def refuse(*args, **kwargs):
        raise AssertionError("a test opened a real connection")

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)


def build_services(papers=(), **options):
    options.setdefault("clock", FakeClock())
    return LookupServices(papers=papers, **options)


def run_lookup(args, services):
    return run_citations(["lookup", *args], services=services,
                         clock=services.clock)


def run_verify(document, services, *extra):
    return run_citations(["verify", str(document), *extra],
                         services=services, clock=services.clock)


def fetch_lookup_json(title, services, year=None):
    args = ["--title", title, "--json"]
    if year is not None:
        args += ["--year", str(year)]
    code, out, err = run_lookup(args, services)
    assert out.strip(), f"no output; stderr: {err!r}"
    return code, json.loads(out), out, err


def read_printed_ids(text):
    """Every DOI and arXiv id in `text`, lower-cased. A JSON document is read
    through its parsed values; any other text through patterns that stop at
    a quote, a backslash or an angle bracket."""
    found = set()

    def walk(value):
        if isinstance(value, dict):
            for key in ("doi", "arxiv"):
                item = value.get(key)
                if isinstance(item, str) and item:
                    found.add(re.sub(r"v\d+$", "", item.lower())
                              if key == "arxiv" else item.lower())
            for item in value.values():
                walk(item)
        elif isinstance(value, list):
            for item in value:
                walk(item)

    try:
        walk(json.loads(text))
    except ValueError:
        for match in DOI_TEXT.findall(text):
            found.add(match.rstrip(".:)>]").lower())
        found.update(ARXIV_TEXT.findall(text))
    return found


def collect_invented_ids(text, services):
    """The ids printed in `text` that no service returned."""
    return read_printed_ids(text) - services.served_ids


def write_document(directory, lines, name="research.md", prefix=None,
                   newline="\n", encoding="utf-8"):
    """A document with a Sources section holding `lines`."""
    body = prefix if prefix is not None else (
        "# Research\n\nProse before the list.\n\n## Sources\n\n")
    text = (body + "\n".join(lines) + "\n").replace("\n", newline)
    target = directory / name
    target.write_bytes(text.encode(encoding))
    return target
