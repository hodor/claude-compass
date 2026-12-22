"""Defects the finished harness can have that a hidden-arm experiment cannot afford.

No researcher, model or network call is made: `subprocess.run` is replaced by a
recorder wherever a launch command is built, and every harness run goes through
an injected fake launcher. Adversarial themes: anything a hidden-arm researcher
can read besides its own brief, the launch command and its environment, failed
runs counted as zero recall, partial output after a crash, arithmetic at empty
sets and one repeat, and the rule that decides the verdict.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from blinding_helpers import (
    OPENALEX_KEY,
    REPO_ROOT,
    UNRELATED_SECRET,
    VERDICT_CHANGES,
    VERDICT_NONE,
    FakeLauncher,
    call_arm,
    call_axis,
    default_environ,
    known_keys,
    load,
    make_axis,
    plan_sentinels,
    render_found,
)

MODEL = "claude-sonnet-5-5"
CREATE_NO_WINDOW = 0x08000000


def collect_subprocess_calls(monkeypatch, run_arms, *, stdout="", stderr="", returncode=0):
    """Replace subprocess.run with a recorder returning a canned completed process."""
    calls = []

    def fake_run(args, **kwargs):
        calls.append({"args": list(args), "kwargs": kwargs})
        return subprocess.CompletedProcess(args, returncode, stdout=stdout, stderr=stderr)

    monkeypatch.setattr(run_arms.subprocess, "run", fake_run)
    monkeypatch.setattr(run_arms.shutil, "which", lambda name: f"/fake/bin/{name}")
    return calls


def prepare_paths(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    return {"repo_root": repo, "arm_root": tmp_path / "arms", "out_dir": tmp_path / "out"}


def run_harness(tmp_path, launch, *, repeats=2, axes=(1, 3, 4), environ=None, judge=None):
    run_arms = load("run_arms")
    return run_arms.run_all(
        [make_axis(number) for number in axes],
        repeats=repeats,
        launch=launch,
        model=MODEL,
        environ=default_environ() if environ is None else environ,
        judge=judge,
        **prepare_paths(tmp_path),
    )


def render_known(call, count):
    return render_found(known_keys(call_axis(call))[:count])


def test_a_hidden_researcher_cannot_read_any_brief_of_another_run_while_it_runs(tmp_path):
    """Adversarial where: every arm folder is created side by side under one root
    before the first call, so a hidden-arm researcher with a shell lists the parent
    folder and reads the shown arm's brief (decisions, draft plan, chosen solution)."""
    paths = prepare_paths(tmp_path)
    leaks = []

    def launch(*, folder, prompt, env, model):
        if "-hidden-" in Path(folder).name:
            for other in paths["arm_root"].rglob("*"):
                if other.is_file() and Path(folder) not in other.parents:
                    text = other.read_text(encoding="utf-8")
                    leaks.extend(
                        (Path(folder).name, other.parent.name, sentinel)
                        for sentinel in plan_sentinels(1) + plan_sentinels(3) + plan_sentinels(4)
                        if sentinel in text
                    )
        return render_found([])

    run_harness(tmp_path, launch)
    assert leaks == []


def test_the_verdict_rule_is_written_into_the_output_folder_before_the_first_run_starts(tmp_path):
    """Adversarial where: the rule exists only in score.py and the final result file,
    so nothing in the output folder shows it was fixed before any run; a rule edited
    after the runs cannot be told from the rule used."""
    seen_at_first_call = []

    def launch(*, folder, prompt, env, model):
        if not seen_at_first_call:
            out = tmp_path / "out"
            seen_at_first_call.append(
                "\n".join(p.read_text(encoding="utf-8") for p in out.rglob("*") if p.is_file())
                if out.exists()
                else ""
            )
        return render_found([])

    run_harness(tmp_path, launch)
    recorded = seen_at_first_call[0]
    for phrase in (VERDICT_CHANGES, VERDICT_NONE, "inconclusive", "spread"):
        assert phrase in recorded


