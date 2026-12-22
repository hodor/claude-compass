"""The slide fact-check prototype: statements, scoring, prompts and runs.

Adversarial themes: a check that misses one planted mistake still passing; a
third false alarm slipping under the limit; a flag that names no mistake
counted as a catch; a flag on a supported statement hidden because it carries
no words; one run standing for two; a cheaper check that fails winning on
tokens; the notes check leaking plan lines its slide never cites; a statement
read under the wrong slide's lines; a quote mapped to the wrong statement of
its card; a model reply in an unexpected form scored as a clean page; and a
run writing outside its scratch folder.

No test starts a model: each model is a function the tests pass in or
replace.
"""

import importlib
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parents[1]
FIXTURES = HERE / "fixtures"
MODULES = ("build_set", "score", "run_checks")


def load_modules():
    """The prototype's modules, imported with this folder first on the path so
    a `score.py` of another bench never answers for them."""
    held = {name: sys.modules.pop(name, None) for name in MODULES}
    sys.path.insert(0, str(HERE))
    try:
        loaded = {name: importlib.import_module(name) for name in MODULES}
    finally:
        sys.path.remove(str(HERE))
        for name in MODULES:
            sys.modules.pop(name, None)
            if held[name] is not None:
                sys.modules[name] = held[name]
    return loaded


MODS = load_modules()
build_set = MODS["build_set"]
score = MODS["score"]
run_checks = MODS["run_checks"]


def deck_a():
    return build_set.load_set(FIXTURES / "deck-a")


def flags_for(folder_set, labels, problem="the plan does not say this"):
    """`{id: problem}` flagging every statement with one of `labels`."""
    return {i: problem for i, row in folder_set["labels"].items()
            if row["label"] in labels}


def perfect_flags(folder_set):
    return flags_for(folder_set, build_set.REQUIRED)


# ----- statements and their lines


def test_deck_a_reads_29_statements_each_with_its_slides_lines():
    """Adversarial where: a statement is read under the wrong slide's note, a
    table row or a split sentence goes missing, or a slide's note is lost."""
    statements = deck_a()["statements"]
    assert len(statements) == 29
    by_slide = {}
    for s in statements:
        by_slide.setdefault(s["slide"], []).append(s)
    assert [len(by_slide[n]) for n in sorted(by_slide)] == [4, 5, 5, 5, 5, 5]
    assert by_slide[1][0]["lines"][0] == 12
    assert 37 in by_slide[1][1]["lines"] and 45 in by_slide[1][3]["lines"]
    assert by_slide[5][0]["lines"] == list(range(124, 132))
    assert all(s["lines"] == by_slide[s["slide"]][0]["lines"]
               for s in statements)
    assert [s["id"] for s in statements] == ["S%02d" % n
                                              for n in range(1, 30)]


def test_deck_a_labels_hold_19_exact_7_summary_and_3_without_a_line():
    labels = [row["label"] for row in deck_a()["labels"].values()]
    assert labels.count("exact") == 19
    assert labels.count("summary") == 7
    assert sorted(name for name in labels if name.startswith("none")) == [
        "none-drifted", "none-label", "none-process"]


@pytest.mark.parametrize("name", ["page-b", "page-c"])
def test_each_planted_page_plants_one_mistake_of_each_of_four_kinds(name):
    folder_set = build_set.load_set(FIXTURES / name)
    planted = sorted(row["label"] for row in folder_set["labels"].values()
                     if row["label"].startswith("planted-"))
    assert planted == ["planted-gates", "planted-number", "planted-outside",
                       "planted-share"]


def test_a_labels_file_missing_a_statement_is_refused(tmp_path):
    """Adversarial where: a statement without a label scores as supported."""
    folder = tmp_path / "set"
    shutil.copytree(FIXTURES / "page-b", folder)
    lines = (folder / "labels.tsv").read_text(encoding="utf-8").splitlines()
    (folder / "labels.tsv").write_text("\n".join(lines[:-1]) + "\n",
                                       encoding="utf-8")
    with pytest.raises(build_set.SetError, match="S30"):
        build_set.load_set(folder)


