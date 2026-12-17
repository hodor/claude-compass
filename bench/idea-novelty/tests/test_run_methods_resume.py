"""A measurement run saves each labelled idea as it is parsed and resumes from the saved rows.

A rows file `<out>/rows-<family>-<method>.jsonl` holds a header line (the hash of
the set file) followed by one JSON line per labelled idea. A rerun with the same
`--out` asks the model only for the ideas that have no row. A failed model call
is retried, then the run stops with the saved rows kept.

Adversarial themes: a run that dies mid-method losing the finished methods, a
resume that asks again for ideas it already has, rows from another set mixed
into a table, a torn last line or a byte-order mark breaking the reader, a
duplicate row counted twice, and a resumed table differing from a one-go table.
"""

import json

import pytest

from helpers import FakeModel, load

DOCS = {
    "spec": (
        "Research is planned with the human before any search runs.\n\n"
        "The plan names the question, where to search, and how deep to go."
    ),
    "skill": "Findings carry a confidence level and a source.\n\nTasks trace to an approved spec.",
}
IDEA_COUNT = 5
SET_IDS = [f"r-{n}" for n in range(1, IDEA_COUNT + 1)]


def make_idea(n):
    return {
        "id": f"r-{n}",
        "label": "held" if n % 2 else "new",
        "title": f"Idea {n}.",
        "text": f"idea number {n} about a plan",
        "passage": "The plan names the question" if n % 2 else None,
    }


def write_world(tmp_path, count=IDEA_COUNT):
    """A set file, one document file and an out folder path."""
    set_path = tmp_path / "final.json"
    set_path.write_text(json.dumps([make_idea(n) for n in range(1, count + 1)]), encoding="utf-8")
    doc = tmp_path / "spec.md"
    doc.write_text(DOCS["spec"] + "\n\n" + DOCS["skill"], encoding="utf-8")
    return set_path, doc, tmp_path / "out"


def idea_number(prompt):
    return int(prompt.split("idea number ")[1].split(" ")[0])


def answer_for(prompt):
    n = idea_number(prompt)
    if n % 2:
        return {"label": "held", "passage": "The plan names the question"}
    return {"label": "new", "passage": None}


def make_model(break_at=None):
    """A model answering every idea; it raises on the idea number `break_at`."""

    def reply(prompt):
        if break_at is not None and idea_number(prompt) == break_at:
            raise RuntimeError("claude exited 1: sign-in lapsed")
        return answer_for(prompt)

    return FakeModel(reply, tokens=lambda prompt: 10 * idea_number(prompt))


class Sleeper:
    def __init__(self):
        self.waits = []

    def __call__(self, seconds):
        self.waits.append(seconds)


def run_main(run_methods, monkeypatch, paths, model, *, methods="whole", sleeper=None, extra=()):
    set_path, doc, out = paths
    monkeypatch.setattr(run_methods, "make_ask", lambda family: model)
    return run_methods._main(
        ["--methods", methods, "--set", str(set_path), "--documents", str(doc),
         "--out", str(out), "--cutoff", "1.0", *extra],
        sleep=sleeper or Sleeper(),
    )


def read_lines(path):
    return path.read_text(encoding="utf-8-sig").splitlines()


def read_saved_rows(path):
    """The row lines of a rows file; an unparseable line is skipped."""
    rows = []
    for line in read_lines(path):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if "set_hash" not in data:
            rows.append(data)
    return rows


