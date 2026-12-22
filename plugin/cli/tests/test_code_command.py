"""Tests for `compass code`: scripts import compassapi modules."""

import ast
import io
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import sessionslib  # noqa: E402
import shotlib  # noqa: E402
from commands import code  # noqa: E402

API_DIR = Path(code.__file__).resolve().parent.parent / "compassapi"
LAUNCHER = API_DIR.parent / "compass"
COMMANDS_BEFORE_CODE = 65


def run_code(args, capsys, stdin=None, monkeypatch=None):
    if stdin is not None:
        monkeypatch.setattr(sys, "stdin", io.StringIO(stdin))
    exit_code = code.run(args)
    captured = capsys.readouterr()
    return exit_code, captured.out, captured.err


def run_launcher(args, tmp_path, stdin=""):
    return subprocess.run(
        [sys.executable, str(LAUNCHER), *args], cwd=tmp_path, input=stdin,
        capture_output=True, text=True, encoding="utf-8", timeout=60,
        env={**os.environ, "COMPASS_NO_LAUNCH": str(tmp_path / "l.txt"),
             "COMPASS_HOME": str(tmp_path / "home")})


def test_a_script_given_with_c_runs_and_its_prints_pass_through(capsys):
    exit_code, out, err = run_code(["-c", "print('hello'); print(1 + 1)"],
                                   capsys)
    assert (exit_code, out, err) == (0, "hello\n2\n", "")


def test_a_script_file_runs(capsys, tmp_path):
    script = tmp_path / "job.py"
    script.write_text("x = 20\nprint(x + 1)\n", encoding="utf-8")
    exit_code, out, err = run_code([str(script)], capsys)
    assert (exit_code, out, err) == (0, "21\n", "")


def test_a_script_on_stdin_runs(capsys, monkeypatch):
    exit_code, out, _ = run_code([], capsys, stdin="print('from stdin')\n",
                                 monkeypatch=monkeypatch)
    assert (exit_code, out) == (0, "from stdin\n")


def test_a_dash_reads_the_script_from_stdin(capsys, monkeypatch):
    exit_code, out, _ = run_code(["-"], capsys, stdin="print('dash')\n",
                                 monkeypatch=monkeypatch)
    assert (exit_code, out) == (0, "dash\n")


def test_a_script_imports_an_api_module_and_calls_it(
        capsys, monkeypatch, tmp_path):
    def record_shot(target, out, **options):
        return {"out": out, "bytes": 5, "pid": 42, "port": 9333,
                "started": True}

    monkeypatch.setattr(shotlib, "take_shot", record_shot)
    script = ("from compassapi import shot\n"
              f"result = shot.take('http://x/', {str(tmp_path / 'a.png')!r})\n"
              "print(result.started, result.path.name)\n")
    exit_code, out, err = run_code(["-c", script], capsys)
    assert (exit_code, out, err) == (0, "True a.png\n", "")


def test_no_api_object_is_injected(capsys):
    exit_code, _, err = run_code(["-c", "api"], capsys)
    assert exit_code == 1
    assert err == "compass code: NameError: name 'api' is not defined\n"


def test_a_script_sees_main_as_its_name(capsys):
    assert run_code(["-c", "print(__name__)"], capsys)[1] == "__main__\n"


def test_an_exception_prints_one_line_and_exits_1(capsys):
    exit_code, out, err = run_code(
        ["-c", "print('before')\nraise ValueError('bad\\nvalue')"], capsys)
    assert exit_code == 1
    assert out == "before\n"
    assert err == "compass code: ValueError: bad value\n"


def test_a_failure_the_api_reports_in_words_prints_only_the_words(
        capsys, monkeypatch):
    def raise_shot_error(*args, **kwargs):
        raise shotlib.ShotError("no Chrome or Edge found")

    monkeypatch.setattr(shotlib, "take_shot", raise_shot_error)
    exit_code, _, err = run_code(
        ["-c", "from compassapi import shot; shot.take('http://x/', 'a')"],
        capsys)
    assert exit_code == 1
    assert err == "compass code: no Chrome or Edge found\n"


def test_a_missing_file_inside_a_script_is_one_line(capsys, tmp_path):
    exit_code, _, err = run_code(
        ["-c", "from compassapi import shot\n"
               f"shot.take({str(tmp_path / 'absent.html')!r}, 'a.png')"],
        capsys)
    assert exit_code == 1
    assert err.count("\n") == 1 and "absent.html" in err


