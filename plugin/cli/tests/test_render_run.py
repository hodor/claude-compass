"""Tests for `compassapi.render.run`: a build command runs with stdin closed
and a time limit, and a failure returns its last lines plus any known cause.

Contract pinned here:

- the command's stdin is closed (end of file at once), so a prompt cannot
  hang a build;
- the time limit defaults to 300 seconds and the failure output to the last
  30 lines; the `timeout` and `lines` arguments change them per call, and
  `meta/render.json` (`timeout_seconds`, `last_lines`) in the Compass system
  folder changes the defaults, with an argument still winning over it;
- a carriage return counts as a line end, so a progress bar cannot swallow the
  lines before it;
- a timeout ends the whole process tree, not only the child;
- exit 0 formats as the output file and its size; any other exit formats as
  the last lines, the command's exit code, and a result `code` that is that
  exit code, except that 2 and a negative status (a signal) become 1;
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

import renderlib  # noqa: E402
from compassapi import render  # noqa: E402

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


def show(result):
    return render.format(result)


def number_lines(count, prefix="line"):
    return "\n".join(f"{prefix} {n}" for n in range(1, count + 1)) + "\n"


def shown_numbered(text):
    return [ln for ln in text.splitlines() if re.fullmatch(r"line \d+", ln)]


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


def test_win_error_2_traceback_gets_the_missing_executable_line(home):
    runner = FakeRunner(f"Traceback (most recent call last):\nFileNotFoundError: {WIN_ERROR_2}\n", 1)
    result = render.run(["manim", "scene.py"], runner=runner)
    assert result.code == 1
    assert MISSING_EXECUTABLE in show(result)


def test_posix_errno_2_gets_the_missing_executable_line(home):
    runner = FakeRunner("FileNotFoundError: [Errno 2] No such file or directory: 'latex'\n", 1)
    assert MISSING_EXECUTABLE in show(render.run(["manim"], runner=runner))


@pytest.mark.parametrize("package", ["x", "standalone", "preview"])
def test_missing_sty_file_gets_the_add_fix(home, package):
    runner = FakeRunner(f"! LaTeX Error: File `{package}.sty' not found.\n\nType X to quit.\n", 1)
    text = show(render.run(["manim"], runner=runner))
    assert f"render.setup_latex(add=['{package}'])" in text
    assert "from compassapi import render" in text


def test_sty_fix_names_the_package_not_the_neighbour(home):
    runner = FakeRunner("! LaTeX Error: File `first.sty' not found.\nlater: File `second.sty' not found.\n", 1)
    result = render.run(["manim"], runner=runner)
    fixes = [fix for _, _, fix in result.causes]
    assert len(fixes) == 1
    assert "add=['first']" in fixes[0] and "second" not in fixes[0]


def test_missing_executable_fix_names_the_latex_setup_call(home):
    runner = FakeRunner(f"FileNotFoundError: {WIN_ERROR_2}\n", 1)
    assert "render.setup_latex()" in show(render.run(["manim"], runner=runner))


def test_no_trap_text_names_a_render_command_that_is_not_registered():
    text = (CLI_DIR / "render_traps.json").read_text(encoding="utf-8")
    assert "compass render" not in text


def test_pkg_resources_error_gets_a_setuptools_fix(home):
    runner = FakeRunner("ModuleNotFoundError: No module named 'pkg_resources'\n", 1)
    assert "setuptools<81" in show(render.run(["manimgl"], runner=runner))


def test_pyaudioop_error_gets_an_audioop_fix(home):
    runner = FakeRunner("ModuleNotFoundError: No module named 'pyaudioop'\n", 1)
    assert "audioop-lts" in show(render.run(["manimgl"], runner=runner))


def test_two_luma_versions_get_the_one_install_fix(home):
    runner = FakeRunner("Error: luma.gl - multiple versions detected: 9.3.6 vs 9.4.3\n", 1)
    text = show(render.run(["node", "build.js"], runner=runner))
    assert "luma.gl" in text and "separate install" in text


def test_output_with_no_known_cause_prints_no_cause_line(home):
    result = render.run(["tool"], runner=FakeRunner("Segmentation fault\n", 1))
    assert result.causes == []
    assert "cause:" not in show(result)


def test_cause_shown_even_when_it_scrolled_out_of_the_tail(home):
    output = f"FileNotFoundError: {WIN_ERROR_2}\n" + number_lines(60)
    text = show(render.run(["manim"], runner=FakeRunner(output, 1)))
    assert MISSING_EXECUTABLE in text
    assert "line 60" in text and "FileNotFoundError" not in text.split("cause:")[0]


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


def test_a_missing_command_is_reported_as_a_missing_executable(home):
    result = render.run(["compass-no-such-command-xyz"], timeout=30)
    assert result.code == 1
    assert MISSING_EXECUTABLE in show(result)


# --- last lines ------------------------------------------------------------


def test_failure_keeps_only_the_last_30_lines_and_returns_the_exit_code(home):
    result = render.run(["tool"], runner=FakeRunner(number_lines(100), 3))
    text = show(result)
    assert result.code == 3 and result.status == 3
    assert "line 100" in text and "line 71" in text
    assert "line 70\n" not in text and "line 1\n" not in text
    assert "exit code: 3" in text


def test_carriage_return_separated_progress_counts_as_lines(home):
    progress = "\r".join(f"step {n}" for n in range(1, 41)) + "\n"
    text = show(render.run(["tool"], lines=5, runner=FakeRunner(progress, 1)))
    assert "step 40" in text and "step 36" in text
    assert "step 35" not in text


def test_crlf_line_ends_count_once(home):
    text_in = "".join(f"row {n}\r\n" for n in range(1, 21))
    text = show(render.run(["tool"], lines=4, runner=FakeRunner(text_in, 1)))
    assert "row 20" in text and "row 17" in text
    assert "row 16" not in text


def test_lines_argument_keeps_exactly_that_many(home):
    result = render.run(["tool"], lines=5, runner=FakeRunner(number_lines(50), 1))
    assert shown_numbered(show(result)) == [f"line {n}" for n in range(46, 51)]
    assert result.tail == [f"line {n}" for n in range(46, 51)]


def test_short_output_is_printed_whole(home):
    assert "only line" in show(render.run(["tool"], runner=FakeRunner("only line\n", 1)))


def test_empty_output_still_reports_the_exit_code(home):
    result = render.run(["tool"], runner=FakeRunner("", 4))
    assert result.code == 4
    assert "exit code: 4" in show(result)


def test_the_result_keeps_the_whole_output(home):
    result = render.run(["tool"], runner=FakeRunner(number_lines(100), 1))
    assert "line 1\n" in result.output and len(result.tail) == 30


# --- settings --------------------------------------------------------------


def test_defaults_are_300_seconds_and_30_lines(home):
    runner = FakeRunner(number_lines(60), 1)
    result = render.run(["tool"], runner=runner)
    assert runner.calls[0][1] == 300
    assert len(shown_numbered(show(result))) == 30


def test_render_json_changes_both_defaults(home):
    write_settings(home, {"timeout_seconds": 2, "last_lines": 4})
    runner = FakeRunner(number_lines(60), 1)
    result = render.run(["tool"], runner=runner)
    assert runner.calls[0][1] == 2
    assert len(shown_numbered(show(result))) == 4


def test_arguments_win_over_render_json(home):
    write_settings(home, {"timeout_seconds": 2, "last_lines": 4})
    runner = FakeRunner(number_lines(60), 1)
    result = render.run(["tool"], timeout=9, lines=6, runner=runner)
    assert runner.calls[0][1] == 9
    assert len(shown_numbered(show(result))) == 6


def test_render_json_with_one_key_leaves_the_other_default(home):
    write_settings(home, {"timeout_seconds": 7})
    runner = FakeRunner("", 0)
    render.run(["tool"], runner=runner)
    assert runner.calls[0][1] == 7
    assert renderlib.load_settings(home)["last_lines"] == 30


@pytest.mark.parametrize(
    "payload",
    ["{not json", "[1, 2]", {"timeout_seconds": "soon", "last_lines": -3}, {"timeout_seconds": 0}, {"timeout_seconds": True}],
)
def test_unusable_render_json_falls_back_to_the_defaults(home, payload):
    write_settings(home, payload)
    assert renderlib.load_settings(home) == {"timeout_seconds": 300, "last_lines": 30}


def test_command_elements_are_passed_through_untouched(home):
    runner = FakeRunner("", 0)
    render.run(["tool", "--timeout", "99", "--lines", "1", "--help", "-h"], timeout=5, runner=runner)
    argv, timeout = runner.calls[0]
    assert argv == ["tool", "--timeout", "99", "--lines", "1", "--help", "-h"]
    assert timeout == 5


@pytest.mark.parametrize(
    "options",
    [{"timeout": 0}, {"timeout": -5}, {"timeout": "abc"}, {"timeout": True}, {"timeout": 1.5},
     {"lines": 0}, {"lines": -1}, {"lines": "3"}],
)
def test_bad_numbers_raise_and_start_nothing(home, options):
    runner = FakeRunner("", 0)
    with pytest.raises(ValueError):
        render.run(["tool"], runner=runner, **options)
    assert runner.calls == []


@pytest.mark.parametrize("command", [[], (), "", "python -c 1", b"tool"])
def test_an_empty_or_text_command_raises_and_starts_nothing(home, command):
    runner = FakeRunner("", 0)
    with pytest.raises(ValueError):
        render.run(command, runner=runner)
    assert runner.calls == []


# --- exit codes ------------------------------------------------------------


def test_a_command_exiting_2_prints_2_and_returns_1(home):
    result = render.run(["tool"], runner=FakeRunner("bad usage\n", 2))
    assert result.code == 1 and result.status == 2
    assert "exit code: 2" in show(result)


@pytest.mark.parametrize("status", [-9, -15, -1])
def test_a_signal_status_returns_1(home, status):
    result = render.run(["tool"], runner=FakeRunner("killed\n", status))
    assert result.code == 1
    assert f"exit code: {status}" in show(result)


@pytest.mark.parametrize("status", [1, 3, 7, 255])
def test_other_nonzero_codes_come_back_unchanged(home, status):
    assert render.run(["tool"], runner=FakeRunner("x\n", status)).code == status


def test_real_failing_command_returns_its_code_and_tail(home):
    program = "print('about to fail'); raise SystemExit(5)"
    result = render.run([sys.executable, "-c", program])
    text = show(result)
    assert result.code == 5
    assert "about to fail" in text and "exit code: 5" in text


# --- success ---------------------------------------------------------------


def test_success_with_out_prints_the_file_and_its_size(home, tmp_path):
    target = tmp_path / "result.bin"
    program = f"open({str(target)!r}, 'wb').write(b'x' * 2048)"
    result = render.run([sys.executable, "-c", program], out=str(target))
    text = show(result)
    assert result.code == 0 and result.size == 2048
    assert str(target) in text and "2048" in text


def test_success_names_only_the_out_file_not_the_command_output(home, tmp_path):
    target = tmp_path / "result.bin"
    program = f"print('chatter'); open({str(target)!r}, 'wb').write(b'abc')"
    result = render.run([sys.executable, "-c", program], out=str(target))
    assert "chatter" not in show(result)


def test_success_without_out_prints_ok_and_returns_0(home):
    result = render.run(["tool"], runner=FakeRunner("whatever\n", 0))
    assert result.code == 0
    assert show(result) == "ok\n"


def test_exit_0_without_the_promised_out_file_is_a_failure(home, tmp_path):
    target = tmp_path / "never-written.mp4"
    result = render.run(["tool"], out=str(target), runner=FakeRunner("done\n", 0))
    assert result.code == 1
    assert "never-written.mp4" in show(result)


def test_exit_0_with_an_empty_out_file_is_a_failure(home, tmp_path):
    target = tmp_path / "empty.mp4"
    target.write_bytes(b"")
    result = render.run(["tool"], out=str(target), runner=FakeRunner("", 0))
    assert result.code == 1
    assert "empty" in show(result)


# --- timeout ---------------------------------------------------------------


def test_timeout_ends_the_command_and_its_grandchild(home, tmp_path):
    pid_file = tmp_path / "grandchild.pid"
    program = (
        "import subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
        f"open({str(pid_file)!r}, 'w').write(str(child.pid))\n"
        "time.sleep(120)\n"
    )
    started = time.time()
    result = render.run([sys.executable, "-c", program], timeout=3)
    elapsed = time.time() - started
    assert result.code == 1 and result.timed_out
    assert "timed out after 3 seconds" in show(result)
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


def test_timeout_report_includes_the_last_lines(home):
    text = show(render.run(["tool"], runner=FakeRunner("compiling\nstuck here\n", -1, timed_out=True)))
    assert "timed out after 300 seconds" in text
    assert "stuck here" in text and "exit code" not in text


def test_a_timeout_with_exit_status_zero_still_fails(home):
    result = render.run(["tool"], runner=FakeRunner("slow\n", 0, timed_out=True))
    assert result.code == 1 and result.timed_out


# --- the compassapi module and the launcher --------------------------------


def test_render_is_a_compassapi_module_and_not_a_registered_command():
    import maincli

    assert "render" not in [name for name, _ in maincli.COMMAND_SPECS]
    assert not (CLI_DIR / "commands" / "render.py").exists()


def test_code_list_names_the_render_module():
    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "code", "--list"],
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode == 0, done.stderr
    assert any(line.split()[0] == "render" for line in done.stdout.splitlines())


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
    script = (
        "import sys\n"
        "from compassapi import render\n"
        f"result = render.run([sys.executable, '-c', {f'raise FileNotFoundError({WIN_ERROR_2!r})'!r}])\n"
        "sys.stdout.write(render.format(result))\n"
        "sys.exit(result.code)\n"
    )
    env = dict(os.environ, COMPASS_HOME=str(home))
    done = subprocess.run(
        [sys.executable, str(LAUNCHER), "code", "-c", script],
        capture_output=True, text=True, timeout=120, env=env,
    )
    assert done.returncode == 1, done.stderr
    assert MISSING_EXECUTABLE in done.stdout
