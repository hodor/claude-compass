"""The `score.py` command line: bad input, fixed pass rule, exit codes.

Adversarial themes: malformed or oddly shaped label and call files ending in a
traceback instead of a message, labels that differ only in case or spacing being
read as another label, duplicate ids silently resolved by the JSON reader, a
pass rule that a flag or the environment can loosen, and the two run counts of
the scorer and the runner drifting apart.
"""

import json
import re
import subprocess
import sys

from note_kind_helpers import NOTE_KIND_DIR, build_calls, build_gold, load_module

GOLD = build_gold()
CALLS = build_calls()


def run_score(tmp_path, labels, calls, *extra, env=None):
    """Run score.py on a labels payload and a calls payload (bytes, str or JSON-able)."""
    paths = []
    for name, payload in (("labels.json", labels), ("calls.json", calls)):
        path = tmp_path / name
        if isinstance(payload, bytes):
            path.write_bytes(payload)
        elif isinstance(payload, str):
            path.write_text(payload, encoding="utf-8")
        else:
            path.write_text(json.dumps(payload), encoding="utf-8")
        paths.append(str(path))
    return subprocess.run(
        [sys.executable, str(NOTE_KIND_DIR / "score.py"), "--labels", paths[0], "--calls", paths[1], *extra],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
    )


def good_calls():
    return {"claude": [CALLS, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]}


