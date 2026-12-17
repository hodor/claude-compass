"""Tests for the lines of a project `practitioners.yaml` the parser cannot
use: each is named on stderr with its line number, the rows it can use still
load, and an unusable line never hands its rows to another field or row.

No test opens a connection: a socket guard is installed for every test.
"""

import io
import os
import socket
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

import sourceslib  # noqa: E402


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    """Run every test inside an empty project with every socket refused."""
    project = tmp_path / "project"
    (project / ".compass" / "meta").mkdir(parents=True)
    monkeypatch.chdir(project)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))

    def refuse_connection(*args, **kwargs):
        raise AssertionError("a test opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse_connection)
    monkeypatch.setattr(socket, "create_connection", refuse_connection)
    return project


def project_file_path():
    return Path(os.getcwd()) / ".compass" / "meta" / "practitioners.yaml"


def write_project_text(text):
    path = project_file_path()
    path.write_bytes(text.encode("utf-8"))
    return path


def run_sources(args):
    """Run `compass sources` in-process; return (exit code, stdout, stderr)."""
    from commands import sources

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sources.run(args)
    return code, out.getvalue(), err.getvalue()


GOOD_ROW = (
    'extra-field:\n'
    '  - name: "Good Source"\n'
    '    home: "https://good.example/"\n'
)


def test_tab_indented_row_is_named_with_its_line_number_and_good_rows_load():
    write_project_text(
        GOOD_ROW
        + '\t- name: "Tabbed Source"\n'
        + '    home: "https://tabbed.example/"\n'
        + '  - name: "Second Good"\n'
    )
    code, out, err = run_sources(["--practitioners", "--field", "extra-field"])
    assert code == 0
    assert "line 4" in err
    assert "tab" in err
    assert "Good Source" in out
    assert "Second Good" in out
    assert "Tabbed Source" not in out
    assert "tabbed.example" not in out


def test_tab_indented_key_is_named_and_the_row_keeps_its_other_keys():
    write_project_text(GOOD_ROW + '\thome: "https://tabbed.example/"\n    note: "kept"\n')
    code, out, err = run_sources(["--practitioners", "--field", "extra-field"])
    assert code == 0
    assert "line 4" in err
    assert "note: kept" in out
    assert "tabbed.example" not in out


def test_rejected_header_is_named_and_its_rows_join_no_field():
    write_project_text(
        'ai-engineering:\n'
        '  - name: "Alpha"\n'
        'Data Science:\n'
        '  - name: "Zed"\n'
        '    home: "https://zed.example/"\n'
        'extra-field:\n'
        '  - name: "After"\n'
    )
    problems = []
    merged = sourceslib.load_practitioners(
        project_file=project_file_path(), problems=problems)
    assert any(p.startswith("line 3:") for p in problems)
    assert "Zed" not in [r["name"] for rows in merged.values() for r in rows]
    assert [r["name"] for r in merged["extra-field"]] == ["After"]
    code, out, err = run_sources(["--practitioners"])
    assert code == 0
    assert "line 3" in err
    assert "Data Science" in err
    assert "Zed" not in out


def test_unknown_key_is_named_and_the_row_still_loads():
    write_project_text(
        'extra-field:\n'
        '  - name: "Extra Key Source"\n'
        '    owner: "someone"\n'
        '    home: "https://added.example/"\n'
    )
    code, out, err = run_sources(["--practitioners", "--field", "extra-field"])
    assert code == 0
    assert "line 3" in err
    assert "owner" in err
    assert "Extra Key Source" in out


def test_row_before_any_header_is_named_and_later_fields_load():
    write_project_text(
        '  - name: "Orphan"\n'
        '    home: "https://orphan.example/"\n'
        + GOOD_ROW
    )
    code, out, err = run_sources(["--practitioners", "--field", "extra-field"])
    assert code == 0
    assert "line 1" in err
    assert "Orphan" not in out
    assert "Good Source" in out


def test_a_clean_project_file_writes_nothing_to_stderr():
    write_project_text(GOOD_ROW)
    code, _, err = run_sources(["--practitioners"])
    assert code == 0
    assert err == ""


def test_the_shipped_list_has_no_unusable_line():
    problems = []
    sourceslib.parse_practitioners(
        (CLI_DIR / "practitioners.yaml").read_text(encoding="utf-8"), problems)
    assert problems == []