def test_the_launch_environment_carries_no_value_naming_the_repository(monkeypatch):
    """Adversarial where: the child environment is copied from the parent shell, so
    CLAUDE_PROJECT_DIR, PWD and OLDPWD point a hidden-arm researcher at the repository
    that holds the spec, the plan and the other arm's results."""
    run_arms = load("run_arms")
    calls = collect_subprocess_calls(monkeypatch, run_arms, stdout=json.dumps({"result": "ok"}))
    repo_text = str(REPO_ROOT).replace("\\", "/").lower()
    for name in ("CLAUDE_PROJECT_DIR", "PWD", "OLDPWD", "INIT_CWD"):
        monkeypatch.setenv(name, str(REPO_ROOT))
    launch = run_arms.make_claude_launcher()
    launch(folder=Path("."), prompt="p", env={"OPENALEX_API_KEY": OPENALEX_KEY}, model=MODEL)
    child = calls[0]["kwargs"]["env"]
    naming_repo = {
        name for name, value in child.items() if repo_text in str(value).replace("\\", "/").lower()
    }
    assert naming_repo == set()


def test_the_launch_environment_drops_every_secret_except_the_research_keys_and_the_model_credential(
    monkeypatch,
):
    """Adversarial where: a secret of the parent shell reaches a researcher that has a
    shell, or the two research keys never reach it."""
    run_arms = load("run_arms")
    calls = collect_subprocess_calls(monkeypatch, run_arms, stdout=json.dumps({"result": "ok"}))
    monkeypatch.setenv("UNRELATED_SECRET_TOKEN", UNRELATED_SECRET)
    monkeypatch.setenv("SOME_PASSWORD", "hunter2-sentinel")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-sentinel")
    launch = run_arms.make_claude_launcher()
    launch(folder=Path("."), prompt="p", env={"OPENALEX_API_KEY": OPENALEX_KEY}, model=MODEL)
    child = calls[0]["kwargs"]["env"]
    assert child["OPENALEX_API_KEY"] == OPENALEX_KEY
    assert child["ANTHROPIC_API_KEY"] == "anthropic-sentinel"
    assert "UNRELATED_SECRET_TOKEN" not in child
    assert "SOME_PASSWORD" not in child


