"""Pre-build contract tests for bench/realbugs/stats.py (TASK-476).

Adversarial themes: a comparison printed without its interval, effect size,
correction or power note; a bootstrap that does not reproduce from its seed;
a correction family smaller than the nine ideas, so one lucky result reads as
real; a twice-run gate that passes a station whose two runs disagree beyond
the interval, or names the wrong station; and a tiny comparison printed as a
claim instead of its power note. Every test drives the CLI the plan names,
`python bench/realbugs/stats.py compare --before ... --after ...` and
`python bench/realbugs/stats.py accept --runs ...`, against fixture runs on
disk, so green certifies the public contract the baseline report parses, not
an internal helper.

The fixture record format these tests pin, for a reader who has only this
file: a run is a directory holding one `records.jsonl`, one JSON object per
line, with three fields. `bug` is the pool issue id; `station` is one of the
four replay stations (`tester-pre`, `builder-review`, `tester-post`,
`validator`); `verdict` is `caught`, `false_alarm` or `neither`. The
acceptance command reads a runs directory holding exactly two subdirectories,
one per run of the whole measurement, each with its own `records.jsonl`.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parents[1]
STATS_PY = REALBUGS_DIR / "stats.py"


@pytest.fixture
def scratch():
    """A unique writable directory, removed after the test.

    Plain default-mode directories, never pytest's 0o700 tmpdir machinery:
    the sandbox this suite can run under denies access to 0o700 dirs.
    """
    base = Path(tempfile.gettempdir()) / "stats476-tests"
    os.makedirs(base, exist_ok=True)
    path = base / ("t-" + uuid.uuid4().hex)
    os.makedirs(path)
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def record(bug, station, verdict):
    """One graded fixture record, the shape both verbs read."""
    return {"bug": bug, "station": station, "verdict": verdict}


def write_run(directory, records):
    """Write one run's `records.jsonl`, one JSON object per line."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "records.jsonl"
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in records:
            handle.write(json.dumps(row) + "\n")
    return path


def run_compare(before, after, seed=None):
    """The plan's compare entry point as a subprocess, with the seed flag
    when one is named."""
    command = [
        sys.executable,
        str(STATS_PY),
        "compare",
        "--before",
        str(before),
        "--after",
        str(after),
    ]
    if seed is not None:
        command += ["--seed", str(seed)]
    return subprocess.run(command, capture_output=True, text=True)


def run_accept(runs_dir):
    """The whole-measurement-twice gate as a subprocess."""
    return subprocess.run(
        [sys.executable, str(STATS_PY), "accept", "--runs", str(runs_dir)],
        capture_output=True,
        text=True,
    )


def paired_run(count, *, station, flip_up, flip_down, caught_both):
    """`(before records, after records)` for `count` paired bugs on one station.

    `flip_up` bugs are `neither` before and `caught` after; `flip_down` bugs
    are `caught` before and `neither` after; `caught_both` bugs are `caught`
    on both sides; the rest are `neither` on both sides. The paired test's
    discordant pair counts are exactly `flip_up` and `flip_down`.
    """
    before = []
    after = []
    number = 0
    for _ in range(flip_up):
        number += 1
        before.append(record("bug-%02d" % number, station, "neither"))
        after.append(record("bug-%02d" % number, station, "caught"))
    for _ in range(flip_down):
        number += 1
        before.append(record("bug-%02d" % number, station, "caught"))
        after.append(record("bug-%02d" % number, station, "neither"))
    for _ in range(caught_both):
        number += 1
        before.append(record("bug-%02d" % number, station, "caught"))
        after.append(record("bug-%02d" % number, station, "caught"))
    while number < count:
        number += 1
        before.append(record("bug-%02d" % number, station, "neither"))
        after.append(record("bug-%02d" % number, station, "neither"))
    return before, after


