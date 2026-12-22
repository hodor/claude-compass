"""Tests for token_profile.py: where a build's tokens go, from its transcripts.

Interface under test:

    token_profile.profile_folder(folder) -> summary
        summary["weighted"]          weighted tokens over every session
        summary["sessions"]          {kind: count}
        summary["by_kind"]           {kind: {input, cache_read, cache_write, output, weighted}}
        summary["by_source"]         {source: {...}}
        summary["by_phase"]          {phase: {...}}
        summary["reconciliation"]    {"sessions_checked", "largest_gap"}
        summary["method"]            the reader's counting method
    token_profile.session_kind(lines) -> "setup" | "build" | "capture-worker"
    token_profile.render(summary) -> markdown text

Adversarial themes: a response written as several records counted more than
once; a split whose parts do not add up to the response's tokens; new content
charged cache-read tokens or old content charged the cache write; a compaction
that leaves the old context charged; a subagent's skills becoming the build's
phase; a session's own totals compared without its subagents; message text, a
session id, a project path or a project file name leaking into the summary.
"""

import itertools
import json
import os
from datetime import datetime, timedelta, timezone

import pytest

import records
import token_profile
from compassapi import tokens

MODEL = "claude-opus-5-5"
SECRET_TEXT = "the user wants a lighthouse keeper simulator"
SECRET_SESSION = "9f8e7d6c-1111-4222-8333-444455556666"
SECRET_PATH = "C:/work/proj-secret/.compass/specs/SPEC-001-lighthouse-keeper.md"


_SECONDS = itertools.count()


def stamp():
    """The next second of an invented day, so records are in the order made."""
    moment = datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=next(_SECONDS))
    return moment.strftime("%Y-%m-%dT%H:%M:%S.000Z")


def assistant(message_id, usage, blocks, request_ref="r1", sidechain=False):
    return {
        "type": "assistant", "timestamp": stamp(), "isSidechain": sidechain, "sessionId": SECRET_SESSION, "requestRef": request_ref,
        "message": {"id": message_id, "model": MODEL, "usage": usage, "content": blocks},
    }


def usage(input_=0, read=0, write=0, output=0):
    return {"input_tokens": input_, "cache_read_input_tokens": read,
            "cache_creation_input_tokens": write, "output_tokens": output}


def user_text(text, meta=False):
    record = {"type": "user", "timestamp": stamp(), "sessionId": SECRET_SESSION,
              "message": {"role": "user", "content": text}}
    if meta:
        record["isMeta"] = True
    return record


def tool_result(tool_id, text):
    return {"type": "user", "timestamp": stamp(), "message": {"role": "user", "content": [
        {"type": "tool_result", "tool_use_id": tool_id, "content": text}]}}


def shape(system_chars=400, tools=True):
    named = [{"name": "Bash", "description": "b" * 100}, {"name": "Skill", "description": "k" * 300}]
    return {"type": "api-request-shape", "shapeHash": "h1", "shape": {
        "system": [{"type": "text", "text": "s" * system_chars}],
        "tools": named if tools else [],
    }}


def request(request_id):
    return {"type": "api-request", "id": request_id, "shapeHash": "h1"}


def write_session(folder, name, lines):
    path = folder / f"{name}.jsonl"
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


def build_lines(cost=None):
    lines = [
        shape(), request("r1"), request("r2"), request("r3"),
        user_text(SECRET_TEXT * 10),
        assistant("m1", usage(input_=5, write=1000, output=40), [{"type": "text", "text": "part one"}]),
        assistant("m1", usage(input_=5, write=1000, output=40), [
            {"type": "tool_use", "id": "t1", "name": "Skill", "input": {"skill": "compass:spec"}}]),
        tool_result("t1", "Launching skill"),
        user_text("x" * 2000, meta=True),
        assistant("m2", usage(input_=2, read=1000, write=500, output=60), [
            {"type": "tool_use", "id": "t2", "name": "Read", "input": {"file_path": SECRET_PATH}}], request_ref="r2"),
        tool_result("t2", SECRET_TEXT * 30),
        assistant("m3", usage(input_=1, read=1500, write=300, output=20), [{"type": "text", "text": "done"}],
                  request_ref="r3"),
    ]
    if cost is not None:
        lines.append({"type": "cost-state", "sessionId": SECRET_SESSION, "modelUsage": cost})
    return lines


@pytest.fixture
def folder(tmp_path):
    folder = tmp_path / "C--work-proj-secret"
    folder.mkdir()
    return folder


def kinds_total(table):
    return {kind: sum(entry[kind] for entry in table.values()) for kind in ("input", "cache_read", "cache_write", "output")}


