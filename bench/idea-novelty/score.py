"""Scoring for the new-or-held measurement.

A gold label and a prediction are each "held" (a spec or plan already says the
idea) or "new". Precision and recall are taken on "held". A ratio with an
empty denominator is None, never 0, so a method that never answers "held" has
no precision and cannot be crowned on it.
"""

import argparse
import json
import re
import sys
from pathlib import Path

LABELS = ("held", "new")
MIN_PASSAGE_SPAN = 8
MAX_DECISION_GAP = 80

_SPEC_TOKEN = re.compile(r"\bSPEC-(\d+)(?:-[a-z0-9][a-z0-9-]*)?", re.IGNORECASE)
_DECISION_TOKEN = re.compile(r"\bD-(\d+)\b", re.IGNORECASE)
_WIKILINK = re.compile(r"\[\[([^\]|#]+)")
_BACKTICKED = re.compile(r"`([\w./\\-]{3,})`")
_NAMED_DOCUMENT = re.compile(
    r"\b(?:SPEC|ADR|PLAN|RESEARCH|REVIEW|GLOSSARY|LESSON|IDEA|VISION)-[\w-]+"
    r"|[\w-]+-SKILL\b"
    r"|[\w./\\-]+\.(?:md|ya?ml|json|js)\b",
    re.IGNORECASE,
)
_NUMBERED_DOCUMENT = re.compile(r"(?:^|-)(spec|adr|plan|lesson|idea)-(\d+)")
_LEADING_NAME = re.compile(r"\s*([\w./\\-]{3,})\s*(?:[,:;(]|$)")
_FILE_SUFFIX = re.compile(r"\.(?:md|ya?ml|json|js)$")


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


def _document_key(name):
    """Comparable form of a document name: a numbered document becomes kind and number."""
    key = _FILE_SUFFIX.sub("", name.strip().lower().replace("\\", "/"))
    key = re.sub(r"[/\s]+", "-", key).strip("-.")
    numbered = _NUMBERED_DOCUMENT.findall(key)
    if numbered:
        return "-".join(numbered[-1])
    if key.endswith("-skill") and len(key) > len("-skill"):
        key = key[: -len("-skill")]
    return key


def extract_references(text, document=None):
    """Spec decisions and document names a passage points at.

    Returns (decisions, documents). A decision is (spec number, decision
    number), read from `SPEC-041 D-02`, `SPEC-041-<slug>, D-02`,
    `SPEC-041/D-02` and lists such as `SPEC-042 D-04, D-05`; a decision
    belongs to the spec mentioned just before it. A document is a normalised
    name from a wikilink, a backticked file or skill name, or a bare document
    name. `document`, the name of the document the passage was taken from,
    adds that document and is the spec of any decision the passage names
    before it mentions a spec. A passage taken from a document is a quotation,
    so only its spec mentions and decision markers count as references.
    """
    decisions, documents = set(), set()
    context = None
    if document:
        documents.add(_document_key(str(document)))
        named = _SPEC_TOKEN.search(str(document))
        if named:
            context = (int(named.group(1)), None)
    text = text if isinstance(text, str) else ("" if text is None else str(text))
    tokens = sorted(
        [(m.start(), m.end(), "spec", m) for m in _SPEC_TOKEN.finditer(text)]
        + [(m.start(), m.end(), "decision", m) for m in _DECISION_TOKEN.finditer(text)],
        key=lambda token: token[0],
    )
    current = context
    for start, end, kind, match in tokens:
        if kind == "spec":
            current = (int(match.group(1)), end)
            documents.add(f"spec-{int(match.group(1)):03d}")
        elif current is not None and (
            current[1] is None or start - current[1] <= MAX_DECISION_GAP
        ):
            decisions.add((current[0], int(match.group(1))))
    if not document:
        for match in _WIKILINK.finditer(text):
            documents.add(_document_key(match.group(1)))
        for match in _BACKTICKED.finditer(text):
            documents.add(_document_key(match.group(1)))
        for match in _NAMED_DOCUMENT.finditer(text):
            documents.add(_document_key(match.group(0)))
        leading = _LEADING_NAME.match(text)
        if leading:
            documents.add(_document_key(leading.group(1)))
    documents.discard("")
    return decisions, documents


