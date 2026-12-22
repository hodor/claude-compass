"""Tests for the wake probe plugin: `probe.py` and the three JSON files that load it.

What the tests pin
- The monitor prints exactly one line per new trigger file and nothing at its start;
  the rewake hook exits 2 with its message on stderr and only for its own kind.
- A logging hook keeps the whole stdin as one JSON line, prints nothing, keeps a line
  for input that is not JSON, and its lines survive concurrent writers.
- A byte lock held by one process is seen held from a second process and free after
  the holder is killed; a survivor's heartbeat stops with the process.
- The process lookup, the liveness check and the verdict read the log and the process
  table as documented, including a trigger that arrives mid-turn and a session that
  ends before any turn.
- The command strings in the three JSON files, run as written through Git Bash,
  behave as the script's own tests do.

Every test works in scratch folders and starts no window.
"""

import json
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

PLUGIN = Path(__file__).resolve().parent.parent
PROBE = PLUGIN / "probe.py"
TEXT = {"text": True, "encoding": "utf-8", "errors": "replace"}
sys.path.insert(0, str(PLUGIN))

import probe  # noqa: E402
import runtmp  # noqa: E402


@pytest.fixture
def state(tmp_path, monkeypatch):
    folder = tmp_path / "state"
    monkeypatch.setenv("WAKE_PROBE_DIR", str(folder))
    monkeypatch.setenv("COMPASS_NO_LAUNCH", "1")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    return folder


def run(args, stdin=None, timeout=60):
    return subprocess.run(
        [sys.executable, str(PROBE)] + list(args),
        input=stdin,
        capture_output=True,
        **TEXT,
        timeout=timeout,
    )


STARTED = []


@pytest.fixture(autouse=True)
def end_started_processes():
    """End every process a test listed in `STARTED`, whether it passed or not."""
    yield
    runtmp.end_trees(*STARTED)
    STARTED.clear()


def spawn(args):
    process = subprocess.Popen(
        [sys.executable, str(PROBE)] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        **TEXT,
    )
    STARTED.append(process)
    return process