def test_a_missing_api_module_is_one_line(capsys):
    exit_code, _, err = run_code(["-c", "from compassapi import nothing"],
                                 capsys)
    assert exit_code == 1
    assert err.startswith("compass code: ImportError:")
    assert err.count("\n") == 1


def test_a_syntax_error_is_one_line(capsys):
    exit_code, _, err = run_code(["-c", "def broken(:\n    pass"], capsys)
    assert exit_code == 1
    assert err.startswith("compass code: SyntaxError:")
    assert err.count("\n") == 1


def test_sys_exit_in_a_script_sets_the_exit_code(capsys):
    assert run_code(["-c", "import sys; sys.exit(1)"], capsys)[0] == 1
    assert run_code(["-c", "import sys; sys.exit(0)"], capsys)[0] == 0
    exit_code, _, err = run_code(["-c", "import sys; sys.exit('stop now')"],
                                 capsys)
    assert exit_code == 1 and err == "compass code: stop now\n"


@pytest.mark.parametrize("status", [2, 3, 7, 127, 255, 256, -1])
def test_a_script_never_exits_with_a_status_other_than_0_or_1(
        status, capsys):
    """Exit 2 blocks a vault write in a hook, so a failing script is 1."""
    assert run_code(["-c", f"import sys; sys.exit({status})"], capsys)[0] == 1


def test_a_launched_script_that_exits_2_ends_the_process_with_1(tmp_path):
    done = run_launcher(["code", "-c", "import sys; sys.exit(2)"], tmp_path)
    assert done.returncode == 1


def test_a_missing_script_file_is_one_line_with_the_usage(capsys, tmp_path):
    exit_code, _, err = run_code([str(tmp_path / "absent.py")], capsys)
    assert exit_code == 1
    assert err.startswith("compass code: cannot read")


@pytest.mark.parametrize("args", [["-c"], ["-c", "1", "2"], ["a.py", "b.py"]])
def test_a_malformed_call_exits_1_with_the_usage(args, capsys):
    exit_code, _, err = run_code(args, capsys)
    assert exit_code == 1
    assert "usage: compass code" in err


