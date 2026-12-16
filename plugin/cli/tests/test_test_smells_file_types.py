"""Test file-type handling in test-smell discovery and CLI reports."""

import json
from pathlib import Path
from unittest.mock import patch

import pytest

import testsmellslib
from commands import test_smells


CLEAN_PYTHON = "def test_reads_value():\n    assert read_value() == 1\n"
JAVASCRIPT = "test('captures a frame', () => { expect(capture()).toBe(1); });\n"
TYPESCRIPT = "const frame: number = capture();\n"


def write_file(directory, name, source):
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    return path


def assert_reports_advisory_and_passes(paths, skipped_path, capsys):
    arguments = [str(path) for path in paths]
    assert test_smells.run(arguments) == 0
    report = capsys.readouterr().out
    assert str(skipped_path) in report
    assert "not a Python file" in report
    assert "not checked" in report
    assert report.endswith("summary: 1 finding(s) (0 gate, 1 advisory) -> PASS\n")

    assert test_smells.run([*arguments, "--json"]) == 0
    findings = json.loads(capsys.readouterr().out)
    assert len(findings) == 1
    finding = findings[0]
    assert set(finding) == {"file", "line", "test", "check", "severity", "detail"}
    assert finding["file"] == str(skipped_path)
    assert finding["line"] == 1
    assert finding["test"] is None
    assert finding["check"] == "non-python"
    assert finding["severity"] == testsmellslib.ADVISORY
    assert "not a Python file" in finding["detail"]
    assert "not checked" in finding["detail"]


def test_reports_an_advisory_and_passes_for_a_js_file(tmp_path, capsys):
    path = write_file(tmp_path, "frameCapture.test.js", JAVASCRIPT)
    assert_reports_advisory_and_passes([path], path, capsys)


def test_reports_an_advisory_and_passes_for_a_test_mjs_file(tmp_path, capsys):
    path = write_file(tmp_path, "x.test.mjs", JAVASCRIPT)
    assert_reports_advisory_and_passes([path], path, capsys)


def test_reports_an_advisory_and_passes_for_a_ts_file(tmp_path, capsys):
    path = write_file(tmp_path, "frameCapture.test.ts", TYPESCRIPT)
    assert_reports_advisory_and_passes([path], path, capsys)


@pytest.mark.parametrize("suffix", [".cjs", ".tsx", ".jsx", ".txt", ""])
def test_reports_an_advisory_for_other_non_python_files(tmp_path, capsys, suffix):
    path = write_file(tmp_path, "test_frame" + suffix, JAVASCRIPT)
    assert_reports_advisory_and_passes([path], path, capsys)


def test_passes_for_a_clean_python_test_and_a_js_file(tmp_path, capsys):
    python_path = write_file(tmp_path, "test_frame.py", CLEAN_PYTHON)
    js_path = write_file(tmp_path, "frameCapture.test.js", JAVASCRIPT)
    assert_reports_advisory_and_passes([python_path, js_path], js_path, capsys)


def test_fails_the_gate_for_a_broken_python_file(tmp_path, capsys):
    path = write_file(tmp_path, "test_broken.py", "def test_broken(:\n")
    assert test_smells.run([str(path)]) == 1
    report = capsys.readouterr().out
    assert "parse-error" in report
    assert report.endswith("summary: 1 finding(s) (1 gate, 0 advisory) -> FAIL\n")

    assert test_smells.run([str(path), "--json"]) == 1
    findings = json.loads(capsys.readouterr().out)
    assert len(findings) == 1
    assert findings[0]["file"] == str(path)
    assert findings[0]["check"] == "parse-error"
    assert findings[0]["severity"] == testsmellslib.GATE


def test_passes_for_a_directory_with_a_clean_python_test_and_a_js_file(tmp_path, capsys):
    write_file(tmp_path, "test_frame.py", CLEAN_PYTHON)
    js_path = write_file(tmp_path, "frontend/frameCapture.test.js", JAVASCRIPT)
    assert_reports_advisory_and_passes([tmp_path], js_path, capsys)


@pytest.mark.parametrize("directory_first", [True, False])
def test_reports_one_advisory_when_a_directory_and_file_overlap(tmp_path, capsys, directory_first):
    path = write_file(tmp_path, "frameCapture.test.js", JAVASCRIPT)
    paths = [tmp_path, path] if directory_first else [path, tmp_path]
    assert_reports_advisory_and_passes(paths, path, capsys)


def test_skips_reading_and_parsing_non_python_files(tmp_path):
    path = write_file(tmp_path, "frameCapture.test.js", JAVASCRIPT)
    with patch.object(Path, "read_text") as read_text, patch.object(testsmellslib.ast, "parse") as parse:
        parsed, findings = testsmellslib.discover([str(path)])
    read_text.assert_not_called()
    parse.assert_not_called()
    assert parsed == []
    assert len(findings) == 1
    assert findings[0]["severity"] == testsmellslib.ADVISORY


def test_fails_the_gate_for_broken_python_in_a_mixed_directory(tmp_path, capsys):
    write_file(tmp_path, "test_broken.py", "def test_broken(:\n")
    write_file(tmp_path, "frameCapture.test.js", JAVASCRIPT)
    assert test_smells.run([str(tmp_path)]) == 1
    report = capsys.readouterr().out
    assert report.endswith("summary: 2 finding(s) (1 gate, 1 advisory) -> FAIL\n")


def test_passes_over_data_files_and_caches_in_a_directory_without_a_finding(tmp_path):
    write_file(tmp_path, "test_clean.py", CLEAN_PYTHON)
    write_file(tmp_path, "README.md", "# notes\n")
    write_file(tmp_path, "fixtures/data.json", "{}\n")
    write_file(tmp_path, "__pycache__/test_clean.cpython-313.pyc", "00")
    write_file(tmp_path, "src/frame.js", "export const frame = 01;\n")

    _, findings = testsmellslib.discover([str(tmp_path)])

    assert findings == []


def test_reports_script_test_files_found_in_a_directory(tmp_path):
    write_file(tmp_path, "src/frame.test.js", "test('x', () => {});\n")
    write_file(tmp_path, "src/frame.spec.ts", "test('x', () => {});\n")

    _, findings = testsmellslib.discover([str(tmp_path)])

    assert sorted(Path(entry["file"]).name for entry in findings) == [
        "frame.spec.ts", "frame.test.js"]
    assert {entry["check"] for entry in findings} == {"non-python"}
