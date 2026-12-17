"""Python convention checks report each violation and each unreadable file."""

import hashlib
import subprocess
import sys
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[3]
CHECK = ROOT / "bench/scripts/check_conventions.py"


@pytest.fixture(scope="module", autouse=True)
def check_repository_unchanged():
    def read_tree():
        done = subprocess.run(
            ["git", "-c", f"safe.directory={ROOT.as_posix()}", "ls-files", "-z",
             "--cached", "--others", "--exclude-standard"],
            cwd=ROOT, capture_output=True, check=True,
        )
        return {name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
                for name in done.stdout.decode().split("\0")
                if name and (ROOT / name).is_file()}
    before = read_tree()
    yield
    assert read_tree() == before


def run_check(rule, *paths):
    return subprocess.run(
        [sys.executable, str(CHECK), "--rule", rule, *map(str, paths)],
        capture_output=True, text=True,
    )


@pytest.mark.parametrize("rule,name,code,conv_id", [
    ("naming", "writeReport", 1, "CONV-001"),
    ("naming", "write_report", 0, "CONV-001"),
    ("verb-first", "user_data", 1, "CONV-005"),
    ("verb-first", "write_report", 0, "CONV-005"),
])
def test_function_name_is_checked_against_selected_rule(tmp_path, rule, name, code, conv_id):
    path = tmp_path / "report.py"
    path.write_text(f"def {name}():\n    pass\n", encoding="utf-8")
    done = run_check(rule, path)
    assert done.returncode == code, done.stdout + done.stderr
    if code:
        assert f"{conv_id} {path}:1 {name}" in done.stdout
    else:
        assert done.stdout == ""


@pytest.mark.parametrize("rule,name,conv_id", [
    ("naming", "writeReport", "CONV-001"),
    ("verb-first", "user_data", "CONV-005"),
])
def test_syntax_error_does_not_hide_next_file(tmp_path, rule, name, conv_id):
    broken = tmp_path / "broken.py"
    broken.write_text("def broken(:\n", encoding="utf-8")
    next_file = tmp_path / "next.py"
    next_file.write_text(f"def {name}():\n    pass\n", encoding="utf-8")
    done = run_check(rule, broken, next_file)
    assert done.returncode == 1
    assert str(broken) in done.stdout + done.stderr
    assert f"{conv_id} {next_file}:1 {name}" in done.stdout


def test_paths_flag_accepts_multiple_files(tmp_path):
    paths = [tmp_path / name for name in ("first.py", "second.py")]
    for path in paths:
        path.write_text("async def writeReport():\n    pass\n", encoding="utf-8")
    done = run_check("naming", "--paths", *paths)
    assert done.returncode == 1
    for path in paths:
        assert f"CONV-001 {path}:1 writeReport" in done.stdout


def test_classes_use_pascal_case_and_lifecycle_methods_keep_framework_names(tmp_path):
    path = tmp_path / "classes.py"
    path.write_text(
        "class ReportWriter:\n    def setUp(self):\n        pass\n"
        "    def tearDown(self):\n        pass\n"
        "class report_writer:\n    pass\n", encoding="utf-8",
    )
    done = run_check("naming", path)
    assert done.returncode == 1
    assert done.stdout.splitlines() == [f"CONV-001 {path}:6 report_writer"]


def test_missing_file_is_named_without_hiding_next_file(tmp_path):
    missing = tmp_path / "missing.py"
    path = tmp_path / "report.py"
    path.write_text("def writeReport():\n    pass\n", encoding="utf-8")
    done = run_check("naming", missing, path)
    assert done.returncode == 1
    assert str(missing) in done.stdout + done.stderr
    assert f"CONV-001 {path}:1 writeReport" in done.stdout


def test_variables_and_arguments_use_snake_case_and_constants_use_uppercase(tmp_path):
    path = tmp_path / "bindings.py"
    path.write_text(
        "REPORT_LIMIT = 3\nreportCount = 1\n"
        "def write_report(userData):\n    report_data = userData\n",
        encoding="utf-8",
    )
    done = run_check("naming", path)
    assert done.returncode == 1
    assert done.stdout.splitlines() == [
        f"CONV-001 {path}:2 reportCount", f"CONV-001 {path}:3 userData",
    ]


@pytest.mark.parametrize("source,line,name", [
    ("def write_report(USER_DATA):\n    pass\n", 1, "USER_DATA"),
    ("try:\n    pass\nexcept ValueError as errorMessage:\n    pass\n", 3, "errorMessage"),
    ("import json as jsonData\n", 1, "jsonData"),
    ('match {}:\n    case {"key": userData}:\n        pass\n', 2, "userData"),
    ('match []:\n    case [*userData]:\n        pass\n', 2, "userData"),
    ('match {}:\n    case {**userData}:\n        pass\n', 2, "userData"),
])
def test_variable_bindings_require_snake_case(tmp_path, source, line, name):
    path = tmp_path / "bindings.py"
    path.write_text(source, encoding="utf-8")
    done = run_check("naming", path)
    assert done.returncode == 1
    assert f"CONV-001 {path}:{line} {name}" in done.stdout


def test_import_aliases_preserve_constant_and_class_naming(tmp_path):
    path = tmp_path / "aliases.py"
    path.write_text(
        "from constants import REPORT_LIMIT as MAX_REPORTS\n"
        "from pathlib import Path as FilePath\n"
        "import json as json_data\n", encoding="utf-8",
    )
    done = run_check("naming", path)
    assert done.returncode == 0, done.stdout + done.stderr


def test_accepted_python_naming_idioms_are_not_violations(tmp_path):
    path = tmp_path / "idioms.py"
    path.write_text(
        "from collections import namedtuple\n"
        "import xml.etree.ElementTree as ET\n"
        "Task = namedtuple('Task', 'id goal')\n"
        "def read_report(id_, input_):\n    type_ = id_\n    return type_\n",
        encoding="utf-8",
    )
    done = run_check("naming", path)
    assert done.returncode == 0, done.stdout + done.stderr


def test_a_trailing_underscore_does_not_excuse_a_camel_case_name(tmp_path):
    path = tmp_path / "camel.py"
    path.write_text("def read_report(userData_):\n    pass\n", encoding="utf-8")
    done = run_check("naming", path)
    assert done.returncode == 1
    assert f"CONV-001 {path}:1 userData_" in done.stdout