def wait_for(check, timeout=20.0, step=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = check()
        if value:
            return value
        time.sleep(step)
    raise AssertionError("condition not met within %.0f s" % timeout)


def log_rows(state_dir):
    return probe.read_log(str(Path(state_dir) / probe.LOG_NAME))


def has_phase(state_dir, source, phase):
    return any(r.get("source") == source and r.get("phase") == phase for r in log_rows(state_dir))


def make_files(state_dir, names):
    folder = Path(state_dir) / probe.TRIGGER_DIR
    folder.mkdir(parents=True, exist_ok=True)
    for name in names:
        (folder / name).write_text("{}", encoding="utf-8")


# ---------------------------------------------------------------- monitor


def test_monitor_prints_exactly_one_line_per_new_trigger(state):
    make_files(state, ["monitor-0-old"])
    proc = spawn(["monitor", "--poll", "0.05", "--max-seconds", "30"])
    wait_for(lambda: has_phase(state, "monitor", "start"))
    make_files(state, ["monitor-1-a", "monitor-2-b", "monitor-3-c"])
    wait_for(lambda: sum(r.get("phase") == "emit" for r in log_rows(state)) == 3)
    time.sleep(0.4)
    proc.kill()
    out, _ = proc.communicate(timeout=20)
    lines = out.splitlines()
    assert len(lines) == 3
    assert [line.split()[-1] for line in lines] == ["monitor-1-a", "monitor-2-b", "monitor-3-c"]
    assert "monitor-0-old" not in out


def test_monitor_prints_nothing_at_start_and_ignores_other_kinds_and_partial_files(state):
    proc = spawn(["monitor", "--poll", "0.05", "--max-seconds", "1.5"])
    wait_for(lambda: has_phase(state, "monitor", "start"))
    make_files(state, ["rewake-1-x", "monitor-2-y.tmp", "other-3-z"])
    out, _ = proc.communicate(timeout=30)
    assert out == ""
    assert proc.returncode == 0


def test_monitor_does_not_repeat_a_line_after_the_file_is_rewritten(state):
    proc = spawn(["monitor", "--poll", "0.05", "--max-seconds", "30"])
    wait_for(lambda: has_phase(state, "monitor", "start"))
    make_files(state, ["monitor-1-a"])
    wait_for(lambda: any(r.get("phase") == "emit" for r in log_rows(state)))
    make_files(state, ["monitor-1-a"])
    time.sleep(0.5)
    proc.kill()
    out, _ = proc.communicate(timeout=20)
    assert out.count("monitor-1-a") == 1


def test_trigger_command_creates_a_file_the_monitor_prints(state):
    proc = spawn(["monitor", "--poll", "0.05", "--max-seconds", "30"])
    wait_for(lambda: has_phase(state, "monitor", "start"))
    made = run(["trigger", "monitor"]).stdout.strip()
    assert made.startswith("monitor-")
    wait_for(lambda: any(r.get("phase") == "emit" for r in log_rows(state)))
    proc.kill()
    out, _ = proc.communicate(timeout=20)
    assert out.splitlines() == ["wake-probe monitor: trigger %s" % made]
    assert not list((state / probe.TRIGGER_DIR).glob("*.tmp"))


# ---------------------------------------------------------------- rewake


def test_rewake_exits_two_with_its_message_on_stderr_only(state):
    proc = spawn(["rewake", "--poll", "0.05", "--max-seconds", "30"])
    wait_for(lambda: has_phase(state, "rewake", "start"))
    made = run(["trigger", "rewake"]).stdout.strip()
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 2
    assert made in err
    assert out == ""
    assert has_phase(state, "rewake", "fire")


def test_rewake_ignores_old_files_and_the_monitor_kind_then_times_out_clean(state):
    make_files(state, ["rewake-0-old"])
    proc = spawn(["rewake", "--poll", "0.05", "--max-seconds", "1.5"])
    wait_for(lambda: has_phase(state, "rewake", "start"))
    make_files(state, ["monitor-1-a"])
    out, err = proc.communicate(timeout=30)
    assert proc.returncode == 0
    assert out == "" and err == ""
    assert has_phase(state, "rewake", "end")
    assert not has_phase(state, "rewake", "fire")


# ---------------------------------------------------------------- logging hooks


STOP_INPUT = {
    "session_id": "abc123",
    "hook_event_name": "Stop",
    "stop_hook_active": False,
    "last_assistant_message": "done \u2713",
    "background_tasks": [
        {"id": "t1", "type": "shell", "status": "running", "command": "compass review --wait R-1"}
    ],
    "session_crons": [],
}


def test_log_hook_keeps_the_whole_input_as_one_json_line_and_prints_nothing(state):
    done = run(["log", "Stop"], stdin=json.dumps(STOP_INPUT))
    assert done.returncode == 0
    assert done.stdout == "" and done.stderr == ""
    rows = log_rows(state)
    assert len(rows) == 1
    assert rows[0]["source"] == "hook" and rows[0]["event"] == "Stop"
    assert rows[0]["input"] == STOP_INPUT
    assert rows[0]["input"]["background_tasks"][0]["command"] == "compass review --wait R-1"


def test_log_hook_keeps_a_line_for_input_that_is_not_json(state):
    run(["log", "SessionStart"], stdin="{broken")
    run(["log", "SessionStart"], stdin="")
    rows = log_rows(state)
    assert [r["input"] for r in rows] == [None, None]
    assert rows[0]["raw"] == "{broken"
    assert rows[1]["raw"] == ""
    assert all("unparsed" not in r for r in rows)


def test_log_hook_keeps_a_large_input_whole(state):
    big = dict(STOP_INPUT, last_assistant_message="x" * 200000)
    run(["log", "Stop"], stdin=json.dumps(big))
    assert log_rows(state)[0]["input"]["last_assistant_message"] == "x" * 200000


def test_concurrent_hooks_never_break_a_line(state):
    procs = []
    for number in range(8):
        payload = json.dumps({"n": number, "pad": "y" * 3000})
        for _ in range(15):
            procs.append(
                subprocess.Popen(
                    [sys.executable, str(PROBE), "log", "Stop"],
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    **TEXT,
                )
            )
            STARTED.append(procs[-1])
            procs[-1].stdin.write(payload)
            procs[-1].stdin.close()
    for proc in procs:
        proc.wait(timeout=120)
        proc.stdout.close()
        proc.stderr.close()
    rows = log_rows(state)
    assert len(rows) == 120
    assert all("unparsed" not in r for r in rows)
    assert sorted(r["input"]["n"] for r in rows) == sorted(n for n in range(8) for _ in range(15))


# ---------------------------------------------------------------- lock


def test_lock_held_by_probe_is_seen_by_a_second_process_and_freed_when_killed(tmp_path):
    path = tmp_path / "wait.lock"
    holder = spawn(["lock", "hold", str(path)])
    try:
        assert holder.stdout.readline().strip() == "held"
        seen = run(["lock", "check", str(path)])
        assert seen.stdout.strip() == "held"
        assert seen.returncode == probe.EXIT_HELD
        second = run(["lock", "hold", str(path), "--seconds", "1"])
        assert second.stdout.strip() == "busy"
        assert second.returncode == 1
    finally:
        holder.kill()
        holder.communicate(timeout=20)
    freed = run(["lock", "check", str(path)])
    assert freed.stdout.strip() == "free"
    assert freed.returncode == probe.EXIT_FREE


def test_lock_that_nobody_holds_is_free_and_taking_it_does_not_keep_it(tmp_path):
    path = tmp_path / "never.lock"
    assert run(["lock", "check", str(path)]).stdout.strip() == "free"
    assert run(["lock", "check", str(path)]).stdout.strip() == "free"


def test_lock_ends_when_the_holder_ends_on_its_own(tmp_path):
    path = tmp_path / "timed.lock"
    holder = spawn(["lock", "hold", str(path), "--seconds", "1"])
    assert holder.stdout.readline().strip() == "held"
    holder.communicate(timeout=30)
    assert run(["lock", "check", str(path)]).stdout.strip() == "free"


# ---------------------------------------------------------------- survivor


def test_survivor_heartbeat_arrives_while_the_process_runs(state):
    assert run(["survive-check"]).stdout.startswith("no-heartbeat in ")
    proc = spawn(["survivor", "--interval", "0.1"])
    try:
        wait_for(
            lambda: (state / probe.SURVIVOR_NAME).exists()
            and (state / probe.SURVIVOR_NAME).read_text().count("\n") >= 3
        )
        alive = run(["survive-check", "--within", "5"])
        assert alive.stdout.startswith("alive") and alive.returncode == 0
    finally:
        proc.kill()
        proc.communicate(timeout=20)
    beats = [json.loads(t) for t in (state / probe.SURVIVOR_NAME).read_text().splitlines()]
    assert [b["n"] for b in beats] == list(range(1, len(beats) + 1))
    assert all(b["pid"] == proc.pid for b in beats)


def test_survive_check_says_stopped_once_the_last_heartbeat_is_older_than_the_window(state, capsys):
    state.mkdir(parents=True, exist_ok=True)
    now = time.time()
    beats = [{"ts": now - 10.0, "pid": 1, "ppid": 0, "n": 1}, {"ts": now - 2.0, "pid": 1, "ppid": 0, "n": 2}]
    (state / probe.SURVIVOR_NAME).write_text("".join(json.dumps(b) + "\n" for b in beats), encoding="utf-8")
    assert probe.run_survive_check(0.5) == 1
    assert capsys.readouterr().out.startswith("stopped")
    assert probe.run_survive_check(5.0) == 0
    assert capsys.readouterr().out.startswith("alive")


# ---------------------------------------------------------------- process lookup


def test_pid_alive_is_true_for_a_live_process_and_false_after_it_ends():
    assert probe.pid_alive(os.getpid()) is True
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    STARTED.append(child)
    child.wait(timeout=30)
    assert probe.pid_alive(child.pid) is False


def test_pid_alive_does_not_end_the_process_it_asks_about():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        for _ in range(3):
            assert probe.pid_alive(child.pid) is True
        assert child.poll() is None
    finally:
        child.kill()
        child.wait(timeout=20)


def test_whoami_chain_starts_at_the_probe_and_reaches_this_test_process(state):
    done = run(["whoami", "--no-agents"])
    result = json.loads(done.stdout)
    assert result["chain"][0]["pid"] != os.getpid()
    assert os.getpid() in [item["pid"] for item in result["chain"]]
    assert result["agents_pid"] is None and result["agents_error"] == "not asked"
    assert result["agree"] is False


def test_walk_picks_the_nearest_claude_ancestor_and_skips_the_process_itself():
    chain = [
        {"pid": 10, "name": "python.exe"},
        {"pid": 9, "name": "bash.exe"},
        {"pid": 8, "name": "Claude.exe"},
        {"pid": 7, "name": "claude.exe"},
    ]
    assert probe.walk_for_claude(chain)["pid"] == 8
    own = [{"pid": 10, "name": "claude-probe.py"}, {"pid": 9, "name": "bash.exe"}]
    assert probe.walk_for_claude(own) is None


def test_ancestor_chain_stops_at_a_loop_and_at_a_missing_parent():
    table = {1: (2, "a"), 2: (3, "b"), 3: (2, "c")}
    assert [i["pid"] for i in probe.ancestor_chain(table, 1)] == [1, 2, 3]
    assert [i["pid"] for i in probe.ancestor_chain({5: (99, "x")}, 5)] == [5]
    assert probe.ancestor_chain({}, 5) == []


def test_agents_row_matches_the_session_and_reports_why_it_cannot(monkeypatch):
    rows = [{"sessionId": "other", "pid": 1}, {"sessionId": "mine", "pid": 42, "status": "idle"}]

    def answering(stdout, code=0):
        def runner(cmd, **_):
            return subprocess.CompletedProcess(cmd, code, stdout=stdout, stderr="")

        return runner

    runner = answering(json.dumps(rows))
    monkeypatch.setattr(shutil, "which", lambda _: "claude")
    assert probe.agents_row("mine", runner)["pid"] == 42
    assert "no row" in probe.agents_row("absent", runner)["error"]
    assert "not JSON" in probe.agents_row("mine", answering("oops", 1))["error"]
    assert "no row" in probe.agents_row("mine", answering("{}"))["error"]
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert probe.agents_row("mine", runner)["error"] == "claude not on PATH"


# ---------------------------------------------------------------- verdict


def make_row(ts, source, line, **fields):
    return dict({"ts": ts, "source": source, "line": line}, **fields)


def test_verdict_tells_a_wake_from_a_human_prompt_and_from_no_turn():
    rows = [
        make_row(100, "hook", 1, event="Stop", input={"background_tasks": []}),
        make_row(400, "trigger", 2, kind="monitor", name="monitor-1"),
        make_row(400.5, "monitor", 3, phase="emit", name="monitor-1"),
        make_row(402, "hook", 4, event="Stop", input={"background_tasks": [{"id": "x"}]}),
        make_row(900, "trigger", 5, kind="rewake", name="rewake-2"),
        make_row(901, "rewake", 6, phase="fire", name="rewake-2"),
        make_row(950, "hook", 7, event="UserPromptSubmit"),
        make_row(960, "hook", 8, event="Stop"),
        make_row(2000, "trigger", 9, kind="monitor", name="monitor-3"),
    ]
    first, second, third = probe.verdicts(rows)
    assert (first["turn"], first["turn_line"], first["emitted_line"]) == ("woke", 4, 3)
    assert first["idle_seconds"] == 300.0
    assert first["background_tasks_at_stop"] == [{"id": "x"}]
    assert (second["turn"], second["turn_event"], second["emitted"]) == (
        "human-prompted",
        "UserPromptSubmit",
        True,
    )
    assert second["idle_seconds"] == 498.0
    assert (third["turn"], third["emitted"], third["turn_line"]) == ("no-turn", False, None)


def test_verdict_without_an_earlier_stop_has_no_idle_time():
    rows = [make_row(5, "trigger", 1, kind="monitor", name="m")]
    assert probe.verdicts(rows)[0]["idle_seconds"] is None


def test_verdict_command_prints_one_line_per_trigger_from_the_real_log(state):
    run(["log", "Stop"], stdin=json.dumps(STOP_INPUT))
    run(["trigger", "monitor"])
    run(["log", "Stop"], stdin=json.dumps(STOP_INPUT))
    lines = run(["verdict"]).stdout.strip().splitlines()
    assert len(lines) == 1 and "turn=woke" in lines[0]
    assert json.loads(run(["verdict", "--json"]).stdout)[0]["turn"] == "woke"


def test_verdict_command_says_when_there_is_no_trigger(state):
    assert run(["verdict"]).stdout.startswith("no trigger in")


def test_state_dir_follows_the_override_then_the_project_then_the_working_folder(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("WAKE_PROBE_DIR", str(tmp_path / "a"))
    assert probe.state_dir() == str(tmp_path / "a")
    monkeypatch.delenv("WAKE_PROBE_DIR")
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path / "p"))
    assert probe.state_dir() == str(tmp_path / "p" / ".wake-probe")
    monkeypatch.delenv("CLAUDE_PROJECT_DIR")
    monkeypatch.chdir(tmp_path)
    assert probe.state_dir() == str(tmp_path / ".wake-probe")