def test_compare_output_carries_interval_effect_size_correction_and_power_note(scratch):
    """Adversarial where: a comparison that makes its claim drops the
    interval, the effect size, the correction or the power note, so a number
    reaches the baseline without its uncertainty or its chance of being too
    small to see, the four things the plan's manual verification reads for.

    Nine discordant pairs all one way are significant after the nine-way
    correction, so every artifact a claim must carry is required here.
    """
    before, after = paired_run(
        20, station="validator", flip_up=9, flip_down=0, caught_both=4
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    output = proc.stdout.lower()
    assert "validator" in output, (
        f"the comparison never names the station: {proc.stdout!r}"
    )
    for artifact in ("interval", "effect", "correct", "power"):
        assert artifact in output, (
            f"the comparison output lacks the {artifact!r} the manual "
            f"verification reads: {proc.stdout!r}"
        )


def test_compare_same_records_through_the_same_seed_give_byte_identical_output(scratch):
    """Adversarial where: the bootstrap draws entropy from a live source
    instead of its fixed seed, so the same records through the same seed
    print different intervals and the twice-run acceptance cannot reproduce
    the very answer it gates."""
    before, after = paired_run(
        20, station="validator", flip_up=5, flip_down=3, caught_both=5
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    first = run_compare(scratch / "before", scratch / "after", seed=7)
    second = run_compare(scratch / "before", scratch / "after", seed=7)
    assert first.returncode == 0, (
        f"first compare failed: rc={first.returncode} stderr={first.stderr!r}"
    )
    assert second.returncode == 0, (
        f"second compare failed: rc={second.returncode} stderr={second.stderr!r}"
    )
    assert first.stdout == second.stdout, (
        "the same records through the same seed printed different output:\n"
        f"first={first.stdout!r}\nsecond={second.stdout!r}"
    )


@pytest.mark.parametrize(
    "flip_up, passes_corrected",
    [(8, False), (9, True)],
    ids=["eight-discordant-fails-corrected", "nine-discordant-passes-corrected"],
)
def test_compare_correction_spans_the_nine_ideas(scratch, flip_up, passes_corrected):
    """Adversarial where: the correction divides by the wrong family size, so
    a p value that passes uncorrected and fails across the nine ideas is
    printed as a real claim.

    Eight discordant pairs all one way give the exact paired p value
    0.0078125: significant uncorrected, 0.0703 after the nine-way correction,
    so the comparison must read not significant; nine pairs give 0.00390625,
    0.0352 corrected, the boundary where the claim becomes printable. Eight
    also catches a correction by the four stations instead of the nine ideas,
    which would call it significant.
    """
    before, after = paired_run(
        20, station="validator", flip_up=flip_up, flip_down=0, caught_both=4
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    verdict_lines = " ".join(
        line for line in proc.stdout.splitlines() if "validator" in line
    )
    assert verdict_lines, f"the comparison never names the station: {proc.stdout!r}"
    verdict = verdict_lines.lower()
    if passes_corrected:
        assert "significant" in verdict, (
            f"the corrected p value 0.0352 crosses the threshold but the "
            f"comparison never reports it: {proc.stdout!r}"
        )
        assert "not significant" not in verdict, (
            f"a claim that passes the nine-way correction reads as not "
            f"significant: {proc.stdout!r}"
        )
    else:
        assert "not significant" in verdict, (
            f"a p value of 0.0078125 uncorrected, 0.0703 corrected across "
            f"nine, was not reported not significant: {proc.stdout!r}"
        )


def test_accept_passes_when_the_two_runs_are_identical(scratch):
    """Adversarial where: the twice-run gate rejects two runs that agree, so
    a measurement that reproduces itself cannot pass its own acceptance and
    no before-and-after claim can ever be accepted."""
    run_a, _ = paired_run(
        20, station="validator", flip_up=4, flip_down=2, caught_both=6
    )
    runs = scratch / "runs"
    write_run(runs / "run-a", run_a)
    write_run(runs / "run-b", list(run_a))
    proc = run_accept(runs)
    assert proc.returncode == 0, (
        f"two identical runs failed the acceptance: rc={proc.returncode} "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )


def test_accept_fails_and_names_the_station_when_a_pair_differs_beyond_the_interval(
    scratch,
):
    """Adversarial where: a station whose two runs disagree beyond the
    interval passes the gate, or the failure names another station, so the
    twice-run check cannot be traced to the measure that moved.

    The validator flips from no bug caught to every bug caught between the
    two runs, a difference no interval spans; the second station is identical
    in both runs, so the named station is unambiguous.
    """
    validator_none, validator_all = paired_run(
        20, station="validator", flip_up=20, flip_down=0, caught_both=0
    )
    tester_post, _ = paired_run(
        20, station="tester-post", flip_up=0, flip_down=0, caught_both=10
    )
    runs = scratch / "runs"
    write_run(runs / "run-a", validator_all + tester_post)
    write_run(runs / "run-b", validator_none + tester_post)
    proc = run_accept(runs)
    assert proc.returncode != 0, (
        "runs that differ beyond the interval must fail the acceptance, "
        f"rc={proc.returncode} stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )
    combined = (proc.stdout + proc.stderr).lower()
    assert "validator" in combined, (
        f"the failure does not name the station whose pair differs: "
        f"stdout={proc.stdout!r} stderr={proc.stderr!r}"
    )


def test_compare_prints_its_power_note_and_no_claim_when_pairs_are_too_few(scratch):
    """Adversarial where: a comparison with three pairs is printed as a claim
    carrying an interval, so noise reads as measurement; or the power note is
    dropped, so a null result cannot say whether it was too small to see."""
    before, after = paired_run(
        3, station="validator", flip_up=1, flip_down=0, caught_both=1
    )
    write_run(scratch / "before", before)
    write_run(scratch / "after", after)
    proc = run_compare(scratch / "before", scratch / "after")
    assert proc.returncode == 0, (
        f"compare failed: rc={proc.returncode} stderr={proc.stderr!r}"
    )
    assert "power" in proc.stdout.lower(), (
        f"the power note is missing from the output: {proc.stdout!r}"
    )
    for line in proc.stdout.splitlines():
        if "validator" in line.lower():
            assert "interval" not in line.lower(), (
                f"a comparison with too few pairs printed a claim with an "
                f"interval: {proc.stdout!r}"
            )
