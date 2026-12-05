"""Paired statistics and the same-answer-twice acceptance for the real-bug
harness.

`stats.py` turns graded run records into the before-and-after numbers the
baseline reports. A run is a directory holding `records.jsonl`, one graded
outcome per line: `bug` (the pool issue id), `station` (one of the four
replay stations) and `verdict` (`caught`, `false_alarm` or `neither`).

    python bench/realbugs/stats.py compare --before DIR --after DIR [--seed N]
    python bench/realbugs/stats.py accept --runs DIR

`compare` pairs the two sides per station on the same bugs and reports the
caught-rate change with the exact paired test, the Bonferroni correction
across nine comparisons, a fixed-seed bootstrap interval, the effect size
and the power note. Every number carries its uncertainty: a measure prints
only beside its interval, and a comparison with fewer than MIN_PAIRS pairs
prints its power note and no claim, because no outcome it can hold passes
the correction. The correction family is nine, one comparison per idea the
baseline later judges, so one lucky p value cannot read as real; a p value
that passes uncorrected and fails corrected prints as not significant.

`accept` runs the harness's own acceptance gate: a runs directory holding
exactly two run subdirectories, the same measurement run twice. Each
station's two runs are paired per bug, and the bootstrap interval of the
between-run difference in the caught rate and the false-alarm rate must
contain zero. A station whose interval misses zero fails the gate and is
named, so a measurement that cannot reproduce its own answer is refused
before any before-and-after claim rests on it.
"""

import argparse
import json
import math
import os
import random
import sys
from pathlib import Path

STATIONS = ("tester-pre", "builder-review", "tester-post", "validator")
VERDICTS = ("caught", "false_alarm", "neither")

# The Bonferroni family size: the baseline makes nine comparisons, one per
# idea, so each p value is multiplied by nine before it may read as real.
NINE_IDEAS = 9
ALPHA = 0.05
CONFIDENCE = 0.95
RESAMPLES = 2000
DEFAULT_SEED = 0
POWER_TARGET = 0.8
# The largest pair count the power search considers. A direction near a
# 50/50 split reaches no power at any size, so the search ends somewhere and
# the note says where it stopped.
POWER_MAX_PAIRS = 200
# Fewest pairs a claim can rest on: nine discordant pairs all one way is the
# smallest outcome the nine-way correction accepts (2/2^9 * 9 = 0.0352), and
# a comparison with fewer total pairs cannot hold it.
MIN_PAIRS = 9


class StatsError(Exception):
    """The command failed; the message says why."""