def test_unusable_label_and_call_files_fail_with_an_error_line_and_no_traceback(tmp_path):
    """Adversarial where: a label file or call file of the wrong shape, an empty
    or non-UTF-8 file, or a label spelt in another case ends in a traceback or
    is accepted as a different label."""
    broken_gold = {
        "empty file": b"",
        "whitespace only": "  \n",
        "not json": "{not json",
        "utf-16 bytes": b"\xff\xfe{\x00}\x00",
        "list": ["r1", "i1"],
        "string": '"idea"',
        "number": "5",
        "null": "null",
        "empty object": "{}",
        "label is a number": {**GOLD, "r1": 5},
        "label is a list": {**GOLD, "r1": ["needs research"]},
        "label in another case": {**GOLD, "r1": "Needs Research"},
        "label with a leading space": {**GOLD, "i1": " idea"},
        "label with a doubled space": {**GOLD, "r1": "needs  research"},
        "id in another case": {**{k.upper(): v for k, v in GOLD.items()}},
    }
    broken_calls = {
        "empty file": b"",
        "list at top": [CALLS],
        "null at top": "null",
        "method holds an object": {"claude": CALLS, "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "method holds null": {"claude": None, "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "run holds a list": {"claude": [[1], [2]], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "run holds null": {"claude": [None, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "call is a number": {"claude": [{**CALLS, "r1": 5}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "call is null": {"claude": [{**CALLS, "r1": None}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "call is a list": {"claude": [{**CALLS, "r1": ["research"]}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "call in another case": {"claude": [{**CALLS, "r1": "Research"}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "call with a trailing space": {"claude": [{**CALLS, "r1": "research "}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "call for an unlabelled note": {"claude": [{**CALLS, "zz": "research"}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
        "note without a call": {"claude": [{k: v for k, v in CALLS.items() if k != "r1"}, CALLS], "second": [CALLS, CALLS], "both": [CALLS, CALLS]},
    }
    problems = []
    for name, labels in broken_gold.items():
        done = run_score(tmp_path, labels, good_calls())
        if done.returncode == 0:
            problems.append(f"labels / {name}: exit 0")
        elif "Traceback" in done.stderr or "error:" not in done.stderr:
            problems.append(f"labels / {name}: {done.stderr.strip().splitlines()[-1][:90]}")
    for name, calls in broken_calls.items():
        done = run_score(tmp_path, GOLD, calls)
        if done.returncode == 0:
            problems.append(f"calls / {name}: exit 0")
        elif "Traceback" in done.stderr or "error:" not in done.stderr:
            problems.append(f"calls / {name}: {done.stderr.strip().splitlines()[-1][:90]}")
    assert not problems, "\n".join(problems)


def test_cost_order_rows_that_name_no_method_or_a_method_twice_are_refused_cleanly(tmp_path):
    """Adversarial where: an empty entry, a repeated method or a method with no
    calls is dropped silently, so the answer is chosen from fewer methods than
    were asked about."""
    problems = []
    for order in ("", "claude,claude", "claude,,second", "claude,third", "claude, second ,both,"):
        done = run_score(tmp_path, GOLD, good_calls(), "--cost-order", order)
        if done.returncode == 0:
            problems.append(f"{order!r}: exit 0")
        elif "Traceback" in done.stderr:
            problems.append(f"{order!r}: traceback")
    assert not problems, "\n".join(problems)


def test_a_byte_order_mark_and_spaces_between_cost_order_names_are_accepted(tmp_path):
    """Adversarial where: a labels file saved by an editor with a byte-order mark
    is rejected as invalid JSON, or the spaces in a cost order are read as part of
    the method names."""
    bom = b"\xef\xbb\xbf" + json.dumps(GOLD).encode("utf-8")
    done = run_score(tmp_path, bom, good_calls(), "--cost-order", "second , claude")
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().endswith("The cheapest method that passes is second.")


def test_a_repeated_id_in_a_label_or_call_file_is_refused_not_resolved_to_the_last(tmp_path):
    """Adversarial where: the JSON reader keeps the last of two equal keys, so a
    note labelled both idea and needs research is scored on whichever came last
    and the contradiction never shows."""
    twice_gold = json.dumps(GOLD)[:-1] + ', "r1": "idea"}'
    twice_call = json.dumps(CALLS)[:-1] + ', "r1": "no research"}'
    calls = f'{{"claude": [{twice_call}, {json.dumps(CALLS)}], "second": [{json.dumps(CALLS)}, {json.dumps(CALLS)}], "both": [{json.dumps(CALLS)}, {json.dumps(CALLS)}]}}'
    for name, labels, call_payload in (
        ("labels", twice_gold, good_calls()),
        ("calls", GOLD, calls),
    ):
        done = run_score(tmp_path, labels, call_payload)
        assert done.returncode != 0, name
        assert "Traceback" not in done.stderr, name


def test_the_pass_rule_has_no_flag_and_no_environment_input(tmp_path):
    """Adversarial where: a flag or an environment variable lowers the number of
    runs, the misses allowed or the ideas allowed, so the pass rule is not the one
    fixed before the first run."""
    options = subprocess.run(
        [sys.executable, str(NOTE_KIND_DIR / "score.py"), "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
    ).stdout
    assert set(re.findall(r"--[a-z][a-z-]*", options)) <= {"--help", "--labels", "--calls", "--cost-order"}
    once = {"claude": [CALLS], "second": [CALLS], "both": [CALLS]}
    for flag in ("--runs", "--min-runs", "--allow-ideas", "--allow-misses", "--threshold", "--runs-required"):
        done = run_score(tmp_path, GOLD, once, flag, "1")
        assert done.returncode == 2, flag
    source = (NOTE_KIND_DIR / "score.py").read_text(encoding="utf-8")
    assert not re.search(r"\benviron\b|\bgetenv\b", source)
    done = run_score(tmp_path, GOLD, once)
    assert done.returncode == 0 and "No method passes" in done.stdout


def test_the_runner_and_the_scorer_agree_on_the_number_of_runs_and_the_vocabulary():
    """Adversarial where: the runner makes a different number of runs than the
    scorer demands, or the page offers a label or the runner emits a call the
    scorer does not know, so a finished measurement cannot be scored."""
    score = load_module("score")
    sample = load_module("build_sample")
    sys.path.insert(0, str(NOTE_KIND_DIR))
    runner = load_module("run_methods")
    assert runner.RUNS == score.RUNS_REQUIRED
    assert tuple(sample.CHOICES) == tuple(score.LABELS)
    assert set(runner.METHODS) == {"claude", "second", "both"}