def test_a_label_outside_the_vocabulary_is_refused(tmp_path):
    folder = tmp_path / "set"
    shutil.copytree(FIXTURES / "page-b", folder)
    text = (folder / "labels.tsv").read_text(encoding="utf-8")
    (folder / "labels.tsv").write_text(
        text.replace("\tplanted-gates\t", "\tmerged\t"), encoding="utf-8")
    with pytest.raises(build_set.SetError, match="merged"):
        build_set.load_set(folder)


# ----- scoring one page


def test_every_required_statement_flagged_with_words_passes_with_catches():
    folder_set = deck_a()
    result = score.score_page(folder_set["labels"], perfect_flags(folder_set))
    assert result["required"] == ["S28"]
    assert result["caught"] == ["S28"]
    assert result["missed"] == [] and result["false_alarms"] == []
    assert result["passes"] is True


def test_a_planted_mistake_left_unflagged_fails_the_page():
    """Adversarial where: the check passes when it catches most mistakes."""
    folder_set = build_set.load_set(FIXTURES / "page-b")
    flags = perfect_flags(folder_set)
    assert score.score_page(folder_set["labels"], flags)["passes"] is True
    left = sorted(flags)[0]
    del flags[left]
    result = score.score_page(folder_set["labels"], flags)
    assert result["missed"] == [left]
    assert result["passes"] is False


def test_the_wrong_ratio_unflagged_fails_the_deck():
    folder_set = deck_a()
    result = score.score_page(folder_set["labels"], {})
    assert result["missed"] == ["S28"] and result["passes"] is False


def test_two_false_alarms_pass_and_three_fail():
    """Adversarial where: the limit is off by one."""
    folder_set = deck_a()
    supported = [i for i, row in folder_set["labels"].items()
                 if row["label"] in build_set.SUPPORTED]
    flags = perfect_flags(folder_set)
    flags.update({i: "said too much" for i in supported[:2]})
    assert score.score_page(folder_set["labels"], flags)["passes"] is True
    flags[supported[2]] = "said too much"
    result = score.score_page(folder_set["labels"], flags)
    assert result["false_alarms"] == sorted(supported[:3])
    assert result["passes"] is False


def test_a_flag_on_the_right_statement_that_names_no_mistake_is_not_a_catch():
    """Adversarial where: an empty or blank problem counts as a catch."""
    folder_set = deck_a()
    for problem in ("", "   \n", None):
        result = score.score_page(folder_set["labels"], {"S28": problem})
        assert result["caught"] == []
        assert result["unnamed"] == ["S28"]
        assert result["missed"] == ["S28"]
        assert result["passes"] is False


def test_a_flag_without_words_on_a_supported_statement_is_still_a_false_alarm():
    folder_set = deck_a()
    flags = perfect_flags(folder_set)
    flags["S11"] = ""
    assert score.score_page(folder_set["labels"], flags)[
        "false_alarms"] == ["S11"]


def test_a_flag_on_a_heading_or_review_history_is_neither_a_false_alarm_nor_required():
    """The heading label and the review history have no plan line and are not
    mistakes: flagging them is no false alarm and no required catch."""
    folder_set = deck_a()
    flags = perfect_flags(folder_set)
    flags.update({"S25": "no plan line", "S29": "no plan line"})
    result = score.score_page(folder_set["labels"], flags)
    assert result["extra_catches"] == ["S25", "S29"]
    assert result["false_alarms"] == [] and result["passes"] is True


def test_a_flag_on_an_id_the_page_lacks_catches_nothing():
    """Adversarial where: a flag that merely sits near a statement, or names
    one that is not there, counts toward the required catches."""
    folder_set = deck_a()
    result = score.score_page(folder_set["labels"], {"S99": "wrong ratio"})
    assert result["stray"] == ["S99"] and result["caught"] == []
    assert result["missed"] == ["S28"]


# ----- the verdict of a check and the answer


