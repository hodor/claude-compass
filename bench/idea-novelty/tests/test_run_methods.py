"""The three methods that label an idea new or held.

Documents are a dict of name to text; a passage is a blank-line separated
paragraph of one document. A model is injected as `ask(prompt)` returning
`{"text": <json reply>, "tokens": <int>}`.

Adversarial themes: the ranker returning text that is not in the documents,
the retrieve method showing more or fewer passages than asked, a prompt that
leaks the reviewer's own label or passage to the model, the cut-off edge, token
accounting, and a model reply wrapped in a code fence.
"""

import subprocess
import sys
from pathlib import Path

import pytest

from helpers import FakeModel, load

RUN_METHODS = Path(__file__).resolve().parents[1] / "run_methods.py"

DOCUMENTS = {
    "SPEC-041": (
        "Research is planned with the human before any search runs.\n\n"
        "The plan names the question, where to search, and how deep to go.\n\n"
        "A glossary of the field's words is approved first."
    ),
    "research-skill": (
        "Step 7 shows the plan and waits for the human.\n\n"
        "Researchers receive a brief with scope and a budget.\n\n"
        "Findings carry a confidence level and a source."
    ),
    "plan-skill": (
        "Tasks trace to an approved spec.\n\n"
        "Only the human approves a plan before tasks are distributed."
    ),
}

IDEA = {
    "id": "r-1",
    "label": "held",
    "title": "Plan review gate.",
    "text": "A plan is shown to the human and approved before any search runs.",
    "passage": "GOLDSENTINEL-passage-text",
}


def _all_passages():
    return {part for text in DOCUMENTS.values() for part in text.split("\n\n")}


def test_parse_methods_returns_known_names_in_order_and_refuses_the_rest():
    """Adversarial where: stray spaces after commas produce a method name that
    matches nothing, one unknown name among known ones is dropped silently
    and the run reports fewer methods than were asked for, and an empty list
    starts a run that measures nothing."""
    run_methods = load("run_methods")
    assert run_methods.parse_methods("whole,retrieve,ranker") == ["whole", "retrieve", "ranker"]
    assert run_methods.parse_methods("ranker, whole") == ["ranker", "whole"]
    for bad in ("whole,bogus,ranker", "", " , "):
        with pytest.raises(ValueError):
            run_methods.parse_methods(bad)


def test_rank_passages_returns_only_passages_of_the_given_documents():
    """Adversarial where: the ranker returns a rewritten, merged or truncated
    passage, or one from outside the given documents, so the "named passage"
    can no longer be checked against the source text."""
    run_methods = load("run_methods")
    ranked = run_methods.rank_passages("plan approved by the human before search", DOCUMENTS, k=5)
    assert ranked
    for item in ranked:
        assert item["document"] in DOCUMENTS
        assert item["passage"] in DOCUMENTS[item["document"]]
        assert item["passage"] in _all_passages()


def test_rank_passages_orders_by_overlap_and_honours_k_at_its_edges():
    """Adversarial where: k=5 returns 6, or returns 4 when exactly 5 exist;
    k larger than the passage count pads or raises; the best passage is not
    first."""
    run_methods = load("run_methods")
    query = "Only the human approves a plan before tasks are distributed"
    everything = run_methods.rank_passages(query, DOCUMENTS, k=100)
    assert len(everything) == len(_all_passages()) == 8
    assert everything[0]["passage"].startswith("Only the human approves a plan")
    scores = [item["score"] for item in everything]
    assert scores == sorted(scores, reverse=True)
    for k in (5, 1, 8):
        assert len(run_methods.rank_passages(query, DOCUMENTS, k=k)) == k
    assert run_methods.rank_passages(query, {}, k=5) == []


def test_ranker_label_cutoff_edge_is_held_at_the_score_and_new_below_it():
    """Adversarial where: the cut-off compared with the wrong operator, so an
    idea scoring exactly the cut-off flips class; and a "new" answer that
    still names a passage."""
    run_methods = load("run_methods")
    top = run_methods.rank_passages(IDEA["text"], DOCUMENTS, k=1)[0]
    at_cutoff = run_methods.ranker_label(IDEA["text"], DOCUMENTS, cutoff=top["score"])
    assert at_cutoff["label"] == "held"
    assert at_cutoff["passage"] == top["passage"]
    above = run_methods.ranker_label(IDEA["text"], DOCUMENTS, cutoff=top["score"] + 1e-6)
    assert above["label"] == "new"
    assert not above["passage"]


