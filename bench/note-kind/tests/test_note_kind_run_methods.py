"""The three note-kind methods: how their calls are combined, saved and resumed.

Adversarial themes: a model answer that is empty, malformed or outside the
vocabulary being recorded as a call, a run that dies mid-way losing every
finished call, a rerun that asks again for calls it already holds, the two runs
of a method collapsing into one, the "both" method deciding on the wrong pairing
of runs, and a model tool that is required although no named method needs it.
Models are stand-in command-line tools; no real model is ever called.
"""

import json
import os
import signal
import stat
import subprocess
import time
from pathlib import Path

import pytest

from note_kind_fakes import (
    Sandbox,
    load_run_methods,
    make_notes_with_markers,
    recorded_calls_for,
)
from note_kind_helpers import load_module

PLAIN = "Rename the save button"
PLAIN_NOTES = make_notes_with_markers(PLAIN, PLAIN + " twice", PLAIN + " thrice", PLAIN + " again")


def reply(call):
    return json.dumps({"call": call})


# ------------------------------------------------------ run_all, in process


def test_both_is_unsure_exactly_where_the_paired_runs_differ():
    """Adversarial where: "both" pairs run n of one family with the wrong run of
    the other, calls "unsure" when the two agree, keeps one family's call when
    they differ, or lets a difference in one run leak into the other run."""
    rm = load_run_methods()
    notes = [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}, {"id": "c", "text": "C"}]
    claude_answers = {
        "A": ["research", "research"],
        "B": ["research", "no research"],
        "C": ["no research", "no research"],
    }
    second_answers = {
        "A": ["research", "no research"],
        "B": ["no research", "no research"],
        "C": ["no research", "research"],
    }

    def scripted(answers):
        seen = {}

        def ask(prompt):
            text = prompt.split("NOTE:", 1)[1].strip()
            run = seen.get(text, 0)
            seen[text] = run + 1
            return reply(answers[text][run])

        return ask

    results = rm.run_all(notes, scripted(claude_answers), scripted(second_answers))
    assert results["claude"] == [
        {"a": "research", "b": "research", "c": "no research"},
        {"a": "research", "b": "no research", "c": "no research"},
    ]
    assert results["second"] == [
        {"a": "research", "b": "no research", "c": "no research"},
        {"a": "no research", "b": "no research", "c": "research"},
    ]
    assert results["both"] == [
        {"a": "research", "b": "unsure", "c": "no research"},
        {"a": "unsure", "b": "no research", "c": "unsure"},
    ]


def test_run_all_asks_only_the_models_a_named_method_needs_and_rejects_unknown_names_unasked():
    """Adversarial where: --methods claude still asks the second model, "both"
    asks one family only, or a misspelt method name is found after a long run
    has already spent model calls."""
    rm = load_run_methods()
    notes = [{"id": "a", "text": "A"}, {"id": "b", "text": "B"}]
    rows = {
        ("claude",): ({"claude"}, 4, 0),
        ("second",): ({"second"}, 0, 4),
        ("both",): ({"both"}, 4, 4),
        ("claude", "second"): ({"claude", "second"}, 4, 4),
    }
    for methods, (keys, claude_asks, second_asks) in rows.items():
        counts = {"claude": 0, "second": 0}

        def make(family):
            def ask(prompt):
                counts[family] += 1
                return reply("no research")

            return ask

        results = rm.run_all(notes, make("claude"), make("second"), methods)
        assert set(results) == keys, methods
        assert (counts["claude"], counts["second"]) == (claude_asks, second_asks), methods
        assert all(len(runs) == 2 for runs in results.values()), methods
    counts = {"n": 0}

    def counting(prompt):
        counts["n"] += 1
        return reply("research")

    with pytest.raises(ValueError):
        rm.run_all(notes, counting, counting, ("claude", "boht"))
    assert counts["n"] == 0


# ------------------------------------------------ command line, fake tools


def test_the_command_line_writes_two_distinct_runs_per_method_that_score_py_reads(tmp_path):
    """Adversarial where: the two runs of a method are written as one run twice
    or in the wrong order, run n of "both" is paired with run m of the others,
    calls.json drifts from what score.py reads, or a run is skipped or repeated."""
    box = Sandbox(tmp_path)
    box.write_sample(
        make_notes_with_markers(
            "Compare A with B [[research]]",
            "Rename the button",
            "Flip this one [[flip]]",
            "A loose idea",
        )
    )
    done = box.run_methods("--methods", "claude,second,both")
    assert done.returncode == 0, done.stderr
    assert "Traceback" not in done.stderr
    calls = box.calls()
    assert set(calls) == {"claude", "second", "both"}
    assert all(len(runs) == 2 for runs in calls.values())
    steady = {"n1": "research", "n2": "no research", "n4": "no research"}
    assert calls["claude"] == [
        {**steady, "n3": "research"},
        {**steady, "n3": "no research"},
    ]
    assert calls["second"] == [{**steady, "n3": "research"}, {**steady, "n3": "research"}]
    assert calls["both"] == [{**steady, "n3": "research"}, {**steady, "n3": "unsure"}]
    asked = box.invocations("run")
    assert len(asked) == 16
    assert sum(1 for a in asked if a["family"] == "claude") == 8
    labels = tmp_path / "labels.json"
    labels.write_text(
        json.dumps({"n1": "needs research", "n2": "instruction", "n3": "needs research", "n4": "idea"}),
        encoding="utf-8",
    )
    scored = box.run("--labels", str(labels), "--calls", str(box.out / "calls.json"), script="score.py")
    assert scored.returncode == 0, scored.stderr
    assert scored.stdout.strip().endswith("The cheapest method that passes is second.")