def test_a_response_written_as_several_records_counts_once(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    summary = token_profile.profile_folder(folder)

    build = summary["by_kind"]["build"]
    assert build["input"] == 5 + 2 + 1
    assert build["cache_write"] == 1000 + 500 + 300
    assert build["cache_read"] == 1000 + 1500
    assert build["output"] == 40 + 60 + 20


def test_the_split_by_source_and_by_phase_add_up_to_the_counted_tokens(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    summary = token_profile.profile_folder(folder)

    counted = {kind: summary["by_kind"]["build"][kind] for kind in ("input", "cache_read", "cache_write", "output")}
    for table in ("by_source", "by_phase"):
        got = kinds_total(summary[table])
        for kind, value in counted.items():
            assert got[kind] == pytest.approx(value, abs=0.5), (table, kind)
    totals = {MODEL: {kind: summary["models"][MODEL][kind] for kind in records.KINDS}}
    assert summary["weighted"] == pytest.approx(records.weigh(totals)[0], abs=0.5)


def test_cache_writes_go_to_content_added_since_the_last_response_and_reads_to_the_rest(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    summary = token_profile.profile_folder(folder)

    sources = summary["by_source"]
    read_result = sources["tool result:Read .compass/specs/"]
    assert read_result["cache_write"] > 0
    assert read_result["cache_read"] == 0
    assert sources["prefix:system prompt"]["cache_read"] > 0
    assert sources["skill body:compass:spec"]["cache_write"] > 0
    assert sources["user:message"]["cache_read"] > 0


def test_a_compaction_leaves_the_old_context_uncharged(folder):
    lines = [
        shape(), request("r1"), request("r2"),
        user_text("y" * 5000),
        assistant("m1", usage(write=1000, output=10), [{"type": "text", "text": "a"}]),
        {"type": "system", "subtype": "compact_boundary"},
        {"type": "user", "isCompactSummary": True, "message": {"role": "user", "content": "z" * 100}},
        assistant("m2", usage(read=500, write=50, output=10), [{"type": "text", "text": "b"}], request_ref="r2"),
    ]
    write_session(folder, SECRET_SESSION, lines)

    summary = token_profile.profile_folder(folder)

    assert summary["by_source"]["user:message"]["cache_read"] == 0
    assert summary["by_source"]["compaction summary"]["cache_write"] > 0


def test_sessions_are_classified_and_a_subagents_skills_stay_out_of_the_build_phases(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_session(folder, "worker", [
        shape(), request("r1"),
        user_text(token_profile.CAPTURE_PROMPT + " and follow its steps"),
        assistant("w1", usage(write=100, output=5), [{"type": "text", "text": "ok"}]),
    ])
    write_session(folder, "setup-only", [
        shape(), request("r1"),
        user_text("<command-message>compass:setup</command-message>\n" + token_profile.SETUP_COMMAND),
        assistant("s1", usage(write=100, output=5), [{"type": "text", "text": "ok"}]),
    ])
    agents = folder / SECRET_SESSION / "subagents"
    agents.mkdir(parents=True)
    (agents / "agent-a1.meta.json").write_text(json.dumps({"agentType": "researcher"}), encoding="utf-8")
    write_session(agents, "agent-a1", [
        shape(), request("r1"),
        user_text("research brief"),
        user_text("<command-message>methodology</command-message>\n<command-name>methodology</command-name>\n"
                  + "w" * 3000, meta=True),
        user_text("The coordinator sent a message while you were working", meta=True),
        assistant("a1", usage(write=200, output=30), [
            {"type": "tool_use", "id": "t9", "name": "Skill", "input": {"skill": "lessons"}}], sidechain=True),
    ])

    summary = token_profile.profile_folder(folder)

    assert summary["sessions"] == {"build": 1, "capture-worker": 1, "setup": 1, "subagent:researcher": 1}
    assert summary["by_kind"]["subagent:researcher"]["output"] == 30
    assert "lessons" not in summary["by_phase"]
    assert summary["by_phase"]["subagent:researcher"]["output"] == 30
    assert summary["by_source"]["skill body:methodology"]["cache_write"] > 0
    assert "user:meta" in summary["by_source"]
    assert summary["by_phase"]["compass:spec"]["output"] > 0


def test_a_sessions_own_totals_are_compared_with_it_and_its_subagents(folder):
    session_total = {"inputTokens": 8, "outputTokens": 120 + 30, "cacheReadInputTokens": 2500,
                     "cacheCreationInputTokens": 1800 + 200}
    write_session(folder, SECRET_SESSION, build_lines(cost={MODEL: session_total}))
    agents = folder / SECRET_SESSION / "subagents"
    agents.mkdir(parents=True)
    write_session(agents, "agent-a1", [assistant("a1", usage(write=200, output=30), [], sidechain=True)])

    summary = token_profile.profile_folder(folder)
    assert summary["reconciliation"] == {"sessions_checked": 1, "largest_gap": 0.0}

    folder_two = folder.parent / "other"
    folder_two.mkdir()
    write_session(folder_two, SECRET_SESSION, build_lines(cost={MODEL: {**session_total, "outputTokens": 1000}}))
    assert token_profile.profile_folder(folder_two)["reconciliation"]["largest_gap"] > 0.1


def test_no_text_session_id_project_path_or_project_file_name_reaches_the_summary(folder):
    write_session(folder, SECRET_SESSION, build_lines(cost={MODEL: {"inputTokens": 1}}))

    summary = token_profile.profile_folder(folder)
    dumped = json.dumps(summary) + token_profile.render(summary)

    for secret in ("lighthouse", SECRET_SESSION, "proj-secret", "SPEC-001", "part one", "C:/work"):
        assert secret not in dumped


@pytest.mark.parametrize("path, expected", [
    ("C:/p/.compass/index.md", ".compass/index.md"),
    ("C:/p/.compass/specs/SPEC-004-name.md", ".compass/specs/"),
    ("C:\\p\\.compass\\research\\deep\\x.md", ".compass/research/"),
    ("C:/p/.claude/skills/spec/SKILL.md", ".claude/skills/spec/SKILL.md"),
    ("C:/p/src/main.rs", "project"),
    (None, "project"),
])
def test_file_paths_fall_into_compass_folders_install_files_or_the_project(path, expected):
    assert token_profile._path_source(path) == expected


def test_an_empty_or_missing_folder_is_refused_so_it_cannot_dilute_a_mean(tmp_path):
    """Adversarial where: a project whose transcripts are missing profiles as
    zero tokens and pulls its arm's mean down."""
    with pytest.raises(ValueError):
        token_profile.profile_folder(tmp_path / "missing")
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError):
        token_profile.profile_folder(tmp_path / "empty")


@pytest.mark.parametrize("source, expected", [
    ("skill body:compass:spec", "skill body:compass:spec"),
    ("skill body:lighthouse", "skill body:(other)"),
    ("output:subagent:researcher", "output:subagent:researcher"),
    ("output:subagent:lighthouse-agent", "output:(other)"),
    ("tool result:Read .claude/skills/spec/SKILL.md", "tool result:Read .claude/skills/spec/SKILL.md"),
    ("tool result:Read .claude/skills/lighthouse/SKILL.md", "tool result:Read .claude/(other)"),
    ("tool result:Read .compass/specs/", "tool result:Read .compass/specs/"),
    ("tool result:Read .compass/lighthouse/", "tool result:Read .compass/(other)"),
    ("tool call:mcp__lighthouse__x", "tool call:(other)"),
    ("attachment:skill_listing", "attachment:skill_listing"),
    ("prefix:tool Bash", "prefix:tool Bash"),
    ("assistant:text", "assistant:text"),
    ("lighthouse", "(other)"),
])
def test_only_names_in_the_public_vocabulary_pass_into_a_public_report(source, expected):
    known = frozenset({"spec", "researcher"})
    assert token_profile.public_source(source, known) == expected


def test_compass_names_cover_the_plugins_skills_and_its_agent_templates(tmp_path):
    """Adversarial where: agents shipped as templates are missed, so every
    subagent of a Compass build shows as `(other)` in the report."""
    (tmp_path / "skills" / "spec").mkdir(parents=True)
    (tmp_path / "templates" / "agents").mkdir(parents=True)
    (tmp_path / "templates" / "agents" / "researcher.md").write_text("x", encoding="utf-8")
    known = token_profile.compass_names(tmp_path)
    assert {"spec", "researcher"} <= known
    assert token_profile.public_phase("subagent:researcher", known) == "subagent:researcher"


@pytest.mark.parametrize("path", [
    r"C:\work\p\.claude\skills\plan\SKILL.md",
    "C:/work/p/.claude/skills/plan/SKILL.md",
])
def test_reading_a_skill_file_in_the_main_session_moves_the_phase_to_that_skill(folder, path):
    """Adversarial where: a build that loads later pipeline steps by reading
    their SKILL.md (not through the Skill tool) books the rest of the build to
    the first skill, in either path spelling."""
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        user_text("<command-message>compass:vision</command-message>\n<command-name>/compass:vision</command-name>"),
        user_text(tokens.SKILL_BODY_START + ": vision skill text", meta=True),
        assistant("m1", usage(write=100, output=10), [
            {"type": "tool_use", "id": "t1", "name": "Read", "input": {"file_path": path}}]),
        tool_result("t1", "plan skill text"),
        assistant("m2", usage(read=100, write=50, output=30), [{"type": "text", "text": "planning"}]),
        user_text("go on"),
        assistant("m3", usage(read=150, write=10, output=7), [{"type": "text", "text": "more"}]),
    ])

    summary = token_profile.profile_folder(folder)

    assert summary["by_phase"]["compass:vision"]["output"] == 10
    assert summary["by_phase"]["plan"]["output"] == 30 + 7


def test_waiting_for_a_quiet_folder_returns_once_nothing_changed_for_the_quiet_time(tmp_path):
    """Adversarial where: the profile is taken while a capture worker still
    writes, or the wait never ends on a folder that stays busy."""
    (tmp_path / "s.jsonl").write_text("{}\n", encoding="utf-8")
    written = (tmp_path / "s.jsonl").stat().st_mtime
    now = {"t": written + 10}
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now["t"] += seconds

    assert token_profile.wait_until_quiet(tmp_path, quiet_seconds=60, limit_seconds=600,
                                          clock=lambda: now["t"], sleep=sleep) is True
    assert now["t"] - written >= 60 and sleeps

    def busy_sleep(seconds):
        now["t"] += seconds
        os.utime(tmp_path / "s.jsonl", (now["t"], now["t"]))

    start = now["t"]
    os.utime(tmp_path / "s.jsonl", (start, start))
    assert token_profile.wait_until_quiet(tmp_path, quiet_seconds=60, limit_seconds=100,
                                          clock=lambda: now["t"], sleep=busy_sleep) is False
    assert now["t"] - start <= 100 + 15


def test_a_response_streamed_as_several_records_is_not_its_own_input(folder):
    """Adversarial where: the thinking and text records of one response sit
    in the context when that response is counted, taking a share of its own
    cache write."""
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        user_text("q" * 1000),
        assistant("m1", usage(write=1000, output=50), [{"type": "text", "text": "t" * 5000}]),
        assistant("m1", usage(write=1000, output=50), [{"type": "tool_use", "id": "t1", "name": "Bash",
                                                       "input": {"command": "c" * 5000}}]),
    ])

    summary = token_profile.profile_folder(folder)

    assert "assistant:text" not in summary["by_source"]
    assert "tool call:Bash" not in summary["by_source"]
    assert summary["by_kind"]["build"]["cache_write"] == 1000