def test_ranker_method_makes_no_model_call_and_spends_no_tokens():
    """Adversarial where: the baseline quietly asks a model, which would
    inflate its cost and erase the comparison it exists to give."""
    run_methods = load("run_methods")
    model = FakeModel()
    ideas = [IDEA, {**IDEA, "id": "r-2", "text": "Zebra quantum marmalade."}]
    out = run_methods.run_method("ranker", ideas, DOCUMENTS, model, cutoff=0.0)
    assert model.prompts == []
    assert [row["id"] for row in out] == ["r-1", "r-2"]
    assert all(row["tokens"] == 0 for row in out)
    assert all(row["label"] in ("held", "new") for row in out)


def test_whole_method_shows_every_document_and_hides_the_reviewers_answer():
    """Adversarial where: the prompt omits a document (the last one is the
    first to be cut), or carries the reviewer's label or passage so the model
    copies the answer instead of finding it."""
    run_methods = load("run_methods")
    model = FakeModel(lambda prompt: {"label": "held", "passage": "SPEC-041"}, tokens=1234)
    out = run_methods.run_method("whole", [IDEA], DOCUMENTS, model)
    assert len(model.prompts) == 1
    prompt = model.prompts[0]
    for text in DOCUMENTS.values():
        assert text in prompt
    assert IDEA["text"] in prompt
    assert "GOLDSENTINEL" not in prompt
    assert out == [{"id": "r-1", "label": "held", "passage": "SPEC-041", "tokens": 1234}]


def test_retrieve_method_shows_exactly_the_top_k_passages_and_no_others():
    """Adversarial where: the model is shown the whole documents (defeating
    the method), shows k+1 passages, or shows the lowest-ranked ones."""
    run_methods = load("run_methods")
    ranked = run_methods.rank_passages(IDEA["text"], DOCUMENTS, k=100)
    for k in (5, 2):
        model = FakeModel()
        run_methods.run_method("retrieve", [IDEA], DOCUMENTS, model, k=k)
        prompt = model.prompts[0]
        shown = [item["passage"] for item in ranked if item["passage"] in prompt]
        assert shown == [item["passage"] for item in ranked[:k]], k
        assert "GOLDSENTINEL" not in prompt
        assert IDEA["text"] in prompt


def test_each_idea_gets_its_own_call_and_its_own_token_count():
    """Adversarial where: tokens summed over the run and divided wrongly, or
    one prediction reused for every idea; the order of predictions must follow
    the ideas."""
    run_methods = load("run_methods")
    ideas = [{**IDEA, "id": f"r-{n}", "text": f"idea number {n} about a plan"} for n in range(1, 4)]
    replies = {
        "idea number 1": {"label": "held", "passage": "SPEC-041"},
        "idea number 2": {"label": "new", "passage": None},
        "idea number 3": {"label": "held", "passage": "plan-skill"},
    }

    def reply(prompt):
        return next(body for key, body in replies.items() if key in prompt)

    model = FakeModel(reply, tokens=lambda prompt: 100 * int(prompt.split("idea number ")[1][0]))
    out = run_methods.run_method("whole", ideas, DOCUMENTS, model)
    assert len(model.prompts) == 3
    assert [(row["id"], row["label"], row["tokens"]) for row in out] == [
        ("r-1", "held", 100),
        ("r-2", "new", 200),
        ("r-3", "held", 300),
    ]
    assert out[1]["passage"] is None


def test_reply_inside_a_code_fence_is_still_read():
    """Adversarial where: models often wrap a JSON answer in a fence; reading
    only bare JSON turns every such reply into a failure or a default label."""
    run_methods = load("run_methods")
    fenced = '```json\n{"label": "held", "passage": "step 7"}\n```'
    model = FakeModel(lambda prompt: fenced)
    out = run_methods.run_method("whole", [IDEA], DOCUMENTS, model)
    assert (out[0]["label"], out[0]["passage"]) == ("held", "step 7")


def test_unknown_method_name_is_refused_before_any_model_call():
    """Adversarial where: a typo in the method name falls through to a default
    method and the table reports numbers under the wrong name."""
    run_methods = load("run_methods")
    model = FakeModel()
    with pytest.raises(ValueError):
        run_methods.run_method("bogus", [IDEA], DOCUMENTS, model)
    assert model.prompts == []


def test_command_line_refuses_an_unknown_method_and_names_it():
    """Adversarial where: the entry point starts model calls for the valid
    names and only then trips over the unknown one, or exits 0."""
    done = subprocess.run(
        [sys.executable, str(RUN_METHODS), "--methods", "whole,bogus"],
        capture_output=True, text=True, timeout=60,
    )
    assert done.returncode != 0
    assert "bogus" in done.stderr + done.stdout
