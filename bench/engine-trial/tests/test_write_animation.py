"""Tests of the dry run of `write_animation.py` and of the probe's syntax: the
planned calls are listed and nothing is written, and the helpers read an
answer's code block and keep the repair prompt tied to the original."""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

import write_animation

TRIAL = Path(__file__).resolve().parent.parent


def test_dry_run_lists_every_planned_call_and_writes_nothing_outside_the_work_folder(tmp_path):
    work = tmp_path / "work"
    before = sorted(path.name for path in TRIAL.rglob("*") if "__pycache__" not in path.parts)
    done = subprocess.run([sys.executable, str(TRIAL / "write_animation.py"), "--work", str(work), "--dry-run"],
                          capture_output=True, text=True)
    after = sorted(path.name for path in TRIAL.rglob("*") if "__pycache__" not in path.parts)
    assert done.returncode == 0
    assert not work.exists()
    assert before == after
    lines = [line for line in done.stdout.splitlines() if line.startswith(("baseline", "still", "animation"))]
    runs = 2
    contents = len(write_animation.CONTENTS)
    assert len(lines) == 1 + contents * runs + len(write_animation.CANDIDATES) * contents * runs
    assert any("candidate=manim" in line and "content=flow" in line and "run=2" in line for line in lines)


def test_dry_run_with_a_named_candidate_lists_only_that_candidate(tmp_path):
    done = subprocess.run([sys.executable, str(TRIAL / "write_animation.py"), "--work", str(tmp_path / "w"),
                           "--dry-run", "--candidates", "waapi", "--contents", "flow", "--runs", "1"],
                          capture_output=True, text=True)
    lines = [line for line in done.stdout.splitlines() if line.startswith("animation")]
    assert len(lines) == 1 and "candidate=waapi" in lines[0]


def test_an_editor_only_candidate_is_refused_a_call(tmp_path):
    done = subprocess.run([sys.executable, str(TRIAL / "write_animation.py"), "--work", str(tmp_path / "w"),
                           "--dry-run", "--candidates", "rive"], capture_output=True, text=True)
    assert done.returncode != 0
    assert "editor-only" in done.stderr


def test_the_first_code_block_of_an_answer_is_the_code():
    answer = "Here:\n```js\nconst a = 1;\n```\nand\n```js\nconst b = 2;\n```"
    assert write_animation.extract_code(answer) == "const a = 1;"


def test_an_answer_with_no_code_block_has_no_code():
    assert write_animation.extract_code("I could not do it.") is None


def test_the_repair_prompt_keeps_the_original_task_the_code_and_the_error():
    prompt = write_animation.repair_prompt("TASK TEXT", "broken()", "ReferenceError: x")
    assert "TASK TEXT" in prompt and "broken()" in prompt and "ReferenceError: x" in prompt


def test_the_animation_prompt_names_the_candidates_guide_and_every_step():
    content = write_animation.build_pages.load_content("flow")
    prompt = write_animation.animation_prompt("lottie", content)
    assert "lottie-web" in prompt
    for step in content["steps"]:
        assert step["words"] in prompt


def test_the_manim_prompt_does_not_carry_the_script_contract():
    content = write_animation.build_pages.load_content("flow")
    assert "CompassMotion.register({ play" not in write_animation.animation_prompt("manim", content)


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_the_probe_and_the_engine_bundler_pass_a_syntax_check():
    for name in ("play_probe.mjs", "bundle_engine.mjs"):
        done = subprocess.run(["node", "--check", str(TRIAL / name)], capture_output=True, text=True)
        assert done.returncode == 0, done.stderr


def test_a_call_found_in_the_log_is_not_asked_again(tmp_path):
    log = write_animation.CallLog(tmp_path / "calls.jsonl")
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return "```js\nx\n```", {"input_tokens": 500, "output_tokens": 40}

    first = write_animation.call(ask, log, 100, "k", "prompt")
    second = write_animation.call(ask, log, 100, "k", "prompt")
    assert first == second == ("```js\nx\n```", 400, 40)
    assert len(asked) == 1
    assert write_animation.CallLog(tmp_path / "calls.jsonl").get("k", "prompt") is not None


def test_a_changed_prompt_is_asked_again(tmp_path):
    log = write_animation.CallLog(tmp_path / "calls.jsonl")
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return "text", {"input_tokens": 10, "output_tokens": 1}

    write_animation.call(ask, log, 0, "k", "one")
    write_animation.call(ask, log, 0, "k", "two")
    assert asked == ["one", "two"]


def test_input_tokens_below_the_baseline_count_as_zero(tmp_path):
    log = write_animation.CallLog(tmp_path / "calls.jsonl")
    _, tokens_in, _ = write_animation.call(lambda p: ("t", {"input_tokens": 5, "output_tokens": 1}), log, 100, "k", "p")
    assert tokens_in == 0


def test_each_model_call_removes_its_working_folder_with_read_only_files(monkeypatch):
    seen = []
    reply = json.dumps({"result": "ok", "usage": {}}).encode("utf-8")

    def run(command, **kwargs):
        folder = Path(kwargs["cwd"])
        seen.append(folder)
        (folder / "left-behind").write_text("x", encoding="utf-8")
        os.chmod(folder / "left-behind", stat.S_IREAD)
        kwargs["stdout"].write(reply)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(write_animation.shutil, "which", lambda name: name)
    monkeypatch.setattr(write_animation.subprocess, "run", run)
    ask = write_animation.make_ask()
    ask("first")
    ask("second")
    assert len(seen) == 2
    assert [folder for folder in seen if folder.exists()] == []