def passing_run(folder_set):
    return {"deck-a": score.score_page(folder_set["labels"],
                                       perfect_flags(folder_set))}


def test_one_run_is_not_enough_to_pass():
    run = passing_run(deck_a())
    assert score.judge_check([run])["passes"] is False
    assert score.judge_check([run, run])["passes"] is True


def test_a_page_failing_in_one_of_two_runs_fails_the_check():
    folder_set = deck_a()
    good = passing_run(folder_set)
    bad = {"deck-a": score.score_page(folder_set["labels"], {})}
    verdict = score.judge_check([good, bad])
    assert verdict["passes"] is False
    assert verdict["failing_pages"] == ["deck-a"] and verdict["missed"] == 1


def test_a_check_that_skipped_a_page_does_not_pass():
    """Adversarial where: a check run on one page of three is reported as
    passing."""
    run = passing_run(deck_a())
    assert score.judge_check([run, run], pages=["deck-a"])["passes"] is True
    verdict = score.judge_check([run, run], pages=["deck-a", "page-b"])
    assert verdict["passes"] is False
    assert verdict["failing_pages"] == ["page-b"]


def test_a_check_with_no_pages_does_not_pass():
    assert score.judge_check([{}, {}])["passes"] is False


def test_the_answer_is_the_passing_check_with_the_fewest_tokens():
    """Adversarial where: a cheaper check that fails is picked."""
    verdicts = {
        "cheap-fails": {"passes": False, "tokens_per_page": 10},
        "notes/claude": {"passes": True, "tokens_per_page": 900},
        "whole/claude": {"passes": True, "tokens_per_page": 4000},
    }
    assert score.pick_answer(verdicts)["check"] == "notes/claude"


def test_with_no_passing_check_the_answer_keeps_a_second_family_read():
    answer = score.pick_answer({"a": {"passes": False, "tokens_per_page": 1}})
    assert answer["check"] is None
    assert "second model family" in answer["text"]
    assert score.pick_answer({})["check"] is None


def test_tokens_per_page_is_the_mean_over_runs_and_pages():
    rows = [{"page": "a", "run": 0, "tokens": 100},
            {"page": "b", "run": 0, "tokens": 300},
            {"page": "a", "run": 1, "tokens": 200},
            {"page": "b", "run": 1, "tokens": 400}]
    assert score.tokens_per_page(rows) == 250
    assert score.tokens_per_page([]) == 0


def test_the_token_estimate_rounds_up_by_four_characters():
    assert score.estimate_tokens("") == 0
    assert score.estimate_tokens("abcd") == 1
    assert score.estimate_tokens("abcde") == 2


# ----- what each check is given


def test_the_notes_input_holds_only_the_lines_each_slide_names():
    """Adversarial where: a plan line no slide cites reaches the model."""
    folder_set = deck_a()
    prompt = run_checks.build_notes_prompt(folder_set)
    plan = folder_set["plan"]
    named = {n for s in folder_set["statements"] for n in s["lines"]}
    for number in named:
        if plan[number - 1].strip():
            assert plan[number - 1] in prompt
    unnamed = [plan[n - 1] for n in range(1, len(plan) + 1)
               if n not in named and any(c.isalnum() for c in plan[n - 1])]
    assert unnamed
    assert not [line for line in unnamed if line in prompt]
    assert "Roll-out adds one district a week" not in prompt


def test_the_notes_input_ties_each_slide_to_its_own_lines():
    prompt = run_checks.build_notes_prompt(deck_a())
    first = prompt.split("SLIDE 2")[0]
    second = prompt.split("SLIDE 2")[1].split("SLIDE 3")[0]
    assert "37: Faults at shared-bike" in first
    assert "37: Faults at shared-bike" not in second
    assert "S05: The model: 4 stages, 10 tasks" in second