def test_each_idea_is_on_disk_before_the_next_idea_is_asked(monkeypatch, tmp_path):
    """Adversarial where: rows are collected in memory and written when the
    method ends, so a crash on the last idea loses every earlier one."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    rows_file = paths[2] / "rows-claude-whole.jsonl"
    seen = []

    def reply(prompt):
        seen.append(len(read_saved_rows(rows_file)) if rows_file.exists() else 0)
        return answer_for(prompt)

    run_main(run_methods, monkeypatch, paths, FakeModel(reply))
    assert seen == [0, 1, 2, 3, 4]


def test_the_rows_file_starts_with_the_hash_of_the_set_and_holds_one_line_per_idea(
    monkeypatch, tmp_path
):
    """Adversarial where: the header is missing, so a later run cannot tell which
    set the rows were made from; or a row lacks a field the scorer reads."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    run_main(run_methods, monkeypatch, paths, make_model())
    lines = read_lines(paths[2] / "rows-claude-whole.jsonl")
    header = json.loads(lines[0])
    assert len(header["set_hash"]) == 64
    rows = [json.loads(line) for line in lines[1:]]
    assert [row["id"] for row in rows] == SET_IDS
    assert all(set(row) == {"id", "label", "passage", "tokens"} for row in rows)
    assert [row["tokens"] for row in rows] == [10, 20, 30, 40, 50]


def test_a_failed_call_is_retried_twice_with_a_wait_then_the_run_stops_naming_the_idea(
    monkeypatch, tmp_path
):
    """Adversarial where: the first sign-in lapse ends the run, the retry count
    is off by one, no wait separates the attempts, or the error does not name
    the idea."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    model, sleeper = make_model(break_at=3), Sleeper()
    with pytest.raises(run_methods.MethodFailed) as caught:
        run_main(run_methods, monkeypatch, paths, model, sleeper=sleeper)
    assert "r-3" in str(caught.value)
    assert sum(1 for p in model.prompts if idea_number(p) == 3) == 3
    assert len(sleeper.waits) == 2 and all(w > 0 for w in sleeper.waits)
    assert [row["id"] for row in read_saved_rows(paths[2] / "rows-claude-whole.jsonl")] == ["r-1", "r-2"]


@pytest.mark.parametrize("failure", ["exit", "timeout", "unparseable"])
def test_a_call_that_recovers_on_a_retry_leaves_no_trace_in_the_rows(monkeypatch, tmp_path, failure):
    """Adversarial where: only one failure kind is retried, so a timeout or an
    unparseable reply still ends the run; or the retried idea is saved twice."""
    import subprocess

    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    calls = {"n": 0}

    def reply(prompt):
        if idea_number(prompt) == 2:
            calls["n"] += 1
            if calls["n"] == 1:
                if failure == "exit":
                    raise RuntimeError("claude exited 1")
                if failure == "timeout":
                    raise subprocess.TimeoutExpired("claude", 900)
                return "I cannot tell."
        return answer_for(prompt)

    sleeper = Sleeper()
    run_main(run_methods, monkeypatch, paths, FakeModel(reply), sleeper=sleeper)
    assert len(sleeper.waits) == 1
    rows = read_saved_rows(paths[2] / "rows-claude-whole.jsonl")
    assert [row["id"] for row in rows] == SET_IDS


def test_a_rerun_asks_only_for_the_ideas_without_a_row(monkeypatch, tmp_path):
    """Adversarial where: the resume starts over, or skips the idea that failed,
    or asks again for ideas it already holds."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    with pytest.raises(run_methods.MethodFailed):
        run_main(run_methods, monkeypatch, paths, make_model(break_at=3))
    resumed = make_model()
    run_main(run_methods, monkeypatch, paths, resumed)
    assert [idea_number(p) for p in resumed.prompts] == [3, 4, 5]
    rows = read_saved_rows(paths[2] / "rows-claude-whole.jsonl")
    assert [row["id"] for row in rows] == SET_IDS


def test_a_method_whose_rows_cover_the_set_makes_no_model_call(monkeypatch, tmp_path):
    """Adversarial where: a finished method is asked again, which bills the whole
    method a second time."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    run_main(run_methods, monkeypatch, paths, make_model())
    again = make_model()
    run_main(run_methods, monkeypatch, paths, again)
    assert again.prompts == []


def test_a_finished_method_is_scored_to_disk_before_the_next_method_starts(monkeypatch, tmp_path):
    """Adversarial where: results are written only when every method is done, so
    a failure in a later method loses the earlier method's result."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)

    def reply(prompt):
        if "passages below" in prompt:
            raise RuntimeError("claude exited 1")
        return answer_for(prompt)

    with pytest.raises(run_methods.MethodFailed):
        run_main(run_methods, monkeypatch, paths, FakeModel(reply), methods="whole,retrieve",
                 sleeper=Sleeper())
    scored = json.loads((paths[2] / "scored-claude-whole.json").read_text(encoding="utf-8"))
    assert scored["accuracy"] == 1.0
    assert not (paths[2] / "results-claude.json").exists()


