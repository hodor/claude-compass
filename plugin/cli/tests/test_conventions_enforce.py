"""Mechanical convention enforcement through configured tools."""

import hashlib
import io
import subprocess
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

import convlib
import maincli
import vaultlib
from commands import conventions


ROOT = Path(__file__).resolve().parents[3]


# Folders any compass command running beside the tests writes to: the usage
# counter and logs, and scratch files.
RUNTIME_STATE = (".compass/meta/", ".compass/tmp/")


def read_tree():
    done = subprocess.run(
        ["git", "-c", f"safe.directory={ROOT.as_posix()}", "ls-files", "-z",
         "--cached", "--others", "--exclude-standard"],
        cwd=ROOT, capture_output=True, check=True,
    )
    return {
        name: hashlib.sha256((ROOT / name).read_bytes()).hexdigest()
        for name in done.stdout.decode().split("\0")
        if name and (ROOT / name).is_file() and not name.startswith(RUNTIME_STATE)
    }


@pytest.fixture(scope="module", autouse=True)
def check_repository_unchanged():
    before = read_tree()
    yield
    assert read_tree() == before


@pytest.fixture
def make_project(tmp_path, monkeypatch):
    (tmp_path / ".compass" / "conventions").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def write_entry(project, conv_id="CONV-001", enforced_by=None,
                paths="[src/*.py]", status="active", tier="mechanical"):
    fields = [
        f"id: {conv_id}", "title: Naming", "type: convention",
        f"status: {status}", f"tier: {tier}", f"paths: {paths}",
        "summary: Use the configured naming rule", "area: code-style",
        "tags: [naming]", "created: 2026-12-12", "updated: 2026-12-12",
    ]
    if enforced_by is not None:
        fields.append(f"enforced_by: {vaultlib.yaml_double_quote(enforced_by)}")
    path = project / ".compass" / "conventions" / f"{conv_id}-naming.md"
    path.write_text("---\n" + "\n".join(fields) + "\n---\n\nUse naming rules.\n",
                    encoding="utf-8")
    return path


def run_cli(*args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["conventions", *args])
    return code, out.getvalue(), err.getvalue()


def write_command(project, exit_code):
    path = project / "check names.py"
    path.write_text(
        "import json, os, sys\n"
        "print(json.dumps({'args': sys.argv[1:], 'cwd': os.getcwd()}))\n"
        f"sys.exit({exit_code})\n", encoding="utf-8",
    )
    return f'command:"{Path(sys.executable).as_posix()}" "{path.name}"'


@pytest.mark.parametrize("exit_code", [0, 1, 7])
def test_command_exit_status_controls_enforcement(make_project, exit_code):
    command = write_command(make_project, exit_code)
    write_entry(make_project, enforced_by=command)
    code, out, err = run_cli("enforce", "--paths", "src/report.py")
    assert code == (1 if exit_code else 0), out + err
    assert "CONV-001" in out + err
    assert '--paths' in out
    assert "src/report.py" in out


def test_command_receives_only_covered_paths_and_runs_from_project(make_project, monkeypatch):
    write_entry(make_project, enforced_by=write_command(make_project, 0))
    nested = make_project / "nested"
    nested.mkdir()
    monkeypatch.chdir(nested)
    code, out, err = run_cli(
        "enforce", "--paths", str(make_project / "src" / "report.py"),
        "docs/readme.md", "src/report.py",
    )
    assert code == 0, err
    import json
    result = next(json.loads(line) for line in out.splitlines() if line.startswith("{"))
    assert result["args"] == ["--paths", "src/report.py"]
    assert Path(result["cwd"]) == make_project


def test_config_entry_reports_rule_without_starting_a_process(make_project, monkeypatch):
    write_entry(make_project, enforced_by='config:"lint rules.toml" N802')

    def reject_process(*args, **kwargs):
        pytest.fail("config entry started a process")

    monkeypatch.setattr(conventions.subprocess, "run", reject_process)
    code, out, err = run_cli("enforce", "--paths", "src/report.py")
    assert code == 0, err
    assert "lint rules.toml" in out
    assert "N802" in out


