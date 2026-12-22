"""Scoring of the animation engine trial: the pass rule, the token caps and
the repair stop rule.

An engine is a candidate that plays an animation written as code inside one
page opened from disk. A measurement record per engine holds:

- `engine`, `kind` ("engine" for a script that plays in the page, "rendered" for the video
  baseline, which is judged by the same rule but never picked), `license`, `open_source` and
  `editor_only` (true when the
  animation can only be made in an editor app);
- `hosts`: for each host, "file" (the page opened from disk) and "served"
  (the page served from 127.0.0.1), and for each content, `opens`,
  `network_requests`, `plays`, `replays`, `pauses`, `first_frame_seconds` and
  `reduced_motion_last_step`;
- `note`: for each content, whether a note on the card `saves`, `stays_on_card`
  and, as a record that never fails the engine, `stays_on_moving_element`
  (None when it was not measured);
- `writing`: for each content, the runs of the agent, each `{"built": bool,
  "rounds": [{"input_tokens", "output_tokens", "error"}]}`, the first round
  the writing call and every later one a repair;
- `still_tokens`: for each content, the tokens of the same card's still
  picture, one number per run.

The answer is the passing engine with the fewest tokens per animation, the cap
for small flow animations and what each repair cost.
"""

import argparse
import json
import re
import statistics
import sys
from pathlib import Path

HOSTS = ("file", "served")
CONTENTS = ("process", "change", "flow")
SMALL_FLOW_CONTENT = "flow"
PLAYBACK_MEASURES = ("opens", "plays", "replays", "pauses")
MAX_REPAIR_ROUNDS = 5
CAP_STILL_FACTOR = 2

PASS_RULE = (
    "An engine passes when its page opens from disk with no network request, plays, replays and "
    "pauses in both hosts, keeps a note on its card, an agent writes all three contents from code "
    "alone (each content built in at least one of its two runs), and its licence is open source. "
    "A note leaving a moving element is recorded and never fails an engine."
)


def judge_engine(record):
    """`{"engine", "passes", "failures", "moving_element_note_lost"}` for one
    measurement record. Every rule that fails adds one line to `failures`."""
    failures = []
    if record.get("editor_only"):
        failures.append("the animation can only be made in an editor app")
    if not record.get("open_source"):
        failures.append(f"licence {record.get('license')!r} is not open source")
    hosts = record.get("hosts") or {}
    for host in HOSTS:
        for content in CONTENTS:
            measured = (hosts.get(host) or {}).get(content)
            if not measured:
                failures.append(f"{host}/{content}: never measured")
                continue
            for measure in PLAYBACK_MEASURES:
                if not measured.get(measure):
                    failures.append(f"{host}/{content}: {measure} failed")
            requests = measured.get("network_requests")
            if requests != 0:
                failures.append(f"{host}/{content}: made {requests} network request(s)")
    notes = record.get("note") or {}
    lost = []
    for content in CONTENTS:
        note = notes.get(content)
        if not note:
            failures.append(f"note/{content}: never measured")
            continue
        if not note.get("saves"):
            failures.append(f"note/{content}: the note did not save")
        if not note.get("stays_on_card"):
            failures.append(f"note/{content}: the note left its card")
        if note.get("stays_on_moving_element") is False:
            lost.append(content)
    writing = record.get("writing") or {}
    for content in CONTENTS:
        runs = writing.get(content) or []
        if not any(run.get("built") for run in runs):
            failures.append(f"writing/{content}: no run built the animation from code alone")
    return {"engine": record.get("engine"), "passes": not failures, "failures": failures,
            "moving_element_note_lost": lost}


def run_tokens(run):
    """The tokens one run spent: input and output of every round."""
    return sum(round_.get("input_tokens", 0) + round_.get("output_tokens", 0)
               for round_ in run.get("rounds", []))


def _built_run_tokens(record):
    return [run_tokens(run) for runs in (record.get("writing") or {}).values()
            for run in runs if run.get("built")]