def _read_records(path):
    """The graded records of one run, one JSON object per line.

    Blank lines are skipped. A row must hold `bug`, `station` and `verdict`,
    the station one of STATIONS and the verdict one of VERDICTS; a row that
    does not fails naming its file and line, so a malformed run never enters
    a statistic silently.
    """
    path = Path(path)
    if not path.is_file():
        raise StatsError(f"{path} is not a file; a run directory holds one records.jsonl")
    rows = []
    with open(path, encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as error:
                raise StatsError(f"{path}:{line_number}: unreadable JSON: {error}")
            if not isinstance(row, dict):
                raise StatsError(f"{path}:{line_number}: row is not a JSON object")
            for field in ("bug", "station", "verdict"):
                if field not in row:
                    raise StatsError(f"{path}:{line_number}: row lacks {field!r}")
            if row["station"] not in STATIONS:
                raise StatsError(
                    f"{path}:{line_number}: unknown station {row['station']!r}"
                )
            if row["verdict"] not in VERDICTS:
                raise StatsError(
                    f"{path}:{line_number}: unknown verdict {row['verdict']!r}"
                )
            rows.append(row)
    return rows


def _by_bug(records, station):
    """{bug id: verdict} of one station's records.

    A bug graded twice fails, so a paired test never sees two verdicts for
    the same bug and station.
    """
    result = {}
    for row in records:
        if row["station"] != station:
            continue
        bug = row["bug"]
        if bug in result:
            raise StatsError(
                f"bug {bug!r} station {station!r} is graded twice; one "
                f"verdict per bug and station"
            )
        result[bug] = row["verdict"]
    return result


def exact_paired_p(up, down):
    """The exact two-sided p of the paired test on (up, down) discordant pairs.

    Under no change each discordant pair flips either way with probability
    one half, so the tail is a binomial tail and the two-sided p doubles the
    smaller one. No discordant pair is a p of 1, not an error.
    """
    total = up + down
    if total == 0:
        return 1.0
    tail = sum(math.comb(total, k) for k in range(min(up, down) + 1))
    return min(1.0, 2.0 * tail / (2.0 ** total))


def corrected_p(p):
    """The p value after the Bonferroni correction across NINE_IDEAS."""
    return min(1.0, p * NINE_IDEAS)


def bootstrap_interval(deltas, seed):
    """(low, high): the percentile CONFIDENCE interval of the mean of `deltas`.

    The resamples draw pairs with replacement through a generator seeded by
    `seed`, so the same records through the same seed give the same
    interval, which is what lets the acceptance gate reproduce the answer it
    judges.
    """
    deltas = list(deltas)
    if not deltas:
        raise StatsError("a bootstrap interval needs at least one pair")
    rng = random.Random(seed)
    count = len(deltas)
    values = []
    for _ in range(RESAMPLES):
        drawn = (deltas[rng.randrange(count)] for _ in range(count))
        values.append(sum(drawn) / count)
    values.sort()
    tail = (1 - CONFIDENCE) / 2
    low = values[min(len(values) - 1, int(tail * len(values)))]
    high = values[max(0, math.ceil((1 - tail) * len(values)) - 1)]
    return low, high


def _binomial_cdf(count, probability, limit):
    """P(X <= limit) for X binomial(count, probability); exact via comb."""
    if limit < 0:
        return 0.0
    if limit >= count:
        return 1.0
    return sum(
        math.comb(count, k) * probability ** k * (1 - probability) ** (count - k)
        for k in range(limit + 1)
    )


# _reject_bound results, keyed by (discordant count, alpha). The bound does
# not depend on the pair count, and the power search asks for the same count
# many times, so each one is computed once.
_REJECT_BOUNDS = {}


def _reject_bound(discordant, alpha):
    """The largest m whose paired p at (m, discordant - m) is at most alpha.

    The paired p grows with m, so the rejection region is min(up, down) <= m
    for this one m. Returns -1 when even m = 0 does not reject, which is
    every discordant count below MIN_PAIRS at the corrected alpha.
    """
    key = (discordant, alpha)
    if key in _REJECT_BOUNDS:
        return _REJECT_BOUNDS[key]
    largest = -1
    for m in range(discordant // 2 + 1):
        if exact_paired_p(m, discordant - m) <= alpha:
            largest = m
        else:
            break
    _REJECT_BOUNDS[key] = largest
    return largest


def _power_at(pairs, flip_share, direction):
    """The rejection probability of the paired test at the corrected alpha.

    Each of `pairs` pairs is discordant with probability `flip_share` and,
    when it is, flips up with probability `direction`. The probability is
    exact: over each discordant count, the rejection region from
    `_reject_bound` times the binomial probability of the up count.
    """
    alpha = ALPHA / NINE_IDEAS
    power = 0.0
    for discordant in range(pairs + 1):
        p_discordant = (
            math.comb(pairs, discordant)
            * flip_share ** discordant
            * (1 - flip_share) ** (pairs - discordant)
        )
        if p_discordant == 0.0:
            continue
        bound = _reject_bound(discordant, alpha)
        if bound < 0:
            continue
        # up is binomial(discordant, direction); the test rejects when up is
        # bound or fewer, or when down is, which is up at discordant - bound
        # or more.
        reject = _binomial_cdf(discordant, direction, bound)
        reject += 1.0 - _binomial_cdf(
            discordant, direction, discordant - bound - 1
        )
        power += p_discordant * min(1.0, reject)
    return power


def pairs_needed_for_power(flip_share, direction):
    """The fewest pairs that reach POWER_TARGET at the observed flip share
    and direction, or None when no count up to POWER_MAX_PAIRS does."""
    for needed in range(MIN_PAIRS, POWER_MAX_PAIRS + 1):
        if _power_at(needed, flip_share, direction) >= POWER_TARGET:
            return needed
    return None


def _power_note(pairs, discordant, up):
    """The power note line: pairs needed at the observed flip share, so a
    null result says whether it was too small to see."""
    if discordant == 0:
        return "  power note: no discordant pairs, so there is no flip share to power against"
    flip_share = discordant / pairs
    direction = up / discordant
    needed = pairs_needed_for_power(flip_share, direction)
    if needed is None:
        return (
            f"  power note: at the observed flip share {flip_share:.4f} "
            f"(direction {direction:.4f}), no pair count up to "
            f"{POWER_MAX_PAIRS} reaches {POWER_TARGET:.0%} power at the "
            f"corrected level"
        )
    return (
        f"  power note: at the observed flip share {flip_share:.4f} "
        f"(direction {direction:.4f}), {needed} pairs reach "
        f"{POWER_TARGET:.0%} power at the corrected level"
    )


def _station_lines(station, before, after, seed):
    """The output lines of one station's before-and-after comparison.

    `before` and `after` map a bug id to its verdict. Bugs graded on one
    side only are counted in a note and never paired, so the paired test
    always runs on the same bugs on both sides.
    """
    bugs = sorted(set(before) & set(after))
    pairs = len(bugs)
    only_before = len(before) - pairs
    only_after = len(after) - pairs
    if pairs == 0:
        lines = [f"station: {station}: no paired bugs; no comparison"]
        if only_before or only_after:
            lines.append(
                f"  unpaired bugs: {only_before} graded only before, "
                f"{only_after} graded only after"
            )
        return lines

    up = down = caught_before = caught_after = 0
    alarm_before = alarm_after = 0
    caught_deltas = []
    alarm_deltas = []
    for bug in bugs:
        before_verdict = before[bug]
        after_verdict = after[bug]
        caught_delta = (after_verdict == "caught") - (before_verdict == "caught")
        alarm_delta = (after_verdict == "false_alarm") - (before_verdict == "false_alarm")
        caught_deltas.append(caught_delta)
        alarm_deltas.append(alarm_delta)
        caught_before += before_verdict == "caught"
        caught_after += after_verdict == "caught"
        alarm_before += before_verdict == "false_alarm"
        alarm_after += after_verdict == "false_alarm"
        if caught_delta > 0:
            up += 1
        elif caught_delta < 0:
            down += 1
    discordant = up + down

    if pairs < MIN_PAIRS:
        lines = [
            f"station: {station}: too few pairs for a claim ({pairs} pairs)",
            f"  pairs: {pairs}, discordant: {discordant} (up {up}, down {down})",
            _power_note(pairs, discordant, up),
            "  no claim: a comparison this small cannot hold an effect the "
            "nine-way correction accepts, so no measure is printed",
        ]
        if only_before or only_after:
            lines.append(
                f"  unpaired bugs: {only_before} graded only before, "
                f"{only_after} graded only after"
            )
        return lines

    p_value = exact_paired_p(up, down)
    corrected = corrected_p(p_value)
    verdict = "significant" if corrected <= ALPHA else "not significant"
    caught_low, caught_high = bootstrap_interval(caught_deltas, seed)
    alarm_low, alarm_high = bootstrap_interval(alarm_deltas, seed)
    effect = (caught_after - caught_before) / pairs
    alarm_change = (alarm_after - alarm_before) / pairs
    lines = [
        f"station: {station}: {verdict} (exact paired p {p_value:.6f}, "
        f"corrected {corrected:.4f} across {NINE_IDEAS} comparisons)",
        f"  pairs: {pairs}, discordant: {discordant} (up {up}, down {down})",
        f"  caught rate: before {caught_before}/{pairs} = "
        f"{caught_before / pairs:.4f}, after {caught_after}/{pairs} = "
        f"{caught_after / pairs:.4f}",
        f"  effect size: caught-rate change {effect:+.4f}",
        f"  bootstrap 95% interval for the caught-rate change: "
        f"[{caught_low:+.4f}, {caught_high:+.4f}] (fixed seed {seed}, "
        f"{RESAMPLES} resamples)",
        f"  false alarms: before {alarm_before}/{pairs} = "
        f"{alarm_before / pairs:.4f}, after {alarm_after}/{pairs} = "
        f"{alarm_after / pairs:.4f}, change {alarm_change:+.4f}",
        f"  bootstrap 95% interval for the false-alarm-rate change: "
        f"[{alarm_low:+.4f}, {alarm_high:+.4f}]",
        _power_note(pairs, discordant, up),
    ]
    if only_before or only_after:
        lines.append(
            f"  unpaired bugs: {only_before} graded only before, "
            f"{only_after} graded only after"
        )
    return lines


def compare(before_dir, after_dir, seed):
    """The compare output for two run directories; see the module docstring."""
    before_rows = _read_records(Path(before_dir) / "records.jsonl")
    after_rows = _read_records(Path(after_dir) / "records.jsonl")
    lines = [
        f"compare: before {before_dir} after {after_dir} seed {seed} "
        f"resamples {RESAMPLES} correction {NINE_IDEAS} comparisons"
    ]
    stations = sorted({row["station"] for row in before_rows + after_rows})
    for station in stations:
        lines.extend(
            _station_lines(
                station,
                _by_bug(before_rows, station),
                _by_bug(after_rows, station),
                seed,
            )
        )
    return "\n".join(lines) + "\n"


def _metric_value(verdict, metric):
    """1 when the verdict is the metric's outcome, else 0."""
    return 1 if verdict == metric else 0


def accept(runs_dir):
    """The same-answer-twice gate; returns the exit code.

    `runs_dir` must hold exactly two run subdirectories, one per run of the
    whole measurement. Each station's two runs are paired per bug and per
    metric, and the bootstrap interval of the between-run difference must
    contain zero; a station whose interval misses zero fails the gate and is
    named.
    """
    root = Path(os.path.abspath(runs_dir))
    if not root.is_dir():
        raise StatsError(f"{root} is not a directory")
    run_dirs = sorted(path for path in root.iterdir() if path.is_dir())
    if len(run_dirs) != 2:
        raise StatsError(
            f"{root} must hold exactly two run directories, found {len(run_dirs)}"
        )
    first_rows = _read_records(run_dirs[0] / "records.jsonl")
    second_rows = _read_records(run_dirs[1] / "records.jsonl")
    print(
        f"accept: runs {root} ({run_dirs[0].name} against {run_dirs[1].name})"
    )
    stations = sorted({row["station"] for row in first_rows + second_rows})
    disagreed = []
    for station in stations:
        first = _by_bug(first_rows, station)
        second = _by_bug(second_rows, station)
        bugs = sorted(set(first) & set(second))
        if not bugs:
            disagreed.append(
                f"station: {station}: the two runs share no graded bug for "
                f"this station, so the runs cannot agree"
            )
            continue
        notes = []
        station_disagreed = False
        for metric in ("caught", "false_alarm"):
            deltas = [
                _metric_value(second[bug], metric) - _metric_value(first[bug], metric)
                for bug in bugs
            ]
            low, high = bootstrap_interval(deltas, DEFAULT_SEED)
            difference = sum(deltas) / len(deltas)
            note = (
                f"{metric}-rate difference {difference:+.4f} with bootstrap "
                f"95% interval [{low:+.4f}, {high:+.4f}]"
            )
            if low <= 0 <= high:
                notes.append(note)
            else:
                disagreed.append(
                    f"station: {station}: {note} does not contain zero; the "
                    f"two runs disagree beyond the stated interval"
                )
                station_disagreed = True
        if not station_disagreed:
            print(
                f"station: {station}: the two runs agree within the stated "
                f"interval ({'; '.join(notes)})"
            )
    for line in disagreed:
        print(line)
    if disagreed:
        print(
            "accept: the two runs disagree beyond the stated interval; no "
            "before-and-after claim is accepted"
        )
        return 1
    print("accept: the two runs agree within the stated interval")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    compare_parser = commands.add_parser(
        "compare", help="compare before and after runs on the same bugs")
    compare_parser.add_argument(
        "--before", required=True, help="the before run directory")
    compare_parser.add_argument(
        "--after", required=True, help="the after run directory")
    compare_parser.add_argument(
        "--seed", type=int, default=DEFAULT_SEED,
        help="the bootstrap seed; the same records through the same seed "
             "give the same intervals (default: %(default)s)")
    accept_parser = commands.add_parser(
        "accept", help="gate a measurement on running twice to the same answer")
    accept_parser.add_argument(
        "--runs", required=True,
        help="a directory holding exactly two run subdirectories")
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            sys.stdout.write(compare(args.before, args.after, args.seed))
            return 0
        return accept(args.runs)
    except (StatsError, OSError) as error:
        print(f"stats: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