# ---------------------------------------------------------------- plugin files


def load(relative):
    return json.loads((PLUGIN / relative).read_text(encoding="utf-8"))


def hook_commands(event):
    return [h for entry in load("hooks/hooks.json")["hooks"][event] for h in entry["hooks"]]


def git_bash():
    candidates = [os.environ.get("CLAUDE_CODE_GIT_BASH_PATH")]
    git = shutil.which("git")
    if git:
        root = Path(git).resolve().parent.parent
        candidates += [str(root / "bin" / "bash.exe"), str(root / "bin" / "bash")]
    candidates.append(shutil.which("bash"))
    for path in candidates:
        if path and Path(path).exists() and "system32" not in path.lower():
            return path
    return None


def in_thread(job):
    """Run `job()` in a thread; the result lands in `box["done"]` after the join."""
    box = {}
    thread = threading.Thread(target=lambda: box.update(done=job()))
    thread.start()
    return thread, box


def shell_run(command, env, stdin=None, timeout=60):
    bash = git_bash()
    if not bash:
        pytest.skip("no bash to run the plugin's command strings")
    text = command.replace("${CLAUDE_PLUGIN_ROOT}", PLUGIN.as_posix())
    return subprocess.run(
        [bash, "-c", text], input=stdin, capture_output=True, **TEXT, timeout=timeout, env=env
    )


