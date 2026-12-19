"""Card file edge cases: labels, key order, used ids and the review commit.

Adversarial where: a blank label written as `### ` and read back as a
paragraph so `deck check` fails right after a build; a text item whose keys
come as text then label refused as malformed; a used id that spans lines
written to a file the reader rejects; a card file that forgets the commit of
the last review so a rebuild from it loses the "Since your last review" slide,
or a check that finds that commit by searching the page for prose.
"""

import json

import pytest

from .test_deck_build import (
    build,
    commit_page,
    create_project,
    load_cards,
    pick_card,
    read_html,
    run_deck,
)
from .test_deck_source import (
    EDITED_HEADLINE,
    assert_loud_failure,
    card_file_of,
)


def labelled_doc(label):
    doc = load_cards()
    card = pick_card(doc, "c-finding")
    card["text"][0]["label"] = label
    return doc


@pytest.mark.parametrize("label", ["", "   "])
def test_a_blank_text_label_is_refused_before_any_file_is_written(
        tmp_path, label):
    project = create_project(tmp_path)
    run = build(project, labelled_doc(label))
    assert_loud_failure(run)
    assert "label" in run.out
    assert not project.page.exists()
    assert not card_file_of(project).exists()


def test_a_text_item_with_its_text_before_its_label_builds_and_checks(tmp_path):
    project = create_project(tmp_path)
    doc = load_cards()
    item = pick_card(doc, "c-finding")["text"][0]
    item.update({"text": item.pop("text"), "label": item.pop("label")})
    assert list(item) == ["text", "label"]
    run = build(project, doc)
    assert run.code == 0, run.out
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out


@pytest.mark.parametrize("bad", ["c-x\ny", "c-x\rz"])
def test_a_used_id_that_spans_lines_is_refused_before_any_file_is_written(
        tmp_path, bad):
    project = create_project(tmp_path)
    doc = load_cards()
    doc["used_ids"] = [bad]
    run = build(project, doc)
    assert_loud_failure(run)
    assert "used_ids" in run.out
    assert not project.page.exists()
    assert not card_file_of(project).exists()


def second_round_with_since(project):
    assert build(project, load_cards()).code == 0
    last = commit_page(project)
    doc = load_cards()
    pick_card(doc, "c-question")["headline"] = EDITED_HEADLINE
    run = build(project, doc, "--since", last)
    assert run.code == 0, run.out
    return last


def test_the_card_file_holds_the_last_review_commit_and_rebuilds_the_slide(
        tmp_path):
    project = create_project(tmp_path)
    last = second_round_with_since(project)
    card_file = card_file_of(project)
    text = card_file.read_text(encoding="utf-8")
    assert "\nsince: %s\n" % last in text
    assert text.index("\nsince: ") < text.index("\n---\n", 4)
    page_bytes = project.page.read_bytes()
    assert "Since your last review" in read_html(project)
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out

    project.page.unlink()
    rebuilt = run_deck(project, "build", str(card_file))
    assert rebuilt.code == 0, rebuilt.out
    assert project.page.read_bytes() == page_bytes
    cards = json.loads(run_deck(project, "cards", str(project.page)).stdout)
    assert cards["since"] == last


def test_check_reads_the_last_review_commit_from_the_card_file_not_the_page(
        tmp_path):
    project = create_project(tmp_path)
    doc = load_cards()
    pick_card(doc, "c-question")["text"].append(
        "Compared with the page at commit deadbee: nothing differs.")
    assert build(project, doc).code == 0
    checked = run_deck(project, "check", str(project.page))
    assert checked.code == 0, checked.out
    assert "\nsince:" not in card_file_of(project).read_text(encoding="utf-8")


def test_a_since_the_card_file_names_that_is_no_commit_fails_check_loudly(
        tmp_path):
    project = create_project(tmp_path)
    second_round_with_since(project)
    card_file = card_file_of(project)
    text = card_file.read_text(encoding="utf-8")
    lines = [("since: " + "0" * 40) if ln.startswith("since: ") else ln
             for ln in text.split("\n")]
    card_file.write_bytes("\n".join(lines).encode("utf-8"))
    checked = run_deck(project, "check", str(project.page))
    assert_loud_failure(checked)
    assert "cards.md" in checked.out