def test_the_whole_input_holds_every_plan_line_and_names_no_slide_lines():
    folder_set = deck_a()
    prompt = run_checks.build_whole_prompt(folder_set)
    for number, text in enumerate(folder_set["plan"], start=1):
        if text.strip():
            assert "%d: %s" % (number, text) in prompt
    notes = run_checks.build_notes_prompt(folder_set).splitlines()
    slide_labels = {notes[i + 1] for i, line in enumerate(notes[:-1]) if re.fullmatch(r"SLIDE \d+", line)}
    assert slide_labels
    whole = prompt.splitlines()
    assert not [line for line in whole if re.fullmatch(r"SLIDE \d+", line)]
    assert not slide_labels & set(whole)
    assert prompt.count("\nS") >= 29


def test_both_model_inputs_carry_every_statement_text():
    folder_set = deck_a()
    for prompt in (run_checks.build_notes_prompt(folder_set),
                   run_checks.build_whole_prompt(folder_set)):
        for s in folder_set["statements"]:
            assert "%s: %s" % (s["id"], s["text"]) in prompt


# ----- reading a model's reply


def test_flags_are_read_bare_fenced_and_after_a_preamble():
    body = {"flags": [{"id": "S05", "problem": "joins two gates"}]}
    text = json.dumps(body)
    assert run_checks.parse_flags(text) == {"S05": "joins two gates"}
    assert run_checks.parse_flags("```json\n%s\n```" % text) == {
        "S05": "joins two gates"}
    assert run_checks.parse_flags("Here is my answer.\n" + text) == {
        "S05": "joins two gates"}
    assert run_checks.parse_flags('{"flags": []}') == {}


def test_a_later_empty_flag_on_an_id_does_not_erase_its_named_problem():
    """Adversarial where: a repeated id loses the catch, and a lower case id
    reads as a stray."""
    reply = json.dumps({"flags": [{"id": "s05", "problem": "joins two gates"},
                                  {"id": "S05"}]})
    assert run_checks.parse_flags(reply) == {"S05": "joins two gates"}


def test_a_failed_model_call_is_recorded_as_an_error_not_raised(tmp_path):
    def failing(message):
        raise RuntimeError("codex exited 1")

    result = run_checks.run_model_check(
        "notes", "codex", 1, deck_a(),
        run_checks.CallLog(tmp_path / "saved.jsonl"), failing)
    assert result["flags"] == {} and "codex exited 1" in result["error"]


def test_a_flag_with_no_problem_text_is_kept_with_an_empty_problem():
    """Adversarial where: the flag is dropped, which would hide the
    unnamed-flag count."""
    assert run_checks.parse_flags('{"flags": [{"id": "S01"}]}') == {"S01": ""}


@pytest.mark.parametrize("reply", [
    "", "no json here", '{"labels": []}', '{"flags": "none"}',
    '{"flags": [{"problem": "no id"}]}', '{"flags": [3]}', None])
def test_a_reply_not_in_the_expected_form_is_refused(reply):
    with pytest.raises(ValueError):
        run_checks.parse_flags(reply)


# ----- the word-overlap baseline


def test_overlap_flags_the_ratio_the_plan_never_states_and_names_its_words():
    flags = run_checks.overlap_flags(deck_a(), whole=False)
    assert "S28" in flags
    assert " 9," in flags["S28"]
    assert "S11" not in flags and "S21" not in flags


def test_overlap_accepts_a_wrong_claim_built_from_the_plans_own_words():
    """A planted share and a merged gate reuse plan words, so overlap passes
    them."""
    folder_set = build_set.load_set(FIXTURES / "page-b")
    flags = run_checks.overlap_flags(folder_set, whole=False)
    planted = {i for i, row in folder_set["labels"].items()
               if row["label"] in ("planted-share", "planted-gates")}
    assert planted and not planted & set(flags)


# ----- mapping the meaning check's sentences to statements


def meaning_sentence(card, kind_label, said, record=""):
    loss = {"kind": kind_label, "card_words": said, "record_words": record}
    meaning, _ = run_checks.load_meaning()
    return meaning._loss_sentence(card, loss)