@pytest.fixture
def shell_env(state):
    assert os.environ["WAKE_PROBE_DIR"] == str(state)
    return dict(os.environ)


def test_manifest_names_the_plugin_and_the_default_component_files_exist():
    manifest = load(".claude-plugin/plugin.json")
    assert manifest["name"] == "wake-probe"
    assert "monitors" not in manifest and "hooks" not in manifest
    assert (PLUGIN / "monitors" / "monitors.json").is_file()
    assert (PLUGIN / "hooks" / "hooks.json").is_file()


def test_hooks_json_logs_the_four_events_and_wakes_from_session_start():
    hooks = load("hooks/hooks.json")["hooks"]
    assert set(hooks) == {"SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"}
    for event in hooks:
        logged = [h for h in hook_commands(event) if " log %s;" % event in h["command"]]
        assert len(logged) == 1, event
        assert not logged[0].get("asyncRewake") and not logged[0].get("async")
    rewake = [h for h in hook_commands("SessionStart") if h.get("asyncRewake")]
    assert len(rewake) == 1
    assert rewake[0]["timeout"] >= 3600
    assert " rewake;" in rewake[0]["command"]


def test_every_command_string_reaches_the_script_through_the_plugin_root():
    commands = [h["command"] for ev in load("hooks/hooks.json")["hooks"] for h in hook_commands(ev)]
    commands += [m["command"] for m in load("monitors/monitors.json")]
    for command in commands:
        assert command.count('"${CLAUDE_PLUGIN_ROOT}/probe.py"') == 2
        assert "python3" in command and "python " in command


