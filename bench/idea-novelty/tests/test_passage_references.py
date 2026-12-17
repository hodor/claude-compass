"""A passage is right when the named passage and the gold passage point at the same place.

Gold passages are the reviewer's pointers ("SPEC-041 D-02, the gate in
`research/SKILL.md` step 7"); a method names a passage as a document name plus
quoted text. The two never contain one another, so the match compares the
references each side carries: spec decisions as (spec number, decision number)
pairs, and document names.
"""

import json
import subprocess
import sys

import pytest

from helpers import IDEA_DIR, load

SPEC_41_SLUG = "SPEC-041-compost-rotation"


def test_a_decision_named_by_spec_slug_matches_the_short_pointer():
    score = load("score")
    named = f"{SPEC_41_SLUG}, D-03: The bed plan names, for each bed, the crop it grows."
    assert score.passage_matches(named, "SPEC-041 D-03") is True


def test_decision_spellings_all_point_at_the_same_decision():
    score = load("score")
    gold = "SPEC-041 D-02"
    for named in (
        "SPEC-041 D-02",
        "spec-041  d-02",
        f"{SPEC_41_SLUG}, D-02",
        "SPEC-041/D-02: Before any seed is sown, you review a plan",
        "see SPEC-041 D-01 and D-02 together",
    ):
        assert score.passage_matches(named, gold) is True, named


def test_a_list_of_decisions_belongs_to_the_spec_it_follows():
    score = load("score")
    gold = "SPEC-042 D-04, D-05"
    assert score.passage_matches("SPEC-042 D-05", gold) is True
    assert score.passage_matches("SPEC-042 D-04", gold) is True
    assert score.passage_matches("SPEC-041 D-05", gold) is False


def test_the_same_decision_number_in_another_spec_is_not_a_match():
    score = load("score")
    assert score.passage_matches("SPEC-042 D-02", "SPEC-041 D-02") is False


def test_the_right_spec_with_another_decision_is_not_a_match():
    score = load("score")
    assert score.passage_matches("SPEC-041 D-03", "SPEC-041 D-02") is False
    assert score.passage_matches(f"{SPEC_41_SLUG}, D-04: Seedlings stay indoors until the last frost", "SPEC-041 D-02") is False


def test_a_gold_decision_is_matched_by_the_other_document_the_gold_names():
    score = load("score")
    gold = "SPEC-041 D-01; [[GLOSSARY-garden-terms]] ran it for this research"
    assert score.passage_matches('GLOSSARY-garden-terms, section 1, Academic terms: "Where to search"', gold) is True
    assert score.passage_matches("SPEC-041 D-01", gold) is True
    assert score.passage_matches("GLOSSARY-other-track, section 1", gold) is False
    assert score.passage_matches("SPEC-041 D-03", gold) is False


def test_the_spec_of_a_gold_decision_is_not_a_place_without_that_decision():
    score = load("score")
    gold = "SPEC-041 D-02 and `sources.yaml`"
    assert score.passage_matches("SPEC-041-compost-rotation, D-04", gold) is False
    assert score.passage_matches("SPEC-041 as a whole, no decision", gold) is False
    assert score.passage_matches("sources: Semantic Scholar, key_requirement", gold) is True


def test_a_passage_opening_with_a_document_name_names_that_document():
    score = load("score")
    gold = '`documents.md` "A view an agent writes" and the Compass view panel'
    assert score.passage_matches('documents: "Where it lives", "Full access"', gold) is True
    assert score.passage_matches('templates: "Where it lives"', gold) is False


def test_a_gold_with_no_decision_matches_on_a_shared_document():
    score = load("score")
    gold = 'the gate in `research/SKILL.md` step 7 and "Protocol registration" in `research-methods`'
    rows = {
        "research-methods-SKILL, Protocol registration": True,
        "research/SKILL.md, step 7": True,
        "`research-methods`": True,
        "`obsidian` documents.md": False,
    }
    for named, want in rows.items():
        assert score.passage_matches(named, gold) is want, named


def test_bare_and_linked_document_names_compare_on_the_normalised_name():
    score = load("score")
    assert score.passage_matches("GLOSSARY-garden-terms, section 1", "[[GLOSSARY-garden-terms]]") is True
    assert score.passage_matches("`GLOSSARY-garden-terms.md`", "[[glossary-garden-terms]]") is True
    assert score.passage_matches("SPEC-031-planting-calendar, D-01", "SPEC-031") is True
    assert score.passage_matches("SPEC-032, D-01", "SPEC-031") is False
    assert score.passage_matches('`documents.md` "A view an agent writes"', "`documents.md` and the view panel") is True
    assert score.passage_matches("`templates.md`", "`documents.md`") is False


def test_empty_or_missing_passages_match_nothing():
    score = load("score")
    for named, gold in (
        (None, "SPEC-041 D-02"),
        ("", "SPEC-041 D-02"),
        ("SPEC-041 D-02", None),
        ("SPEC-041 D-02", ""),
        (None, None),
        ("   ", "   "),
    ):
        assert score.passage_matches(named, gold) is False, (named, gold)


def test_containment_still_matches_text_that_carries_no_reference():
    score = load("score")
    gold = "A view an agent writes sits in the vault views folder"
    assert score.passage_matches("the note: a view an agent writes sits in the vault views folder, always", gold) is True
    assert score.passage_matches("something else entirely about slides", gold) is False