def test_a_forked_subagent_does_not_count_the_parent_response_it_repeats(folder):
    """Adversarial where: a fork's file repeats the parent's last response,
    and its tokens are counted in both files."""
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        user_text("go"),
        assistant("m1", usage(write=700, output=10), [{"type": "text", "text": "spawning"}]),
    ])
    agents = folder / SECRET_SESSION / "subagents"
    agents.mkdir(parents=True)
    write_session(agents, "agent-f1", [
        shape(), request("r1"),
        {"type": "fork-context-ref", "parentLastUuid": "x"},
        assistant("m1", usage(write=700, output=10), [{"type": "text", "text": "spawning"}], sidechain=True),
        user_text("fork brief"),
        assistant("f2", usage(read=700, write=30, output=5), [{"type": "text", "text": "ok"}], sidechain=True),
    ])

    summary = token_profile.profile_folder(folder)

    assert summary["models"][MODEL]["cache_write"] == 700 + 30
    assert summary["models"][MODEL]["output"] == 10 + 5


@pytest.mark.parametrize("source, expected", [
    ("tool result:Read .claude/rules/lighthouse.md", "tool result:Read .claude/(other)"),
    ("tool result:Read .claude/rules/compass-pipeline.md", "tool result:Read .claude/rules/compass-pipeline.md"),
    ("tool result:Read .claude/cli/commands/lighthouse.py", "tool result:Read .claude/cli/"),
    ("tool call:Lighthouse", "tool call:(other)"),
    ("prefix:tool Lighthouse", "prefix:tool (other)"),
])
def test_install_paths_and_tool_names_pass_only_from_the_known_lists(source, expected):
    assert token_profile.public_source(source, frozenset({"compass-pipeline"})) == expected


def write_agent(folder, parent, name, agent_type, usages):
    """A subagent session of `parent` whose responses carry `usages`, one
    response each, after a plain brief."""
    agents = folder / parent / "subagents"
    agents.mkdir(parents=True, exist_ok=True)
    (agents / f"{name}.meta.json").write_text(json.dumps({"agentType": agent_type}), encoding="utf-8")
    lines = [shape(100, tools=False), request("r1"), user_text("b" * 300)]
    for index, one in enumerate(usages):
        lines.append(assistant(f"{name}-{index}", one, [{"type": "text", "text": "ok"}], sidechain=True))
    write_session(agents, name, lines)