def test_monitors_json_entries_have_exactly_the_documented_fields():
    monitors = load("monitors/monitors.json")
    assert isinstance(monitors, list) and len(monitors) == 1
    assert set(monitors[0]) == {"name", "command", "description"}
    assert " monitor;" in monitors[0]["command"]


@pytest.mark.parametrize("event", ["SessionStart", "UserPromptSubmit", "Stop", "SessionEnd"])
def test_logging_hook_string_run_through_a_shell_writes_one_json_line(event, state, shell_env):
    command = next(h["command"] for h in hook_commands(event) if " log %s;" % event in h["command"])
    done = shell_run(command, shell_env, stdin=json.dumps({"hook_event_name": event, "k": [1]}))
    assert done.returncode == 0
    assert done.stdout == ""
    rows = log_rows(state)
    assert len(rows) == 1 and rows[0]["event"] == event
    assert rows[0]["input"] == {"hook_event_name": event, "k": [1]}


def test_monitor_string_run_through_a_shell_prints_one_line_per_trigger(state, shell_env):
    command = load("monitors/monitors.json")[0]["command"]
    bounded = command.replace(" monitor;", " monitor --poll 0.05 --max-seconds 6;")
    assert bounded.count("--max-seconds") == 2

    thread, box = in_thread(lambda: shell_run(bounded, shell_env))
    wait_for(lambda: has_phase(state, "monitor", "start"))
    made = [run(["trigger", "monitor"]).stdout.strip() for _ in range(2)]
    thread.join(timeout=60)
    assert box["done"].returncode == 0
    assert [text.split()[-1] for text in box["done"].stdout.splitlines()] == made


