"""Import paths for the bench/idea-novelty tests.

The modules under test sit one folder above this one. Tests import them inside
the test body through `helpers.load`, so a missing module fails only the tests
that need it.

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

import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
IDEA_DIR = TESTS_DIR.parent

for _path in (TESTS_DIR, IDEA_DIR):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))
