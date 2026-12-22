"""Adversarial cases for the idea-novelty harness.

Each test targets behaviour that only shows once the code handles real files,
real model replies and the Windows console: file stems, byte-order marks,
console encodings, reply shapes, fitted cut-offs, settled labels and the model
call itself.
"""

import json
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from helpers import FakeModel, load, write_review

IDEA_DIR = Path(__file__).resolve().parents[1]
BUILD_SET = IDEA_DIR / "build_set.py"
RUN_METHODS = IDEA_DIR / "run_methods.py"
REPO_ROOT = IDEA_DIR.parents[1]

DOCS = {
    "spec": "Research is planned with the human before any search runs.\n\nThe plan names the question.",
    "plan": "Tasks trace to an approved spec.\n\nOnly the human approves a plan.",
}


def _idea(idea_id="x-001", label="new", text="a unique idea about nothing", passage=None):
    return {
        "id": idea_id,
        "review": "x",
        "label": label,
        "title": text[:20],
        "text": text,
        "passage": passage,
    }


def _clean_env():
    env = dict(os.environ)
    for name in ("PYTHONUTF8", "PYTHONIOENCODING"):
        env.pop(name, None)
    return env


# --------------------------------------------------------------- documents


def test_documents_with_the_same_file_name_in_different_folders_all_reach_the_model(tmp_path):
    """Adversarial where: read_documents keys on the file stem, so two SKILL.md
    files (research and research-methods) overwrite one another and one
    document silently never reaches any method."""
    run_methods = load("run_methods")
    first = tmp_path / "research" / "SKILL.md"
    second = tmp_path / "research-methods" / "SKILL.md"
    first.parent.mkdir()
    second.parent.mkdir()
    first.write_text("alpha text of the first skill", encoding="utf-8")
    second.write_text("beta text of the second skill", encoding="utf-8")

    documents = run_methods.read_documents([first, second])

    joined = "\n".join(documents.values())
    assert "alpha text" in joined and "beta text" in joined


def test_two_reviews_with_the_same_file_name_get_distinct_idea_ids(tmp_path):
    """Adversarial where: idea ids are built from the file stem, so reviews in
    two folders with one file name give duplicate ids and the scorer later
    refuses the whole set."""
    build_set = load("build_set")
    body = "## New\n\n- [ ] **One idea.** Some body text here.\n"
    first = tmp_path / "a"
    second = tmp_path / "b"
    first.mkdir()
    second.mkdir()
    one = write_review(first / "REVIEW-same.md", part_b=body)
    two = write_review(second / "REVIEW-same.md", part_b=body)

    ids = [i["id"] for i in build_set.build_set([one, two])]

    assert len(ids) == len(set(ids))


# ------------------------------------------------------- idea text leakage


def test_a_held_clause_of_two_sentences_leaves_no_passage_text_in_the_idea(tmp_path):
    """Adversarial where: the held clause ends at the first sentence break, so
    a passage named over two sentences leaves its second half in the text the
    model is shown, leaking the label."""
    build_set = load("build_set")
    review = write_review(
        tmp_path / "REVIEW-a.md",
        part_b=(
            "## Already held\n\n"
            "- [ ] **A plan is reviewed.** Researchers see it first. "
            "Held by SPEC-041 D-02. Also the gate in research SKILL step 7.\n"
        ),
    )

    idea = build_set.read_ideas(review)[0]

    assert "gate in research SKILL" not in idea["text"]
    assert "SPEC-041" not in idea["text"]


def test_a_bullet_that_opens_with_the_held_clause_does_not_keep_it_in_the_idea(tmp_path):
    """Adversarial where: an idea without a bold title takes its first
    sentence as the title, so a bullet that opens with the held clause keeps
    the clause, passage included, in the text shown to the model."""
    build_set = load("build_set")
    review = write_review(
        tmp_path / "REVIEW-a.md",
        part_b=(
            "## Already held\n\n"
            "- [ ] Held by SPEC-041 D-02. Researchers see the plan first.\n"
        ),
    )

    idea = build_set.read_ideas(review)[0]

    assert "SPEC-041" not in idea["text"]
    assert "Held by" not in idea["text"]


def test_no_method_prompt_carries_the_reviewer_label_passage_or_id():
    """Adversarial where: a prompt built from the whole idea record instead of
    its text field would hand the model the answer key."""
    run_methods = load("run_methods")
    idea = _idea(
        idea_id="REVIEW-zeta-007",
        label="held",
        text="researchers see the plan first",
        passage="SPEC-041 D-02 gold-passage-marker",
    )
    for method in ("whole", "retrieve"):
        model = FakeModel(lambda prompt: {"label": "held", "passage": "spec plan paragraph"})
        run_methods.run_method(method, [idea], DOCS, model, k=2)
        prompt = model.prompts[0]
        assert "REVIEW-zeta-007" not in prompt
        assert "gold-passage-marker" not in prompt
        assert '"label": "held"' not in prompt.split("IDEA:")[-1]


