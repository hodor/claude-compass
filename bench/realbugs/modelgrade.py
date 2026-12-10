"""Two models grade the judge's sample; the human checks where they split.

`modelgrade.py run --model kimi|codex` gives a model each finding on the
grading sheet, one at a time, and asks the sheet's question: does the
finding describe the bug in the report? Each finding's text goes to a
file in its own empty folder, and the model runs there with only that
file. The answers go to DIR/model-grades-MODEL.jsonl as
{"finding_id", "verdict", "reason"}. A finding already in that file is
skipped, so a stopped run continues where it stopped.

`modelgrade.py spotcheck` compares the two models' files. A finding that
both models grade the same way takes that grade. Each other finding goes
to a spot-check sheet with both models' reasons; the sheet uses the
grading sheet's tick boxes, so `gradesheet.py read` reads it.

`modelgrade.py merge` writes DIR/human-grades.jsonl: the spot-check
sheet's ticks for the findings the models split on, and the shared model
grade for the rest. Each row names its source, "human" or "models".

    python bench/realbugs/modelgrade.py run --model kimi --runs DIR --sheet SHEET [--workers 4]
    python bench/realbugs/modelgrade.py spotcheck --runs DIR --sheet SHEET --out SPOT
    python bench/realbugs/modelgrade.py merge --runs DIR --spot SPOT
"""

import argparse
import json
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

REALBUGS_DIR = Path(__file__).resolve().parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import grade  # noqa: E402
import gradesheet  # noqa: E402

MODELS = ("kimi", "codex")
HEADER = re.compile(r"^## \d+\. ")
VERDICT_LINE = re.compile(r"^\W*VERDICT\W*(CATCH|ALARM)\W*$", re.IGNORECASE)
REASON_LINE = re.compile(r"^\W*REASON\W*(.+)$", re.IGNORECASE)
TIMEOUT_SECONDS = 900

PROMPT = """You grade one finding from an automatic code check.

A builder tried to fix the bug in the report. The fix's own test shows that \
the builder's attempt still has the bug. A check then looked at the \
attempt and wrote the finding.

Read the file finding.md in the current folder. It holds the bug report, \
the finding, and the real fix (for reference).

Answer one question: does the finding describe the bug in the report?
- CATCH: the finding names that bug, in any words.
- ALARM: the finding names a different problem, even a true one, or no problem.

Read only finding.md. Do not open other files and do not run commands.

End your answer with exactly these two lines:
VERDICT: CATCH or ALARM
REASON: one sentence
"""


def _inline_prompt(finding_text):
    """PROMPT with the finding's text in place of the file, for a model
    that reads its prompt on standard input."""
    head = PROMPT.replace(
        "Read the file finding.md in the current folder. It holds",
        "The text after the line FINDING holds",
    ).replace("Read only finding.md. Do not open other files and do not run commands.",
              "Use only that text. Do not open files and do not run commands.")
    return head + "\nFINDING\n" + finding_text


def sections(text):
    """{finding_id: section text} for each finding on a grading sheet, in
    sheet order. The section text holds no tick boxes."""
    found, current_id, lines = {}, None, []

    def close():
        if current_id is not None:
            found[current_id] = "\n".join(lines).strip() + "\n"

    for line in text.splitlines():
        if HEADER.match(line):
            close()
            current_id, lines = None, [line]
            continue
        mark = gradesheet.ID_MARK.match(line.strip())
        if mark:
            current_id = mark.group(1)
            continue
        if gradesheet.BOX.match(line.strip()):
            continue
        lines.append(line)
    close()
    return found


def parse_answer(output):
    """(verdict, reason) from a model's answer; the last VERDICT line wins.
    verdict is None when the answer has no VERDICT line."""
    verdict, reason = None, ""
    for line in output.splitlines():
        match = VERDICT_LINE.match(line.strip())
        if match:
            verdict = grade.CATCH if match.group(1).upper() == "CATCH" else grade.ALARM
            continue
        match = REASON_LINE.match(line.strip())
        if match:
            reason = match.group(1).strip()
    return verdict, reason


def command(model, folder):
    if model == "kimi":
        return ["kimi", "-p", PROMPT]
    if model == "codex":
        return ["codex", "exec", "--skip-git-repo-check", "-s", "read-only", "-c", "model_reasoning_effort=medium", "-C", str(folder), "-"]
    raise ValueError("unknown model %r" % model)


def ask(model, finding_text):
    """The model's raw answer for one finding."""
    with tempfile.TemporaryDirectory(prefix="modelgrade-") as folder:
        Path(folder, "finding.md").write_text(finding_text, encoding="utf-8")
        exe = command(model, folder)
        resolved = _which(exe[0])
        done = subprocess.run(
            [resolved] + exe[1:], cwd=folder, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=TIMEOUT_SECONDS,
            input=_inline_prompt(finding_text) if exe[-1] == "-" else "",
        )
        return done.stdout + "\n" + done.stderr


def _which(name):
    for candidate in (name + ".cmd", name + ".exe", name):
        path = shutil.which(candidate)
        if path:
            return path
    raise FileNotFoundError(name)


def _read_jsonl(path):
    path = Path(path)
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def grades_path(runs_dir, model):
    return Path(runs_dir) / ("model-grades-%s.jsonl" % model)


