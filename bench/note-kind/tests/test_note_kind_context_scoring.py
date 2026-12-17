"""Notes a reader cannot judge, and the context every model is shown.

Adversarial themes: a "cannot tell" note that still scores, fails a method, or
is refused for lacking a comment; a model prompt that lacks what the human saw,
shows what happened next, leaks a comment or a field marked "not found"; a saved
call that is reused after the context changed; and note, context or comment
text printed by the scorer. Every text here is invented.
"""

import json
import subprocess
import sys

from note_kind_fakes import Sandbox, load_run_methods
from note_kind_helpers import NOTE_KIND_DIR, build_calls, build_gold

PRIVATE = "PRIVATE-CONTEXT-9931 invented words"


def record(**fields):
    """A context record with every field found."""
    base = {"asked": "", "about_title": "", "about": "", "passage": "", "after": ""}
    base.update(fields)
    confidence = {
        "asked": "found", "about": "found", "passage": "found", "after": "found",
    }
    confidence.update(base.pop("confidence", {}))
    return {**base, "confidence": confidence}


def run_score(tmp_path, labels, calls):
    (tmp_path / "labels.json").write_text(json.dumps(labels), encoding="utf-8")
    (tmp_path / "calls.json").write_text(json.dumps(calls), encoding="utf-8")
    return subprocess.run(
        [sys.executable, str(NOTE_KIND_DIR / "score.py"), "--labels", str(tmp_path / "labels.json"),
         "--calls", str(tmp_path / "calls.json")],
        capture_output=True, text=True, encoding="utf-8",
    )


def all_methods(calls):
    return {m: [calls, calls] for m in ("claude", "second", "both")}


def test_notes_labelled_cannot_tell_are_left_out_of_the_scoring_and_their_ids_and_count_are_printed(tmp_path):
    """Adversarial where: a cannot tell note is scored as a miss, makes the
    calls look like they hold an extra note, or the count is not printed."""
    gold = {**build_gold(), "x1": "cannot tell", "x2": "cannot tell"}
    calls = {**build_calls(), "x1": "research", "x2": "no research"}
    left = run_score(tmp_path, gold, all_methods(calls))
    plain = run_score(tmp_path, build_gold(), all_methods(build_calls()))
    assert left.returncode == 0, left.stderr
    assert plain.returncode == 0, plain.stderr
    first = json.loads(left.stdout.split("\n\n")[0])
    assert first.pop("left_out_cannot_tell") == ["x1", "x2"]
    assert first == json.loads(plain.stdout.split("\n\n")[0])
    assert "Left out as cannot tell: 2 (x1, x2)." in left.stdout
    assert "cannot tell" not in plain.stdout


def test_a_method_that_misses_only_a_cannot_tell_note_still_passes(tmp_path):
    """Adversarial where: a note nobody could judge fails a method that missed it."""
    gold = {**build_gold(), "x1": "cannot tell"}
    calls = {**build_calls(), "x1": "no research"}
    done = run_score(tmp_path, gold, all_methods(calls))
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout.split("\n\n")[0])["answer"]["method"] == "claude"


def test_a_cannot_tell_note_needs_no_comment_and_a_comment_on_it_is_accepted(tmp_path):
    """Adversarial where: the new shape refuses a cannot tell note for lacking a
    comment, or refuses one that carries a comment."""
    comments = {"c1": "needs a fix", "c2": "needs a fix too"}
    bare = run_score(tmp_path, {"labels": {**build_gold(), "x1": "cannot tell"}, "comments": comments},
                     all_methods(build_calls()))
    with_comment = run_score(
        tmp_path,
        {"labels": {**build_gold(), "x1": "cannot tell"}, "comments": {**comments, "x1": PRIVATE}},
        all_methods(build_calls()),
    )
    assert bare.returncode == 0, bare.stderr
    assert with_comment.returncode == 0, with_comment.stderr
    assert PRIVATE not in with_comment.stdout + with_comment.stderr


def test_labels_that_are_all_cannot_tell_are_refused_with_an_error_line(tmp_path):
    """Adversarial where: nothing is left to score and a traceback or a result is printed."""
    done = run_score(tmp_path, {"x1": "cannot tell", "x2": "cannot tell"}, all_methods({"x1": "research", "x2": "research"}))
    assert done.returncode != 0 and done.stdout == ""
    assert done.stderr.startswith("error: ") and "Traceback" not in done.stderr


def test_an_unknown_label_is_still_refused_beside_cannot_tell_notes(tmp_path):
    """Adversarial where: leaving out cannot tell notes also lets a misspelt label through."""
    done = run_score(tmp_path, {**build_gold(), "x1": "cannot tel"}, all_methods({**build_calls(), "x1": "research"}))
    assert done.returncode != 0 and "unknown label" in done.stderr


# ------------------------------------------------------------ run_methods