# ------------------------------------------------------------ file encoding


def test_set_and_answer_files_with_a_byte_order_mark_load(tmp_path):
    """Adversarial where: Windows editors and PowerShell write JSON with a
    byte-order mark; reading with plain utf-8 raises on it."""
    build_set = load("build_set")
    path = tmp_path / "set.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps([_idea()]).encode("utf-8"))

    assert build_set.load_set(path)[0]["id"] == "x-001"


def test_settle_reads_an_answers_file_with_a_byte_order_mark(tmp_path):
    """Adversarial where: the human writes the answers file by hand on Windows;
    a byte-order mark must not abort the settle command."""
    build_set = load("build_set")
    set_path = tmp_path / "set.json"
    checker = tmp_path / "checker.json"
    answers = tmp_path / "answers.json"
    out = tmp_path / "final.json"
    build_set.write_set([_idea("x-001", "new")], set_path)
    checker.write_text(json.dumps({"x-001": "held"}), encoding="utf-8")
    answers.write_bytes(b"\xef\xbb\xbf" + json.dumps({"x-001": "new"}).encode("utf-8"))

    build_set._main(
        ["settle", "--set", str(set_path), "--checker", str(checker),
         "--answers", str(answers), "--out", str(out)]
    )

    assert json.loads(out.read_text(encoding="utf-8"))[0]["label"] == "new"


def test_a_review_with_a_byte_order_mark_and_non_ascii_text_reads(tmp_path):
    """Adversarial where: a review saved with a byte-order mark and accented
    text must give the same ideas, accents intact."""
    build_set = load("build_set")
    review = write_review(
        tmp_path / "REVIEW-a.md",
        part_b="## New\n\n- [ ] **Ideia nova.** Busca por \u00e7\u00e3o e \u4e2d\u6587.\n",
    )
    review.write_bytes(b"\xef\xbb\xbf" + review.read_bytes())

    ideas = build_set.read_ideas(review)

    assert "\u00e7\u00e3o" in ideas[0]["text"] and "\u4e2d\u6587" in ideas[0]["text"]


def test_disputes_lists_a_title_outside_the_console_code_page_to_a_pipe(tmp_path):
    """Adversarial where: print of a title with characters outside the Windows
    console code page raises when stdout is a pipe, failing the command after
    the checker has already been paid for."""
    set_path = tmp_path / "set.json"
    checker = tmp_path / "checker.json"
    idea = _idea("x-001", "new")
    idea["title"] = "Busca \u4e2d\u6587 \u0928\u092e\u0938\u094d\u0924\u0947"
    set_path.write_text(json.dumps([idea], ensure_ascii=False), encoding="utf-8")
    checker.write_text(json.dumps({"x-001": "held"}), encoding="utf-8")

    done = subprocess.run(
        [sys.executable, str(BUILD_SET), "disputes", "--set", str(set_path),
         "--checker", str(checker)],
        capture_output=True,
        env=_clean_env(),
    )

    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")


# ------------------------------------------------------------ model replies


def test_a_reply_with_a_note_holding_braces_after_the_json_parses():
    """Adversarial where: parse_reply slices from the first brace to the last,
    so a trailing remark that holds a brace pair makes valid JSON unreadable."""
    run_methods = load("run_methods")
    reply = '{"label": "held", "passage": "SPEC-041 D-02"}\nNote: see {the plan} too.'

    assert run_methods.parse_reply(reply)["label"] == "held"


def test_a_reply_naming_the_passage_as_a_list_scores_without_crashing():
    """Adversarial where: a model that returns passage as a list flows through
    parse_reply untouched and passage_matches then fails on a non-string."""
    run_methods = load("run_methods")
    score = load("score")
    answer = run_methods.parse_reply('{"label": "held", "passage": ["SPEC-041 D-02"]}')
    gold = [{"id": "x-001", "label": "held", "passage": "SPEC-041 D-02"}]
    predictions = [{"id": "x-001", "label": answer["label"], "passage": answer["passage"], "tokens": 5}]

    result = score.score_method(gold, predictions)

    assert result["passage_accuracy"] in (0.0, 1.0)


def test_a_reply_with_an_upper_case_fence_tag_parses():
    """Adversarial where: the fence pattern only knows a lower-case json tag;
    a reply fenced as JSON must still be read."""
    run_methods = load("run_methods")

    reply = '```JSON\n{"label": "new", "passage": null}\n```'

    assert run_methods.parse_reply(reply) == {"label": "new", "passage": None}


