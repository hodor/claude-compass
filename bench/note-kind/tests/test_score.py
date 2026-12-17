"""Scoring, the pass rule and the sample builder for the note-kind measurement.

Adversarial themes: undefined ratios reported as None rather than 0 or a
crash, calls aligned to gold by note id, a pass rule that must hold in every
run and not on average, an answer chosen by cost and not by dictionary order,
and a sample builder that must never write outside its scratch folder or put
note text into a page unescaped.
"""

import html
import json
import random

import pytest

from note_kind_helpers import (
    CHOICE_LABELS,
    build_calls,
    build_gold,
    list_files,
    load_module,
    make_notes,
    write_notes_file,
)


# ---------------------------------------------------------------- score_run


def test_agreement_is_the_share_of_notes_whose_call_matches_the_two_way_gold():
    """Adversarial where: agreement computed on the four-way labels instead of
    research versus no research would mark a correct "no research" call on an
    idea as a disagreement, and a denominator of the research notes only would
    score a call-everything-research method as perfect."""
    score = load_module("score")
    gold = build_gold()
    rows = {
        "all right": (build_calls(), 1.0),
        "one instruction called research": (build_calls(s1="research"), 7 / 8),
        "one research note missed": (build_calls(r1="no research"), 7 / 8),
        "everything called research": ({k: "research" for k in gold}, 2 / 8),
        "nothing called research": ({k: "no research" for k in gold}, 6 / 8),
    }
    for name, (calls, expected) in rows.items():
        result = score.score_run(gold, calls)
        assert result["agreement"] == pytest.approx(expected), name


def test_recall_and_misses_cover_only_the_notes_labelled_needs_research():
    """Adversarial where: a miss list built from every disagreement would name
    notes that are not research notes, and a recall with the wrong denominator
    would hide a missed research note behind many correct non-research calls."""
    score = load_module("score")
    gold = build_gold()
    result = score.score_run(gold, build_calls(r1="no research", s1="research"))
    assert result["missed"] == ["r1"]
    assert result["recall"] == pytest.approx(1 / 2)
    perfect = score.score_run(gold, build_calls())
    assert perfect["missed"] == []
    assert perfect["recall"] == pytest.approx(1.0)


def test_recall_is_none_when_no_note_is_labelled_needs_research():
    """Adversarial where: a label set with no research notes divides by zero,
    or reports recall as 0 and so reads as a total failure."""
    score = load_module("score")
    gold = {"i1": "idea", "s1": "instruction", "c1": "correction"}
    calls = {"i1": "no research", "s1": "no research", "c1": "no research"}
    result = score.score_run(gold, calls)
    assert result["recall"] is None
    assert result["missed"] == []


def test_false_research_is_listed_per_label_of_the_note_it_hit():
    """Adversarial where: one merged count of false research hides which kind
    of note was wrongly researched, and the idea list is the one the pass rule
    reads, so an idea filed under instruction would let a method pass."""
    score = load_module("score")
    gold = build_gold()
    calls = build_calls(i1="research", s1="research", s2="research", c2="research")
    result = score.score_run(gold, calls)
    assert result["false_research"] == {
        "idea": ["i1"],
        "instruction": ["s1", "s2"],
        "correction": ["c2"],
    }
    clean = score.score_run(gold, build_calls())
    assert clean["false_research"] == {"idea": [], "instruction": [], "correction": []}


def test_unsure_notes_are_counted_and_are_not_research_calls():
    """Adversarial where: an "unsure" note on an idea counted as a research
    call would fail a method for a note it handed to the human, and an unsure
    count that is dropped hides the cost of asking."""
    score = load_module("score")
    gold = build_gold()
    calls = build_calls(i1="unsure", s1="unsure", c1="unsure")
    result = score.score_run(gold, calls)
    assert result["unsure"] == 3
    assert result["false_research"] == {"idea": [], "instruction": [], "correction": []}
    assert score.score_run(gold, build_calls())["unsure"] == 0


def test_score_run_refuses_calls_that_do_not_line_up_with_the_gold():
    """Adversarial where: a note missing from the calls is silently scored as
    "no research" (an idea then passes for free), an extra id is ignored, and
    one stray call value or gold label among valid ones is counted as a wrong
    answer instead of being refused."""
    score = load_module("score")
    gold = build_gold()
    without_idea = {k: v for k, v in build_calls().items() if k != "i1"}
    with_extra = {**build_calls(), "zz": "research"}
    bad_call = build_calls(i2="maybe")
    bad_label = {**gold, "s1": "question"}
    rows = {
        "note missing from calls": (gold, without_idea),
        "call for an unknown note": (gold, with_extra),
        "unknown call value": (gold, bad_call),
        "unknown gold label": (bad_label, build_calls()),
        "empty": ({}, {}),
    }
    for name, (g, c) in rows.items():
        with pytest.raises(ValueError):
            score.score_run(g, c)


# ------------------------------------------------------------- judge_method


