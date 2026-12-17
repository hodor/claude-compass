"""Scoring of a note-kind method against the human's labels, and the pass rule.

A note carries one of four labels from the human: "needs research", "idea",
"instruction", "correction". A method calls each note "research",
"no research" or "unsure" (handed to the human). Compass's decision is
two-way, so a call is compared with the label as research versus not.

A method passes when it was run twice and, in both runs, it calls research every note labelled needs research
and calls research none of the notes labelled idea. Calls on instructions and
corrections, and notes sent to the human as unsure, do not fail a method; they
show in the measures.
"""

import argparse
import json
import sys
from pathlib import Path

LABELS = ("needs research", "idea", "instruction", "correction")
CALLS = ("research", "no research", "unsure")
RESEARCH_LABEL = "needs research"
NON_RESEARCH_LABELS = ("idea", "instruction", "correction")
RUNS_REQUIRED = 2


def _no_repeated_keys(pairs):
    keys = [key for key, _ in pairs]
    repeated = sorted({key for key in keys if keys.count(key) > 1})
    if repeated:
        raise ValueError(f"repeated id: {', '.join(repeated)}")
    return dict(pairs)


def _read_json(path):
    """The JSON in a file, refused when an object repeats a key."""
    return json.loads(
        Path(path).read_text(encoding="utf-8-sig"), object_pairs_hook=_no_repeated_keys
    )


def _check(gold, calls):
    if not isinstance(gold, dict) or not gold:
        raise ValueError("labels must be a non-empty JSON object of note id to label")
    if not isinstance(calls, dict):
        raise ValueError("a run must be a JSON object of note id to call")
    missing = sorted(set(gold) - set(calls))
    extra = sorted(set(calls) - set(gold))
    if missing:
        raise ValueError(f"no call for note: {', '.join(missing)}")
    if extra:
        raise ValueError(f"call for a note that is not labelled: {', '.join(extra)}")
    for note_id, label in gold.items():
        if label not in LABELS:
            raise ValueError(f"note {note_id}: unknown label {label!r}")
    for note_id, call in calls.items():
        if call not in CALLS:
            raise ValueError(f"note {note_id}: unknown call {call!r}")


def score_run(gold, calls):
    """Measures of one run of one method.

    gold maps note id to the human's label; calls maps note id to the method's
    call. Returns agreement (share of notes whose call matches the two-way
    label; an unsure call matches none), recall (share of needs-research notes
    called research, None when there are none), missed (needs-research notes
    not called research), false_research (notes called research, per label of
    the note) and unsure (count of notes sent to the human).
    """
    _check(gold, calls)
    matches = 0
    for note_id, label in gold.items():
        call = calls[note_id]
        if call == "unsure":
            continue
        if (call == "research") == (label == RESEARCH_LABEL):
            matches += 1
    research_ids = [n for n, label in gold.items() if label == RESEARCH_LABEL]
    missed = [n for n in research_ids if calls[n] != "research"]
    recall = None
    if research_ids:
        recall = (len(research_ids) - len(missed)) / len(research_ids)
    false_research = {
        label: [n for n, g in gold.items() if g == label and calls[n] == "research"]
        for label in NON_RESEARCH_LABELS
    }
    return {
        "agreement": matches / len(gold),
        "recall": recall,
        "missed": missed,
        "false_research": false_research,
        "unsure": sum(1 for call in calls.values() if call == "unsure"),
    }


def judge_method(gold, runs):
    """Apply the pass rule to the runs of one method.

    Returns passes, run_count, missed (needs-research notes missed in any run)
    and ideas_called_research (ideas called research in any run), both in the
    order of the labels and without repeats.
    """
    if not isinstance(runs, list):
        raise ValueError("a method's calls must be a list of runs")
    scored = [score_run(gold, calls) for calls in runs]
    missed = {n for s in scored for n in s["missed"]}
    ideas = {n for s in scored for n in s["false_research"]["idea"]}
    return {
        "passes": len(runs) == RUNS_REQUIRED and not missed and not ideas,
        "run_count": len(runs),
        "missed": [n for n in gold if n in missed],
        "ideas_called_research": [n for n in gold if n in ideas],
    }


def pick_answer(verdicts, cost_order):
    """The cheapest method that passes, or the notes each method missed.

    verdicts maps method name to a judge_method result; cost_order lists the
    same names cheapest first. Returns {"method": name, "missed": {}} for the
    first passing method in cost order; when none passes, {"method": None,
    "missed": {name: notes missed}} for every method.
    """
    if set(verdicts) != set(cost_order) or len(cost_order) != len(verdicts):
        raise ValueError("cost order must list each judged method once")
    for name in cost_order:
        if verdicts[name]["passes"]:
            return {"method": name, "missed": {}}
    return {
        "method": None,
        "missed": {name: list(verdicts[name]["missed"]) for name in cost_order},
    }


def answer_sentence(answer, verdicts):
    """One plain sentence stating the answer."""
    if answer["method"]:
        return f"The cheapest method that passes is {answer['method']}."
    parts = []
    for name, notes in answer["missed"].items():
        ideas = verdicts[name]["ideas_called_research"]
        detail = f"missed {', '.join(notes)}" if notes else "missed no research note"
        if ideas:
            detail += f" and called these ideas research: {', '.join(ideas)}"
        parts.append(f"{name} {detail}")
    return "No method passes. " + "; ".join(parts) + "."


def _main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--labels", required=True, help="JSON of note id to label")
    parser.add_argument(
        "--calls",
        required=True,
        help="JSON of method name to a list of runs, each a map of note id to call",
    )
    parser.add_argument(
        "--cost-order", default="claude,second,both", help="methods, cheapest first"
    )
    args = parser.parse_args(argv)
    gold = _read_json(args.labels)
    by_method = _read_json(args.calls)
    if not isinstance(by_method, dict):
        raise ValueError("calls must be a JSON object of method name to runs")
    order = [name.strip() for name in args.cost_order.split(",")]
    absent = [name for name in order if name not in by_method]
    if absent:
        raise ValueError(f"no calls for method: {', '.join(absent)}")
    verdicts = {name: judge_method(gold, by_method[name]) for name in order}
    measures = {
        name: [score_run(gold, calls) for calls in by_method[name]] for name in order
    }
    answer = pick_answer(verdicts, order)
    print(
        json.dumps(
            {"verdicts": verdicts, "measures": measures, "answer": answer}, indent=2
        )
    )
    print()
    print(answer_sentence(answer, verdicts))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(_main())
    except (ValueError, KeyError, OSError) as error:
        sys.exit(f"error: {error}")