def test_a_raw_paragraph_is_matched_through_its_document_name():
    score = load("score")
    paragraph = (
        "> - **D-01:** The soil of each bed is tested first.\n"
        "> - **D-02:** Before any seed is sown, you review a short visual planting plan."
    )
    assert score.passage_matches(paragraph, "SPEC-041 D-02", document=SPEC_41_SLUG) is True
    assert score.passage_matches(paragraph, "SPEC-041 D-02", document="SPEC-042-frost-alerts") is False
    assert score.passage_matches(paragraph, "SPEC-041 D-02") is False
    assert score.passage_matches(paragraph, "SPEC-041 D-05", document=SPEC_41_SLUG) is False


def test_a_prediction_row_document_field_is_used():
    score = load("score")
    gold = [{"id": "a", "label": "held", "passage": "SPEC-041 D-02"}]
    row = {"id": "a", "label": "held", "passage": "**D-02:** Before any seed is sown", "tokens": 0,
           "document": SPEC_41_SLUG}
    assert score.score_method(gold, [row])["passage_accuracy"] == pytest.approx(1.0)
    row = dict(row, document="SPEC-042-frost-alerts")
    assert score.score_method(gold, [row])["passage_accuracy"] == pytest.approx(0.0)


def test_score_method_finds_the_document_of_a_raw_paragraph_among_the_documents():
    score = load("score")
    paragraph = "**D-02:** Before any seed is sown, you review a short visual planting plan."
    documents = {SPEC_41_SLUG: f"# Spec\n\n{paragraph}\n\nMore text.", "SPEC-042-other": "nothing here"}
    gold = [{"id": "a", "label": "held", "passage": "SPEC-041 D-02"}]
    predictions = [{"id": "a", "label": "held", "passage": paragraph, "tokens": 0}]
    assert score.score_method(gold, predictions)["passage_accuracy"] == pytest.approx(0.0)
    assert score.score_method(gold, predictions, documents=documents)["passage_accuracy"] == pytest.approx(1.0)


def test_importing_score_runs_no_command(capsys):
    load("score")
    assert capsys.readouterr().out == ""


def _write_rescore_fixture(tmp_path):
    ideas = [
        {"id": "i1", "label": "held", "passage": "SPEC-041 D-03", "text": "t1"},
        {"id": "i2", "label": "held", "passage": "SPEC-041 D-02", "text": "t2"},
        {"id": "i3", "label": "new", "passage": None, "text": "t3"},
    ]
    rows = [
        {"id": "i1", "label": "held", "passage": f"{SPEC_41_SLUG}, D-03: The bed plan names", "tokens": 100},
        {"id": "i2", "label": "held", "passage": "SPEC-042 D-02", "tokens": 100},
        {"id": "i3", "label": "new", "passage": None, "tokens": 100},
    ]
    set_path = tmp_path / "final.json"
    set_path.write_text(json.dumps(ideas), encoding="utf-8")
    predictions_path = tmp_path / "predictions-claude.json"
    predictions_path.write_text(json.dumps({"whole": rows}), encoding="utf-8")
    return set_path, predictions_path


def test_rescore_prints_the_table_and_verdict_and_writes_the_results(tmp_path, capsys):
    score = load("score")
    set_path, predictions_path = _write_rescore_fixture(tmp_path)
    out = tmp_path / "results.json"
    code = score.main(["rescore", "--set", str(set_path), "--predictions", str(predictions_path), "--out", str(out)])
    printed = capsys.readouterr().out
    assert code == 0
    results = json.loads(out.read_text(encoding="utf-8"))
    assert results["whole"]["passage_accuracy"] == pytest.approx(0.5)
    assert score.results_table(results) in printed
    assert score.verdict_sentence(results) in printed


def test_rescore_runs_as_a_script_and_needs_no_out(tmp_path):
    set_path, predictions_path = _write_rescore_fixture(tmp_path)
    done = subprocess.run(
        [sys.executable, str(IDEA_DIR / "score.py"), "rescore", "--set", str(set_path),
         "--predictions", str(predictions_path)],
        capture_output=True, text=True, cwd=tmp_path,
    )
    assert done.returncode == 0, done.stderr
    assert "| whole |" in done.stdout
    assert "50.0%" in done.stdout
    assert "The best method is whole" in done.stdout


def test_rescore_reads_documents_to_name_the_passage_of_a_raw_paragraph(tmp_path, capsys):
    score = load("score")
    paragraph = "**D-02:** Before any seed is sown, you review a short visual planting plan."
    doc = tmp_path / f"{SPEC_41_SLUG}.md"
    doc.write_text(f"# Spec\n\n{paragraph}\n", encoding="utf-8")
    set_path = tmp_path / "final.json"
    set_path.write_text(json.dumps([{"id": "i1", "label": "held", "passage": "SPEC-041 D-02", "text": "t"}]), encoding="utf-8")
    predictions_path = tmp_path / "p.json"
    predictions_path.write_text(
        json.dumps({"ranker": [{"id": "i1", "label": "held", "passage": paragraph, "tokens": 0}]}), encoding="utf-8"
    )
    code = score.main(["rescore", "--set", str(set_path), "--predictions", str(predictions_path),
                       "--documents", str(doc)])
    assert code == 0
    assert "| ranker | 100.0% | 100.0% | 100.0% | 100.0% |" in capsys.readouterr().out


def test_rescore_refuses_predictions_that_do_not_cover_the_set(tmp_path):
    score = load("score")
    set_path, predictions_path = _write_rescore_fixture(tmp_path)
    data = json.loads(predictions_path.read_text(encoding="utf-8"))
    data["whole"].pop()
    predictions_path.write_text(json.dumps(data), encoding="utf-8")
    with pytest.raises(ValueError):
        score.main(["rescore", "--set", str(set_path), "--predictions", str(predictions_path)])
