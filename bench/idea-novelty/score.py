"""Scoring for the new-or-held measurement.

A gold label and a prediction are each "held" (a spec or plan already says the
idea) or "new". Precision and recall are taken on "held". A ratio with an
empty denominator is None, never 0, so a method that never answers "held" has
no precision and cannot be crowned on it.
"""

import re

LABELS = ("held", "new")
MIN_PASSAGE_SPAN = 8


def _check_labels(gold, predicted):
    if not gold:
        raise ValueError("no labels to score")
    if len(gold) != len(predicted):
        raise ValueError(f"{len(gold)} gold labels but {len(predicted)} predictions")
    for label in list(gold) + list(predicted):
        if label not in LABELS:
            raise ValueError(f"unknown label {label!r}; expected one of {LABELS}")


def accuracy(gold, predicted):
    """Share of ideas whose predicted label equals the gold label."""
    _check_labels(gold, predicted)
    return sum(1 for g, p in zip(gold, predicted) if g == p) / len(gold)


def _positive_counts(gold, predicted, positive):
    _check_labels(gold, predicted)
    true_positive = sum(
        1 for g, p in zip(gold, predicted) if g == positive and p == positive
    )
    predicted_positive = sum(1 for p in predicted if p == positive)
    gold_positive = sum(1 for g in gold if g == positive)
    return true_positive, predicted_positive, gold_positive


def precision(gold, predicted, positive="held"):
    """True positives over predicted positives; None when nothing was predicted positive."""
    true_positive, predicted_positive, _ = _positive_counts(gold, predicted, positive)
    return true_positive / predicted_positive if predicted_positive else None


def recall(gold, predicted, positive="held"):
    """True positives over gold positives; None when the gold has no positive."""
    true_positive, _, gold_positive = _positive_counts(gold, predicted, positive)
    return true_positive / gold_positive if gold_positive else None


def _normalise(text):
    return re.sub(r"\s+", " ", text or "").strip().lower()


def passage_matches(named, gold):
    """True when the named passage and the gold passage contain one another.

    Case and spacing are ignored. The contained side must span at least
    MIN_PASSAGE_SPAN characters, so a stray word matches nothing.
    """
    named_text, gold_text = _normalise(named), _normalise(gold)
    if not named_text or not gold_text:
        return False
    shorter, longer = sorted((named_text, gold_text), key=len)
    return len(shorter) >= MIN_PASSAGE_SPAN and shorter in longer


def score_method(gold_records, predictions):
    """Score one method over the whole set, pairing predictions to gold by id.

    gold_records: [{"id", "label", "passage"}]
    predictions:  [{"id", "label", "passage", "tokens"}]
    """
    if not gold_records:
        raise ValueError("no gold records to score")
    by_id = {}
    for prediction in predictions:
        if prediction["id"] in by_id:
            raise ValueError(f"two predictions for idea {prediction['id']}")
        by_id[prediction["id"]] = prediction
    gold_ids = [record["id"] for record in gold_records]
    missing = [i for i in gold_ids if i not in by_id]
    if missing:
        raise ValueError(f"no prediction for ideas: {', '.join(missing)}")
    extra = sorted(set(by_id) - set(gold_ids))
    if extra:
        raise ValueError(f"predictions for unknown ideas: {', '.join(extra)}")

    paired = [(record, by_id[record["id"]]) for record in gold_records]
    gold = [record["label"] for record, _ in paired]
    predicted = [prediction["label"] for _, prediction in paired]
    held_pairs = [(r, p) for r, p in paired if r["label"] == "held"]
    right_passage = sum(
        1
        for r, p in held_pairs
        if p["label"] == "held" and passage_matches(p.get("passage"), r["passage"])
    )
    return {
        "accuracy": accuracy(gold, predicted),
        "precision_held": precision(gold, predicted),
        "recall_held": recall(gold, predicted),
        "passage_accuracy": right_passage / len(held_pairs) if held_pairs else None,
        "tokens_per_idea": sum(p["tokens"] for _, p in paired) / len(paired),
    }


def best_method(results):
    """Name of the method with the highest precision on "held".

    A method whose precision is undefined is skipped. Ties go to higher
    recall, then fewer tokens per idea, then the name.
    """
    ranked = [
        (-r["precision_held"], -(r["recall_held"] or 0.0), r["tokens_per_idea"], name)
        for name, r in results.items()
        if r["precision_held"] is not None
    ]
    if not ranked:
        raise ValueError("no method has a defined precision on held")
    return min(ranked)[3]


def verdict_sentence(results):
    """One sentence naming the best method and its precision on "held"."""
    name = best_method(results)
    percent = results[name]["precision_held"] * 100
    return f"The best method is {name}, with {percent:.1f} percent precision on ideas the documents already hold."


def _cell(value, percent=False):
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%" if percent else f"{value:.0f}"


def results_table(results):
    """Markdown table with one row per method."""
    lines = [
        "| method | accuracy | precision on held | recall on held | right passage | tokens per idea |",
        "|---|---|---|---|---|---|",
    ]
    for name, r in results.items():
        lines.append(
            f"| {name} | {_cell(r['accuracy'], True)} | {_cell(r['precision_held'], True)} "
            f"| {_cell(r['recall_held'], True)} | {_cell(r.get('passage_accuracy'), True)} "
            f"| {_cell(r['tokens_per_idea'])} |"
        )
    return "\n".join(lines)
