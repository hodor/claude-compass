"""Shared builders and import paths for the idea-novelty tests.

The modules under test sit one folder above this one. Tests import them inside
the test body through `load`, so a missing module fails only the tests that
need it.

Module contract the tests pin
-----------------------------
score.py
    accuracy(gold, predicted) -> float
    precision(gold, predicted, positive="held") -> float | None
    recall(gold, predicted, positive="held") -> float | None
    passage_matches(named, gold) -> bool
    score_method(gold_records, predictions) -> dict
    best_method(results) -> str
    verdict_sentence(results) -> str
    results_table(results) -> str
build_set.py
    read_ideas(path) -> [dict]
    build_set(paths) -> [dict]
    write_set(ideas, path) / load_set(path) -> [dict]
    find_disputes(ideas, checker_labels) -> [id]
    settle_labels(ideas, checker_labels, settled) -> [dict]
run_methods.py
    parse_methods(text) -> [str]
    rank_passages(query, documents, k=5) -> [dict]
    ranker_label(query, documents, cutoff) -> dict
    run_method(method, ideas, documents, ask, *, k=5, cutoff=None) -> [dict]
"""

import importlib
import json
import os
import sys
from pathlib import Path

IDEA_DIR = Path(__file__).resolve().parents[1]
if str(IDEA_DIR) not in sys.path:
    sys.path.insert(0, str(IDEA_DIR))

REPO_ROOT = Path(__file__).resolve().parents[3]

REAL_REVIEWS = tuple(
    Path(path) for path in os.environ.get("COMPASS_IDEA_REVIEWS", "").split(os.pathsep) if path
) or (
    REPO_ROOT / ".compass" / "research" / "REVIEW-research.md",
    REPO_ROOT / ".compass" / "research" / "REVIEW-visual.md",
)


def load(name):
    """Import a module of the idea-novelty folder by name."""
    return importlib.import_module(name)


def write_review(path, *, part_a_bullets=(), part_b=""):
    """Write a review document shaped like the real ones: Part A, then Part B."""
    part_a = "\n".join(part_a_bullets)
    path.write_text(
        "---\nname: demo\n---\n\n# Review: Demo\n\n"
        "# Part A: The evidence\n\n## Gaps\n\n### New\n\n"
        f"{part_a}\n\n"
        "# Part B: Ideas from this research\n\n"
        "These are ideas, not findings.\n\n"
        f"{part_b}\n",
        encoding="utf-8",
    )
    return path


class FakeModel:
    """A stand-in for a model call: records prompts, replies from a function."""

    def __init__(self, reply=None, tokens=10):
        self.prompts = []
        self._reply = reply or (lambda prompt: {"label": "new", "passage": None})
        self._tokens = tokens

    def __call__(self, prompt):
        self.prompts.append(prompt)
        body = self._reply(prompt)
        text = body if isinstance(body, str) else json.dumps(body)
        tokens = self._tokens(prompt) if callable(self._tokens) else self._tokens
        return {"text": text, "tokens": tokens}
