"""Tests for `compass render run`: a build command runs with stdin closed and
a time limit, and a failure returns its last lines plus any known cause.

Contract pinned here:

- the command's stdin is closed (end of file at once), so a prompt cannot
  hang a build;
- the time limit defaults to 300 seconds and the failure output to the last
  30 lines; `--timeout` and `--lines` change them per call, and
  `meta/render.json` (`timeout_seconds`, `last_lines`) in the Compass system
  folder changes the defaults, with a flag still winning over it;
- a carriage return counts as a line end, so a progress bar cannot swallow the
  lines before it;
- a timeout ends the whole process tree, not only the child;
- exit 0 prints the output file and its size; any other exit prints the last
  lines, the command's exit code, and returns it, except that 2 and a negative
  status (a signal) become 1;
- `render_traps.json` maps output text to a known cause and fix.

Runner-level tests inject a stand-in runner; the process-level tests start
`sys.executable` with tiny inline programs. Every file lives under `tmp_path`,
which is also the Compass system folder (`COMPASS_HOME`).
"""

import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

import maincli  # noqa: E402
import renderlib  # noqa: E402
from commands import render  # noqa: E402

LAUNCHER = CLI_DIR / "compass"
WIN_ERROR_2 = "[WinError 2] The system cannot find the file specified"
MISSING_EXECUTABLE = "an executable is missing: LaTeX when the scene uses MathTex or Tex, else ffmpeg"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty Compass system folder."""
    folder = tmp_path / "compass-home"
    folder.mkdir()
    monkeypatch.setenv("COMPASS_HOME", str(folder))
    return folder


def write_settings(home, payload):
    meta = home / "meta"
    meta.mkdir(exist_ok=True)
    text = payload if isinstance(payload, str) else json.dumps(payload)
    (meta / "render.json").write_text(text, encoding="utf-8")


class FakeRunner:
    """A stand-in for the process runner: records each call and answers with
    a fixed result."""

    def __init__(self, output="", returncode=0, timed_out=False):
        self.result = renderlib.ProcessResult(returncode, output, timed_out)
        self.calls = []

    def __call__(self, argv, timeout):
        self.calls.append((list(argv), timeout))
        return self.result


def run_render(args, runner=None):
    return render.run(args, runner=runner)


def number_lines(count, prefix="line"):
    return "\n".join(f"{prefix} {n}" for n in range(1, count + 1)) + "\n"


def is_pid_alive(pid):
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


# --- stdin -----------------------------------------------------------------


def test_command_reading_stdin_gets_end_of_file_at_once():
    program = "import sys; print('got', repr(sys.stdin.read()))"
    started = time.time()
    result = renderlib.run_process([sys.executable, "-c", program], 60)
    assert result.returncode == 0
    assert "got ''" in result.output
    assert not result.timed_out
    assert time.time() - started < 30


def test_stderr_is_part_of_the_output():
    program = "import sys; sys.stderr.write('from stderr\\n')"
    result = renderlib.run_process([sys.executable, "-c", program], 60)
    assert "from stderr" in result.output


def test_non_utf8_output_does_not_raise():
    program = "import sys; sys.stdout.buffer.write(b'ok \\xff\\xfe end\\n')"
    result = renderlib.run_process([sys.executable, "-c", program], 60)
    assert result.returncode == 0
    assert "ok" in result.output and "end" in result.output


# --- known causes ----------------------------------------------------------


def test_win_error_2_traceback_gets_the_missing_executable_line(home, capsys):
    runner = FakeRunner(f"Traceback (most recent call last):\nFileNotFoundError: {WIN_ERROR_2}\n", 1)
    assert run_render(["run", "--", "manim", "scene.py"], runner) == 1
    assert MISSING_EXECUTABLE in capsys.readouterr().out


def test_posix_errno_2_gets_the_missing_executable_line(home, capsys):
    runner = FakeRunner("FileNotFoundError: [Errno 2] No such file or directory: 'latex'\n", 1)
    run_render(["run", "--", "manim"], runner)
    assert MISSING_EXECUTABLE in capsys.readouterr().out


@pytest.mark.parametrize("package", ["x", "standalone", "preview"])
def test_missing_sty_file_gets_the_add_fix(home, capsys, package):
    runner = FakeRunner(f"! LaTeX Error: File `{package}.sty' not found.\n\nType X to quit.\n", 1)
    run_render(["run", "--", "manim"], runner)
    out = capsys.readouterr().out
    assert f"compass render setup latex --add {package}" in out


def test_sty_fix_names_the_package_not_the_neighbour(home, capsys):
    runner = FakeRunner("! LaTeX Error: File `first.sty' not found.\nlater: File `second.sty' not found.\n", 1)
    run_render(["run", "--", "manim"], runner)
    out = capsys.readouterr().out
    assert "--add first" in out


def test_pkg_resources_error_gets_a_setuptools_fix(home, capsys):
    runner = FakeRunner("ModuleNotFoundError: No module named 'pkg_resources'\n", 1)
    run_render(["run", "--", "manimgl"], runner)
    assert "setuptools<81" in capsys.readouterr().out


def test_pyaudioop_error_gets_an_audioop_fix(home, capsys):
    runner = FakeRunner("ModuleNotFoundError: No module named 'pyaudioop'\n", 1)
    run_render(["run", "--", "manimgl"], runner)
    assert "audioop-lts" in capsys.readouterr().out


def test_two_luma_versions_get_the_one_install_fix(home, capsys):
    runner = FakeRunner("Error: luma.gl - multiple versions detected: 9.3.6 vs 9.4.3\n", 1)
    run_render(["run", "--", "node", "build.js"], runner)
    out = capsys.readouterr().out
    assert "luma.gl" in out and "separate install" in out


def test_output_with_no_known_cause_prints_no_cause_line(home, capsys):
    runner = FakeRunner("Segmentation fault\n", 1)
    run_render(["run", "--", "tool"], runner)
    assert "cause:" not in capsys.readouterr().out


def test_cause_shown_even_when_it_scrolled_out_of_the_tail(home, capsys):
    output = f"FileNotFoundError: {WIN_ERROR_2}\n" + number_lines(60)
    run_render(["run", "--", "manim"], FakeRunner(output, 1))
    out = capsys.readouterr().out
    assert MISSING_EXECUTABLE in out
    assert "line 60" in out and "FileNotFoundError" not in out.split("cause:")[0]


def test_trap_file_entries_are_complete_and_compile():
    traps = json.loads((CLI_DIR / "render_traps.json").read_text(encoding="utf-8"))
    assert len(traps) >= 5
    ids = set()
    for trap in traps:
        assert {"id", "pattern", "cause", "fix"} <= set(trap)
        assert trap["id"] not in ids
        ids.add(trap["id"])
        re.compile(trap["pattern"])
        assert trap["cause"].strip() and trap["fix"].strip()
        assert "\u2014" not in json.dumps(trap) and "\u2013" not in json.dumps(trap)


def test_a_missing_command_is_reported_as_a_missing_executable(home, capsys):
    code = run_render(["run", "--timeout", "30", "--", "compass-no-such-command-xyz"])
    out = capsys.readouterr().out
    assert code == 1
    assert MISSING_EXECUTABLE in out


# --- last lines ------------------------------------------------------------


def test_failure_prints_only_the_last_30_lines_and_returns_the_exit_code(home, capsys):
    code = run_render(["run", "--", "tool"], FakeRunner(number_lines(100), 3))
    out = capsys.readouterr().out
    assert code == 3
    assert "line 100" in out and "line 71" in out
    assert "line 70\n" not in out and "line 1\n" not in out
    assert "exit code: 3" in out


def test_carriage_return_separated_progress_counts_as_lines(home, capsys):
    progress = "\r".join(f"step {n}" for n in range(1, 41)) + "\n"
    run_render(["run", "--lines", "5", "--", "tool"], FakeRunner(progress, 1))
    out = capsys.readouterr().out
    assert "step 40" in out and "step 36" in out
    assert "step 35" not in out


def test_crlf_line_ends_count_once(home, capsys):
    text = "".join(f"row {n}\r\n" for n in range(1, 21))
    run_render(["run", "--lines", "4", "--", "tool"], FakeRunner(text, 1))
    out = capsys.readouterr().out
    assert "row 20" in out and "row 17" in out
    assert "row 16" not in out


def test_lines_flag_prints_exactly_that_many(home, capsys):
    run_render(["run", "--lines", "5", "--", "tool"], FakeRunner(number_lines(50), 1))
    shown = [ln for ln in capsys.readouterr().out.splitlines() if re.fullmatch(r"line \d+", ln)]
    assert shown == [f"line {n}" for n in range(46, 51)]


def test_short_output_is_printed_whole(home, capsys):
    run_render(["run", "--", "tool"], FakeRunner("only line\n", 1))
    assert "only line" in capsys.readouterr().out


def test_empty_output_still_reports_the_exit_code(home, capsys):
    code = run_render(["run", "--", "tool"], FakeRunner("", 4))
    assert code == 4
    assert "exit code: 4" in capsys.readouterr().out


# --- settings --------------------------------------------------------------


def test_defaults_are_300_seconds_and_30_lines(home, capsys):
    runner = FakeRunner(number_lines(60), 1)
    run_render(["run", "--", "tool"], runner)
    assert runner.calls[0][1] == 300
    shown = [ln for ln in capsys.readouterr().out.splitlines() if re.fullmatch(r"line \d+", ln)]
    assert len(shown) == 30


def test_render_json_changes_both_defaults(home, capsys):
    write_settings(home, {"timeout_seconds": 2, "last_lines": 4})
    runner = FakeRunner(number_lines(60), 1)
    run_render(["run", "--", "tool"], runner)
    assert runner.calls[0][1] == 2
    shown = [ln for ln in capsys.readouterr().out.splitlines() if re.fullmatch(r"line \d+", ln)]
    assert len(shown) == 4


def test_flags_win_over_render_json(home, capsys):
    write_settings(home, {"timeout_seconds": 2, "last_lines": 4})
    runner = FakeRunner(number_lines(60), 1)
    run_render(["run", "--timeout", "9", "--lines", "6", "--", "tool"], runner)
    assert runner.calls[0][1] == 9
    shown = [ln for ln in capsys.readouterr().out.splitlines() if re.fullmatch(r"line \d+", ln)]
    assert len(shown) == 6


def test_render_json_with_one_key_leaves_the_other_default(home):
    write_settings(home, {"timeout_seconds": 7})
    runner = FakeRunner("", 0)
    run_render(["run", "--", "tool"], runner)
    assert runner.calls[0][1] == 7
    assert renderlib.load_settings(home)["last_lines"] == 30


def test_equals_form_of_flags_is_accepted(home):
    runner = FakeRunner("", 0)
    run_render(["run", "--timeout=11", "--", "tool"], runner)
    assert runner.calls[0][1] == 11


@pytest.mark.parametrize(
    "payload",
    ["{not json", "[1, 2]", {"timeout_seconds": "soon", "last_lines": -3}, {"timeout_seconds": 0}, {"timeout_seconds": True}],
)
def test_unusable_render_json_falls_back_to_the_defaults(home, payload):
    write_settings(home, payload)
    settings = renderlib.load_settings(home)
    assert settings == {"timeout_seconds": 300, "last_lines": 30}


def test_command_after_the_separator_is_never_read_as_a_flag(home):
    runner = FakeRunner("", 0)
    run_render(["run", "--timeout", "5", "--", "tool", "--timeout", "99", "--lines", "1"], runner)
    argv, timeout = runner.calls[0]
    assert argv == ["tool", "--timeout", "99", "--lines", "1"]
    assert timeout == 5


@pytest.mark.parametrize(
    "args",
    [
        ["run", "--timeout", "0", "--", "tool"],
        ["run", "--timeout", "abc", "--", "tool"],
        ["run", "--lines", "-1", "--", "tool"],
        ["run", "--lines", "0", "--", "tool"],
        ["run", "--timeout"],
        ["run", "--bogus", "--", "tool"],
        ["run", "--timeout", "5"],
        ["run", "--"],
        ["run"],
    ],
)
def test_bad_invocations_exit_1_and_start_nothing(home, capsys, args):
    runner = FakeRunner("", 0)
    assert run_render(args, runner) == 1
    assert runner.calls == []
    assert capsys.readouterr().err.strip()


def test_no_subcommand_and_unknown_subcommand_exit_1(home, capsys):
    assert run_render([]) == 1
    assert run_render(["frobnicate"]) == 1
    assert "run" in capsys.readouterr().err


# --- exit codes ------------------------------------------------------------


def test_a_command_exiting_2_prints_2_and_returns_1(home, capsys):
    code = run_render(["run", "--", "tool"], FakeRunner("bad usage\n", 2))
    assert code == 1
    assert "exit code: 2" in capsys.readouterr().out


@pytest.mark.parametrize("status", [-9, -15, -1])
def test_a_signal_status_returns_1(home, capsys, status):
    code = run_render(["run", "--", "tool"], FakeRunner("killed\n", status))
    assert code == 1
    assert f"exit code: {status}" in capsys.readouterr().out


@pytest.mark.parametrize("status", [1, 3, 7, 255])
def test_other_nonzero_codes_come_back_unchanged(home, status):
    assert run_render(["run", "--", "tool"], FakeRunner("x\n", status)) == status


def test_real_failing_command_returns_its_code_and_tail(home, capsys):
    program = "print('about to fail'); raise SystemExit(5)"
    code = run_render(["run", "--", sys.executable, "-c", program])
    out = capsys.readouterr().out
    assert code == 5
    assert "about to fail" in out and "exit code: 5" in out


# --- success ---------------------------------------------------------------


def test_success_with_out_prints_the_file_and_its_size(home, tmp_path, capsys):
    target = tmp_path / "result.bin"
    program = f"open({str(target)!r}, 'wb').write(b'x' * 2048)"
    code = run_render(["run", "--out", str(target), "--", sys.executable, "-c", program])
    out = capsys.readouterr().out
    assert code == 0
    assert str(target) in out and "2048" in out


def test_success_names_only_the_out_file_not_the_command_output(home, tmp_path, capsys):
    target = tmp_path / "result.bin"
    program = f"print('chatter'); open({str(target)!r}, 'wb').write(b'abc')"
    run_render(["run", "--out", str(target), "--", sys.executable, "-c", program])
    assert "chatter" not in capsys.readouterr().out


def test_success_without_out_prints_ok_and_returns_0(home, capsys):
    code = run_render(["run", "--", "tool"], FakeRunner("whatever\n", 0))
    assert code == 0
    assert capsys.readouterr().out.strip()


def test_exit_0_without_the_promised_out_file_is_a_failure(home, tmp_path, capsys):
    target = tmp_path / "never-written.mp4"
    code = run_render(["run", "--out", str(target), "--", "tool"], FakeRunner("done\n", 0))
    captured = capsys.readouterr()
    assert code == 1
    assert "never-written.mp4" in captured.out + captured.err


def test_exit_0_with_an_empty_out_file_is_a_failure(home, tmp_path, capsys):
    target = tmp_path / "empty.mp4"
    target.write_bytes(b"")
    code = run_render(["run", "--out", str(target), "--", "tool"], FakeRunner("", 0))
    assert code == 1


# --- timeout ---------------------------------------------------------------


def test_timeout_ends_the_command_and_its_grandchild(home, tmp_path, capsys):
    pid_file = tmp_path / "grandchild.pid"
    program = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(120)\n"
    )
    started = time.time()
    code = run_render(["run", "--timeout", "3", "--", sys.executable, "-c", program])
    elapsed = time.time() - started
    out = capsys.readouterr().out
    assert code == 1
    assert "timed out after 3 seconds" in out
    assert elapsed < 60
    assert pid_file.is_file(), "the command never started its grandchild"
    pid = int(pid_file.read_text())
    deadline = time.time() + 10
    while is_pid_alive(pid) and time.time() < deadline:
        time.sleep(0.2)
    assert not is_pid_alive(pid)


def test_timeout_keeps_the_output_written_before_it(home):
    program = "import time; print('before the hang', flush=True); time.sleep(120)"
    result = renderlib.run_process([sys.executable, "-c", program], 2)
    assert result.timed_out
    assert "before the hang" in result.output


def test_timeout_report_includes_the_last_lines(home, capsys):
    run_render(["run", "--", "tool"], FakeRunner("compiling\nstuck here\n", -1, timed_out=True))
    out = capsys.readouterr().out
    assert "timed out after 300 seconds" in out
    assert "stuck here" in out


# --- registration and entry point -----------------------------------------


def test_render_is_registered_with_the_cli():
    names = [name for name, _ in maincli.COMMAND_SPECS]
    assert names.count("render") == 1
    assert "render" in maincli.VALID_COMMANDS


def test_render_help_exits_0():
    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "render", "--help"],
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0
    assert "render run" in done.stdout


def test_help_flags_after_the_separator_belong_to_the_command(home):
    runner = FakeRunner("", 0)
    assert run_render(["run", "--", "marp", "--help", "-h"], runner) == 0
    assert runner.calls[0][0] == ["marp", "--help", "-h"]


def test_help_before_the_separator_prints_usage_without_running(home, capsys):
    runner = FakeRunner("", 0)
    assert run_render(["run", "--help", "--", "marp"], runner) == 0
    assert runner.calls == []
    assert "render run" in capsys.readouterr().out


@pytest.mark.skipif(sys.platform != "win32", reason="a .cmd shim is a Windows file kind")
def test_a_cmd_shim_on_path_starts_by_its_bare_name(tmp_path, monkeypatch):
    shim_folder = tmp_path / "shims"
    shim_folder.mkdir()
    (shim_folder / "shimtool.cmd").write_text("@echo shim ran\r\n", encoding="utf-8")
    monkeypatch.setenv("PATH", str(shim_folder) + os.pathsep + os.environ["PATH"])
    result = renderlib.run_process(["shimtool"], 60)
    assert result.returncode == 0
    assert "shim ran" in result.output


def test_entry_point_reports_the_cause_line(home):
    env = dict(os.environ, COMPASS_HOME=str(home))
    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "render", "run", "--",
         sys.executable, "-c", f"raise FileNotFoundError({WIN_ERROR_2!r})"],
        capture_output=True, text=True, timeout=120, env=env,
    )
    assert done.returncode == 1
    assert MISSING_EXECUTABLE in done.stdout