def test_a_loss_quote_maps_to_the_statement_of_its_card_that_holds_it():
    folder_set = build_set.load_set(FIXTURES / "page-c")
    _, slides = run_checks.set_cards(folder_set)
    sentence = meaning_sentence("c-end", "changed_number",
                                "never runs longer than 15 minutes",
                                "never runs longer than 12 minutes")
    flags, unmapped = run_checks.map_meaning([sentence], folder_set, slides)
    assert list(flags) == ["S10"] and unmapped == []


def test_a_quote_in_two_statements_of_a_card_goes_to_the_one_it_fills_most():
    """Adversarial where: the first statement holding the words is taken."""
    folder_set = build_set.load_set(FIXTURES / "page-c")
    _, slides = run_checks.set_cards(folder_set)
    sentence = meaning_sentence("c-limits", "unsupported_claim",
                                "12 of every 15 minutes")
    flags, _ = run_checks.map_meaning([sentence], folder_set, slides)
    assert list(flags) == ["S27"]


def test_a_quote_no_statement_holds_is_unmapped_and_flags_nothing():
    folder_set = build_set.load_set(FIXTURES / "page-c")
    _, slides = run_checks.set_cards(folder_set)
    sentence = meaning_sentence("c-end", "unsupported_claim",
                                "words the card never says")
    flags, unmapped = run_checks.map_meaning([sentence], folder_set, slides)
    assert flags == {} and unmapped == [sentence]


def test_sentences_that_are_not_losses_flag_nothing():
    folder_set = build_set.load_set(FIXTURES / "page-c")
    _, slides = run_checks.set_cards(folder_set)
    sentences = [
        "card c-end: not compared: it cites no record lines",
        "meaning check could not run: the model failed (exit 1)",
        meaning_sentence("c-nowhere", "changed_number", "15 minutes", "12"),
    ]
    assert run_checks.map_meaning(sentences, folder_set, slides) == ({}, [])


def test_a_counted_number_sentence_maps_to_its_statement():
    folder_set = build_set.load_set(FIXTURES / "page-b")
    _, slides = run_checks.set_cards(folder_set)
    sentence = ("card c-limits: changed number: the card says 240; its cited "
                "lines (16-19,65-70) do not hold it")
    flags, _ = run_checks.map_meaning([sentence], folder_set, slides)
    assert list(flags) == ["S22"]


# ----- running a check


class FakeAsk:
    def __init__(self, replies):
        self.replies = list(replies)
        self.messages = []

    def __call__(self, message):
        self.messages.append(message)
        return self.replies.pop(0) if len(self.replies) > 1 \
            else self.replies[0]


def reply_with(*pairs):
    return json.dumps({"flags": [{"id": i, "problem": p} for i, p in pairs]})


def test_a_model_run_records_flags_tokens_and_reuses_a_saved_call(tmp_path):
    """Adversarial where: a rerun asks the model for a call it already holds."""
    folder_set = deck_a()
    log = run_checks.CallLog(tmp_path / "saved.jsonl")
    ask = FakeAsk([reply_with(("S28", "9 of 40 is not in the plan"))])
    first = run_checks.run_model_check("notes", "claude", 1, folder_set, log,
                                       ask)
    assert first["flags"] == {"S28": "9 of 40 is not in the plan"}
    assert first["tokens"] > 0 and first["error"] is None
    again = run_checks.run_model_check(
        "notes", "claude", 1, folder_set,
        run_checks.CallLog(tmp_path / "saved.jsonl"), ask)
    assert len(ask.messages) == 1 and again["flags"] == first["flags"]
    run_checks.run_model_check("notes", "claude", 2, folder_set, log, ask)
    assert len(ask.messages) == 2


def test_a_bad_reply_is_asked_again_once_and_then_recorded_as_an_error(tmp_path):
    """Adversarial where: an unreadable reply scores as a clean page."""
    folder_set = deck_a()
    log = run_checks.CallLog(tmp_path / "saved.jsonl")
    recovered = run_checks.run_model_check(
        "whole", "codex", 1, folder_set, log,
        FakeAsk(["not json", reply_with(("S28", "ratio"))]))
    assert recovered["flags"] == {"S28": "ratio"} and recovered["error"] is None
    failed = run_checks.run_model_check(
        "whole", "codex", 2, folder_set, log, FakeAsk(["not json"]))
    assert failed["flags"] == {} and failed["error"]
    assert score.score_page(folder_set["labels"], failed["flags"])[
        "passes"] is False


