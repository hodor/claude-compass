"""Tests for `live_round.py`, the headless reproduction of a web review send
that gets no answer.

Adversarial themes: a "done" or "send answered" test that reads a boolean
`after_send` or an `after_send` one below the newest send as answered; a
finding that counts a snapshot taken while a waiting command runs; a symptom
declared for a busy page that already says nobody listens, or for a busy
stretch shorter than the silence limit; a classification that reads the
snapshot taken before the send; a run that is allowed without `--headless`;
and, in the browser, a scenario whose rows lack the page, bar and file record
or that opens a window.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

import live_round as lr  # noqa: E402
import review_browser  # noqa: E402

CHROME = review_browser.find_chrome()
NO_BROWSER = pytest.mark.skipif(CHROME is None, reason="no headless Chrome or Edge installed")
NO_NODE = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")

SEND_1 = ["<id>.notes.1.json", "<id>.request.json", "<id>.send.1.json"]
SEND_1_TAKEN = [*SEND_1, "<id>.send.1.taken"]
SEND_2 = [*SEND_1_TAKEN, "<id>.send.2.json"]
DONE_1 = {"state": "done", "after_send": 1, "text": "Ready", "step": None, "of": None}


def snapshot(t, files=SEND_1, status=None, waiter=False, look="working", send_disabled=True, bar="open",
             status_words="", hint="", character_words=""):
    return {"step": "x", "t": t, "files": files, "status": status, "waiter_running": waiter,
            "page": {"look": look, "send_disabled": send_disabled, "status": status_words, "hint": hint,
                     "band": "", "character_words": character_words},
            "bar": {"state": bar, "text": "Ready for you", "note": ""}}


# ----- what the human can read

def test_words_that_say_nobody_listens_are_found_in_every_place_the_human_reads():
    for place in ("hint", "character_words", "status_words"):
        assert lr.says_nobody_listens(snapshot(2, **{place: "Saved. Compass is not listening"})), place
    assert lr.says_nobody_listens({"page": None, "bar": {"text": "No agent is running", "note": ""}})


def test_words_that_only_say_working_do_not_say_nobody_listens():
    assert not lr.says_nobody_listens(snapshot(2, character_words="Working on your notes",
                                               status_words="Compass is working"))
    assert not lr.says_nobody_listens({"page": None, "bar": None})


def test_the_sends_still_untaken_are_the_ones_without_a_taken_marker():
    assert lr.untaken_sends(SEND_1) == [1]
    assert lr.untaken_sends(SEND_1_TAKEN) == []
    assert lr.untaken_sends(SEND_2) == [2]
    assert lr.untaken_sends(["<id>.send.12.json", "<id>.send.1.taken"]) == [12]


def test_a_send_is_answered_only_by_a_done_status_written_at_or_after_it():
    assert lr.unanswered(SEND_1_TAKEN, None)
    assert lr.unanswered(SEND_1_TAKEN, {"state": "working", "after_send": 1})
    assert not lr.unanswered(SEND_1_TAKEN, DONE_1)
    assert lr.unanswered(SEND_2, DONE_1), "a done written before the newest send answers an earlier one"
    assert not lr.unanswered(SEND_2, {**DONE_1, "after_send": 2})
    assert lr.unanswered(SEND_1_TAKEN, {**DONE_1, "after_send": True}), "a boolean is no send number"
    assert lr.unanswered(SEND_1_TAKEN, {**DONE_1, "after_send": None})
    assert not lr.unanswered(["<id>.notes.1.json"], None), "no send, nothing to answer"


# ----- the finding

def test_a_page_busy_for_twelve_seconds_with_no_listener_and_no_word_is_the_symptom():
    steps = [snapshot(None, files=["<id>.notes.1.json"], send_disabled=False, look="waiting"),
             snapshot(0.5), snapshot(12)]
    found = lr.classify(steps)
    assert found["symptom"] is True
    assert found["busy_without_listener_seconds"] == 12.0
    assert found["says_nobody_listens"] is False


def test_a_page_last_seen_busy_before_the_silence_limit_is_not_the_symptom():
    found = lr.classify([snapshot(0.5), snapshot(lr.SILENT_SECONDS - 0.1)])
    assert found["symptom"] is False


def test_a_page_seen_busy_at_the_silence_limit_is_the_symptom():
    assert lr.classify([snapshot(lr.SILENT_SECONDS)])["symptom"] is True


def test_a_page_that_says_nobody_listens_is_not_the_symptom():
    found = lr.classify([snapshot(0.5), snapshot(9, hint="Saved. Compass is not listening")])
    assert found["says_nobody_listens"] is True
    assert found["symptom"] is False


def test_a_step_that_records_the_output_of_a_waiting_command_that_took_the_send_is_not_counted_busy():
    steps = [snapshot(0.5), {**snapshot(30), "output": ["sent 1"]}]
    assert lr.classify(steps)["busy_without_listener_seconds"] == 0.5


def test_a_snapshot_with_a_running_waiting_command_does_not_count_as_busy_without_a_listener():
    found = lr.classify([snapshot(0.5, waiter=True), snapshot(20, waiter=True)])
    assert found["busy_without_listener_seconds"] == 0.0
    assert found["symptom"] is False


def test_snapshots_taken_before_the_send_are_left_out():
    found = lr.classify([snapshot(None, send_disabled=False, look="waiting")])
    assert found == {"busy_without_listener_seconds": 0.0, "says_nobody_listens": False,
                     "claims_done_while_untaken": False, "bar_says_ready_while_page_busy": False,
                     "send_open_while_unanswered": False, "symptom": False}


def test_a_page_that_says_done_over_an_untaken_send_is_the_symptom_at_once():
    found = lr.classify([snapshot(0.5, files=SEND_2, status=DONE_1, look="done", send_disabled=False,
                                  status_words="Compass is done: ready for your review")])
    assert found["claims_done_while_untaken"] is True
    assert found["symptom"] is True


def test_a_done_over_a_taken_and_answered_send_is_not_a_claim():
    found = lr.classify([snapshot(0.5, files=SEND_1_TAKEN, status=DONE_1, look="done", send_disabled=False,
                                  status_words="Compass is done: ready for your review")])
    assert found["claims_done_while_untaken"] is False
    assert found["symptom"] is False


def test_a_bar_that_says_ready_while_the_page_is_busy_with_an_unanswered_send_is_reported():
    assert lr.classify([snapshot(1, bar="open")])["bar_says_ready_while_page_busy"] is True
    assert lr.classify([snapshot(1, bar="working")])["bar_says_ready_while_page_busy"] is False
    assert lr.classify([snapshot(1, bar="open", files=SEND_1_TAKEN, status=DONE_1, look="done",
                                 send_disabled=False)])["bar_says_ready_while_page_busy"] is False


def test_send_on_while_the_newest_send_is_unanswered_is_reported_only_when_send_is_on():
    assert lr.classify([snapshot(1, send_disabled=False, look="waiting")])["send_open_while_unanswered"] is True
    assert lr.classify([snapshot(1, send_disabled=True)])["send_open_while_unanswered"] is False


# ----- the command line

def test_a_run_without_headless_is_refused_before_anything_starts():
    with pytest.raises(SystemExit) as stopped:
        lr.main([])
    assert stopped.value.code == 2


def test_an_empty_list_of_causes_is_refused():
    with pytest.raises(SystemExit) as stopped:
        lr.main(["--headless", "--only"])
    assert stopped.value.code == 2


def test_an_unknown_cause_is_refused_naming_it(capsys):
    with pytest.raises(SystemExit) as stopped:
        lr.main(["--headless", "--only", "no_such_cause"])
    assert stopped.value.code == 2
    assert "no_such_cause" in capsys.readouterr().err


def test_every_cause_has_a_sentence_for_a_title():
    for name, fn in lr.CAUSES.items():
        assert fn.__doc__ and " ".join(fn.__doc__.split()).endswith("."), name


def test_the_obsidian_script_runs_no_test_of_the_copied_file_and_reads_its_fixtures_in_place():
    source = lr.obsidian_source()
    assert 'require("node:test")' not in source
    assert "__dirname" not in source
    assert json.dumps(str(lr.OBSIDIAN_TESTS)) in source
    assert "process.exit(0)" in source
    assert "OBSIDIAN_ROW " in source


# ----- the browser and the Obsidian host

@NO_BROWSER
def test_a_send_with_no_waiting_command_leaves_the_page_busy_and_silent_and_opens_no_window(tmp_path):
    out = tmp_path / "rows.jsonl"
    assert lr.main(["--headless", "--only", "no_waiting_command_at_send", "--out", str(out)]) == 0
    rows = [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines()]
    assert [r["cause"] for r in rows] == ["no_waiting_command_at_send"]
    row = rows[0]
    assert row["unexpected_launches"] == []
    first, sent = row["steps"][0], row["steps"][1]
    assert first["t"] is None and first["page"]["send_disabled"] is False
    assert sent["page"]["look"] == "working" and sent["page"]["send_disabled"] is True
    assert "<id>.send.1.json" in sent["files"] and "<id>.send.1.taken" not in sent["files"]
    assert row["steps"][-1]["files"][-1] == "<id>.send.1.taken", "the waiting command that starts last takes it"
    assert row["finding"]["symptom"] is True


@NO_BROWSER
def test_a_waiting_command_killed_before_its_marker_prints_the_same_send_again(tmp_path):
    out = tmp_path / "rows.jsonl"
    assert lr.main(["--headless", "--only", "waiting_command_killed_between_its_print_and_its_marker",
                    "--out", str(out)]) == 0
    row = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert row["same_send_printed_twice"] is True
    assert row["first_wait_output"] == row["second_wait_output"]
    assert row["unexpected_launches"] == []


@NO_NODE
def test_a_failed_send_in_the_obsidian_host_shows_a_toast_and_tells_the_page_nothing(tmp_path):
    out = tmp_path / "rows.jsonl"
    assert lr.main(["--headless", "--only", lr.OBSIDIAN_CAUSE, "--out", str(out)]) == 0
    row = json.loads(out.read_text(encoding="utf-8").splitlines()[0])
    assert row["host_posts_send_failed"] is False
    assert len(row["steps"]) == 2
    for step in row["steps"]:
        assert step["toasts"] and "failed" in step["toasts"][0]
        assert step["send_files"] == []
        assert "send-failed" not in step["posted_after"]


def leave_read_only_file(folder):
    """A file a child process left behind, which a plain removal cannot take."""
    path = Path(folder) / "left-behind"
    path.write_text("x", encoding="utf-8")
    os.chmod(path, stat.S_IREAD)


def test_the_obsidian_scenario_folder_is_removed_with_read_only_files(monkeypatch):
    seen = []

    def run(command, **kwargs):
        seen.append(Path(kwargs["cwd"]))
        leave_read_only_file(kwargs["cwd"])
        return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

    monkeypatch.setattr(lr.shutil, "which", lambda name: name)
    monkeypatch.setattr(lr, "obsidian_source", lambda: "")
    monkeypatch.setattr(lr.subprocess, "run", run)
    assert "error" in lr.play_obsidian()
    assert seen and not seen[0].exists()


def test_a_scratch_project_of_the_round_is_removed_with_its_git_objects():
    project = review_browser.GardenProject()
    project.remove()
    assert not project.base.exists()