def test_by_agent_counts_each_type_and_its_means_are_the_hand_summed_weighted_tokens(folder):
    """Defect class: a per-type mean that divides by the project's session count,
    or sums the types into one row. Weights: input 1, output 5."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [usage(input_=100, output=10)])
    write_agent(folder, SECRET_SESSION, "agent-b2", "builder", [usage(input_=200, output=20)])
    write_agent(folder, SECRET_SESSION, "agent-v1", "validator", [usage(input_=40, output=2)])

    by_agent = token_profile.profile_folder(folder)["by_agent"]

    assert set(by_agent) == {"subagent:builder", "subagent:validator"}
    assert by_agent["subagent:builder"]["sessions"] == 2
    assert by_agent["subagent:validator"]["sessions"] == 1
    assert by_agent["subagent:builder"]["mean"] == pytest.approx((150 + 300) / 2)
    assert by_agent["subagent:validator"]["mean"] == pytest.approx(50)
    assert sorted(by_agent["subagent:builder"]["session_weighted"]) == [150, 300]


def test_by_agent_median_is_the_middle_session_not_the_mean(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    for index, tokens in enumerate((100, 200, 1000)):
        write_agent(folder, SECRET_SESSION, f"agent-b{index}", "builder", [usage(input_=tokens)])

    entry = token_profile.profile_folder(folder)["by_agent"]["subagent:builder"]

    assert entry["median"] == pytest.approx(200)
    assert entry["mean"] == pytest.approx(1300 / 3, abs=0.1)


def test_a_sessions_weighted_tokens_sum_every_response_of_that_session(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [usage(input_=10, output=1), usage(input_=20, output=2)])

    entry = token_profile.profile_folder(folder)["by_agent"]["subagent:builder"]

    assert entry["session_weighted"] == [pytest.approx(10 + 5 + 20 + 10)]


def test_by_agent_shares_split_a_types_tokens_by_source_family_and_sum_to_one(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [usage(input_=100, output=10)])

    shares = token_profile.profile_folder(folder)["by_agent"]["subagent:builder"]["families"]

    assert shares == {"prefix": pytest.approx(25 / 150, abs=1e-3), "user": pytest.approx(75 / 150, abs=1e-3),
                      "output": pytest.approx(50 / 150, abs=1e-3)}
    assert sum(shares.values()) == pytest.approx(1.0, abs=1e-3)


def test_by_agent_is_empty_without_subagent_sessions_and_top_level_kinds_stay_out(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    assert token_profile.profile_folder(folder)["by_agent"] == {}


def test_a_subagent_with_no_counted_response_still_counts_as_a_session_with_zero_tokens(folder):
    """Defect class: a launch that wrote nothing disappearing from the per-launch mean."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [])
    write_agent(folder, SECRET_SESSION, "agent-b2", "builder", [usage(input_=100)])

    entry = token_profile.profile_folder(folder)["by_agent"]["subagent:builder"]

    assert entry["sessions"] == 2
    assert entry["mean"] == pytest.approx(50)
    assert entry["families"] != {}


def test_an_agent_with_no_tokens_has_empty_shares_rather_than_a_division_error(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [])

    entry = token_profile.profile_folder(folder)["by_agent"]["subagent:builder"]

    assert entry["mean"] == 0
    assert entry["families"] == {}


def test_public_by_agent_renames_private_types_and_pools_them_into_one_row():
    by_agent = {
        "subagent:builder": {"sessions": 1, "mean": 100.0, "median": 100.0, "families": {"user": 1.0},
                             "session_weighted": [100.0]},
        "subagent:lighthouse-agent": {"sessions": 1, "mean": 200.0, "median": 200.0, "families": {"tool result": 1.0},
                                      "session_weighted": [200.0]},
        "subagent:keeper-agent": {"sessions": 2, "mean": 500.0, "median": 500.0, "families": {"tool result": 1.0},
                                  "session_weighted": [400.0, 600.0]},
    }

    public = token_profile.public_by_agent(by_agent, frozenset({"builder"}))

    assert set(public) == {"subagent:builder", "(other)"}
    assert public["(other)"]["sessions"] == 3
    assert public["(other)"]["mean"] == pytest.approx((200 + 400 + 600) / 3)
    assert public["(other)"]["median"] == pytest.approx(400)
    assert public["(other)"]["families"] == {"tool result": pytest.approx(1.0)}


def test_the_by_agent_render_lists_counts_means_and_family_shares_without_private_names(folder):
    write_session(folder, SECRET_SESSION, build_lines())
    write_agent(folder, SECRET_SESSION, "agent-b1", "builder", [usage(input_=100, output=10)])
    write_agent(folder, SECRET_SESSION, "agent-b2", "builder", [usage(input_=200, output=20)])
    write_agent(folder, SECRET_SESSION, "agent-x1", "lighthouse-agent", [usage(input_=40)])
    summary = token_profile.profile_folder(folder)

    text = token_profile.render_by_agent(summary, frozenset({"builder"}))

    assert "subagent:builder" in text
    assert "225" in text
    assert "(other)" in text
    assert "lighthouse" not in text
    assert "output" in text and "user" in text