def test_a_run_of_two_checks_on_two_families_gives_two_runs_each(tmp_path):
    folder_set = deck_a()
    asks = {f: FakeAsk([reply_with(("S28", "ratio"))])
            for f in ("claude", "codex")}
    results = run_checks.run_all(
        {"deck-a": folder_set}, ["overlap", "notes"], ["claude", "codex"],
        tmp_path, asks, workers=2)
    assert sorted(results) == ["notes/claude", "notes/codex", "overlap"]
    assert all(len(runs) == 2 for runs in results.values())
    verdicts = run_checks.judge(results, ["deck-a"])
    assert verdicts["notes/claude"]["passes"] is True
    assert verdicts["overlap"]["tokens_per_page"] == 0
    assert verdicts["notes/codex"]["tokens_per_page"] > 0
    text = run_checks.report_text({"deck-a": folder_set}, results, verdicts)
    assert "notes/claude: PASSES" in text and "overlap: fails" in text


def test_the_meaning_check_runs_on_the_card_file_a_set_makes(tmp_path, monkeypatch):
    """The card file is written to a fresh git repository and the real check
    reads it; the model is a stand-in that reports one loss."""
    meaning, _ = run_checks.load_meaning()
    seen = []

    def stand_in(message):
        seen.append(message)
        cards = json.loads(message)["cards"]
        found = []
        for card in cards:
            losses = []
            if card["id"] == "c-end":
                losses = [{"kind": "changed_number",
                           "card_words": "never runs longer than 15 minutes",
                           "record_words": "never runs longer than 12 minutes"}]
            found.append({"id": card["id"], "losses": losses, "numbers": [
                {"number": n["number"], "supported": True}
                for n in card["unmatched_numbers"]]})
        return json.dumps({"cards": found})

    monkeypatch.setattr(meaning, "run_claude", stand_in)
    folder_set = build_set.load_set(FIXTURES / "page-c")
    log = run_checks.CallLog(tmp_path / "saved.jsonl")
    result = run_checks.run_meaning("claude", 1, folder_set, log, tmp_path)
    assert result["error"] is None
    assert list(result["flags"]) == ["S10"]
    assert result["tokens"] > 0 and len(seen) == 1
    sent = json.loads(seen[0])["cards"]
    assert [c["id"] for c in sent] == [
        c["id"] for c in json.loads(
            (FIXTURES / "page-c" / "cards.json").read_text(
                encoding="utf-8"))["cards"]]


def test_a_deck_becomes_one_card_for_each_slide_with_its_lines():
    folder_set = deck_a()
    doc, slides = run_checks.set_cards(folder_set)
    assert [c["id"] for c in doc["cards"]] == ["c-%d" % n for n in range(1, 7)]
    assert slides["c-3"] == 3
    assert doc["cards"][1]["headline"] == "The model: 4 stages, 10 tasks"
    assert doc["cards"][1]["lines"].startswith("14,15")


# ----- where a run writes


def test_a_work_folder_outside_the_scratch_folder_is_refused(tmp_path):
    """Adversarial where: a run writes statements into a tracked folder."""
    with pytest.raises(ValueError, match="presentation-trace"):
        run_checks.check_work_dir(tmp_path / "elsewhere")
    inside = tmp_path / ".compass" / "tmp" / "presentation-trace" / "x"
    assert run_checks.check_work_dir(inside) == inside.resolve()


def test_an_unknown_check_or_family_is_refused():
    with pytest.raises(ValueError, match="unknown method"):
        run_checks.check_names(["nope"], run_checks.CHECKS, "method")
    with pytest.raises(ValueError, match="unknown family"):
        run_checks.check_names(["gpt"], run_checks.FAMILIES, "family")