def tokens_per_animation(record):
    """The median tokens of the runs that built, over every content, or None
    when no run built."""
    values = _built_run_tokens(record)
    return statistics.median(values) if values else None


def small_flow_cap(record):
    """The cap for a small flow animation: twice the median tokens of the same
    card's still picture, or the engine's median tokens per animation when
    that is lower. With no still measured, the engine's median alone."""
    median = tokens_per_animation(record)
    stills = (record.get("still_tokens") or {}).get(SMALL_FLOW_CONTENT) or []
    if not stills:
        return median
    twice = CAP_STILL_FACTOR * statistics.median(stills)
    return twice if median is None else min(twice, median)


def _normalise_error(text):
    return re.sub(r"\d+", "N", text).strip()


def should_stop_repair(errors):
    """True when repairing should stop: the latest error equals an earlier
    one (its numbers aside), or the rounds reached the ceiling. `errors` lists
    the error of each failed build so far, oldest first."""
    if not errors:
        return False
    if len(errors) >= MAX_REPAIR_ROUNDS:
        return True
    latest = _normalise_error(errors[-1])
    return any(_normalise_error(earlier) == latest for earlier in errors[:-1])


def repair_cost(record):
    """What the repairs of an engine took: for each run that needed one, its
    rounds of repair and their tokens."""
    rounds_of_repair, tokens_of_repair = [], []
    for runs in (record.get("writing") or {}).values():
        for run in runs:
            repairs = run.get("rounds", [])[1:]
            if repairs:
                rounds_of_repair.append(len(repairs))
                tokens_of_repair.append(sum(r.get("input_tokens", 0) + r.get("output_tokens", 0) for r in repairs))
    return {
        "runs_repaired": len(rounds_of_repair),
        "rounds_of_repair": rounds_of_repair,
        "tokens_of_repair": tokens_of_repair,
        "median_tokens_of_repair": statistics.median(tokens_of_repair) if tokens_of_repair else None,
    }


def pick_answer(records):
    """The answer of the trial: the passing engine with the fewest tokens per
    animation (a tie goes to the name first alphabetically), the cap for small
    flow animations, and the repair cost; or, when no engine passes, a text
    saying rendered video carries motion while the engine path waits."""
    rendered = [record for record in records if record.get("kind") == "rendered"]
    records = [record for record in records if record.get("kind") != "rendered"]
    baseline = [{"engine": record["engine"], "passes": judge_engine(record)["passes"],
                 "tokens_per_animation": tokens_per_animation(record)} for record in rendered]
    judged = [(record, judge_engine(record)) for record in records]
    passing = sorted(
        ((tokens_per_animation(record), record["engine"], record) for record, result in judged if result["passes"]),
        key=lambda row: (float("inf") if row[0] is None else row[0], row[1]))
    failing = [result["engine"] for _, result in judged if not result["passes"]]
    rows = [{"engine": name, "tokens_per_animation": tokens} for tokens, name, _ in passing]
    if not passing:
        return {"engine": None, "passing": [], "failing": failing, "rendered_baseline": baseline,
                "text": "No engine passed the rule, so rendered video carries motion in the first release "
                        "while the engine path waits."}
    tokens, name, record = passing[0]
    return {"engine": name, "tokens_per_animation": tokens, "small_flow_cap": small_flow_cap(record),
            "repair": repair_cost(record), "passing": rows, "failing": failing, "rendered_baseline": baseline,
            "text": f"{name} passes with the fewest tokens per animation ({tokens})."}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Judge the measurement records of the engine trial.")
    parser.add_argument("measurements", help="a JSON file holding a list of engine records, or {'engines': [...]}")
    args = parser.parse_args(argv)
    data = json.loads(Path(args.measurements).read_text(encoding="utf-8"))
    records = data["engines"] if isinstance(data, dict) else data
    report = {"rule": PASS_RULE, "judgements": [judge_engine(r) for r in records], "answer": pick_answer(records)}
    json.dump(report, sys.stdout, indent=2)
    sys.stdout.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