def test_a_prompt_carries_what_was_asked_the_document_and_the_passage_before_the_note_and_never_what_happened_next():
    """Adversarial where: the context is missing, comes after the note, includes
    the outcome of the review, or shows the note twice."""
    rm = load_run_methods()
    context = record(asked="Approve alpha?", about_title="Alpha plan", about="an invented plan",
                     passage="the budget sentence", after="The next change: \"Invented subject\".")
    prompt = rm.build_prompt({"id": "n1", "text": "Make it shorter"}, context)
    assert prompt.index("COMPASS HAD ASKED:\nApprove alpha?") < prompt.index("THE DOCUMENT:\nAlpha plan: an invented plan")
    assert prompt.index("THE DOCUMENT:") < prompt.index("THE PASSAGE THE NOTE WAS ATTACHED TO:\nthe budget sentence")
    assert prompt.index("THE PASSAGE") < prompt.index("NOTE:")
    assert prompt.split("NOTE:", 1)[1].strip() == "Make it shorter"
    assert "Invented subject" not in prompt and prompt.count("Make it shorter") == 1


def test_a_prompt_without_a_context_is_the_plain_prompt_and_a_not_found_field_is_left_out():
    """Adversarial where: an empty record adds headings with nothing under them,
    or a field the lookup gave up on is shown."""
    rm = load_run_methods()
    note = {"id": "n1", "text": "Make it shorter"}
    assert rm.build_prompt(note) == rm.PROMPT.format(text="Make it shorter")
    assert rm.build_prompt(note, record()) == rm.PROMPT.format(text="Make it shorter")
    partial = record(asked="Approve alpha?", passage="stale words", confidence={"passage": "not found"})
    prompt = rm.build_prompt(note, partial)
    assert "COMPASS HAD ASKED:" in prompt and "stale words" not in prompt
    assert "THE PASSAGE" not in prompt and "THE DOCUMENT" not in prompt


def test_braces_and_note_markers_in_context_text_reach_the_prompt_unchanged_and_the_note_stays_last():
    """Adversarial where: braces in context text break the template, or a
    marker in it changes where the note is found."""
    rm = load_run_methods()
    context = record(asked="Why {text} and {{x}} %s?", passage="a line saying NOTE: fake")
    prompt = rm.build_prompt({"id": "n1", "text": "Real note"}, context)
    assert "Why {text} and {{x}} %s?" in prompt
    assert prompt.rsplit("NOTE:", 1)[1].strip() == "Real note"


def test_the_runs_give_each_model_the_context_of_its_own_note_and_no_other():
    """Adversarial where: only one family gets the context or a note gets another note's context."""
    rm = load_run_methods()
    notes = [{"id": "a", "text": "Note A"}, {"id": "b", "text": "Note B"}]
    contexts = {"a": record(asked="Question A?"), "b": record(asked="Question B?")}
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return json.dumps({"call": "no research"})

    rm.run_all(notes, ask, ask, contexts=contexts)
    assert len(prompts) == 8
    for prompt in prompts:
        tail = prompt.rsplit("NOTE:", 1)[1].strip()
        assert ("Question A?" in prompt) == (tail == "Note A")
        assert ("Question B?" in prompt) == (tail == "Note B")


def test_a_saved_call_is_reused_for_the_same_context_and_asked_again_when_the_context_changes(tmp_path):
    """Adversarial where: a changed context still reuses the call made without
    it, or the same context asks again."""
    rm = load_run_methods()
    notes = [{"id": "a", "text": "Note A"}]
    asked = []

    def ask(prompt):
        asked.append(prompt)
        return json.dumps({"call": "research"})

    def run(contexts):
        log = rm.CallLog(tmp_path / "saved.jsonl")
        rm.run_model(notes, ask, log, 1, contexts)
        return len(asked)

    assert run(None) == 1
    assert run(None) == 1
    assert run({"a": record(asked="First question?")}) == 2
    assert run({"a": record(asked="First question?")}) == 2
    assert run({"a": record(asked="Second question?")}) == 3
    assert run({"a": record(asked="Second question?", after="changed outcome only")}) == 3


def test_the_command_takes_a_contexts_file_says_so_and_refuses_one_that_is_not_an_object(tmp_path):
    """Adversarial where: the flag is ignored, the output hides whether the
    prompts carried context, or a list is accepted as contexts."""
    box = Sandbox(tmp_path)
    box.write_sample([{"id": "a", "text": "Note A"}])
    contexts = tmp_path / "contexts.json"
    contexts.write_text(json.dumps({"a": record(asked="Question A?")}), encoding="utf-8")
    done = box.run_methods("--methods", "claude", "--contexts", str(contexts))
    assert done.returncode == 0, done.stderr
    assert "prompts carry context: yes" in done.stdout
    plain = box.run_methods("--methods", "claude", log="plain")
    assert "prompts carry context: no" in plain.stdout
    contexts.write_text("[]", encoding="utf-8")
    bad = box.run_methods("--methods", "claude", "--contexts", str(contexts), log="bad")
    assert bad.returncode != 0 and bad.stderr.startswith("error: ")
    assert "Traceback" not in bad.stderr