def test_a_failed_empty_or_malformed_reply_is_never_recorded_as_a_call(tmp_path):
    """Adversarial where: a lapsed sign-in, an empty reply, prose, an answer
    outside the vocabulary or a null result is read as "no research" (or any
    call) for that note, or ends the run with a traceback and no explanation."""
    rows = [
        ("nonzero exit", "exit2"),
        ("empty reply", "empty"),
        ("prose without JSON", "prose"),
        ("label outside the vocabulary", "maybe"),
        ("a model answering unsure", "unsure"),
        ("claude result null", "nullresult"),
    ]
    problems = []
    for family, method in (("claude", "claude"), ("codex", "second")):
        for name, marker in rows:
            if marker == "nullresult" and family != "claude":
                continue
            box = Sandbox(tmp_path / f"{method}-{marker}")
            box.write_sample(make_notes_with_markers(f"Bad one [[{marker}]]", PLAIN))
            done = box.run_methods("--methods", method)
            where = f"{method} / {name}"
            if "Traceback" in done.stderr:
                problems.append(f"{where}: traceback: {done.stderr.strip().splitlines()[-1]}")
            if done.returncode == 0:
                problems.append(f"{where}: exit 0 although a reply was unusable")
            held = recorded_calls_for(box.out, "n1")
            if held:
                problems.append(f"{where}: n1 recorded as {held}")
    assert not problems, "\n".join(problems)


@pytest.mark.parametrize("fail_at", [3, 5])
def test_finished_calls_are_saved_and_a_rerun_asks_only_for_the_rest(tmp_path, fail_at):
    """Adversarial where: a sign-in that lapses part-way loses every finished
    call because results are written once at the end, or the rerun starts over
    and spends the model calls again. fail_at 3 dies inside a model run, 5 dies
    on the first call after a whole model run of 4 notes finished."""
    full = 16
    box = Sandbox(tmp_path / "interrupted")
    box.write_sample(PLAIN_NOTES)
    first = box.run_methods("--methods", "claude,second,both", log="first", fail_at=fail_at)
    assert first.returncode != 0
    assert "Traceback" not in first.stderr
    assert len(box.invocations("first")) >= fail_at
    second = box.run_methods("--methods", "claude,second,both", log="second")
    assert second.returncode == 0, second.stderr
    saved_before_the_failure = fail_at - 1
    assert len(box.invocations("second")) <= full - saved_before_the_failure
    clean = Sandbox(tmp_path / "clean")
    clean.write_sample(PLAIN_NOTES)
    assert clean.run_methods("--methods", "claude,second,both").returncode == 0
    assert box.calls() == clean.calls()
    third = box.run_methods("--methods", "claude,second,both", log="third")
    assert third.returncode == 0, third.stderr
    assert box.invocations("third") == []


def test_a_saved_call_is_not_reused_for_a_note_whose_text_changed(tmp_path):
    """Adversarial where: a resume keyed on the note id alone hands the call
    saved for an old text to a rewritten note with the same id."""
    box = Sandbox(tmp_path)
    box.write_sample(make_notes_with_markers("First wording", "Second wording"))
    assert box.run_methods("--methods", "claude", log="old").returncode == 0
    box.write_sample(make_notes_with_markers("Compare A with B [[research]]", "Second wording"))
    assert box.run_methods("--methods", "claude", log="new").returncode == 0
    assert all(run["n1"] == "research" for run in box.calls()["claude"])


def test_methods_flag_needs_only_the_tools_of_the_named_methods_and_rejects_bad_names(tmp_path):
    """Adversarial where: --methods claude demands the second family's tool on
    PATH, a misspelt method starts model calls before it is rejected, or the
    second family can be set to claude so "both" compares a model with itself."""
    only_claude = Sandbox(tmp_path / "a", codex=False)
    only_claude.write_sample(PLAIN_NOTES)
    done = only_claude.run_methods("--methods", "claude")
    assert done.returncode == 0, done.stderr
    assert set(only_claude.calls()) == {"claude"}
    assert {a["family"] for a in only_claude.invocations("run")} == {"claude"}

    only_codex = Sandbox(tmp_path / "b", claude=False)
    only_codex.write_sample(PLAIN_NOTES)
    done = only_codex.run_methods("--methods", "second")
    assert done.returncode == 0, done.stderr
    assert set(only_codex.calls()) == {"second"}

    for index, bad in enumerate(("boht", "", "claude,,second")):
        box = Sandbox(tmp_path / f"bad{index}")
        box.write_sample(PLAIN_NOTES)
        done = box.run_methods("--methods", bad)
        assert done.returncode != 0, bad
        assert "Traceback" not in done.stderr, bad
        assert box.invocations("run") == [], bad
        assert not (box.out / "calls.json").exists(), bad

    box = Sandbox(tmp_path / "second-claude")
    box.write_sample(PLAIN_NOTES)
    done = box.run_methods("--second", "claude")
    assert done.returncode != 0 and box.invocations("run") == []
    done = box.run_methods("--second", "kimi")
    assert done.returncode != 0 and "Traceback" not in done.stderr
    assert box.invocations("run") == []