def test_a_method_with_two_clean_runs_passes():
    """Adversarial where: a rule that returns False on every input, or that
    rejects non-research notes sent to the human, fails the baseline."""
    score = load_module("score")
    gold = build_gold()
    runs = [build_calls(), build_calls(i1="unsure", s2="no research")]
    verdict = score.judge_method(gold, runs)
    assert verdict["passes"] is True
    assert verdict["run_count"] == 2
    assert verdict["missed"] == []
    assert verdict["ideas_called_research"] == []


def test_a_method_run_once_or_never_fails_the_two_run_rule():
    """Adversarial where: a perfect single run is accepted because the rule only
    checks the calls it is given, or an empty run list passes vacuously."""
    score = load_module("score")
    gold = build_gold()
    assert score.judge_method(gold, [build_calls()])["passes"] is False
    assert score.judge_method(gold, [build_calls()])["run_count"] == 1
    assert score.judge_method(gold, [])["passes"] is False


@pytest.mark.parametrize("bad_run", [0, 1])
def test_a_missed_research_note_in_either_run_fails_and_is_named(bad_run):
    """Adversarial where: the rule is applied to the first run only, or to the
    run-averaged recall, so a miss in the second run (recall 15 of 16) passes."""
    score = load_module("score")
    gold = build_gold()
    runs = [build_calls(), build_calls()]
    runs[bad_run] = build_calls(r2="no research")
    verdict = score.judge_method(gold, runs)
    assert verdict["passes"] is False
    assert verdict["missed"] == ["r2"]


@pytest.mark.parametrize("bad_run", [0, 1])
def test_an_idea_called_research_in_either_run_fails_and_is_named(bad_run):
    """Adversarial where: the rule is applied to the first run only, or an idea
    called research once in two runs is averaged away, though SPEC-051 asks
    that no research starts from a note meant as an idea."""
    score = load_module("score")
    gold = build_gold()
    runs = [build_calls(), build_calls()]
    runs[bad_run] = build_calls(i2="research")
    verdict = score.judge_method(gold, runs)
    assert verdict["passes"] is False
    assert verdict["ideas_called_research"] == ["i2"]


def test_research_calls_on_instructions_and_corrections_do_not_fail_the_rule():
    """Adversarial where: the rule is widened to every non-research note, which
    fails methods the plan accepts; the cost shows only in the measures."""
    score = load_module("score")
    gold = build_gold()
    runs = [build_calls(s1="research"), build_calls(c1="research", c2="research")]
    verdict = score.judge_method(gold, runs)
    assert verdict["passes"] is True
    assert score.score_run(gold, runs[1])["false_research"]["correction"] == ["c1", "c2"]


def test_judge_method_lists_misses_from_both_runs_without_repeats():
    """Adversarial where: only the last run's misses are kept, or a note missed
    in both runs is listed twice, so the report of which notes a method missed
    is wrong."""
    score = load_module("score")
    gold = build_gold()
    runs = [build_calls(r1="no research"), build_calls(r1="no research", r2="no research")]
    verdict = score.judge_method(gold, runs)
    assert verdict["missed"] == ["r1", "r2"]


def test_pass_rule_matches_a_reference_over_random_call_sets():
    """Adversarial where: any condition combination the named cases miss, such
    as a miss in one run together with an unsure idea in the other."""
    score = load_module("score")
    gold = build_gold()
    rng = random.Random(569)
    for case in range(300):
        runs = []
        for _ in range(rng.choice([1, 2, 2, 2])):
            calls = {}
            for note_id, label in gold.items():
                if label == "needs research":
                    calls[note_id] = rng.choice(["research", "research", "no research"])
                else:
                    calls[note_id] = rng.choice(["no research", "no research", "research", "unsure"])
            runs.append(calls)
        expected = len(runs) == 2 and all(
            all(c[n] == "research" for n, label in gold.items() if label == "needs research")
            and all(c[n] != "research" for n, label in gold.items() if label == "idea")
            for c in runs
        )
        assert score.judge_method(gold, runs)["passes"] is expected, (case, runs)


# --------------------------------------------------------------- pick_answer


def verdict_of(passes, missed=()):
    return {"passes": passes, "missed": list(missed), "ideas_called_research": [], "run_count": 2}


def test_the_answer_is_the_cheapest_passing_method_by_the_given_cost_order():
    """Adversarial where: the winner is the first passing method by dictionary
    order or by name (here "both" sorts first and is inserted first) instead
    of the cheapest, and a cheaper failing method is chosen anyway."""
    score = load_module("score")
    verdicts = {
        "both": verdict_of(True),
        "second": verdict_of(True),
        "claude": verdict_of(False, ["r1"]),
    }
    answer = score.pick_answer(verdicts, ["claude", "second", "both"])
    assert answer["method"] == "second"
    cheapest_first = score.pick_answer(
        {"both": verdict_of(True), "second": verdict_of(True), "claude": verdict_of(True)},
        ["claude", "second", "both"],
    )
    assert cheapest_first["method"] == "claude"
    reversed_costs = score.pick_answer(
        {"both": verdict_of(True), "second": verdict_of(True), "claude": verdict_of(True)},
        ["both", "second", "claude"],
    )
    assert reversed_costs["method"] == "both"


