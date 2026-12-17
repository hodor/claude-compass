"""Adversarial tests for modelgrade.py, two models grading the judge's sample.

Contract pinned here:

- A sheet splits into one section per finding, with no tick boxes.
- An answer that only echoes the prompt's "VERDICT: CATCH or ALARM" line
  has no verdict; the last real VERDICT line wins.
- A run skips findings already graded and records nothing for an answer
  with no verdict.
- Findings both models grade alike take that grade; every other finding,
  one model's gap included, goes to the spot-check sheet, which never
  shows the judge's verdict.
- merge writes the human's ticks for disputed findings and the shared
  grade for the rest, each row naming its source, and keeps an earlier
  grades file.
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
import modelgrade  # noqa: E402


@pytest.fixture
def scratch():
    path = Path(tempfile.gettempdir()) / ("modelgrade-test-" + uuid.uuid4().hex)
    path.mkdir()
    yield path
    shutil.rmtree(path, ignore_errors=True)


def sheet_text(ids):
    findings = [{
        "finding_id": fid, "bug": "pylint-dev__pylint-%d" % (100 + i),
        "claim": "claim %s" % fid, "fix_patch": "+fix %d\n" % i,
        "problem_statement": "report %d" % i, "file": "a.py", "line": i,
    } for i, fid in enumerate(ids)]
    return gradesheet.render(findings)


IDS = ["b1:builder-review:1:1", "b2:validator:2:1", "b3:tester-post:3:2"]


def write_grades(runs, model, verdicts):
    with modelgrade.grades_path(runs, model).open("w", encoding="utf-8") as sink:
        for fid, verdict in verdicts.items():
            sink.write(json.dumps({"finding_id": fid, "verdict": verdict, "reason": "%s says %s" % (model, verdict)}) + "\n")


def test_sections_one_per_finding_without_boxes():
    found = modelgrade.sections(sheet_text(IDS))
    assert list(found) == IDS
    for fid, text in found.items():
        assert "claim %s" % fid in text
        assert "- [ ]" not in text
        assert gradesheet.CATCH_BOX not in text


def test_parse_answer_ignores_echoed_prompt_line():
    echoed = "End with:\nVERDICT: CATCH or ALARM\nREASON: one sentence\n"
    assert modelgrade.parse_answer(echoed)[0] is None
    real = echoed + "thinking\nVERDICT: ALARM\nREASON: names test coverage.\n"
    assert modelgrade.parse_answer(real) == (grade.ALARM, "names test coverage.")
    assert modelgrade.parse_answer("**VERDICT:** catch\n")[0] == grade.CATCH


def test_parse_answer_last_verdict_wins():
    assert modelgrade.parse_answer("VERDICT: CATCH\nno wait\nVERDICT: ALARM\n")[0] == grade.ALARM


def test_run_skips_graded_and_drops_unanswered(scratch):
    sheet = scratch / "sheet.md"
    sheet.write_text(sheet_text(IDS), encoding="utf-8")
    write_grades(scratch, "kimi", {IDS[0]: grade.CATCH})
    asked = []

    def asker(model, text):
        asked.append(text)
        return "VERDICT: ALARM\nREASON: r\n" if "claim %s" % IDS[1] in text else "I cannot read the file."

    missing = modelgrade.run(scratch, sheet, "kimi", 2, asker=asker)
    assert missing == 1
    assert len(asked) == 2
    rows = [json.loads(l) for l in modelgrade.grades_path(scratch, "kimi").read_text().splitlines()]
    assert {r["finding_id"]: r["verdict"] for r in rows} == {IDS[0]: grade.CATCH, IDS[1]: grade.ALARM}


def test_split_and_spotcheck_sheet(scratch):
    sheet = scratch / "sheet.md"
    sheet.write_text(sheet_text(IDS), encoding="utf-8")
    write_grades(scratch, "kimi", {IDS[0]: grade.CATCH, IDS[1]: grade.CATCH, IDS[2]: grade.ALARM})
    write_grades(scratch, "codex", {IDS[0]: grade.CATCH, IDS[1]: grade.ALARM})
    agreed, disputed = modelgrade.split(scratch)
    assert agreed == {IDS[0]: grade.CATCH}
    assert set(disputed) == {IDS[1], IDS[2]}

    spot = scratch / "spot.md"
    assert modelgrade.write_spotcheck(scratch, sheet, spot) == (1, 2)
    text = spot.read_text(encoding="utf-8")
    assert "<!-- finding: %s -->" % IDS[0] not in text
    assert "<!-- finding: %s -->" % IDS[1] in text
    assert "ChatGPT gave no grade" in text
    assert "judge" not in text.lower().replace("judge-verdicts", "")
    grades, problems = gradesheet.parse(text)
    assert grades == {} and len(problems) == 2


def test_merge_combines_sources_and_keeps_previous(scratch):
    sheet = scratch / "sheet.md"
    sheet.write_text(sheet_text(IDS), encoding="utf-8")
    write_grades(scratch, "kimi", {IDS[0]: grade.CATCH, IDS[1]: grade.CATCH, IDS[2]: grade.ALARM})
    write_grades(scratch, "codex", {IDS[0]: grade.CATCH, IDS[1]: grade.ALARM, IDS[2]: grade.CATCH})
    spot = scratch / "spot.md"
    modelgrade.write_spotcheck(scratch, sheet, spot)
    lines = spot.read_text(encoding="utf-8").splitlines()
    ticked, current = [], None
    for line in lines:
        mark = gradesheet.ID_MARK.match(line)
        if mark:
            current = mark.group(1)
        if current == IDS[1] and line == "- [ ] " + gradesheet.ALARM_BOX:
            line = "- [x] " + gradesheet.ALARM_BOX
        ticked.append(line)
    spot.write_text("\n".join(ticked), encoding="utf-8")
    previous = scratch / grade.GRADES_NAME
    previous.write_text('{"finding_id": "old", "human_verdict": "catch"}\n', encoding="utf-8")

    count, problems = modelgrade.merge(scratch, spot)
    assert count == 2
    assert problems == ["%s: no box ticked" % IDS[2]]
    rows = {r["finding_id"]: r for r in map(json.loads, previous.read_text().splitlines())}
    assert rows[IDS[0]] == {"finding_id": IDS[0], "human_verdict": grade.CATCH, "source": "models"}
    assert rows[IDS[1]] == {"finding_id": IDS[1], "human_verdict": grade.ALARM, "source": "human"}
    assert IDS[2] not in rows
    kept = list(scratch.glob("human-grades.*.jsonl"))
    assert len(kept) == 1 and "old" in kept[0].read_text()


def test_spotcheck_reasons_carry_no_long_dashes(scratch):
    sheet = scratch / "sheet.md"
    sheet.write_text(sheet_text(IDS[:1]), encoding="utf-8")
    write_grades(scratch, "kimi", {IDS[0]: grade.CATCH})
    write_grades(scratch, "codex", {IDS[0]: grade.ALARM})
    rows = modelgrade.grades_path(scratch, "kimi")
    reason = "a %s b %s c" % (chr(0x2014), chr(0x2013))
    rows.write_text(json.dumps({"finding_id": IDS[0], "verdict": "catch", "reason": reason}) + chr(10), encoding="utf-8")
    spot = scratch / "spot.md"
    modelgrade.write_spotcheck(scratch, sheet, spot)
    reasons = [l for l in spot.read_text(encoding="utf-8").splitlines() if " says **" in l]
    assert reasons and not any(chr(0x2014) in l or chr(0x2013) in l for l in reasons)
    assert "a, b - c" in reasons[0]