def _contains(named_text, gold_text):
    shorter, longer = sorted((named_text, gold_text), key=len)
    return len(shorter) >= MIN_PASSAGE_SPAN and shorter in longer


def passage_matches(named, gold, document=None):
    """True when the named passage and the gold passage point at the same place.

    The passages match when they contain one another (case and spacing
    ignored, the contained side spanning at least MIN_PASSAGE_SPAN
    characters), or by their references. A gold passage that names a spec
    decision is matched by a named passage that names the same decision of the
    same spec, or the same document the gold names besides the spec (a skill,
    a glossary, a file); the spec itself is a place only through its decisions.
    A gold passage that names no decision is matched by any shared document,
    a spec included. `document` is the name of the document the named passage was
    taken from, when it is known apart from the text.
    """
    named_text, gold_text = _normalise(named), _normalise(gold)
    if not named_text or not gold_text:
        return False
    if _contains(named_text, gold_text):
        return True
    named_decisions, named_documents = extract_references(named, document)
    gold_decisions, gold_documents = extract_references(gold)
    if gold_decisions:
        if named_decisions & gold_decisions:
            return True
        gold_documents -= {f"spec-{spec:03d}" for spec, _ in gold_decisions}
    return bool(named_documents & gold_documents)


def _locate_document(passage, documents):
    """Name of the first document whose text holds the passage, or None."""
    text = _normalise(passage)
    if len(text) < MIN_PASSAGE_SPAN:
        return None
    for name, document_text in documents.items():
        if text in document_text:
            return name
    return None


def score_method(gold_records, predictions, documents=None):
    """Score one method over the whole set, pairing predictions to gold by id.

    gold_records: [{"id", "label", "passage"}]
    predictions:  [{"id", "label", "passage", "tokens"}], optionally with the
                  "document" the passage was taken from
    documents:    optional {name: text}; a prediction without a "document"
                  whose passage is a paragraph of one of them takes that
                  document's name
    """
    normalised_documents = {
        name: _normalise(text) for name, text in (documents or {}).items()
    }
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
        if p["label"] == "held"
        and passage_matches(
            p.get("passage"),
            r["passage"],
            p.get("document")
            or _locate_document(p.get("passage"), normalised_documents),
        )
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


def _read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def rescore(set_path, predictions_path, out=None, document_paths=None):
    """Score saved predictions again with no model call; prints the table and verdict.

    set_path holds the labelled ideas, predictions_path the {method: rows}
    file a run saved. document_paths names the documents the run read, which
    lets a ranker paragraph take the name of the document it came from. The
    results are written to `out` as JSON when it is given.
    """
    ideas = _read_json(set_path)
    predictions = _read_json(predictions_path)
    documents = None
    if document_paths:
        from run_methods import read_documents

        documents = read_documents(document_paths)
    results = {
        method: score_method(ideas, rows, documents)
        for method, rows in predictions.items()
    }
    if out:
        Path(out).parent.mkdir(parents=True, exist_ok=True)
        Path(out).write_text(json.dumps(results, indent=2), encoding="utf-8")
    print(results_table(results))
    print()
    print(verdict_sentence(results))
    return results


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    again = commands.add_parser(
        "rescore", help="score saved predictions again, with no model call"
    )
    again.add_argument("--set", required=True, help="the labelled set, final.json")
    again.add_argument(
        "--predictions", required=True, help="the predictions-FAMILY.json of a run"
    )
    again.add_argument("--out", help="file that receives the results as JSON")
    again.add_argument(
        "--documents", nargs="+", help="the documents the run read, to name ranker paragraphs"
    )
    args = parser.parse_args(argv)
    rescore(args.set, args.predictions, args.out, args.documents)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError) as error:
        sys.exit(f"error: {error}")
