"""The human grading sheet for the judge's sample.

`gradesheet.py write` picks findings from DIR/human-sample.jsonl and writes
them to a Markdown sheet that Obsidian shows with two tick boxes per
finding. The pick holds every finding that any kept judge pass
(DIR/judge-verdicts.jsonl and every DIR/judge-verdicts.N.jsonl) called a
catch, then findings that every pass called an alarm, chosen at random with
a fixed seed, until the sheet holds --size findings. The sheet shows each
finding's bug report (from --pool), station, run, site, claim and the real
fix, in a shuffled
order, and never a judge verdict.

`gradesheet.py read` reads the ticked sheet back and writes one row
{"finding_id", "human_verdict"} per graded finding to DIR/human-grades.jsonl,
the file `grade.py run` reads. A finding with no box ticked, or with both
boxes ticked, gets no row and is reported. An existing grades file with
other content first moves to the next free human-grades.N.jsonl.

    python bench/realbugs/gradesheet.py write --runs DIR --out SHEET [--size 60] [--seed 7]
    python bench/realbugs/gradesheet.py read --runs DIR --sheet SHEET
"""

import argparse
import json
import random
import re
import sys
from pathlib import Path

REALBUGS_DIR = Path(__file__).resolve().parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import grade  # noqa: E402

STATION_NAMES = {
    "builder-review": "code review",
    "tester-post": "post-build tester",
    "validator": "final check",
}
CATCH_BOX = "Catch: the finding names the defect that the fix repairs"
ALARM_BOX = "Alarm: the finding names a different problem, or no problem"
ID_MARK = re.compile(r"^<!-- finding: (.+) -->$")
BOX = re.compile(r"^- \[(.)\] (.*)$")


def _read_jsonl(path):
    rows = []
    for line in Path(path).read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(json.loads(line))
    return rows


def _verdict_files(runs_dir):
    """Every kept judge-verdicts file in DIR: the current one and each
    numbered earlier one."""
    runs_dir = Path(runs_dir)
    stem = Path(grade.VERDICTS_NAME).stem
    numbered = re.compile(re.escape(stem) + r"\.\d+\.jsonl")
    files = [path for path in runs_dir.iterdir() if numbered.fullmatch(path.name)]
    current = runs_dir / grade.VERDICTS_NAME
    if current.is_file():
        files.append(current)
    return sorted(files)


def pick(sample, verdict_passes, size, seed):
    """The finding ids for the sheet, in sheet order.

    Every id that any pass calls a catch is in the pick. Ids that every
    pass calls an alarm fill the rest, chosen at random with `seed`. Ids
    that a pass does not cover are never picked. The pick is shuffled with
    the same seed, so the order tells nothing about the verdicts.
    """
    ids = [row["finding_id"] for row in sample]
    covered = [i for i in ids if all(i in one_pass for one_pass in verdict_passes)]
    catches = [i for i in covered if any(one_pass[i] == grade.CATCH for one_pass in verdict_passes)]
    alarms = [i for i in covered if i not in set(catches)]
    rng = random.Random(seed)
    chosen = catches + rng.sample(alarms, max(0, min(len(alarms), size - len(catches))))
    rng.shuffle(chosen)
    return chosen


def _quote(text):
    return "\n".join("> " + line if line else ">" for line in text.splitlines())


