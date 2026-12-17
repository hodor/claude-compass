"""Scoring arithmetic for the new-or-held measurement.

Adversarial themes: class-asymmetric metrics (precision and recall on "held"
must not collapse into accuracy), undefined ratios reported as None rather than
0 or a crash, alignment of predictions to gold by idea id rather than by
position, and a verdict rule that cannot crown a method on an undefined number.
"""

import pytest

from helpers import load

HELD, NEW = "held", "new"


def test_accuracy_is_the_share_of_labels_that_agree():
    """Adversarial where: accuracy computed against the wrong denominator, or
    as a share of "held" only, would score a predict-everything-held method
    as perfect on a held-heavy set."""
    score = load("score")
    rows = {
        "all agree": ([HELD, NEW, HELD], [HELD, NEW, HELD], 1.0),
        "none agree": ([HELD, NEW], [NEW, HELD], 0.0),
        "three of four": ([HELD, NEW, NEW, HELD], [HELD, NEW, NEW, NEW], 0.75),
        "all-held guess on one held in four": ([HELD, NEW, NEW, NEW], [HELD] * 4, 0.25),
    }
    for name, (gold, predicted, expected) in rows.items():
        assert score.accuracy(gold, predicted) == pytest.approx(expected), name


def test_metrics_reject_empty_unequal_and_unknown_labels():
    """Adversarial where: an empty set divides by zero, unequal lists pair the
    wrong ideas by silent truncation, and one stray label ("maybe") among
    valid ones is counted as a wrong "new" instead of being refused."""
    score = load("score")
    rows = {
        "empty": ([], []),
        "unequal lengths": ([HELD, NEW, HELD], [HELD, NEW]),
        "one unknown label among good ones": ([HELD, NEW, HELD, NEW], [HELD, NEW, "maybe", NEW]),
    }
    for name, (gold, predicted) in rows.items():
        with pytest.raises(ValueError):
            score.accuracy(gold, predicted)
        with pytest.raises(ValueError):
            score.precision(gold, predicted)
        with pytest.raises(ValueError):
            score.recall(gold, predicted)


def test_precision_and_recall_on_held_use_different_denominators():
    """Adversarial where: precision divides by the predicted-held count and
    recall by the gold-held count; swapping them, or counting "new" as the
    positive class, gives the same number only when the two counts match."""
    score = load("score")
    gold = [HELD] * 4 + [NEW] * 6
    predicted = [HELD, HELD, NEW, NEW] + [HELD, NEW, NEW, NEW, NEW, NEW]
    # true held 2, false held 1, missed held 2
    assert score.precision(gold, predicted) == pytest.approx(2 / 3)
    assert score.recall(gold, predicted) == pytest.approx(2 / 4)
    everything_held = [HELD] * 10
    assert score.precision(gold, everything_held) == pytest.approx(4 / 10)
    assert score.recall(gold, everything_held) == pytest.approx(1.0)


def test_undefined_ratios_are_none_not_zero():
    """Adversarial where: a method that never says "held" has no precision;
    reporting 0.0 would rank it below a method that is merely wrong, and a
    ZeroDivisionError would stop the whole results table."""
    score = load("score")
    never_held = [NEW, NEW, NEW]
    assert score.precision([HELD, NEW, HELD], never_held) is None
    assert score.recall([NEW, NEW, NEW], [HELD, NEW, NEW]) is None


def test_passage_matches_ignores_case_and_spacing_but_not_substance():
    """Adversarial where: an exact-string comparison rejects a correctly named
    passage that differs in case or line wrapping, and a containment check
    with an empty gold passage accepts every answer."""
    score = load("score")
    gold = "SPEC-041 D-02"
    rows = {
        "identical": ("SPEC-041 D-02", gold, True),
        "case and spacing differ": ("spec-041   d-02", gold, True),
        "named text contains the gold passage": ("SPEC-041 D-02, the gate in step 7", gold, True),
        "different passage": ("SPEC-043 D-01", gold, False),
        "nothing named": ("", gold, False),
        "nothing named, none given": (None, gold, False),
        "empty gold matches nothing": ("SPEC-041 D-02", "", False),
        "no gold matches nothing": ("SPEC-041 D-02", None, False),
    }
    for name, (named, expected_gold, want) in rows.items():
        assert score.passage_matches(named, expected_gold) is want, name


def _gold(idea_id, label, passage=None):
    return {"id": idea_id, "label": label, "passage": passage}


def _pred(idea_id, label, passage, tokens):
    return {"id": idea_id, "label": label, "passage": passage, "tokens": tokens}