def test_an_unparseable_reply_error_names_the_idea_it_came_from():
    """Adversarial where: one bad reply in a long run aborts it; the error must
    say which idea, or the run cannot be resumed or the prompt fixed."""
    run_methods = load("run_methods")
    ideas = [_idea("x-001"), _idea("x-002")]
    replies = iter(['{"label": "new", "passage": null}', "I cannot tell."])
    model = FakeModel(lambda prompt: next(replies))

    with pytest.raises(Exception) as caught:
        run_methods.run_method("whole", ideas, DOCS, model)

    assert "x-002" in str(caught.value)


# ------------------------------------------------------ ranker and cut-off


def test_a_cutoff_fitted_on_an_all_new_set_labels_every_idea_new():
    """Adversarial where: calibrate_cutoff only tries observed scores, so it
    can never pick a cut-off above them and always forces the highest-scoring
    idea to held, understating the ranker baseline on a set that is all new."""
    run_methods = load("run_methods")
    ideas = [
        _idea("x-001", "new", "plan names the question before any search"),
        _idea("x-002", "new", "tasks trace to an approved spec"),
    ]

    cutoff = run_methods.calibrate_cutoff(ideas, DOCS)
    labels = [run_methods.ranker_label(i["text"], DOCS, cutoff)["label"] for i in ideas]

    assert labels == ["new", "new"]


def test_retrieve_with_no_passages_requested_is_refused_before_any_model_call():
    """Adversarial where: k below one shows the model nothing (zero) or all but
    the last passage (negative), and the run still bills every idea."""
    run_methods = load("run_methods")
    for k in (0, -1):
        model = FakeModel()
        with pytest.raises(ValueError):
            run_methods.run_method("retrieve", [_idea()], DOCS, model, k=k)
        assert model.prompts == []


def test_rank_passages_handles_non_ascii_words_and_an_empty_query():
    """Adversarial where: tokenisation on non-ASCII words and a query with no
    words must neither crash nor return text outside the documents."""
    run_methods = load("run_methods")
    documents = {"d": "A busca por \u00e7\u00e3o \u4e2d\u6587 funciona.\n\n!!!\n\nOutra linha."}

    for query in ("busca \u00e7\u00e3o", "", "!!!"):
        for item in run_methods.rank_passages(query, documents, k=5):
            assert item["passage"] in documents["d"]


def test_listing_the_same_method_twice_is_refused_or_collapsed():
    """Adversarial where: a repeated method name runs the method twice, pays
    twice and overwrites its own result entry."""
    run_methods = load("run_methods")

    try:
        names = run_methods.parse_methods("whole,whole")
    except ValueError:
        return
    assert names == ["whole"]


# ------------------------------------------------------------ settled labels


def test_a_settled_label_outside_new_and_held_is_refused():
    """Adversarial where: settle_labels copies the human's text into the label
    field unchecked, so a typo or capital surfaces only later as a scoring crash."""
    build_set = load("build_set")
    ideas = [_idea("x-001", "new")]

    for answer in ("maybe", "New"):
        with pytest.raises(ValueError):
            build_set.settle_labels(ideas, {"x-001": "held"}, {"x-001": answer})


def test_settling_a_disputed_idea_to_held_without_a_passage_is_refused():
    """Adversarial where: build refuses a held idea with no passage, but a
    settle that flips new to held without one writes exactly that record."""
    build_set = load("build_set")
    ideas = [_idea("x-001", "new")]

    with pytest.raises(ValueError):
        build_set.settle_labels(ideas, {"x-001": "held"}, {"x-001": "held"})


# --------------------------------------------------------- the model call


class _Done:
    returncode = 0
    stderr = ""

    def __init__(self, stdout):
        self.stdout = stdout


@pytest.mark.parametrize("family", ["claude", "codex"])
def test_the_model_call_runs_outside_the_repository_with_the_answer_key_unreachable(
    monkeypatch, family
):
    """Adversarial where: an agent started with the repository as its working
    folder can read the review documents and the set file that hold the labels,
    so a method could look the answer up instead of judging."""
    run_methods = load("run_methods")
    seen = {}

    def fake_run(command, **kwargs):
        seen["command"] = command
        seen["kwargs"] = kwargs
        return _Done(json.dumps({"result": "{}", "usage": {}}) if family == "claude" else "{}")

    monkeypatch.setattr(run_methods.shutil, "which", lambda name: name)
    monkeypatch.setattr(run_methods.subprocess, "run", fake_run)

    run_methods.make_ask(family)("prompt")

    cwd = seen["kwargs"].get("cwd")
    restricted = any(
        flag in seen["command"] for flag in ("--tools", "--allowedTools", "--disallowedTools")
    )
    outside = cwd is not None and (
        REPO_ROOT.resolve() not in Path(cwd).resolve().parents
        or Path(cwd).resolve().is_relative_to(REPO_ROOT.resolve() / ".tmp-tests")
    )
    assert outside or (family == "claude" and restricted)