def test_the_by_agent_render_of_a_project_with_no_subagents_says_so(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    text = token_profile.render_by_agent(token_profile.profile_folder(folder), frozenset())

    assert "no subagent" in text.lower()


def test_the_by_agent_flag_prints_only_the_per_agent_table(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(token_profile, "wait_until_quiet", lambda folder: True)
    root = tmp_path / "private"
    project = tmp_path / "proj-abc123"
    project.mkdir()
    transcripts = token_profile.transcript_folder(project, root)
    transcripts.mkdir(parents=True)
    write_session(transcripts, SECRET_SESSION, build_lines())
    write_agent(transcripts, SECRET_SESSION, "agent-b1", "builder", [usage(input_=100, output=10)])
    plugin = tmp_path / "plugin"
    (plugin / "agents").mkdir(parents=True)
    (plugin / "agents" / "builder.md").write_text("x", encoding="utf-8")

    assert token_profile.main([str(project), "--private-root", str(root)]) == 0
    full = {line for line in capsys.readouterr().out.splitlines() if line.strip() and not line.startswith("|---")}
    code = token_profile.main([str(project), "--private-root", str(root), "--by-agent", "--plugin-root", str(plugin)])

    out = capsys.readouterr().out
    assert code == 0
    assert "subagent:builder" in out
    shown = [line for line in out.splitlines() if line.strip()]
    assert shown and all(line.startswith("|") for line in shown), shown
    assert not full & set(shown)


def write_child(folder, parent_session, agent_id, agent_type, usages, parent_agent_id=None, meta=True):
    """A subagent session `agent-<agent_id>` under `parent_session`. Its
    `.meta.json` names `parent_agent_id` as the spawning agent when one is given;
    `meta=False` writes no `.meta.json` at all."""
    agents = folder / parent_session / "subagents"
    agents.mkdir(parents=True, exist_ok=True)
    if meta:
        record = {"agentType": agent_type}
        if parent_agent_id is not None:
            record["parentAgentId"] = parent_agent_id
        (agents / f"agent-{agent_id}.meta.json").write_text(json.dumps(record), encoding="utf-8")
    lines = [shape(100, tools=False), request("r1"), user_text("b" * 300)]
    for index, one in enumerate(usages):
        lines.append(assistant(f"{agent_id}-{index}", one, [{"type": "text", "text": "ok"}], sidechain=True))
    write_session(agents, f"agent-{agent_id}", lines)


def test_a_child_of_a_builder_is_filed_as_the_builders_review_and_other_sessions_keep_their_type(folder):
    """Adversarial where: a review child filed by agent type alone lands in
    `subagent:general-purpose` and cannot be told from the unrelated
    general-purpose session; a filter that renames every general-purpose
    session, or leaves the builder's tokens inflated by the child's, fails.
    Weights: input 1, output 5."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100, output=10)])
    write_child(folder, SECRET_SESSION, "r1", "general-purpose", [usage(input_=70, output=4)], parent_agent_id="b1")
    write_child(folder, SECRET_SESSION, "g1", "general-purpose", [usage(input_=33, output=1)])

    summary = token_profile.profile_folder(folder)

    assert summary["sessions"] == {"build": 1, "subagent:builder": 1, "subagent:builder-review": 1,
                                   "subagent:general-purpose": 1}
    assert summary["by_kind"]["subagent:builder"]["weighted"] == pytest.approx(150)
    assert summary["by_kind"]["subagent:builder-review"]["weighted"] == pytest.approx(90)
    assert summary["by_kind"]["subagent:general-purpose"]["weighted"] == pytest.approx(38)
    by_agent = summary["by_agent"]
    assert by_agent["subagent:builder-review"]["sessions"] == 1
    assert by_agent["subagent:builder-review"]["mean"] == pytest.approx(90)
    assert by_agent["subagent:builder"]["mean"] == pytest.approx(150)
    assert by_agent["subagent:general-purpose"]["mean"] == pytest.approx(38)


def test_every_child_of_a_builder_is_its_review_whatever_its_own_type(folder):
    """Adversarial where: attribution keyed on the child being `general-purpose`
    misses a `reviewer` child, and one that stops at the first child of a
    builder misses the second."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100)])
    write_child(folder, SECRET_SESSION, "r1", "general-purpose", [usage(input_=10)], parent_agent_id="b1")
    write_child(folder, SECRET_SESSION, "r2", "reviewer", [usage(input_=30)], parent_agent_id="b1")

    summary = token_profile.profile_folder(folder)

    assert summary["sessions"]["subagent:builder-review"] == 2
    assert "subagent:general-purpose" not in summary["sessions"]
    assert "subagent:reviewer" not in summary["sessions"]
    assert summary["by_agent"]["subagent:builder-review"]["mean"] == pytest.approx(20)
    assert sorted(summary["by_agent"]["subagent:builder-review"]["session_weighted"]) == [10, 30]


@pytest.mark.parametrize("parent_agent_id", [
    pytest.param("zz9", id="parent-id-names-no-session"),
    pytest.param(None, id="meta-has-no-parentAgentId"),
    pytest.param("", id="empty-parent-id"),
    pytest.param("b", id="parent-id-is-only-a-prefix-of-the-builders-id"),
    pytest.param("b12", id="builders-id-is-only-a-prefix-of-the-parent-id"),
    pytest.param("v1", id="parent-is-a-validator-session"),
])
def test_a_child_whose_parent_is_not_a_builder_session_keeps_its_own_type(folder, parent_agent_id):
    """Adversarial where: matching the parent id loosely (prefix, substring,
    empty string) or defaulting an unresolved parent to builder files an
    unrelated child as `subagent:builder-review`."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100)])
    write_child(folder, SECRET_SESSION, "v1", "validator", [usage(input_=40)])
    write_child(folder, SECRET_SESSION, "c1", "general-purpose", [usage(input_=33)], parent_agent_id=parent_agent_id)

    summary = token_profile.profile_folder(folder)

    assert summary["sessions"] == {"build": 1, "subagent:builder": 1, "subagent:validator": 1,
                                   "subagent:general-purpose": 1}
    assert "subagent:builder-review" not in summary["by_agent"]


def test_a_subagent_with_no_meta_json_does_not_raise_and_its_tokens_stay_counted(folder):
    """Adversarial where: reading `parentAgentId` from a `.meta.json` that is
    absent raises FileNotFoundError, for the child itself or for a parent that
    no meta file describes, or drops the session's tokens."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100)])
    write_child(folder, SECRET_SESSION, "r1", "general-purpose", [usage(input_=70)], parent_agent_id="b1")
    write_child(folder, SECRET_SESSION, "n1", "general-purpose", [usage(input_=11)], meta=False)
    write_child(folder, SECRET_SESSION, "n2", "general-purpose", [usage(input_=22)], parent_agent_id="n1")

    summary = token_profile.profile_folder(folder)

    assert summary["by_kind"]["subagent:builder-review"]["weighted"] == pytest.approx(70)
    assert summary["by_kind"]["subagent:builder"]["weighted"] == pytest.approx(100)
    assert summary["by_kind"]["subagent:general-purpose"]["weighted"] == pytest.approx(22)
    assert summary["sessions"]["subagent:general-purpose"] == 1
    assert summary["by_kind"]["subagent:unknown"]["weighted"] == pytest.approx(11)


def test_the_by_agent_flag_lists_the_builder_review_row(tmp_path, capsys, monkeypatch):
    """Adversarial where: the new kind exists in the summary but the table
    `--by-agent` prints drops it, or pools it away from the builder row."""
    monkeypatch.setattr(token_profile, "wait_until_quiet", lambda folder: True)
    root = tmp_path / "private"
    project = tmp_path / "proj-abc123"
    project.mkdir()
    transcripts = token_profile.transcript_folder(project, root)
    transcripts.mkdir(parents=True)
    write_session(transcripts, SECRET_SESSION, build_lines())
    write_child(transcripts, SECRET_SESSION, "b1", "builder", [usage(input_=100, output=10)])
    write_child(transcripts, SECRET_SESSION, "r1", "general-purpose", [usage(input_=70, output=4)],
                parent_agent_id="b1")
    plugin = tmp_path / "plugin"
    (plugin / "agents").mkdir(parents=True)
    (plugin / "agents" / "builder.md").write_text("x", encoding="utf-8")

    code = token_profile.main([str(project), "--private-root", str(root), "--by-agent", "--plugin-root", str(plugin)])

    out = capsys.readouterr().out
    assert code == 0
    cells = [[cell.strip() for cell in line.split("|")] for line in out.splitlines()]
    first_cells = {row[1] for row in cells if len(row) > 2}
    assert "subagent:builder-review" in first_cells, out
    assert "subagent:builder" in first_cells, out
    assert "(other)" not in first_cells, out


def write_raw_meta(folder, parent_session, agent_id, text):
    """Overwrite `agent-<agent_id>.meta.json` under `parent_session` with `text` verbatim."""
    path = folder / parent_session / "subagents" / f"agent-{agent_id}.meta.json"
    path.write_text(text, encoding="utf-8")


@pytest.mark.parametrize("child_meta, kind", [
    pytest.param('["builder", "b1"]', "subagent:unknown", id="child-meta-is-a-json-list"),
    pytest.param('{"agentType": "general-purpose", "parentAgentId": 1}', "subagent:general-purpose",
                 id="parent-id-is-an-int"),
    pytest.param('{"agentType": "general-purpose", "parentAgentId": ["b1"]}', "subagent:general-purpose",
                 id="parent-id-is-a-list"),
    pytest.param('{"agentType": "general-purpose", "parentAgentId": "b1"', "subagent:unknown",
                 id="child-meta-is-truncated-json"),
])
def test_a_malformed_child_meta_json_never_raises_and_never_files_a_review(folder, child_meta, kind):
    """Adversarial where: `parentAgentId` read without a type check lets a
    non-string id reach the dict lookup (a list raises TypeError as an
    unhashable key), and a non-dict or truncated meta raises on `.get`."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100)])
    write_child(folder, SECRET_SESSION, "c1", "general-purpose", [usage(input_=33)])
    write_raw_meta(folder, SECRET_SESSION, "c1", child_meta)

    summary = token_profile.profile_folder(folder)

    assert "subagent:builder-review" not in summary["sessions"]
    assert summary["by_kind"]["subagent:builder"]["weighted"] == pytest.approx(100)
    assert summary["by_kind"][kind]["weighted"] == pytest.approx(33)


@pytest.mark.parametrize("parent_meta", [
    pytest.param("not json at all", id="parent-meta-is-garbage"),
    pytest.param('{"agentType": ["builder"]}', id="parent-agent-type-is-a-list"),
    pytest.param('{"agentType": "builder agent"}', id="parent-agent-type-fails-the-name-pattern"),
    pytest.param('{"agentType": "Builder"}', id="parent-agent-type-differs-in-case"),
])
def test_a_parent_whose_own_type_cannot_be_read_as_builder_does_not_make_its_children_reviews(folder, parent_meta):
    """Adversarial where: the parent test compares a raw `agentType` value
    instead of the validated one, or defaults an unreadable parent type to
    builder, filing the child as a review."""
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100)])
    write_raw_meta(folder, SECRET_SESSION, "b1", parent_meta)
    write_child(folder, SECRET_SESSION, "c1", "general-purpose", [usage(input_=33)], parent_agent_id="b1")

    summary = token_profile.profile_folder(folder)

    assert "subagent:builder-review" not in summary["sessions"]
    assert summary["by_kind"]["subagent:general-purpose"]["weighted"] == pytest.approx(33)


def test_review_attribution_is_one_level_deep_and_stays_inside_its_own_session_folder(folder):
    """Adversarial where: attribution that follows the parent chain files a
    review's own child as a review, and one that pools agent ids across
    top-level sessions files a child of another session's builder as a review."""
    other = "0a1b2c3d-aaaa-4bbb-8ccc-ddddeeeeffff"
    write_session(folder, SECRET_SESSION, build_lines())
    write_child(folder, SECRET_SESSION, "b1", "builder", [usage(input_=100)])
    write_child(folder, SECRET_SESSION, "r1", "general-purpose", [usage(input_=10)], parent_agent_id="b1")
    write_child(folder, SECRET_SESSION, "g2", "general-purpose", [usage(input_=7)], parent_agent_id="r1")
    write_session(folder, other, build_lines())
    write_child(folder, other, "x1", "general-purpose", [usage(input_=50)], parent_agent_id="b1")

    summary = token_profile.profile_folder(folder)

    assert summary["sessions"]["subagent:builder-review"] == 1
    assert summary["by_kind"]["subagent:builder-review"]["weighted"] == pytest.approx(10)
    assert summary["sessions"]["subagent:general-purpose"] == 2
    assert summary["by_kind"]["subagent:general-purpose"]["weighted"] == pytest.approx(57)


@pytest.mark.parametrize("source, expected", [
    ("output:subagent:builder-review", "output:subagent:builder-review"),
    ("output:subagent:builder-reviewer", "output:(other)"),
    ("output:subagent:Builder-review", "output:(other)"),
])
def test_the_builder_review_kind_passes_the_public_vocabulary_without_widening_it(source, expected):
    """Adversarial where: the review kind is absent from the fixed public
    names (so a published report folds it into `(other)`), or is admitted by a
    prefix match that also lets `subagent:builder-reviewer` through. `known`
    holds no review name, so only the fixed entry can admit it."""
    assert token_profile.public_source(source, frozenset({"builder"})) == expected


def make_attachment(kind, rendered_chars, **fields):
    return {"type": "attachment", "timestamp": stamp(), "attachment": {"type": kind, **fields},
            "rendered": [{"content": "a" * rendered_chars}]}


def call(tool_id, name, **given):
    return {"type": "tool_use", "id": tool_id, "name": name, "input": given}


def make_command_text(name):
    return f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>"


def write_invented_build(folder):
    """A build session holding every kind of text, with a builder under it."""
    body_start = tokens.SKILL_BODY_START
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        make_attachment("skill_listing", 300, content="- spec: write\n- build: build"),
        make_attachment("agent_listing_delta", 120, addedLines=["- builder: builds"]),
        make_attachment("instructions", 500, files=[{"path": "p/.claude/rules/compass-pipeline.md", "content": "x" * 200}]),
        make_attachment("nested_memory", 90, path="p/.claude/rules/x.md"),
        make_attachment("hook_additional_context", 150, content=["Compass conventions for a.py:"]),
        make_attachment("invoked_skills", 200, skills=[{"name": "spec", "content": "y" * 100}]),
        make_attachment("todo_reminder", 60),
        make_attachment("queued_command", 40, origin={"kind": "task-notification"}),
        make_attachment("edited_text_file", 30),
        user_text("u" * 700),
        user_text("<task-notification>" + "n" * 80),
        user_text("<system-reminder>" + "s" * 90),
        user_text("Caveat: " + "c" * 50, meta=True),
        user_text("<system-reminder>" + "m" * 70, meta=True),
        user_text(make_command_text("compass:plan")),
        user_text(body_start + "p" * 900, meta=True),
        assistant("m1", usage(input_=5, write=4000, output=40), [
            {"type": "thinking", "thinking": "h" * 120}, {"type": "text", "text": "t" * 60},
            call("t1", "Skill", skill="compass:spec")]),
        tool_result("t1", "Launching skill"),
        user_text(body_start + "k" * 600, meta=True),
        assistant("m2", usage(input_=2, read=3000, write=800, output=60), [
            call("t2", "Read", file_path=SECRET_PATH),
            call("t3", "Write", file_path="C:/p/.claude/skills/spec/SKILL.md", content="w" * 90),
            call("t4", "Edit", file_path="C:/p/src/main.py"),
            call("t5", "Bash", command="ls"),
            call("t6", "Grep", pattern="x")]),
        tool_result("t2", "a" * 800), tool_result("t3", "b" * 40), tool_result("t4", "c" * 50),
        tool_result("t5", "d" * 300), tool_result("t6", "e" * 200), tool_result("gone", "f" * 25),
        assistant("m3", usage(input_=1, read=4200, write=900, output=20), [
            call("t7", "Read", file_path="C:/p/.claude/skills/build/SKILL.md")]),
        tool_result("t7", "g" * 400),
        assistant("m4", usage(read=5000, write=100, output=10), [{"type": "text", "text": "ok"}]),
        {"type": "system", "subtype": "compact_boundary", "timestamp": stamp()},
        {"type": "user", "isCompactSummary": True, "timestamp": stamp(),
         "message": {"role": "user", "content": "z" * 250}},
        assistant("m5", usage(read=500, write=200, output=5), [
            call("t8", "MultiEdit", path="C:/p/.compass/index.md")]),
        tool_result("t8", "i" * 70),
        assistant("m6", usage(read=700, write=100, output=3), [{"type": "text", "text": "done"}]),
    ])
    agents = folder / SECRET_SESSION / "subagents"
    agents.mkdir(parents=True)
    (agents / "agent-b1.meta.json").write_text(json.dumps({"agentType": "builder"}), encoding="utf-8")
    write_session(agents, "agent-b1", [
        shape(), request("r1"),
        user_text("build the task" * 20),
        user_text(make_command_text("obsidian") + "o" * 500, meta=True),
        assistant("b1", usage(input_=3, write=900, output=12), [
            call("u1", "Read", file_path="C:/p/.compass/plans/PLAN-1.md")], sidechain=True),
        tool_result("u1", "p" * 600),
        assistant("b2", usage(input_=1, read=900, write=200, output=8), [
            {"type": "text", "text": "built"}], sidechain=True),
    ])