def test_no_script_and_a_terminal_exits_1_with_the_usage(capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    exit_code, _, err = run_code([], capsys)
    assert exit_code == 1 and "usage: compass code" in err


# ----- the API folder

def test_list_prints_each_module_with_its_summary_read_from_its_file(capsys):
    exit_code, out, _ = run_code(["--list"], capsys)
    assert exit_code == 0
    modules = code.list_modules()
    assert ("shot", "Page screenshots from one shared headless browser.") \
        in modules
    lines = out.splitlines()
    assert len(lines) == len(modules)
    for line, (name, summary) in zip(lines, modules):
        assert line.split()[0] == name and line.endswith(summary)


def test_list_follows_the_files_with_nothing_hard_coded(
        capsys, monkeypatch, tmp_path):
    (tmp_path / "alpha.py").write_text(
        '"""Alpha things.\n\nMore."""\n', encoding="utf-8")
    (tmp_path / "beta.py").write_text("x = 1\n", encoding="utf-8")
    (tmp_path / "_private.py").write_text('"""Hidden."""\n',
                                          encoding="utf-8")
    (tmp_path / "__init__.py").write_text('"""Index."""\n', encoding="utf-8")
    monkeypatch.setattr(code, "API_DIR", tmp_path)
    out = run_code(["--list"], capsys)[1]
    assert out.splitlines() == ["alpha  Alpha things.", "beta   "]


def test_where_prints_the_api_folder(capsys):
    exit_code, out, _ = run_code(["--where"], capsys)
    assert exit_code == 0
    assert Path(out.strip()) == API_DIR
    assert (API_DIR / "shot.py").is_file()


def test_the_package_docstring_names_every_module_with_its_summary():
    index = (API_DIR / "__init__.py").read_text(encoding="utf-8")
    for name, summary in code.list_modules():
        assert f"- {name}: {summary}" in index


def test_every_api_function_has_a_docstring_and_type_hints():
    for path in API_DIR.glob("[!_]*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        assert ast.get_docstring(tree), path.name
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) \
                    and not node.name.startswith("_"):
                assert ast.get_docstring(node), (path.name, node.name)
                assert node.returns is not None, (path.name, node.name)
                assert all(arg.annotation for arg in node.args.args), (
                    path.name, node.name)


# ----- through the launcher

def test_the_launcher_prints_the_usage_for_help(tmp_path):
    done = run_launcher(["code", "--help"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert "usage: compass code" in done.stdout
    assert "--list" in done.stdout and "--where" in done.stdout


def test_the_launcher_lists_modules_and_prints_the_folder(tmp_path):
    listing = run_launcher(["code", "--list"], tmp_path)
    assert listing.returncode == 0, listing.stderr
    names = [line.split()[0] for line in listing.stdout.splitlines()]
    assert names == ["anim", "coldread", "fountain", "meaning", "parts", "privacy", "readings", "render", "shot", "tokens"]
    where = run_launcher(["code", "--where"], tmp_path)
    assert Path(where.stdout.strip()) == API_DIR


def test_the_launcher_imports_an_api_module(tmp_path):
    done = run_launcher(
        ["code", "-c",
         "from compassapi import shot; print(shot.take.__name__)"], tmp_path)
    assert done.returncode == 0, done.stderr
    assert done.stdout == "take\n"


def test_the_launcher_reads_the_totals_of_a_projects_sessions(tmp_path):
    project = tmp_path / "proj"
    (project / ".compass").mkdir(parents=True)
    config = tmp_path / "claude"
    folder = config / "projects" / sessionslib.project_key(project.resolve())
    folder.mkdir(parents=True)
    stamp = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    (folder / "s.jsonl").write_text(json.dumps({
        "type": "assistant", "timestamp": stamp,
        "message": {"id": "m1", "model": "claude-sonnet-5-5",
                    "usage": {"input_tokens": 3, "output_tokens": 4,
                              "cache_read_input_tokens": 5,
                              "cache_creation_input_tokens": 6}}}) + "\n",
        encoding="utf-8")
    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "code", "-c",
         "from compassapi import tokens\n"
         "r = tokens.read_project('.')\n"
         "print(r.totals['requests'], r.totals['output'])"],
        cwd=project, capture_output=True, text=True, encoding="utf-8",
        timeout=60,
        env={**os.environ, "COMPASS_NO_LAUNCH": str(tmp_path / "l.txt"),
             "COMPASS_HOME": str(tmp_path / "home"),
             "CLAUDE_CONFIG_DIR": str(config)})
    assert done.returncode == 0, done.stderr
    assert done.stdout == "1 4\n"


def test_the_launcher_reads_a_script_from_stdin(tmp_path):
    done = run_launcher(["code"], tmp_path, stdin="print('piped')\n")
    assert done.returncode == 0, done.stderr
    assert done.stdout == "piped\n"


def test_the_launcher_reports_an_exception_as_one_line(tmp_path):
    done = run_launcher(["code", "-c", "1/0"], tmp_path)
    assert done.returncode == 1
    assert done.stderr == "compass code: ZeroDivisionError: division by zero\n"


def test_the_launcher_starts_no_browser_while_launches_are_off(tmp_path):
    fake = tmp_path / "chrome.exe"
    fake.write_bytes(b"")
    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "code", "-c",
         "from compassapi import shot\n"
         f"shot.take('http://x/', {str(tmp_path / 'a.png')!r})"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8",
        timeout=60,
        env={**os.environ, "COMPASS_NO_LAUNCH": str(tmp_path / "l.txt"),
             "COMPASS_HOME": str(tmp_path / "home"),
             "COMPASS_SHOT_BROWSER": str(fake)})
    assert done.returncode == 1
    assert "COMPASS_NO_LAUNCH" in done.stderr
    assert "shot headless browser" in (tmp_path / "l.txt").read_text(
        encoding="utf-8")
    assert not (tmp_path / "a.png").exists()


# ----- the command table

def test_code_is_the_one_added_command_and_shot_is_not_registered():
    names = [name for name, _ in maincli.COMMAND_SPECS]
    assert names.count("code") == 1
    assert "shot" not in names and "stop-shot" not in names
    assert len(names) == len(set(names))
    assert len(names) <= COMMANDS_BEFORE_CODE + 1


def test_the_registered_help_describes_imports_not_an_api_object():
    text = dict(maincli.COMMAND_SPECS)["code"]
    assert "compassapi" in text
    assert "--list" in text and "--where" in text
    assert "`api`" not in text and "ready object" not in text


def test_the_shot_command_is_refused_as_unknown(capsys):
    assert maincli.main(["shot", "http://x/", "a.png"]) == 1
    assert "unknown command 'shot'" in capsys.readouterr().err