def test_score_method_pairs_by_id_and_reports_every_measure():
    """Adversarial where: pairing predictions to gold by list position, when a
    method returns them in a different order, scores every idea against the
    wrong label; passage accuracy must be measured over gold-held ideas only."""
    score = load("score")
    gold = [
        _gold("i1", HELD, "SPEC-041 D-02"),
        _gold("i2", HELD, "research skill step 7"),
        _gold("i3", HELD, "documents block ids"),
        _gold("i4", NEW),
        _gold("i5", NEW),
        _gold("i6", HELD, "plan skill gate"),
        _gold("i7", NEW),
    ]
    shuffled_predictions = [
        _pred("i7", NEW, None, 700),
        _pred("i3", NEW, None, 300),
        _pred("i1", HELD, "SPEC-041 D-02, the gate", 100),
        _pred("i6", NEW, None, 600),
        _pred("i4", HELD, "something", 400),
        _pred("i2", HELD, "SPEC-043 D-01", 200),
        _pred("i5", NEW, None, 500),
    ]
    result = score.score_method(gold, shuffled_predictions)
    assert result["accuracy"] == pytest.approx(4 / 7)
    assert result["precision_held"] == pytest.approx(2 / 3)
    assert result["recall_held"] == pytest.approx(2 / 4)
    assert result["passage_accuracy"] == pytest.approx(1 / 4)
    assert result["tokens_per_idea"] == pytest.approx(400)


def test_score_method_refuses_missing_predictions_and_empty_sets():
    """Adversarial where: a method that crashed on one idea leaves no
    prediction; scoring the rest would hide the loss and inflate accuracy."""
    score = load("score")
    gold = [_gold("a", HELD, "x"), _gold("b", NEW), _gold("c", NEW)]
    missing_one = [_pred("a", HELD, "x", 1), _pred("b", NEW, None, 1)]
    with pytest.raises(ValueError):
        score.score_method(gold, missing_one)
    with pytest.raises(ValueError):
        score.score_method([], [])


def test_best_method_is_highest_precision_on_held_and_skips_undefined():
    """Adversarial where: crowning the method with the best accuracy or recall
    instead of precision on held, or crowning a method whose precision is
    undefined because it never said "held"."""
    score = load("score")
    results = {
        "whole": {"accuracy": 0.70, "precision_held": 0.80, "recall_held": 0.60, "tokens_per_idea": 9000},
        "retrieve": {"accuracy": 0.90, "precision_held": 0.75, "recall_held": 0.95, "tokens_per_idea": 1500},
        "ranker": {"accuracy": 0.99, "precision_held": None, "recall_held": 0.0, "tokens_per_idea": 0},
    }
    assert score.best_method(results) == "whole"
    tied = {
        "a": {"accuracy": 0.5, "precision_held": 0.8, "recall_held": 0.4, "tokens_per_idea": 1},
        "b": {"accuracy": 0.5, "precision_held": 0.8, "recall_held": 0.7, "tokens_per_idea": 1},
    }
    assert score.best_method(tied) == "b"


def test_verdict_sentence_names_the_best_method_and_its_precision():
    """Adversarial where: the sentence names the wrong method, drops the
    precision, spans several lines, or carries a dash character the project
    forbids in written output."""
    score = load("score")
    results = {
        "whole": {"accuracy": 0.70, "precision_held": 0.80, "recall_held": 0.60, "tokens_per_idea": 9000},
        "retrieve": {"accuracy": 0.90, "precision_held": 0.75, "recall_held": 0.95, "tokens_per_idea": 1500},
    }
    sentence = score.verdict_sentence(results)
    assert "whole" in sentence
    assert "retrieve" not in sentence
    assert "80" in sentence
    assert "\n" not in sentence.strip()
    assert "\u2014" not in sentence and "\u2013" not in sentence


def test_results_table_has_one_row_per_method_under_a_header():
    """Adversarial where: the table drops a method, repeats one, or loses the
    separator line that makes the document render as a table."""
    score = load("score")
    results = {
        "whole": {"accuracy": 0.7, "precision_held": 0.8, "recall_held": 0.6, "tokens_per_idea": 9000},
        "retrieve": {"accuracy": 0.9, "precision_held": 0.75, "recall_held": 0.95, "tokens_per_idea": 1500},
        "ranker": {"accuracy": 0.6, "precision_held": None, "recall_held": 0.0, "tokens_per_idea": 0},
    }
    lines = [line for line in score.results_table(results).splitlines() if line.strip()]
    assert all(line.startswith("|") for line in lines)
    assert set(lines[1].replace("|", "").replace(" ", "")) <= set("-:")
    body = lines[2:]
    assert len(body) == 3
    for name in results:
        assert sum(1 for line in body if name in line) == 1, name