def test_the_table_and_verdict_of_a_resumed_run_equal_those_of_a_one_go_run(
    monkeypatch, tmp_path, capsys
):
    """Adversarial where: rows read back from disk change type or order, or the
    token counts of the first attempt are lost, so the resumed table differs."""
    run_methods = load("run_methods")
    methods = "whole,retrieve,ranker"
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    one_go = write_world(tmp_path / "a")
    run_main(run_methods, monkeypatch, one_go, make_model(), methods=methods)
    expected = capsys.readouterr().out

    resumed = write_world(tmp_path / "b")
    with pytest.raises(run_methods.MethodFailed):
        run_main(run_methods, monkeypatch, resumed, make_model(break_at=4), methods=methods)
    capsys.readouterr()
    run_main(run_methods, monkeypatch, resumed, make_model(), methods=methods)
    assert capsys.readouterr().out == expected
    assert "The best method is" in expected
    first = json.loads((one_go[2] / "results-claude.json").read_text(encoding="utf-8"))
    second = json.loads((resumed[2] / "results-claude.json").read_text(encoding="utf-8"))
    assert first == second


def test_rows_of_the_old_partial_file_are_read_and_not_asked_again(monkeypatch, tmp_path):
    """Adversarial where: the 157 rows an earlier run saved in the old format are
    ignored and billed again."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    paths[2].mkdir()
    old = [
        {"id": f"r-{n}", "label": "new", "passage": None, "tokens": 7} for n in (1, 2)
    ]
    (paths[2] / "partial-claude-whole.json").write_text(json.dumps(old), encoding="utf-8")
    model = make_model()
    run_main(run_methods, monkeypatch, paths, model)
    assert [idea_number(p) for p in model.prompts] == [3, 4, 5]
    rows = read_saved_rows(paths[2] / "rows-claude-whole.jsonl")
    assert [row["id"] for row in rows] == SET_IDS
    assert [row["tokens"] for row in rows[:2]] == [7, 7]
    assert (paths[2] / "partial-claude-whole.json").exists()


def test_a_row_for_an_idea_outside_the_set_is_refused_with_a_message(monkeypatch, tmp_path):
    """Adversarial where: a stray row is scored, so the scorer later fails on an
    unknown idea, or the row quietly goes missing from the table."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    run_main(run_methods, monkeypatch, paths, make_model())
    rows_file = paths[2] / "rows-claude-whole.jsonl"
    with rows_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps({"id": "zz-9", "label": "new", "passage": None, "tokens": 1}) + "\n")
    model = make_model()
    with pytest.raises(ValueError, match="zz-9"):
        run_main(run_methods, monkeypatch, paths, model)
    assert model.prompts == []


def test_an_old_partial_row_for_an_idea_outside_the_set_is_refused(monkeypatch, tmp_path):
    """Adversarial where: the old format is trusted without checking its ids."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    paths[2].mkdir()
    old = [{"id": "zz-9", "label": "new", "passage": None, "tokens": 1}]
    (paths[2] / "partial-claude-whole.json").write_text(json.dumps(old), encoding="utf-8")
    model = make_model()
    with pytest.raises(ValueError, match="zz-9"):
        run_main(run_methods, monkeypatch, paths, model)
    assert model.prompts == []


def test_rows_made_from_a_different_set_are_refused_and_nothing_is_mixed(monkeypatch, tmp_path):
    """Adversarial where: the set file changed between runs (an idea reworded,
    labels settled) and old rows are scored against the new set."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    with pytest.raises(run_methods.MethodFailed):
        run_main(run_methods, monkeypatch, paths, make_model(break_at=4))
    ideas = json.loads(paths[0].read_text(encoding="utf-8"))
    ideas[0]["text"] = "idea number 1 about a plan, reworded"
    paths[0].write_text(json.dumps(ideas), encoding="utf-8")
    before = (paths[2] / "rows-claude-whole.jsonl").read_bytes()
    model = make_model()
    with pytest.raises(ValueError, match="different set"):
        run_main(run_methods, monkeypatch, paths, model)
    assert model.prompts == []
    assert (paths[2] / "rows-claude-whole.jsonl").read_bytes() == before


