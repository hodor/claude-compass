"""Tests for the warning a profile gives when a model has no price.

A model missing from the price table weighs 0.0, so its tokens vanish from the
weighted total. Adversarial themes: a profile of an unpriced model reporting a
clean 0.0, the warning naming no model, a warning that appears when every
model is priced, a model with no tokens raising a false alarm, the by-agent
table staying silent, the JSON form dropping the list, and the warning
swallowing the figures it qualifies.
"""

import json

import pytest

import token_profile

from test_token_profile import (
    SECRET_SESSION, assistant, build_lines, request, shape, usage, user_text, write_agent, write_session,
)

UNPRICED = "claude-zzz-9-9"


def lines_for(model, use=None):
    use = use or usage(input_=100, output=50)
    record = assistant("u1", use, [{"type": "text", "text": "ok"}])
    record["message"]["model"] = model
    return [shape(), request("r1"), user_text("hello there"), record]


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "proj"
    folder.mkdir()
    return folder


def test_a_profile_of_an_unpriced_model_names_it_in_the_summary(folder):
    write_session(folder, SECRET_SESSION, lines_for(UNPRICED))

    summary = token_profile.profile_folder(folder)

    assert summary["weighted"] == 0.0
    assert summary["unpriced_models"] == [UNPRICED]


def test_the_render_warns_and_names_the_model_before_the_figure(folder):
    write_session(folder, SECRET_SESSION, lines_for(UNPRICED))

    text = token_profile.render(token_profile.profile_folder(folder))

    first = text.splitlines()[0]
    assert UNPRICED in first
    assert "no price" in first.lower()
    assert "Weighted tokens: 0" in text


def test_a_priced_profile_carries_no_warning(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    summary = token_profile.profile_folder(folder)
    text = token_profile.render(summary)

    assert summary["unpriced_models"] == []
    assert "no price" not in text.lower()
    assert text.startswith("Weighted tokens:")


def test_one_unpriced_model_beside_a_priced_one_is_named_and_the_priced_total_stays(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_session(folder, "other-session", lines_for(UNPRICED))

    summary = token_profile.profile_folder(folder)

    assert summary["unpriced_models"] == [UNPRICED]
    assert summary["weighted"] > 0


def test_an_unpriced_model_with_no_tokens_raises_no_warning(folder):
    write_session(folder, SECRET_SESSION, lines_for(UNPRICED, usage()))

    summary = token_profile.profile_folder(folder)

    assert summary["unpriced_models"] == []


def test_the_unknown_model_placeholder_is_named_too(folder):
    record = assistant("m1", usage(input_=10, output=5), [{"type": "text", "text": "ok"}])
    record["message"].pop("model")
    write_session(folder, SECRET_SESSION, [shape(), request("r1"), user_text("hello there"), record])

    summary = token_profile.profile_folder(folder)

    assert summary["unpriced_models"] == ["unknown-model"]


def test_the_by_agent_table_warns_as_well(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [usage(input_=100, output=10)])
    child = folder / SECRET_SESSION / "subagents" / "agent-b1.jsonl"
    rewritten = [json.loads(line) for line in child.read_text(encoding="utf-8").splitlines()]
    for entry in rewritten:
        if entry.get("type") == "assistant":
            entry["message"]["model"] = UNPRICED
    child.write_text("\n".join(json.dumps(entry) for entry in rewritten) + "\n", encoding="utf-8")

    summary = token_profile.profile_folder(folder)
    text = token_profile.render_by_agent(summary, frozenset())

    assert UNPRICED in text
    assert "no price" in text.lower()


def test_main_prints_the_warning_on_stderr_and_keeps_the_json_parseable(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(token_profile, "wait_until_quiet", lambda folder: True)
    root = tmp_path / "private"
    project = tmp_path / "proj-abc123"
    project.mkdir()
    transcripts = token_profile.transcript_folder(project, root)
    transcripts.mkdir(parents=True)
    write_session(transcripts, SECRET_SESSION, lines_for(UNPRICED))

    code = token_profile.main([str(project), "--private-root", str(root), "--json"])

    captured = capsys.readouterr()
    assert code == 0
    assert json.loads(captured.out)["unpriced_models"] == [UNPRICED]
    assert UNPRICED in captured.err