def test_unconfigured_ruby_rule_reports_language_without_writing(make_project):
    write_entry(make_project, paths="[src/*.rb]")
    before = {p.relative_to(make_project): p.read_bytes()
              for p in make_project.rglob("*") if p.is_file()}
    code, out, err = run_cli("enforce", "--paths", "src/report.rb")
    assert code == 0, err
    assert "CONV-001: no linter configured for ruby" in out
    assert {p.relative_to(make_project): p.read_bytes()
            for p in make_project.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("fields", [
    {"paths": "[other/*.py]"}, {"status": "draft"},
    {"status": "retired"}, {"tier": "judgment"},
])
def test_unselected_rule_does_not_run(make_project, fields):
    write_entry(make_project, enforced_by=write_command(make_project, 1), **fields)
    code, out, err = run_cli("enforce", "--paths", "src/report.py")
    assert (code, out, err) == (0, "", "")


def test_enforcement_continues_after_a_failed_command(make_project):
    write_entry(make_project, enforced_by=write_command(make_project, 1))
    write_entry(make_project, "CONV-005", "config:lint.toml N802")
    code, out, err = run_cli("enforce", "--paths", "src/report.py")
    assert code == 1
    assert "CONV-001" in out + err
    assert "CONV-005" in out


def test_gate_exempts_enforced_rules_and_requires_judgment(make_project, monkeypatch):
    write_entry(make_project, "CONV-001", "command:python naming.py")
    write_entry(make_project, "CONV-005", "command:python verbs.py")
    write_entry(make_project, "CONV-034", tier="judgment")
    monkeypatch.setattr(conventions, "_changed_files", lambda *_: (["src/report.py"], None))
    review = make_project / "review.md"
    review.write_text("CONV-034: clean\n", encoding="utf-8")
    assert run_cli("gate", "--diff", "HEAD", "--review", str(review))[0] == 0
    review.write_text("Review complete.\n", encoding="utf-8")
    code, out, err = run_cli("gate", "--diff", "HEAD", "--review", str(review))
    assert code == 1
    assert "CONV-034" in err
    assert "CONV-001" not in err
    assert "CONV-005" not in err


@pytest.mark.parametrize("value", [
    "ruff rule N802", "", "command:", "command:   ", 'command:"unclosed',
    "config:lint.toml", "config:lint.toml N802 extra", "other:python check.py",
])
def test_malformed_enforcer_fails_validation_naming_file(make_project, value):
    path = write_entry(make_project, enforced_by=value)
    errors = convlib.check_store(make_project / ".compass")
    assert errors
    assert path.name in "\n".join(errors)
    assert "enforced_by" in "\n".join(errors)


def test_missing_command_fails_naming_rule(make_project):
    write_entry(make_project, enforced_by="command:missing-convention-check-xyz")
    code, out, err = run_cli("enforce", "--paths", "src/report.py")
    assert code == 1
    assert "CONV-001" in err


def test_enforcement_without_paths_checks_governed_project_files(make_project):
    source = make_project / "src"
    source.mkdir()
    (source / "report.py").write_text("value = 1\n", encoding="utf-8")
    write_entry(make_project, enforced_by=write_command(make_project, 0))
    code, out, err = run_cli("enforce")
    assert code == 0, err
    assert "src/report.py" in out


def test_builder_runs_enforcement_after_formatting():
    text = (ROOT / "plugin/templates/agents/builder.md").read_text(encoding="utf-8")
    assert text.index("### 7. Format") < text.index("compass conventions enforce --paths")
    assert text.index("compass conventions enforce --paths") < text.index("### 8. Code review")
    assert "enforced_by" in text


def test_fetch_identifies_the_tool_enforcing_each_rule(make_project):
    write_entry(make_project, enforced_by="config:lint.toml N802")
    code, out, err = run_cli("--for", "src/report.py")
    assert code == 0, err
    assert "enforced_by: config:lint.toml N802" in out


@pytest.mark.parametrize("args", [
    [r"C:\Program Files\Python\python.exe", "-c", 'print("ok")'],
    [r"C:\tools\python.exe", "check.py", r"C:\source files" + "\\"],
    [r"\\server\share\python.exe", "", 'quoted "value"'],
])
def test_windows_command_arguments_preserve_quotes_and_backslashes(args):
    assert convlib._windows_command_args(subprocess.list2cmdline(args)) == args