# source: (input, cache_read, cache_write, output) of the invented build.
INVENTED_SOURCES = {
    "assistant:text": [0.1, 90.6, 56.5, 0.0],
    "assistant:thinking": [0.3, 181.2, 113.1, 0.0],
    "attachment:agent_listing_delta": [0.1, 262.5, 108.3, 0.0],
    "attachment:edited_text_file": [0.0, 65.6, 27.1, 0.0],
    "attachment:hook_additional_context": [0.2, 328.1, 135.4, 0.0],
    "attachment:instructions": [0.6, 1093.5, 451.4, 0.0],
    "attachment:invoked_skills": [0.2, 437.4, 180.5, 0.0],
    "attachment:nested_memory": [0.1, 196.8, 81.2, 0.0],
    "attachment:queued_command": [0.0, 87.5, 36.1, 0.0],
    "attachment:skill_listing": [0.3, 656.1, 270.8, 0.0],
    "attachment:todo_reminder": [0.1, 131.2, 54.2, 0.0],
    "compaction summary": [0.0, 156.1, 200.0, 0.0],
    "output:build": [0.0, 0.0, 0.0, 18.0],
    "output:compass:plan": [0.0, 0.0, 0.0, 40.0],
    "output:compass:spec": [0.0, 0.0, 0.0, 80.0],
    "output:subagent:builder": [0.0, 0.0, 0.0, 20.0],
    "prefix:system prompt": [1.1, 1562.0, 568.8, 0.0],
    "prefix:tool Bash": [0.4, 527.2, 192.0, 0.0],
    "prefix:tool Skill": [1.0, 1312.1, 477.8, 0.0],
    "skill body:compass:plan": [1.0, 2031.8, 838.6, 0.0],
    "skill body:compass:spec": [1.5, 949.8, 592.7, 0.0],
    "skill body:obsidian": [1.0, 302.3, 302.3, 0.0],
    "tool call:Bash": [0.0, 12.1, 8.9, 0.0],
    "tool call:Edit": [0.0, 23.6, 17.3, 0.0],
    "tool call:Grep": [0.0, 11.4, 8.4, 0.0],
    "tool call:MultiEdit": [0.0, 0.0, 32.7, 0.0],
    "tool call:Read": [0.1, 57.9, 68.0, 0.0],
    "tool call:Skill": [0.1, 37.8, 23.6, 0.0],
    "tool call:Write": [0.1, 110.8, 81.2, 0.0],
    "tool result:Bash": [0.2, 214.4, 157.3, 0.0],
    "tool result:Edit project": [0.0, 35.7, 26.2, 0.0],
    "tool result:Grep": [0.1, 142.9, 104.8, 0.0],
    "tool result:MultiEdit .compass/index.md": [0.0, 0.0, 67.3, 0.0],
    "tool result:Read .claude/skills/build/SKILL.md": [0.0, 0.0, 88.7, 0.0],
    "tool result:Read .compass/plans/": [0.9, 0.0, 185.8, 0.0],
    "tool result:Read .compass/specs/": [0.5, 571.7, 419.3, 0.0],
    "tool result:Skill": [0.0, 22.7, 14.1, 0.0],
    "tool result:Write .claude/skills/spec/SKILL.md": [0.0, 28.6, 21.0, 0.0],
    "tool result:unknown": [0.0, 17.9, 13.1, 0.0],
    "user:message": [1.3, 1676.4, 777.3, 0.0],
    "user:meta": [0.2, 317.1, 130.9, 0.0],
    "user:slash command": [0.1, 196.8, 81.2, 0.0],
    "user:system reminder": [0.1, 234.0, 96.6, 0.0],
    "user:task notification": [0.1, 216.5, 89.4, 0.0],
}