def run(runs_dir, sheet, model, workers, asker=ask):
    """Grades each finding the model has no grade for. Returns the count of
    findings still without a grade."""
    found = sections(Path(sheet).read_text(encoding="utf-8"))
    out = grades_path(runs_dir, model)
    done = {row["finding_id"] for row in _read_jsonl(out)}
    todo = [fid for fid in found if fid not in done]
    failed = []

    def one(fid):
        try:
            answer = asker(model, found[fid])
        except (subprocess.TimeoutExpired, OSError) as error:
            return fid, None, "", str(error)
        verdict, reason = parse_answer(answer)
        return fid, verdict, reason, answer[-400:]

    with ThreadPoolExecutor(max_workers=workers) as pool, out.open("a", encoding="utf-8") as sink:
        for fid, verdict, reason, tail in pool.map(one, todo):
            if verdict is None:
                failed.append(fid)
                print("no verdict: %s: %s" % (fid, tail.strip().replace("\n", " ")[-200:]), flush=True)
                continue
            sink.write(json.dumps({"finding_id": fid, "verdict": verdict, "reason": reason}) + "\n")
            sink.flush()
            print("%s %s %s" % (model, verdict, fid), flush=True)
    return len(failed)


def split(runs_dir):
    """(agreed, disputed): agreed maps finding ids both models graded the
    same way to that grade; disputed maps the rest to {model: row}."""
    by_model = {m: {r["finding_id"]: r for r in _read_jsonl(grades_path(runs_dir, m))} for m in MODELS}
    agreed, disputed = {}, {}
    for fid in set().union(*by_model.values()):
        rows = {m: by_model[m].get(fid) for m in MODELS}
        verdicts = {r["verdict"] for r in rows.values() if r}
        if all(rows.values()) and len(verdicts) == 1:
            agreed[fid] = verdicts.pop()
        else:
            disputed[fid] = rows
    return agreed, disputed


def _no_dashes(text):
    """text with each em-dash and en-dash written as a comma or a hyphen."""
    return re.sub("\\s*\u2014\\s*", ", ", text).replace("\u2013", "-")


def write_spotcheck(runs_dir, sheet, out):
    found = sections(Path(sheet).read_text(encoding="utf-8"))
    agreed, disputed = split(runs_dir)
    parts = [
        "---",
        "title: \"Spot-check the findings where two models disagree\"",
        "type: grading-sheet",
        "status: active",
        "summary: \"the findings on which the two cross-family graders gave different grades; the human ticks catch or alarm for each\"",
        "---",
        "",
        "# Spot-check the findings where two models disagree",
        "",
        "> [!IMPORTANT]",
        "> The two cross-family graders each graded all %d findings. They agree on %d. Below are the %d where they disagree." % (len(found), len(agreed), len(disputed)),
        "> Answer one question for each finding: does the finding describe the bug in the report?",
        "> - Tick **Catch** when the finding names that bug, in any words.",
        "> - Tick **Alarm** when the finding names a different problem, even a true one, or no problem.",
        "",
    ]
    number = 0
    for fid in found:
        if fid not in disputed:
            continue
        number += 1
        body = found[fid].split("\n", 1)
        heading = re.sub(r"^## \d+\. ", "## %d. " % number, body[0])
        parts += [heading, "", "<!-- finding: %s -->" % fid, body[1].strip() if len(body) > 1 else "", ""]
        for model in MODELS:
            row = disputed[fid].get(model)
            label = {"kimi": "Kimi", "codex": "ChatGPT"}[model]
            parts.append("- %s says **%s**: %s" % (label, row["verdict"], _no_dashes(row["reason"])) if row else "- %s gave no grade" % label)
        parts += ["", "- [ ] " + gradesheet.CATCH_BOX, "- [ ] " + gradesheet.ALARM_BOX, ""]
    Path(out).write_text("\n".join(parts), encoding="utf-8")
    return len(agreed), len(disputed)


def merge(runs_dir, spot):
    agreed, disputed = split(runs_dir)
    ticks, problems = gradesheet.parse(Path(spot).read_text(encoding="utf-8")) if disputed else ({}, [])
    rows = [{"finding_id": f, "human_verdict": v, "source": "models"} for f, v in sorted(agreed.items())]
    rows += [{"finding_id": f, "human_verdict": v, "source": "human"} for f, v in sorted(ticks.items()) if f in disputed]
    grade._write_keeping_previous(Path(runs_dir) / grade.GRADES_NAME, rows)
    return len(rows), problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("run")
    p.add_argument("--model", choices=MODELS, required=True)
    p.add_argument("--runs", required=True)
    p.add_argument("--sheet", required=True)
    p.add_argument("--workers", type=int, default=4)
    p = sub.add_parser("spotcheck")
    p.add_argument("--runs", required=True)
    p.add_argument("--sheet", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("merge")
    p.add_argument("--runs", required=True)
    p.add_argument("--spot", required=True)
    args = parser.parse_args(argv)
    if args.cmd == "run":
        missing = run(args.runs, args.sheet, args.model, args.workers)
        print("%s: %d findings without a grade" % (args.model, missing))
        return 1 if missing else 0
    if args.cmd == "spotcheck":
        agreed, disputed = write_spotcheck(args.runs, args.sheet, args.out)
        print("agreed %d, disputed %d" % (agreed, disputed))
        return 0
    count, problems = merge(args.runs, args.spot)
    print("wrote %d grades" % count)
    for problem in problems:
        print("not graded: " + problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