def test_the_launch_command_is_the_same_for_every_run_and_adds_no_folder_or_setting_sources(
    monkeypatch, tmp_path
):
    """Adversarial where: the command depends on the arm, or carries --add-dir,
    --settings, --mcp-config or a resume flag that gives a run more than its own
    folder; the prompt travels in the command line instead of standard input; a run
    has no time limit; the working folder is not the run's folder."""
    run_arms = load("run_arms")
    calls = collect_subprocess_calls(monkeypatch, run_arms, stdout=json.dumps({"result": "ok"}))
    launch = run_arms.make_claude_launcher()
    first, second = tmp_path / "a", tmp_path / "b"
    launch(folder=first, prompt="prompt one", env={}, model=MODEL)
    launch(folder=second, prompt="prompt two", env={}, model=MODEL)
    assert calls[0]["args"] == calls[1]["args"]
    command = calls[0]["args"]
    for forbidden in ("--add-dir", "--settings", "--mcp-config", "--continue", "--resume", "--plugin-dir"):
        assert forbidden not in command
    for required in ("--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
        assert required in command
    assert command[command.index("--model") + 1] == MODEL
    assert "prompt one" not in command
    assert calls[0]["kwargs"]["input"] == "prompt one"
    assert calls[0]["kwargs"]["cwd"] == str(first)
    assert calls[0]["kwargs"]["encoding"] == "utf-8"
    assert calls[0]["kwargs"]["timeout"]


@pytest.mark.skipif(sys.platform != "win32", reason="the no-window flag exists only on Windows")
@pytest.mark.parametrize("which", ["researcher", "judge", "checkout_lookup"])
def test_every_subprocess_the_harness_starts_asks_for_no_console_window(monkeypatch, tmp_path, which):
    """Adversarial where: one of the harness's subprocess calls (the researcher launch,
    the judge launch, the repository lookup) omits creationflags, so a console window
    opens on Windows for each run."""
    run_arms = load("run_arms")
    calls = collect_subprocess_calls(
        monkeypatch, run_arms, stdout=json.dumps({"result": "ok"}), returncode=0
    )
    if which == "researcher":
        run_arms.make_claude_launcher()(folder=tmp_path, prompt="p", env={}, model=MODEL)
    elif which == "judge":
        run_arms.make_judge("codex")("prompt")
    else:
        run_arms._main_checkout(tmp_path)
    assert calls
    for call in calls:
        assert call["kwargs"].get("creationflags", 0) & CREATE_NO_WINDOW


@pytest.mark.parametrize(
    "payload",
    [
        {"is_error": True, "subtype": "error_max_turns"},
        {"type": "result", "is_error": False},
        {"result": None},
        [],
    ],
    ids=["error-result-without-text", "success-without-text", "null-text", "not-an-object"],
)
def test_a_launch_that_returns_no_answer_text_is_reported_not_returned_as_an_empty_answer(
    monkeypatch, tmp_path, payload
):
    """Adversarial where: the launcher reads `result` with a default of "", so an
    error result, a missing field or a null reaches the scorer as an answer that found
    nothing and counts as recall 0 instead of a failed run."""
    run_arms = load("run_arms")
    collect_subprocess_calls(monkeypatch, run_arms, stdout=json.dumps(payload))
    launch = run_arms.make_claude_launcher()
    with pytest.raises((RuntimeError, ValueError)):
        launch(folder=tmp_path, prompt="p", env={}, model=MODEL)


def test_an_error_message_never_holds_the_start_of_a_research_key_cut_by_truncation(
    monkeypatch, tmp_path
):
    """Adversarial where: stderr is cut to 200 characters before any redaction, so a
    key straddling the cut leaves its first characters in the failure record, which
    the redaction of whole values cannot match."""
    run_arms = load("run_arms")
    stderr = "e" * 190 + OPENALEX_KEY + " trailing"
    collect_subprocess_calls(monkeypatch, run_arms, stderr=stderr, returncode=1)
    launch = run_arms.make_claude_launcher()
    with pytest.raises(RuntimeError) as caught:
        launch(folder=tmp_path, prompt="p", env={"OPENALEX_API_KEY": OPENALEX_KEY}, model=MODEL)
    assert OPENALEX_KEY[:10] not in str(caught.value)


def test_a_timed_out_or_crashed_run_is_listed_as_failed_and_leaves_the_arm_mean_to_its_other_repeat(
    tmp_path,
):
    """Adversarial where: a failed launch is scored as an empty answer (recall 0), so
    the arm mean halves, or the failure is dropped from the result so the run looks
    complete."""

    def reply(call):
        if call_axis(call) == 1 and call_arm(call) == "hidden" and call["nth"] == 0:
            raise subprocess.TimeoutExpired(cmd="claude", timeout=1)
        return render_known(call, 2)

    result = run_harness(tmp_path, FakeLauncher(reply))
    row = next(r for r in result["rows"] if r["axis"] == 1 and r["arm"] == "hidden")
    assert row["runs"] == 1
    assert row["mean_recall"] == pytest.approx(0.5)
    assert result["complete"] is False
    assert [(f["axis"], f["arm"], f["repeat"]) for f in result["failures"]] == [(1, "hidden", 0)]
    assert "failed" in (tmp_path / "out" / "results.md").read_text(encoding="utf-8")


def test_an_arm_whose_every_repeat_failed_stops_the_harness_and_keeps_the_finished_answers(tmp_path):
    """Adversarial where: an arm with no completed run is compared as recall 0 or
    divides by zero, or the failure record and the answers of finished runs are lost
    when the harness stops."""

    def reply(call):
        if call_axis(call) == 3 and call_arm(call) == "shown":
            raise RuntimeError("claude exited 1")
        return render_known(call, 2)

    with pytest.raises(ValueError):
        run_harness(tmp_path, FakeLauncher(reply))
    out = tmp_path / "out"
    failures = json.loads((out / "failures.json").read_text(encoding="utf-8"))
    assert {(f["axis"], f["arm"]) for f in failures} == {(3, "shown")}
    assert (out / "runs" / "axis1-hidden-r0.md").read_text(encoding="utf-8")
    assert not (out / "results.json").exists()


def test_the_answers_of_runs_finished_before_a_crash_stay_on_disk(tmp_path):
    """Adversarial where: answers are written only after every run ends, so an
    unexpected error in a late run discards the hours of earlier runs."""
    counter = {"calls": 0}

    def launch(*, folder, prompt, env, model):
        counter["calls"] += 1
        if counter["calls"] == 3:
            raise KeyError("unexpected")
        return render_found(known_keys(1)[:2])

    try:
        run_harness(tmp_path, launch)
    except Exception:
        pass
    written = sorted(p.name for p in (tmp_path / "out" / "runs").glob("*.md"))
    assert written == ["axis1-hidden-r0.md", "axis1-hidden-r1.md"]


def test_one_repeat_per_arm_compares_the_arms_with_a_spread_of_zero(tmp_path):
    """Adversarial where: the range of a single recall is taken from an empty or
    one-element list and raises, or a one-repeat run reports every gap as noise."""
    result = run_harness(
        tmp_path,
        FakeLauncher(lambda call: render_known(call, 4 if call_arm(call) == "shown" else 1)),
        repeats=1,
    )
    assert result["verdict"] == VERDICT_CHANGES
    assert all(result["axes"][str(n)]["spread"] == 0 for n in (1, 3, 4))
    assert all(row["runs"] == 1 for row in result["rows"])


def test_one_repeat_per_arm_with_equal_recall_gives_no_change_found_and_no_direction(tmp_path):
    """Adversarial where: a zero difference with a zero spread counts as differing
    (zero is not larger than zero), or a direction is reported for an axis that does
    not differ."""
    result = run_harness(
        tmp_path, FakeLauncher(lambda call: render_known(call, 2)), repeats=1
    )
    assert result["verdict"] == VERDICT_NONE
    assert all(result["axes"][str(n)]["direction"] is None for n in (1, 3, 4))


def test_answers_that_list_no_source_score_zero_and_write_a_readable_result_without_asking_the_judge(
    tmp_path,
):
    """Adversarial where: an empty found set divides by zero in overlap or the
    repeat-overlap mean, the result holds NaN that is not valid JSON, or the judge is
    sent a prompt of zero findings."""
    asked = []
    result = run_harness(
        tmp_path,
        FakeLauncher(lambda call: "No sources found."),
        judge=lambda prompt: asked.append(prompt) or "[]",
    )
    assert asked == []
    assert result["verdict"] == VERDICT_NONE
    written = json.loads(
        (tmp_path / "out" / "results.json").read_text(encoding="utf-8"),
        parse_constant=lambda name: pytest.fail(f"{name} in results.json"),
    )
    axis = written["axes"]["1"]
    assert axis["overlap_between_arms"] is None
    assert axis["overlap_between_repeats"] == {"hidden": None, "shown": None}
    assert axis["mean_counterexamples"] == {"hidden": 0, "shown": 0}


def test_a_short_secret_value_in_the_environment_does_not_corrupt_the_stored_answers(tmp_path):
    """Adversarial where: redaction replaces every occurrence of every secret value,
    so a secret of one character rewrites the digits of the numbered source lines and
    recall reads 0 for a run that found every known source."""
    environ = dict(default_environ(), SHORT_TOKEN="1")
    result = run_harness(
        tmp_path,
        FakeLauncher(lambda call: render_known(call, 4)),
        environ=environ,
    )
    assert all(row["mean_recall"] == pytest.approx(1.0) for row in result["rows"])


def test_non_ascii_answer_text_is_stored_and_scored_unchanged(tmp_path):
    """Adversarial where: answers are written with the platform encoding, so a name
    or a dash outside it fails the write or changes the stored text."""
    note = "\nF1. M\u00fcller \u4f8b \u2013 found it\n"
    result = run_harness(
        tmp_path,
        FakeLauncher(lambda call: render_known(call, 2) + note),
        axes=(1,),
        repeats=1,
    )
    stored = (tmp_path / "out" / "runs" / "axis1-hidden-r0.md").read_text(encoding="utf-8")
    assert "M\u00fcller \u4f8b \u2013 found it" in stored
    assert result["rows"][0]["mean_recall"] == pytest.approx(0.5)


def test_a_symbolic_link_named_like_the_brief_is_never_written_through(tmp_path):
    """Adversarial where: a leftover link called BRIEF.md passes the allowed-name
    check and the brief is written through it into a file outside the arm folder."""
    run_arms = load("run_arms")
    target = tmp_path / "outside.txt"
    target.write_text("original", encoding="utf-8")
    folder = tmp_path / "arms" / "axis1-hidden-r0"
    folder.mkdir(parents=True)
    try:
        os.symlink(target, folder / "BRIEF.md")
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")
    try:
        run_arms.prepare_arm_folder(tmp_path / "arms", 1, "hidden", 0, "BRIEF TEXT")
    except run_arms.IsolationError:
        pass
    assert target.read_text(encoding="utf-8") == "original"


@pytest.mark.parametrize("name", ["CLAUDE.md", ".claude", "CLAUDE.local.md"])
def test_an_instruction_file_in_any_parent_folder_is_found(tmp_path, name):
    """Adversarial where: the parent scan misses a file a headless call reads from
    the folder hierarchy, so a hidden arm runs under project instructions."""
    run_arms = load("run_arms")
    parent = tmp_path / "parent"
    folder = parent / "arms" / "run"
    folder.mkdir(parents=True)
    if name == ".claude":
        (parent / name).mkdir()
    else:
        (parent / name).write_text("instructions", encoding="utf-8")
    assert (parent / name).resolve() in [p.resolve() for p in run_arms.ancestor_instruction_files(folder)]


@pytest.mark.parametrize("axis_id", [1, 3, 4])
def test_the_hidden_brief_built_from_the_real_vault_names_no_spec_plan_or_task(axis_id):
    """Adversarial where: the question, scope, budget or glossary text copied from the
    vault carries a wikilink to a spec, a task id or a plan name, so the hidden arm is
    told what the plan is built on."""
    run_arms = load("run_arms")
    if not (os.environ.get(run_arms.AXES_CONFIG_ENV) or (REPO_ROOT / run_arms.AXES_CONFIG_DEFAULT).is_file()):
        pytest.skip("no axis configuration for the repository's own research plans")
    axis = next(a for a in run_arms.load_axes([axis_id], REPO_ROOT))
    hidden = run_arms.build_brief(axis, "hidden")
    for marker in ("[[", "SPEC-", "TASK-", "PLAN-", "ADR-", "D-0"):
        assert marker not in hidden
    for sentence in (axis["chosen_solution"], axis["draft_plan"][:80], axis["decisions"][:80]):
        assert sentence not in hidden


def test_each_judge_call_removes_its_working_folder_with_read_only_files(monkeypatch):
    run_arms = load("run_arms")
    seen = []

    def run(command, **kwargs):
        folder = Path(kwargs["cwd"])
        seen.append(folder)
        (folder / "left-behind").write_text("x", encoding="utf-8")
        os.chmod(folder / "left-behind", stat.S_IREAD)
        return subprocess.CompletedProcess(command, 0, stdout="ok", stderr="")

    monkeypatch.setattr(run_arms.shutil, "which", lambda name: name)
    monkeypatch.setattr(run_arms.subprocess, "run", run)
    ask = run_arms.make_judge("codex")
    ask("first")
    ask("second")
    assert len(seen) == 2
    assert [folder for folder in seen if folder.exists()] == []
