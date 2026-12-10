"""Adversarial tests for gradesheet.py, the human grading sheet.

Contract pinned here:

- Every finding any judge pass calls a catch is picked; alarms fill the
  rest; findings a pass does not cover are never picked.
- The sheet never shows a judge verdict, and its order does not group the
  catches first.
- A ticked sheet reads back to exactly the ticked grades; a finding with no
  box or both boxes ticked gets no grade and is reported.
- The grades file is the shape grade.py reads, and an earlier grades file
  is kept.
"""

import json
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

import pytest

REALBUGS_DIR = Path(__file__).resolve().parent.parent
if str(REALBUGS_DIR) not in sys.path:
    sys.path.insert(0, str(REALBUGS_DIR))

import grade  # noqa: E402
import gradesheet  # noqa: E402


@pytest.fixture
def scratch():
    path = Path(tempfile.gettempdir()) / ("gradesheet-" + uuid.uuid4().hex)
    path.mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def finding(index, station="builder-review"):
    return {
        "finding_id": "org__proj-%d:%s:1:1" % (index, station),
        "bug": "org__proj-%d" % index,
        "file": "src/mod.py",
        "line": index,
        "claim": "claim %d\nsecond line" % index,
        "fix_patch": "diff --git a/src/mod.py b/src/mod.py\n-old\n+new\n",
    }


def write_jsonl(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def fixture(scratch, count=20, first_catches=(0, 1), second_catches=(1, 2)):
    sample = [finding(i) for i in range(count)]
    write_jsonl(scratch / "human-sample.jsonl", sample)
    for name, catches in (("judge-verdicts.1.jsonl", first_catches), ("judge-verdicts.jsonl", second_catches)):
        write_jsonl(scratch / name, [
            {"finding_id": row["finding_id"], "verdict": "catch" if i in catches else "alarm"}
            for i, row in enumerate(sample)
        ])
    return sample


def test_every_catch_of_any_pass_is_picked_and_alarms_fill_the_rest(scratch):
    """Adversarial where: only the current pass's catches are picked, so a
    catch the earlier pass found and the later one dropped is never graded,
    or the sheet holds more or fewer findings than asked."""
    sample = fixture(scratch)
    out = scratch / "sheet.md"
    chosen = gradesheet.write_sheet(scratch, out, size=6, seed=3)
    ids = [row["finding_id"] for row in sample]
    assert len(chosen) == 6
    assert {ids[0], ids[1], ids[2]} <= set(chosen)


def test_a_finding_a_pass_does_not_cover_is_never_picked(scratch):
    """Adversarial where: a finding with no verdict in one pass is picked as
    an alarm, so the agreement compares the human with a verdict that does
    not exist."""
    sample = fixture(scratch, count=4)
    rows = [json.loads(line) for line in (scratch / "judge-verdicts.jsonl").read_text().splitlines()]
    write_jsonl(scratch / "judge-verdicts.jsonl", rows[:-1])
    chosen = gradesheet.write_sheet(scratch, scratch / "sheet.md", size=10, seed=3)
    assert sample[-1]["finding_id"] not in chosen


def test_the_sheet_shows_no_verdict_and_mixes_the_order(scratch):
    """Adversarial where: the sheet prints a verdict, or lists the catches
    first, so the human sees what the judge said."""
    fixture(scratch, count=30, first_catches=(0, 1, 2, 3), second_catches=(0, 1, 2, 3))
    out = scratch / "sheet.md"
    chosen = gradesheet.write_sheet(scratch, out, size=20, seed=5)
    text = out.read_text(encoding="utf-8")
    assert '"verdict"' not in text and "judge" not in text.split("# Grade the judge's sample", 1)[1].lower()
    catch_ids = {"org__proj-%d:builder-review:1:1" % i for i in range(4)}
    assert [i in catch_ids for i in chosen[:4]] != [True] * 4


def tick(text, finding_id, *labels):
    lines = text.splitlines()
    start = lines.index("<!-- finding: %s -->" % finding_id)
    for index in range(start, len(lines)):
        for label in labels:
            if lines[index] == "- [ ] " + label:
                lines[index] = "- [x] " + label
        if index > start and lines[index].startswith("<!-- finding:"):
            break
    return "\n".join(lines)


def test_a_ticked_sheet_reads_back_to_the_ticked_grades(scratch):
    """Adversarial where: a tick is credited to the next finding, a catch
    reads as an alarm, or an unticked or double-ticked finding gets a grade.
    Exactly the findings with one ticked box are graded, with that box's
    verdict, and the others are reported."""
    fixture(scratch, count=6, first_catches=(), second_catches=())
    out = scratch / "sheet.md"
    chosen = gradesheet.write_sheet(scratch, out, size=4, seed=1)
    text = out.read_text(encoding="utf-8")
    text = tick(text, chosen[0], gradesheet.CATCH_BOX)
    text = tick(text, chosen[1], gradesheet.ALARM_BOX)
    text = tick(text, chosen[2], gradesheet.CATCH_BOX, gradesheet.ALARM_BOX)
    out.write_text(text, encoding="utf-8")
    grades, problems = gradesheet.read_sheet(scratch, out)
    assert grades == {chosen[0]: "catch", chosen[1]: "alarm"}
    assert sorted(problems) == sorted([
        "%s: both boxes ticked" % chosen[2],
        "%s: no box ticked" % chosen[3],
    ])
    assert grade._read_human_grades(scratch) == grades


def test_an_earlier_grades_file_is_kept(scratch):
    """Adversarial where: reading the sheet again overwrites grades written
    by an earlier reading, so a grade the human later unticked is lost
    without a trace."""
    fixture(scratch, count=4, first_catches=(), second_catches=())
    out = scratch / "sheet.md"
    chosen = gradesheet.write_sheet(scratch, out, size=2, seed=1)
    out.write_text(tick(out.read_text(encoding="utf-8"), chosen[0], gradesheet.CATCH_BOX), encoding="utf-8")
    gradesheet.read_sheet(scratch, out)
    first = (scratch / "human-grades.jsonl").read_bytes()
    out.write_text(tick(out.read_text(encoding="utf-8"), chosen[1], gradesheet.ALARM_BOX), encoding="utf-8")
    gradesheet.read_sheet(scratch, out)
    assert (scratch / "human-grades.1.jsonl").read_bytes() == first


def test_the_sheet_shows_each_bug_report_from_the_pool(scratch):
    """Adversarial where: the bug report is missing, or one bug's report is
    shown under another bug's finding, so the human compares the finding
    with the wrong bug."""
    sample = fixture(scratch, count=3, first_catches=(0, 1, 2), second_catches=())
    pool = scratch / "pool.jsonl"
    write_jsonl(pool, [
        {"instance_id": row["bug"], "problem_statement": "REPORT-OF-%s" % row["bug"]} for row in sample
    ])
    out = scratch / "sheet.md"
    gradesheet.write_sheet(scratch, out, size=3, seed=1, pool=pool)
    sections = out.read_text(encoding="utf-8").split("<!-- finding: ")[1:]
    assert len(sections) == 3
    for section in sections:
        bug = section.split(":", 1)[0]
        assert "> REPORT-OF-%s" % bug in section
        assert section.count("REPORT-OF-") == 1
