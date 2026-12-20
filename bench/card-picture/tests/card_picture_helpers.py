"""Shared paths, module loading and readers for the card-picture tests.

The interface the modules must meet is stated in the docstring at the top of
test_score.py. This file holds only the mechanics the two test files share.
"""

import importlib.util
import json
import os
import re
import subprocess
import sys
from html.parser import HTMLParser
from pathlib import Path

CARD_PICTURE_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).resolve().parent / "fixtures"
SOURCE = FIXTURES / "source.json"
COMPASS = REPO_ROOT / "plugin" / "cli" / "compass"
START = "2026-12-01T10:00:00+00:00"

OVERVIEW_ID = "c-overview"
JUDGED_IDS = ["c%02d" % n for n in range(1, 13)]


def load_module(name):
    """Import a module of the card-picture folder by name, under a private name.

    A missing module raises ModuleNotFoundError inside the test body, so it
    fails only the tests that need it. The private name keeps the sibling
    bench folders that also ship a `score.py` from shadowing it.
    """
    private = "card_picture_" + name
    if private in sys.modules:
        return sys.modules[private]
    path = CARD_PICTURE_DIR / (name + ".py")
    if not path.is_file():
        raise ModuleNotFoundError("No module named '%s' in %s" % (name, CARD_PICTURE_DIR))
    spec = importlib.util.spec_from_file_location(private, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[private] = module
    spec.loader.exec_module(module)
    return module


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def clean_env():
    """The environment without variables that point git or the deck builder at this repository."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") and k != "CLAUDE_PROJECT_DIR"}
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def run_build(out, source=SOURCE, seed=7):
    """Run build_cards.py as its entry point does, in a clean environment."""
    return subprocess.run(
        [sys.executable, str(CARD_PICTURE_DIR / "build_cards.py"), "--out", str(out), "--source", str(source), "--seed", str(seed)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=clean_env(),
        cwd=str(Path(out).parent),
        timeout=300,
    )


def run_deck(*args):
    """Runs `compass deck` with the card limit raised to the judging page's
    size: every studied card beside the overview."""
    env = clean_env()
    env["COMPASS_DECK_CARD_LIMIT"] = "13"
    return subprocess.run(
        [sys.executable, str(COMPASS), "deck", *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=120,
    )


def shown_text(card):
    """Every word a card shows as text: headline, then each text item with its label."""
    parts = [card["headline"]]
    for item in card.get("text", []):
        parts.append(item if isinstance(item, str) else item["label"] + " " + item["text"])
    return " ".join(parts)


def tokens(text):
    return re.findall(r"\d+|[^\W\d_]+", text.lower())


class _PictureReader(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tags = []
        self.names = []
        self._in_name = 0

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        for key, value in attrs:
            if key == "aria-label" and value:
                self.names.append(value)
        if tag in ("title", "text", "desc"):
            self._in_name += 1

    def handle_endtag(self, tag):
        if tag in ("title", "text", "desc") and self._in_name:
            self._in_name -= 1

    def handle_data(self, data):
        if self._in_name and data.strip():
            self.names.append(data)


def read_picture(picture):
    """The element names and the words a picture states (aria-label, title, desc, text)."""
    reader = _PictureReader()
    reader.feed(picture or "")
    reader.close()
    return reader.tags, " ".join(reader.names)