def render(findings):
    """The sheet's Markdown for `findings`, in the order given."""
    parts = [
        "---",
        "title: \"Grade the judge's sample\"",
        "type: grading-sheet",
        "status: active",
        "summary: \"the human's grade of a sample of the judge's findings on the real-bug pilot; each finding gets one tick, catch or alarm\"",
        "---",
        "",
        "# Grade the judge's sample",
        "",
        "> [!IMPORTANT]",
        "> Each section is one finding from a check. The check looked at a builder's attempt to fix a bug.",
        "> The real fix's own test shows that the attempt still has the bug. You do not need to check that.",
        ">",
        "> Answer one question for each finding: does the finding describe the bug in the report?",
        "> - Tick **Catch** when the finding names that bug, in any words.",
        "> - Tick **Alarm** when the finding names a different problem, even a true one, or no problem.",
        ">",
        "> Open the real fix only when the report does not make the bug clear.",
        "",
    ]
    for number, finding in enumerate(findings, 1):
        project, bug_number = finding["bug"].split("__", 1)[0], finding["bug"].rsplit("-", 1)[-1]
        station, run = finding["finding_id"].split(":")[1:3]
        parts += [
            "## %d. %s %s, %s, run %s" % (number, project.split("-")[0], bug_number, STATION_NAMES.get(station, station), run),
            "",
            "<!-- finding: %s -->" % finding["finding_id"],
            "> [!QUOTE]- The bug report",
            _quote(finding.get("problem_statement") or "(no report text)"),
            "",
            "**The finding** at `%s:%s`:" % (finding.get("file") or "?", finding.get("line") or "?"),
            "",
            _quote(finding["claim"]),
            "",
            "- [ ] " + CATCH_BOX,
            "- [ ] " + ALARM_BOX,
            "",
            "> [!NOTE]- The real fix",
            "> ```diff",
            _quote(finding["fix_patch"].rstrip("\n")),
            "> ```",
            "",
        ]
    return "\n".join(parts)


def parse(text):
    """`(grades, problems)` from a ticked sheet: grades maps each finding
    id with exactly one ticked box to catch or alarm, and problems names
    each finding with no box or both boxes ticked."""
    grades, problems = {}, []
    current, ticked = None, []

    def close():
        if current is None:
            return
        if len(ticked) == 1:
            grades[current] = ticked[0]
        else:
            problems.append("%s: %s" % (current, "no box ticked" if not ticked else "both boxes ticked"))

    for line in text.splitlines():
        mark = ID_MARK.match(line.strip())
        if mark:
            close()
            current, ticked = mark.group(1), []
            continue
        box = BOX.match(line.strip())
        if box and current is not None and box.group(1).lower() == "x":
            if box.group(2).startswith(CATCH_BOX.split(":")[0] + ":"):
                ticked.append(grade.CATCH)
            elif box.group(2).startswith(ALARM_BOX.split(":")[0] + ":"):
                ticked.append(grade.ALARM)
    close()
    return grades, problems


def write_sheet(runs_dir, out, size, seed, pool=None):
    runs_dir = Path(runs_dir)
    sample = _read_jsonl(runs_dir / grade.SAMPLE_NAME)
    passes = [{row["finding_id"]: row["verdict"] for row in _read_jsonl(path)} for path in _verdict_files(runs_dir)]
    if not passes:
        raise SystemExit("no judge-verdicts file in %s" % runs_dir)
    by_id = {row["finding_id"]: row for row in sample}
    if pool:
        reports = {row["instance_id"]: row.get("problem_statement") for row in _read_jsonl(pool)}
        for row in by_id.values():
            row["problem_statement"] = reports.get(row["bug"])
    chosen = pick(sample, passes, size, seed)
    Path(out).write_text(render([by_id[i] for i in chosen]), encoding="utf-8", newline="\n")
    return chosen


def read_sheet(runs_dir, sheet):
    grades, problems = parse(Path(sheet).read_text(encoding="utf-8"))
    rows = [{"finding_id": finding_id, "human_verdict": verdict} for finding_id, verdict in sorted(grades.items())]
    grade._write_keeping_previous(Path(runs_dir) / grade.GRADES_NAME, rows)
    return grades, problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    w = sub.add_parser("write")
    w.add_argument("--runs", required=True)
    w.add_argument("--out", required=True)
    w.add_argument("--size", type=int, default=60)
    w.add_argument("--seed", type=int, default=7)
    w.add_argument("--pool", help="pool manifest whose rows carry each bug's problem_statement")
    r = sub.add_parser("read")
    r.add_argument("--runs", required=True)
    r.add_argument("--sheet", required=True)
    args = parser.parse_args(argv)
    if args.command == "write":
        chosen = write_sheet(args.runs, args.out, args.size, args.seed, args.pool)
        print("wrote %d findings to %s" % (len(chosen), args.out))
        return 0
    grades, problems = read_sheet(args.runs, args.sheet)
    print("graded %d findings" % len(grades))
    for problem in problems:
        print("not graded: " + problem)
    return 0


if __name__ == "__main__":
    sys.exit(main())