# phase: output tokens of the invented build.
INVENTED_PHASES = {
    "build": 18.0,
    "compass:plan": 40.0,
    "compass:spec": 80.0,
    "subagent:builder": 20.0,
}

# source family: share of the builder's weighted tokens in the invented build.
INVENTED_BUILDER_FAMILIES = {
    "output": 0.0656,
    "prefix": 0.1777,
    "prefix:tool definitions": 0.2092,
    "skill body": 0.2585,
    "tool call": 0.0117,
    "tool result": 0.153,
    "user": 0.1244,
}


def test_each_text_of_a_build_takes_its_source_name_and_share_of_tokens(folder):
    write_invented_build(folder)

    summary = token_profile.profile_folder(folder)

    found = {name: [kinds[kind] for kind in ("input", "cache_read", "cache_write", "output")]
             for name, kinds in summary["by_source"].items()}
    assert set(found) == set(INVENTED_SOURCES)
    for name, expected in INVENTED_SOURCES.items():
        assert found[name] == pytest.approx(expected, abs=0.11), name
    assert {phase: kinds["output"] for phase, kinds in summary["by_phase"].items()} == INVENTED_PHASES
    builder = summary["by_agent"]["subagent:builder"]["families"]
    assert builder == pytest.approx(INVENTED_BUILDER_FAMILIES, abs=1e-4)