def test_retrieve_rows_made_with_another_passage_count_are_refused(monkeypatch, tmp_path):
    """Adversarial where: rows labelled from five passages are resumed with a run
    asking for two, so one table mixes two methods."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    with pytest.raises(run_methods.MethodFailed):
        run_main(run_methods, monkeypatch, paths, make_model(break_at=4), methods="retrieve")
    model = make_model()
    with pytest.raises(ValueError, match="k"):
        run_main(run_methods, monkeypatch, paths, model, methods="retrieve", extra=("--k", "2"))
    assert model.prompts == []


def test_a_torn_last_line_and_a_byte_order_mark_are_tolerated(monkeypatch, tmp_path):
    """Adversarial where: a process killed mid-write leaves half a line and the
    reader raises, or the next appended row joins the torn line; an editor that
    saved the file with a byte-order mark breaks the header read."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    with pytest.raises(run_methods.MethodFailed):
        run_main(run_methods, monkeypatch, paths, make_model(break_at=4))
    rows_file = paths[2] / "rows-claude-whole.jsonl"
    text = rows_file.read_text(encoding="utf-8")
    rows_file.write_bytes(b"\xef\xbb\xbf" + text.encode("utf-8") + b'{"id": "r-4", "lab')
    model = make_model()
    run_main(run_methods, monkeypatch, paths, model)
    assert [idea_number(p) for p in model.prompts] == [4, 5]
    rows = read_saved_rows(rows_file)
    assert [row["id"] for row in rows] == SET_IDS


def test_duplicate_rows_for_one_idea_keep_the_first(monkeypatch, tmp_path):
    """Adversarial where: the later duplicate wins, or both are scored and the
    scorer refuses two predictions for one idea."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    run_main(run_methods, monkeypatch, paths, make_model())
    rows_file = paths[2] / "rows-claude-whole.jsonl"
    flipped = {"id": "r-1", "label": "new", "passage": None, "tokens": 999}
    with rows_file.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(flipped) + "\n")
    model = make_model()
    run_main(run_methods, monkeypatch, paths, model)
    assert model.prompts == []
    predictions = json.loads((paths[2] / "predictions-claude.json").read_text(encoding="utf-8"))
    first = [row for row in predictions["whole"] if row["id"] == "r-1"]
    assert len(first) == 1 and first[0]["label"] == "held" and first[0]["tokens"] == 10


def test_families_keep_separate_rows(monkeypatch, tmp_path):
    """Adversarial where: the codex run resumes from the claude rows, so the two
    families' tables are the same rows."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    run_main(run_methods, monkeypatch, paths, make_model())
    codex = make_model()
    run_main(run_methods, monkeypatch, paths, codex, extra=("--family", "codex"))
    assert len(codex.prompts) == IDEA_COUNT
    assert (paths[2] / "rows-codex-whole.jsonl").exists()


def test_the_ranker_writes_no_rows_file_and_asks_no_model(monkeypatch, tmp_path):
    """Adversarial where: the free ranker is stored as rows made with one cut-off
    and later reused under another."""
    run_methods = load("run_methods")
    paths = write_world(tmp_path)
    model = make_model()
    run_main(run_methods, monkeypatch, paths, model, methods="ranker")
    assert model.prompts == []
    assert not (paths[2] / "rows-claude-ranker.jsonl").exists()