def test_the_ranker_alone_needs_no_model_command_on_the_path(monkeypatch, tmp_path):
    """Adversarial where: _main builds the model call before choosing methods,
    so a ranker-only run fails on a machine without claude although it never
    calls a model."""
    run_methods = load("run_methods")
    set_path = tmp_path / "final.json"
    doc = tmp_path / "doc.md"
    doc.write_text(DOCS["spec"], encoding="utf-8")
    set_path.write_text(json.dumps([_idea("x-001", "new", "plan names the question")]), encoding="utf-8")
    monkeypatch.setattr(run_methods.shutil, "which", lambda name: None)
    monkeypatch.setattr(
        run_methods.subprocess, "run",
        lambda *a, **k: pytest.fail("a model process was started"),
    )

    code = run_methods._main(
        ["--methods", "ranker", "--set", str(set_path), "--documents", str(doc),
         "--out", str(tmp_path / "out"), "--cutoff", "1.0"]
    )

    assert code == 0


def test_a_run_writes_only_inside_the_out_folder(monkeypatch, tmp_path):
    """Adversarial where: result and prediction files must land under --out and
    nowhere else, whatever the working folder."""
    run_methods = load("run_methods")
    work = tmp_path / "work"
    work.mkdir()
    set_path = work / "final.json"
    doc = work / "doc.md"
    doc.write_text(DOCS["spec"], encoding="utf-8")
    set_path.write_text(json.dumps([_idea("x-001", "new", "plan names the question")]), encoding="utf-8")
    model = FakeModel(lambda prompt: {"label": "new", "passage": None})
    monkeypatch.setattr(run_methods, "make_ask", lambda family: model)
    before = {p for p in work.rglob("*")}
    out = tmp_path / "out"

    run_methods._main(
        ["--methods", "whole,retrieve,ranker", "--set", str(set_path),
         "--documents", str(doc), "--out", str(out), "--cutoff", "1.0"]
    )

    assert {p for p in work.rglob("*")} == before
    assert sorted(p.name for p in out.iterdir()) == [
        "predictions-claude.json",
        "results-claude.json",
        "rows-claude-retrieve.jsonl",
        "rows-claude-whole.jsonl",
        "scored-claude-ranker.json",
        "scored-claude-retrieve.json",
        "scored-claude-whole.json",
    ]


def test_default_output_folders_sit_under_the_vault_tmp_of_this_checkout():
    """Adversarial where: a wrong parents[] depth sends default output to a
    folder outside the checkout."""
    expected = (REPO_ROOT / ".compass" / "tmp" / "idea-novelty").resolve()
    for name in ("run_methods", "build_set"):
        assert Path(load(name).TMP_DIR).resolve() == expected


# ------------------------------------------------------ command line input


def test_build_with_a_missing_review_exits_with_a_message_not_a_traceback(tmp_path):
    """Adversarial where: a mistyped review path must end as a one-line error."""
    done = subprocess.run(
        [sys.executable, str(BUILD_SET), "build", "--reviews", str(tmp_path / "nope.md"),
         "--out", str(tmp_path / "set.json")],
        capture_output=True, text=True, env=_clean_env(),
    )

    assert done.returncode != 0
    assert "Traceback" not in done.stderr
    assert not (tmp_path / "set.json").exists()


def test_run_methods_with_an_unknown_method_exits_before_reading_any_file(tmp_path):
    """Adversarial where: a bad method list must stop at argument parsing."""
    done = subprocess.run(
        [sys.executable, str(RUN_METHODS), "--methods", "whole,bogus",
         "--set", str(tmp_path / "missing.json"), "--documents", str(tmp_path / "d.md")],
        capture_output=True, text=True, env=_clean_env(),
    )

    assert done.returncode == 2
    assert "bogus" in done.stderr
    assert "Traceback" not in done.stderr


def test_each_model_call_removes_its_working_folder_with_read_only_files(monkeypatch):
    run_methods = load("run_methods")
    seen = []

    def run(command, **kwargs):
        folder = Path(kwargs["cwd"])
        seen.append(folder)
        (folder / "left-behind").write_text("x", encoding="utf-8")
        os.chmod(folder / "left-behind", stat.S_IREAD)
        return _Done(json.dumps({"result": "ok", "usage": {}}))

    monkeypatch.setattr(run_methods.shutil, "which", lambda name: name)
    monkeypatch.setattr(run_methods.subprocess, "run", run)
    ask = run_methods.make_ask("claude")
    ask("first")
    ask("second")
    assert len(seen) == 2
    assert [folder for folder in seen if folder.exists()] == []