def test_a_response_repeated_in_a_resumed_session_and_in_sibling_subagents_counts_once(folder):
    repeated = assistant("m1", usage(write=700, output=10), [{"type": "text", "text": "a"}])
    sibling = assistant("s1", usage(write=300, output=4), [{"type": "text", "text": "b"}], sidechain=True)
    head = [shape(), request("r1"), user_text("go")]
    write_session(folder, "first", head + [repeated])
    write_session(folder, "resumed", head + [dict(repeated, timestamp=stamp())])
    agents = folder / "first" / "subagents"
    agents.mkdir(parents=True)
    for name in ("agent-a1", "agent-a2"):
        write_session(agents, name, head + [repeated, sibling])

    summary = token_profile.profile_folder(folder)

    assert summary["models"][MODEL]["cache_write"] == 700 + 300
    assert summary["models"][MODEL]["output"] == 10 + 4
    assert summary["sessions"] == {"build": 2, "subagent:unknown": 2}


def test_a_skill_call_gives_its_skill_to_the_requests_that_follow_it(folder):
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        user_text("go"),
        assistant("m1", usage(write=100, output=10), [call("t1", "Skill", skill="compass:spec")]),
        tool_result("t1", "Launching skill"),
        assistant("m2", usage(read=100, write=50, output=30), [{"type": "text", "text": "spec"}]),
    ])

    by_phase = token_profile.profile_folder(folder)["by_phase"]

    assert by_phase["none"]["output"] == 10
    assert by_phase["compass:spec"]["output"] == 30


def test_a_measured_compass_command_result_keeps_its_measured_size(folder):
    """The second request's prompt grew by 1380 - 1010 = 370 tokens, 50 of them
    the first reply, so the command result holds 320."""
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        user_text("go"),
        assistant("m1", usage(input_=10, write=1000, output=50), [
            call("t1", "Bash", command="python .claude/cli/compass review notes")]),
        tool_result("t1", "r" * 40),
        assistant("m2", usage(input_=20, read=1010, write=350, output=5), [{"type": "text", "text": "ok"}]),
    ])

    result = token_profile.profile_folder(folder)["by_source"]["tool result:Bash"]

    assert result["input"] + result["cache_write"] == pytest.approx(320, abs=0.2)


def test_the_summary_names_the_readers_counting_method(folder):
    write_session(folder, SECRET_SESSION, build_lines())

    assert token_profile.profile_folder(folder)["method"] == tokens.METHOD


def test_a_session_with_no_request_shape_and_an_image_have_sources_of_their_own(folder):
    write_session(folder, "unshaped", [
        user_text("go"),
        assistant("m1", usage(input_=7, write=100, output=5), [{"type": "text", "text": "ok"}]),
    ])
    write_session(folder, SECRET_SESSION, [
        shape(), request("r1"),
        {"type": "user", "timestamp": stamp(), "message": {"role": "user", "content": [
            {"type": "image", "source": "x"}]}},
        assistant("m2", usage(write=900, output=5), [{"type": "text", "text": "ok"}]),
    ])

    by_source = token_profile.profile_folder(folder)["by_source"]

    assert by_source["sessions that could not be split"]["cache_write"] == 100
    assert by_source["sessions that could not be split"]["output"] == 0
    assert by_source["user:media"]["cache_write"] > 0
    for name in ("sessions that could not be split", "user:media"):
        assert token_profile.public_source(name, frozenset()) == name


@pytest.mark.parametrize("kind, name, how, expected", [
    ("other", "tool result", "", "tool result:unknown"),
    ("other", "tool call:not a name", "", "tool call:unknown"),
    ("other", "tool definitions", "host", "prefix:tool unnamed"),
    ("other", "file read:Read", "", "tool result:Read project"),
    ("other", "tool result:Grep", "", "tool result:Grep"),
    ("skill_body", "", "skill_call", "skill body:preloaded"),
    ("skill_body", "not a name", "command", "skill body:unnamed"),
    ("other", "agent message", "meta", "user:meta"),
    ("other", "system message", "host", "user:system reminder"),
    ("other", "system message:meta", "host", "user:meta"),
    ("command_output", "compass review", "PowerShell", "tool result:PowerShell"),
])
def test_a_piece_of_text_takes_its_source_name_from_what_the_reader_tells(kind, name, how, expected):
    assert token_profile.name_source(kind, name, how) == expected