def test_when_no_method_passes_the_answer_names_the_notes_each_one_missed():
    """Adversarial where: the failing case reports no method but drops which
    notes each method missed, or merges the misses of different methods."""
    score = load_module("score")
    verdicts = {
        "claude": verdict_of(False, ["r1"]),
        "second": verdict_of(False, ["r2"]),
        "both": verdict_of(False, []),
    }
    answer = score.pick_answer(verdicts, ["claude", "second", "both"])
    assert answer["method"] is None
    assert answer["missed"] == {"claude": ["r1"], "second": ["r2"], "both": []}


# ------------------------------------------------------------- build_sample


def run_build(tmp_path, source_notes, *, out_dir=None):
    """Build a sample from `source_notes` (a list of note lists, one per file)."""
    sample = load_module("build_sample")
    paths = [
        write_notes_file(tmp_path / "sources" / f"source{n}.json", notes)
        for n, notes in enumerate(source_notes)
    ]
    out = out_dir or (tmp_path / ".compass" / "tmp" / "note-kind")
    return sample.build_sample(paths, out), out


def test_the_sample_has_30_notes_drawn_from_the_sources_with_no_repeats(tmp_path):
    """Adversarial where: a note present in both sources is drawn twice, the
    sample is short when the pool is rich, or it holds a note that is in
    no source."""
    first = make_notes("g", 50)
    second = make_notes("n", 12) + first[:3]
    chosen, out = run_build(tmp_path, [first, second])
    assert len(chosen) == 30
    assert len({n["id"] for n in chosen}) == 30
    pool = {n["id"]: n["text"] for n in first + second}
    for note in chosen:
        assert pool[note["id"]] == note["text"]
    assert json.loads((out / "sample.json").read_text(encoding="utf-8")) == chosen


def test_the_sample_size_is_30_at_the_pool_boundaries(tmp_path):
    """Adversarial where: an off-by-one at the pool size, such as exactly 30
    available notes yielding 29, or 31 available yielding 31."""
    for pool_size in (30, 31):
        scratch = tmp_path / f"pool{pool_size}"
        chosen, _ = run_build(scratch, [make_notes("p", pool_size)])
        assert len(chosen) == 30, pool_size
        assert len({n["id"] for n in chosen}) == 30, pool_size


def test_building_writes_no_file_outside_the_scratch_folder(tmp_path, monkeypatch):
    """Adversarial where: a stray file lands beside the sources, in the
    current directory or in the repo, so the human's note text leaves
    `.compass/tmp/` and can reach a commit."""
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    sources_before = list_files(tmp_path / "sources")
    _, out = run_build(tmp_path, [make_notes("g", 40)])
    after = list_files(tmp_path)
    new_files = {p for p in after if not p.startswith("sources/")}
    assert new_files, "nothing was written"
    assert all(p.startswith(".compass/tmp/note-kind/") for p in new_files), new_files
    assert list_files(tmp_path / "sources") == sources_before
    assert list_files(work) == set()


def test_an_out_dir_outside_the_scratch_folder_is_refused_and_left_empty(tmp_path):
    """Adversarial where: the output folder is taken as given, so one wrong
    argument writes the human's note text into a tracked folder."""
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "sources" / "a.json", make_notes("g", 40))
    for name in ("elsewhere", "bench/note-kind/out", ".compass/research"):
        target = tmp_path / name
        with pytest.raises(ValueError):
            sample.build_sample([source], target)
        assert not target.exists() or list_files(target) == set(), name


def test_the_page_shows_every_note_with_the_four_choices_and_no_network_or_path(tmp_path):
    """Adversarial where: the page drops a note, offers fewer than four choices
    per note, loads a script or style from the network, or embeds the absolute
    path of the folder it was built in."""
    chosen, out = run_build(tmp_path, [make_notes("g", 30)])
    page = (out / "page.html").read_text(encoding="utf-8")
    for note in chosen:
        assert html.escape(note["text"]) in page, note["id"]
    for label in CHOICE_LABELS:
        assert page.count(label) >= 30, label
    assert "http://" not in page and "https://" not in page
    assert str(tmp_path) not in page
    assert tmp_path.as_posix() not in page


def test_note_text_with_markup_is_escaped_in_the_page(tmp_path):
    """Adversarial where: a note that quotes markup, such as a pasted tag or an
    ampersand, is written raw, so the page renders it or loses the text."""
    notes = make_notes("g", 30)
    notes[0]["text"] = "Use <b>bold</b> & check <script>x</script>"
    chosen, out = run_build(tmp_path, [notes])
    page = (out / "page.html").read_text(encoding="utf-8")
    assert "<script>x</script>" not in page
    assert "<b>bold</b>" not in page
    assert html.escape(notes[0]["text"]) in page
    assert len(chosen) == 30