def test_rewake_string_run_through_a_shell_exits_two_on_a_rewake_trigger(state, shell_env):
    rewake = next(h for h in hook_commands("SessionStart") if h.get("asyncRewake"))
    bounded = rewake["command"].replace(" rewake;", " rewake --poll 0.05 --max-seconds 20;")
    assert bounded.count("--max-seconds") == 2

    thread, box = in_thread(lambda: shell_run(bounded, shell_env))
    wait_for(lambda: has_phase(state, "rewake", "start"))
    made = run(["trigger", "rewake"]).stdout.strip()
    thread.join(timeout=60)
    assert box["done"].returncode == 2
    assert made in box["done"].stderr
    assert box["done"].stdout == ""


@pytest.mark.skipif(shutil.which("claude") is None, reason="claude is not installed")
def test_claude_plugin_validate_accepts_the_plugin():
    env = dict(os.environ, COMPASS_NO_LAUNCH="1")
    done = subprocess.run(
        [shutil.which("claude"), "plugin", "validate", str(PLUGIN)],
        capture_output=True,
        **TEXT,
        timeout=180,
        env=env,
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "Validation passed" in done.stdout


# ---------------------------------------------------------------- verdict and report details


def stop_in(session, line, ts):
    return make_row(ts, "hook", line, event="Stop", input={"session_id": session})


def test_verdict_reports_not_idle_for_a_trigger_that_arrives_mid_turn():
    rows = [
        stop_in("a", 1, 100),
        make_row(200, "hook", 2, event="UserPromptSubmit", input={"session_id": "a"}),
        make_row(250, "trigger", 3, kind="monitor", name="m"),
        stop_in("a", 4, 300),
    ]
    only = probe.verdicts(rows)[0]
    assert only["turn"] == "not-idle"
    assert only["was_idle"] is False
    assert only["idle_seconds"] is None and only["turn_line"] is None


def test_verdict_does_not_credit_a_later_session_with_the_wake():
    ended = [
        stop_in("a", 1, 100),
        make_row(200, "trigger", 2, kind="monitor", name="m"),
        make_row(210, "hook", 3, event="SessionEnd", input={"session_id": "a"}),
        make_row(220, "hook", 4, event="SessionStart", input={"session_id": "b"}),
        stop_in("b", 5, 230),
    ]
    assert probe.verdicts(ended)[0]["turn"] == "no-turn"
    switched = [
        stop_in("a", 1, 100),
        make_row(200, "trigger", 2, kind="monitor", name="m"),
        stop_in("b", 3, 230),
    ]
    assert probe.verdicts(switched)[0]["turn"] == "no-turn"


def test_verdict_counts_every_wake_line_for_one_trigger():
    rows = [
        stop_in("a", 1, 100),
        make_row(200, "trigger", 2, kind="rewake", name="r"),
        make_row(200.1, "rewake", 3, phase="fire", name="r"),
        make_row(200.2, "rewake", 4, phase="fire", name="r"),
    ]
    only = probe.verdicts(rows)[0]
    assert (only["emitted"], only["emit_count"], only["emitted_line"]) == (True, 2, 3)


def test_the_trigger_line_always_comes_before_the_watcher_line_for_it(state):
    proc = spawn(["monitor", "--poll", "0.01", "--max-seconds", "60"])
    wait_for(lambda: has_phase(state, "monitor", "start"))
    for _ in range(6):
        run(["trigger", "monitor"])
        time.sleep(0.02)
    wait_for(lambda: sum(r.get("phase") == "emit" for r in log_rows(state)) == 6)
    proc.kill()
    proc.communicate(timeout=20)
    results = probe.verdicts(log_rows(state))
    assert len(results) == 6
    assert all(r["emitted"] and r["trigger_line"] < r["emitted_line"] for r in results)


def test_monitor_starts_with_no_trigger_folder_and_prints_the_first_trigger(state):
    assert not state.exists()
    proc = spawn(["monitor", "--poll", "0.05", "--max-seconds", "30"])
    wait_for(lambda: has_phase(state, "monitor", "start"))
    made = run(["trigger", "monitor"]).stdout.strip()
    wait_for(lambda: any(r.get("phase") == "emit" for r in log_rows(state)))
    proc.kill()
    out, _ = proc.communicate(timeout=20)
    assert out.splitlines() == ["wake-probe monitor: trigger %s" % made]


def test_every_log_line_names_the_state_folder_it_was_written_to(state):
    run(["log", "Stop"], stdin="{}")
    run(["trigger", "rewake"])
    assert {r["dir"] for r in log_rows(state)} == {str(state)}


def test_report_prints_one_line_per_log_line_with_the_keys_of_each_hook_input(state):
    run(["log", "Stop"], stdin=json.dumps(STOP_INPUT))
    run(["log", "SessionStart"], stdin=json.dumps({"source": "resume", "session_id": "s"}))
    run(["trigger", "monitor"])
    lines = run(["report"]).stdout.splitlines()
    assert len(lines) == 3
    assert "event=Stop" in lines[0] and "background_tasks=1" in lines[0]
    assert "last_assistant_message" in lines[0] and "stop_hook_active" in lines[0]
    assert "start_source=resume" in lines[1]
    assert "kind=monitor" in lines[2]


def test_report_says_when_there_is_no_log(state):
    assert run(["report"]).stdout.startswith("no log in")


def test_the_log_refuses_to_write_when_its_lock_stays_taken(state, monkeypatch):
    monkeypatch.setattr(probe, "LOG_LOCK_WAIT", 0.2)
    state.mkdir()
    fd = os.open(str(state / (probe.LOG_NAME + ".lock")), os.O_RDWR | os.O_CREAT)
    probe.take_lock(fd)
    try:
        with pytest.raises(TimeoutError):
            probe.log("hook", event="Stop")
    finally:
        probe.free_lock(fd)
        os.close(fd)
    probe.log("hook", event="Stop")
    assert len(log_rows(state)) == 1


@pytest.mark.skipif(sys.platform == "win32", reason="a stop signal reaches the handler on Unix")
def test_survivor_logs_the_signal_that_stopped_it_and_exits_clean(state):
    import signal

    proc = spawn(["survivor", "--interval", "0.05"])
    wait_for(lambda: has_phase(state, "survivor", "start"))
    proc.send_signal(signal.SIGTERM)
    proc.communicate(timeout=20)
    assert proc.returncode == 0
    assert has_phase(state, "survivor", "signal")


def test_whoami_still_prints_the_chain_when_the_agent_listing_cannot_answer(
    state, monkeypatch, capsys
):
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "some-session")
    monkeypatch.setattr(shutil, "which", lambda _: None)
    assert probe.run_whoami(True) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["agents_error"] == "claude not on PATH"
    assert result["agents_pid"] is None and result["agree"] is False
    assert result["chain"][0]["pid"] == os.getpid()


@pytest.mark.parametrize("native", [False, True])
def test_logging_hook_string_works_with_the_plugin_root_written_either_way(
    native, state, shell_env
):
    command = next(h["command"] for h in hook_commands("Stop") if " log Stop;" in h["command"])
    root = str(PLUGIN) if native else PLUGIN.as_posix()
    bash = git_bash()
    if not bash:
        pytest.skip("no bash to run the plugin's command strings")
    done = subprocess.run(
        [bash, "-c", command.replace("${CLAUDE_PLUGIN_ROOT}", root)],
        input='{"k": 1}',
        capture_output=True,
        env=shell_env,
        timeout=60,
        **TEXT,
    )
    assert done.returncode == 0 and done.stdout == ""
    assert log_rows(state)[0]["input"] == {"k": 1}