def test_a_sample_the_runs_cannot_tell_apart_is_refused_before_any_model_call(tmp_path):
    """Adversarial where: two notes with one id collapse into one call, a null
    text is sent to the model as the word None, or an empty sample "succeeds"
    with no calls, so the damage shows only later as a score on nothing."""
    rows = {
        "duplicate id": [{"id": "n1", "text": "One"}, {"id": "n1", "text": "Two"}],
        "null text": [{"id": "n1", "text": None}, {"id": "n2", "text": "Two"}],
        "empty sample": [],
        "id is not a string": [{"id": 1, "text": "One"}],
    }
    problems = []
    for name, notes in rows.items():
        box = Sandbox(tmp_path / name.replace(" ", "-"))
        box.write_sample(notes)
        done = box.run_methods("--methods", "claude")
        if done.returncode == 0:
            problems.append(f"{name}: exit 0")
        if "Traceback" in done.stderr:
            problems.append(f"{name}: traceback")
        if box.invocations("run"):
            problems.append(f"{name}: {len(box.invocations('run'))} model calls made")
    assert not problems, "\n".join(problems)


# ------------------------------------------------------ make_ask boundary


def end_fake_models(log):
    """End the fake models `log` names. The launcher ends the `.cmd` shim it
    started at its timeout, which leaves the fake model behind the shim."""
    if not log.is_file():
        return
    for line in log.read_text(encoding="utf-8").splitlines():
        try:
            os.kill(json.loads(line)["pid"], signal.SIGTERM)
        except OSError:
            pass


def test_a_model_call_that_runs_past_the_timeout_raises_promptly(tmp_path, monkeypatch):
    """Adversarial where: a hung model tool blocks the run far beyond the
    timeout because the launcher's child keeps the pipe open, or the timeout
    is turned into an answer instead of an error."""
    rm = load_run_methods()
    box = Sandbox(tmp_path)
    monkeypatch.setenv("PATH", box.path_value())
    monkeypatch.setenv("FAKE_LOG", str(box.logs / "timeout.jsonl"))
    monkeypatch.setattr(rm, "ASK_TIMEOUT_SECONDS", 1)
    ask = rm.make_ask("claude")
    started = time.monotonic()
    try:
        with pytest.raises((subprocess.TimeoutExpired, RuntimeError)):
            ask(rm.PROMPT.format(text="Hang please [[hang]]"))
        assert time.monotonic() - started < 12
    finally:
        end_fake_models(box.logs / "timeout.jsonl")


def test_model_tools_are_started_so_note_text_is_kept_off_the_disk_outside_the_scratch_folder(
    monkeypatch,
):
    """Adversarial where: the claude call saves a session transcript of every
    note under the user's home folder, the codex call keeps its session, or
    either runs with the repository as its working folder and reads or writes
    tracked files."""
    rm = load_run_methods()
    seen = {}

    def capture(command, **kwargs):
        seen[command[0]] = (command, kwargs)
        stdout = json.dumps({"result": reply("no research")})
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(rm.shutil, "which", lambda name: f"/fake/{name}")
    monkeypatch.setattr(rm.subprocess, "run", capture)
    for family in ("claude", "codex"):
        rm.make_ask(family)("NOTE: x")
    claude_command, claude_kwargs = seen["/fake/claude"]
    codex_command, codex_kwargs = seen["/fake/codex"]
    assert "--no-session-persistence" in claude_command
    assert "--ephemeral" in codex_command
    repo = str(load_module("build_sample").REPO_ROOT)
    for kwargs in (claude_kwargs, codex_kwargs):
        cwd = Path(kwargs["cwd"]).resolve()
        assert not cwd.is_relative_to(repo) or cwd.is_relative_to(Path(repo) / ".tmp-tests")


def test_each_model_call_removes_its_working_folder_with_read_only_files(monkeypatch):
    rm = load_run_methods()
    seen = []

    def run(command, **kwargs):
        folder = Path(kwargs["cwd"])
        seen.append(folder)
        (folder / "left-behind").write_text("x", encoding="utf-8")
        os.chmod(folder / "left-behind", stat.S_IREAD)
        return subprocess.CompletedProcess(command, 0, stdout=json.dumps({"result": "ok"}), stderr="")

    monkeypatch.setattr(rm.shutil, "which", lambda name: f"/fake/{name}")
    monkeypatch.setattr(rm.subprocess, "run", run)
    ask = rm.make_ask("claude")
    ask("first")
    ask("second")
    assert len(seen) == 2
    assert [folder for folder in seen if folder.exists()] == []
