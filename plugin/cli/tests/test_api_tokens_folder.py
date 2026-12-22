"""Tests for `compassapi.tokens.read_folder`: the reader of one Claude Code
project folder, whose caller can name the text of each request, be handed each
request with its shares, and read, for each request, the position of its file in
the reading and the last skill its session loaded. A reading made through `read_project` is the reading `read_folder` gives of the
same folder, and both equal `fixtures/token_reading_rich_folder.json`, the
stored reading of one invented folder that holds every kind of text. Every
session file here is invented in a temporary folder."""

import dataclasses
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sessionslib  # noqa: E402
from commands import capture_worker  # noqa: E402
from compassapi import parts, tokens  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
SONNET = "claude-sonnet-5-5"
GOLDEN = Path(__file__).with_name("fixtures") / "token_reading_rich_folder.json"

OTHER = parts.GROUP_OTHER
BUILD_LINK = "general-purpose agents started by skill build"


def stamp(seconds=0, days=1):
    return (NOW - timedelta(days=days, seconds=seconds)).isoformat().replace(
        "+00:00", "Z")


def write_lines(path, lines):
    path.parent.mkdir(parents=True, exist_ok=True)
    body = "\n".join(
        line if isinstance(line, str) else json.dumps(line) for line in lines)
    path.write_text(body + "\n", encoding="utf-8")
    return path


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    project = tmp_path / "secret-project-5521"
    (project / ".compass").mkdir(parents=True)
    folder = sessionslib.transcripts_dir(project)
    folder.mkdir(parents=True)
    return {"root": tmp_path, "project": project, "folder": folder}


def read_by_project(world, **kwargs):
    kwargs.setdefault("now", NOW)
    return tokens.read_project(world["project"], **kwargs)


def read_by_folder(world, **kwargs):
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("days", 7)
    return tokens.read_folder(world["folder"], **kwargs)


# ----- record builders

def shape(shape_hash="h1", system_chars=100, tools=()):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": [{"name": name, "description": "d" * 20}
                                for name in tools]}}


def api_call(request_id="q1", shape_hash="h1"):
    return {"type": "api-request", "id": request_id, "shapeHash": shape_hash,
            "timestamp": stamp(100)}


def say(msg, seconds, blocks=None, ref="q1", extra=None, model=SONNET, inp=0,
        out=0, read=0, write=0, days=1):
    record = {
        "type": "assistant", "timestamp": stamp(seconds, days),
        "requestId": "req-" + msg,
        "message": {
            "id": msg, "model": model,
            "content": blocks if blocks is not None else [],
            "usage": {"input_tokens": inp, "output_tokens": out,
                      "cache_read_input_tokens": read,
                      "cache_creation_input_tokens": write}}}
    if ref:
        record["requestRef"] = ref
    record.update(extra or {})
    return record


def text(chars):
    return {"type": "text", "text": "t" * chars}


def typed(chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": "u" * chars}}


def tool_use(block_id, name, tool_input):
    return {"type": "tool_use", "id": block_id, "name": name,
            "input": tool_input}


def skill_use(block_id, name):
    return tool_use(block_id, "Skill", {"skill": name})


def agent_use(block_id, kind="general-purpose"):
    return tool_use(block_id, "Agent", {"subagent_type": kind, "prompt": "go"})


def result(block_id, chars, seconds=0):
    return {"type": "user", "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [
                {"type": "tool_result", "tool_use_id": block_id,
                 "content": "r" * chars}]}}


def compaction(seconds=0):
    return {"type": "system", "subtype": "compact_boundary",
            "timestamp": stamp(seconds)}


def command_tag(name, seconds=0, meta=False):
    body = ("<command-message>%s</command-message>\n"
            "<command-name>/%s</command-name>" % (name, name))
    record = {"type": "user", "timestamp": stamp(seconds),
              "message": {"role": "user",
                          "content": [{"type": "text", "text": body}]}}
    if meta:
        record["isMeta"] = True
    return record


def skill_body(source, chars=200, seconds=0):
    return {"type": "user", "isMeta": True, "sourceToolUseID": source,
            "timestamp": stamp(seconds),
            "message": {"role": "user", "content": [
                {"type": "text",
                 "text": "Base directory for this skill: x" + "b" * chars}]}}


def attach(kind, chars, seconds=50, **fields):
    record = {"type": "attachment", "timestamp": stamp(seconds),
              "attachment": dict(type=kind, **fields)}
    if chars:
        record["rendered"] = [{"content": "x" * chars}]
    return record


def write_agent_file(folder, name, agent_type, tool_id, records, session="s1"):
    """A subagent file of `session` and its `.meta.json`."""
    side = folder / session / "subagents"
    path = write_lines(side / ("agent-%s.jsonl" % name), records)
    meta = {"agentType": agent_type}
    if tool_id is not None:
        meta["toolUseId"] = tool_id
    (side / ("agent-%s.meta.json" % name)).write_text(
        json.dumps(meta), encoding="utf-8")
    return path


def write_main_file(world, records, name="s1", shaped=True):
    head = [shape(tools=("Bash", "Read", "Grep")), api_call()] if shaped else []
    return write_lines(world["folder"] / (name + ".jsonl"), [*head, *records])


# ----- an invented folder that holds every kind of text

def write_rich(folder):
    """One folder with a main session, three subagent files (a builder, a
    general-purpose agent started under a skill and one never found), the
    lesson-capture worker, a session that cannot be split, a measured Compass
    command result, a compaction and one of each kind of attachment."""
    clock = [1000]

    def tick():
        clock[0] -= 5
        return clock[0]

    main = [
        shape("h1", 300, ("Bash", "Read", "Grep")), api_call("q1", "h1"),
        "this line is not json",
        {"type": "mystery", "timestamp": stamp(tick())},
        attach("instructions", 300, tick(), files=[
            {"path": "proj/.claude/rules/compass-pipeline.md",
             "content": "p" * 120},
            {"path": "CLAUDE.md", "content": "c" * 80}]),
        attach("skill_listing", 80, tick(),
               content="- build: build things\n- my-notes: mine\n  more text"),
        attach("agent_listing_delta", 50, tick(),
               addedLines=["- builder: it builds", "- own-agent: mine"]),
        attach("nested_memory", 40, tick(),
               path="proj/.claude/rules/compass-pipeline.md"),
        attach("hook_additional_context", 70, tick(),
               content=["Compass conventions for some/file.py:\nCONV-001"]),
        attach("queued_command", 30, tick(), origin={"kind": "task-notification"}),
        attach("queued_command", 30, tick(), origin={"kind": "human"}),
        attach("edited_text_file", 20, tick()),
        attach("date_change", 10, tick()),
        attach("invoked_skills", 90, tick(),
               skills=[{"name": "build", "content": "k" * 40}]),
        typed(200, tick()),
        say("m1", tick(), [text(30), skill_use("sk1", "build")], inp=10,
            out=20, write=900),
        result("sk1", 25, tick()),
        skill_body("sk1", 500, tick()),
        say("m2", tick(), [
            text(10),
            tool_use("c1", "Bash", {"command": "python .claude/cli/compass review notes"}),
            tool_use("r1", "Read", {"file_path": ".claude/skills/build/SKILL.md"}),
            tool_use("g1", "Grep", {"pattern": "x"}),
            tool_use("w1", "WebFetch", {"url": "u"})],
            inp=5, out=15, read=900, write=100),
        result("c1", 400, tick()),
        result("r1", 200, tick()),
        result("g1", 60, tick()),
        result("w1", 45, tick()),
        say("m3", tick(), [text(5), tool_use("b1", "Bash", {"command": "ls"})],
            inp=5, out=12, read=1000, write=80),
        result("b1", 70, tick()),
        say("m4", tick(), [tool_use("c2", "PowerShell", {
            "command": "python .claude/cli/compass coverage plan"})],
            inp=5, out=40, read=1000, write=300),
        result("c2", 350, tick()),
        say("m5", tick(), [text(5), {"type": "thinking", "thinking": "h" * 25}],
            inp=5, out=8, read=1300, write=245),
        {"type": "user", "timestamp": stamp(tick()), "message": {
            "role": "user", "content": [{"type": "image", "source": "x"}]}},
        compaction(tick()),
        {"type": "user", "isCompactSummary": True, "timestamp": stamp(tick()),
         "message": {"role": "user", "content": "s" * 120}},
        command_tag("compass:plan", tick()),
        command_tag("compass:plan", tick(), meta=True),
        typed(40, tick()),
        say("m6", tick(), [text(20), agent_use("tg"), agent_use("tx", "builder"),
                           agent_use("tn")],
            inp=7, out=9, write=500, extra={"attributionSkill": "compass:build"}),
        {"type": "cost-state", "startTime": 1766000000000,
         "totalDuration": 86400000, "modelUsage": {SONNET: {
             "inputTokens": 50, "outputTokens": 120, "cacheReadInputTokens": 4200,
             "cacheCreationInputTokens": 2200}}},
    ]
    write_lines(folder / "s1.jsonl", main)
    write_agent_file(folder, "gp", "general-purpose", "tg", [
        shape("h1", 150, ("Bash",)), api_call("q1", "h1"), typed(60, 70),
        say("gm1", 60, [text(10), tool_use("gb", "Bash", {"command": "ls"})],
            inp=30, out=11, write=250),
        result("gb", 90, 55),
        say("gm2", 50, [text(4)], inp=6, out=3, read=250, write=95)])
    write_agent_file(folder, "bd", "builder", "tx", [
        shape("h1", 400, ("Bash", "Read")), api_call("q1", "h1"),
        command_tag("obsidian", 70, meta=True), typed(30, 65),
        say("bm1", 60, [text(10), tool_use("bg", "Grep", {"pattern": "p"})],
            inp=15, out=5, write=300),
        result("bg", 33, 55),
        say("bm2", 50, [text(5)], inp=2, out=2, read=300, write=44)])
    write_agent_file(folder, "lost", "general-purpose", "never-called", [
        shape("h1", 90), api_call("q1", "h1"), typed(20, 70),
        say("lm1", 60, [text(3)], inp=8, out=4, write=60)])
    write_lines(folder / "s2.jsonl", [
        shape("h1", 120, ("Bash",)), api_call("q1", "h1"),
        {"type": "user", "timestamp": stamp(300, 2), "message": {
            "role": "user",
            "content": capture_worker.WORKER_PROMPT_TEMPLATE.split(
                "{opp_path}")[0] + "x"}},
        say("cm1", 290, [text(9)], inp=12, out=6, write=210, days=2)])
    write_lines(folder / "s3.jsonl", [
        typed(25, 200),
        say("um1", 190, [text(7)], ref=None, inp=3, out=2, write=40, days=3)])


@pytest.fixture
def rich(world):
    write_rich(world["folder"])
    return world


# ----- read_folder and read_project give the same reading, equal to the stored one

def test_a_folder_gives_what_read_project_gives_of_the_project_it_holds(rich):
    old = read_by_project(rich).as_dict()
    new = read_by_folder(rich).as_dict()
    assert new == old
    assert new["by_part"]
    assert new["totals"]["requests"] >= 8


def assert_same(found, expected, where="reading"):
    """Assert two JSON values are equal, numbers to a part in a million."""
    if isinstance(expected, dict):
        assert isinstance(found, dict) and found.keys() == expected.keys(), where
        for key in expected:
            assert_same(found[key], expected[key], where + "." + key)
    elif isinstance(expected, list):
        assert isinstance(found, list) and len(found) == len(expected), where
        for index, item in enumerate(expected):
            assert_same(found[index], item, "%s[%d]" % (where, index))
    elif isinstance(expected, float):
        assert found == pytest.approx(expected, rel=1e-6, abs=1e-9), where
    else:
        assert found == expected, where


def test_a_reading_of_the_invented_folder_equals_its_stored_reading(rich):
    stored = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert_same(json.loads(json.dumps(read_by_project(rich).as_dict())), stored)
    assert_same(json.loads(json.dumps(read_by_folder(rich).as_dict())), stored)


def test_the_stored_reading_holds_every_kind_of_link_and_result(rich):
    stored = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert stored["agent_links"]["exact"] == 1
    assert stored["agent_links"]["unlinked"] == 1
    assert stored["command_results"]["measured"] >= 1
    assert stored["command_results"]["estimated"] >= 1
    assert stored["unsplit_requests"] >= 1
    assert stored["skipped_lines"] == 1 and stored["unknown_records"] == 1
    assert {"capture-worker", "subagent", "main"} <= set(stored["by_kind"])
    assert stored["reconciliation"]


def test_method_is_3():
    assert tokens.METHOD == 3


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


def test_the_session_and_the_skill_stay_out_of_the_printed_forms(rich):
    reading = read_by_folder(rich)
    assert {r.skill for r in reading.requests} >= {"", "build", "compass:plan"}
    assert len({r.session for r in reading.requests}) > 3
    assert not {"session", "skill"} & set(walk_keys(reading.as_dict()))
    for request in reading.requests:
        assert "skill=" not in repr(request)
        assert "session=" not in repr(request)


def test_a_request_with_another_session_or_skill_is_the_same_request(rich):
    request = read_by_folder(rich).requests[0]
    other = dataclasses.replace(request, session=99, skill="elsewhere")
    assert other == request


# ----- days

def test_every_request_is_kept_when_days_is_none(world):
    write_main_file(world, [say("old", 10, [text(5)], inp=4, out=2, write=30,
                          days=400)])
    assert read_by_folder(world, days=7).totals["requests"] == 0
    kept = read_by_folder(world, days=None)
    assert kept.totals["requests"] == 1
    assert kept.totals["input"] == 4
    assert kept.days is None
    assert kept.period_start is None


def test_a_folder_of_a_year_old_session_file_is_read_when_days_is_none(world):
    path = write_main_file(world, [say("old", 10, [text(5)], inp=4, out=2, write=30,
                                 days=400)])
    year = (NOW - timedelta(days=400)).timestamp()
    os.utime(path, (year, year))
    assert read_by_folder(world, days=7).totals["requests"] == 0
    assert read_by_folder(world, days=None).totals["requests"] == 1


@pytest.mark.parametrize("days", [0, -1, 1.5, True, "7"])
def test_a_period_that_is_not_a_whole_number_of_days_is_refused(world, days):
    with pytest.raises(ValueError):
        tokens.read_folder(world["folder"], days=days)


def test_a_missing_folder_reads_as_no_requests(tmp_path):
    reading = tokens.read_folder(tmp_path / "none", days=None)
    assert reading.totals["requests"] == 0
    assert reading.by_part == []


def test_a_folder_given_as_text_is_read(rich):
    assert tokens.read_folder(str(rich["folder"]), days=7,
                              now=NOW).as_dict() == read_by_project(rich).as_dict()


# ----- a caller's label function

class Namer:
    """A label function that records what it is asked and names each piece of
    text `<kind>|<name>|<how>` in one group of its own."""

    def __init__(self, group="g"):
        self.seen = []
        self.group = group

    def __call__(self, kind, name, how):
        self.seen.append((kind, name, how))
        return parts.Label(self.group, "%s|%s|%s" % (kind, name, how))


def assert_adds_up(reading):
    totals = reading.totals
    exact = {"input": totals["input"], "output": totals["output"],
             "cache_read": totals["cache_read"],
             "cache_write": totals["cache_write"] + totals["cache_write_1h"]}
    for kind, value in exact.items():
        assert sum(r["tokens"][kind] for r in reading.by_part) == pytest.approx(value)
        assert sum(g["tokens"][kind] for g in reading.by_group.values()) \
            == pytest.approx(value)
    assert sum(r["cost_usd"] or 0 for r in reading.by_part) \
        == pytest.approx(reading.cost_usd)
    assert sum(g["cost_usd"] or 0 for g in reading.by_group.values()) \
        == pytest.approx(reading.cost_usd)


def test_the_labels_a_caller_gives_become_the_part_rows(rich):
    namer = Namer()
    reading = read_by_folder(rich, label=namer)
    named = {"%s|%s|%s" % triple for triple in namer.seen}
    rows = [(r["group"], r["part"]) for r in reading.by_part
            if r["part"] != tokens.UNSPLIT]
    assert rows
    assert {group for group, _ in rows} == {"g"}
    assert {part for _, part in rows} <= named
    assert len(named) >= 40
    assert_adds_up(reading)


def test_a_request_that_cannot_be_split_keeps_its_own_part_under_a_custom_label(rich):
    reading = read_by_folder(rich, label=Namer())
    unsplit = [r for r in reading.by_part if r["part"] == tokens.UNSPLIT]
    assert [r["group"] for r in unsplit] == [OTHER]
    assert reading.unsplit_requests == 1


def test_a_custom_label_leaves_the_totals_and_the_cost_as_they_are(rich):
    old = read_by_folder(rich)
    new = read_by_folder(rich, label=Namer())
    assert new.totals == old.totals
    assert new.cost_usd == pytest.approx(old.cost_usd)
    assert [r.session for r in new.requests] == [r.session for r in old.requests]
    assert new.agent_links == old.agent_links
    assert new.command_results == old.command_results


def test_a_tool_call_and_its_result_carry_the_tool_name(rich):
    namer = Namer()
    read_by_folder(rich, label=namer)
    seen = set(namer.seen)
    for tool in ("Bash", "Read", "Grep", "WebFetch", "Skill", "PowerShell",
                 "Agent"):
        assert ("other", "tool call:" + tool, "") in seen
    assert ("other", "tool result:Grep", "") in seen
    assert ("other", "tool result:WebFetch", "") in seen
    assert ("other", "file read:Read", ".claude/skills/build/SKILL.md") in seen
    assert ("other", "tool result:Skill", "") in seen


def test_a_shell_result_carries_the_shell_tool_in_how(rich):
    namer = Namer()
    read_by_folder(rich, label=namer)
    seen = set(namer.seen)
    assert ("command_output", "compass review", "Bash") in seen
    assert ("command_output", "compass coverage", "PowerShell") in seen
    assert ("command_output", "", "Bash") in seen


def test_a_tool_definition_carries_the_tool_name(rich):
    namer = Namer()
    read_by_folder(rich, label=namer)
    seen = set(namer.seen)
    for tool in ("Bash", "Read", "Grep"):
        assert ("other", "tool definitions:" + tool, "host") in seen


def test_an_attachment_carries_its_kind(rich):
    namer = Namer()
    read_by_folder(rich, label=namer)
    seen = set(namer.seen)
    assert ("other", "listing:skill_listing", "host") in seen
    assert ("other", "listing:agent_listing_delta", "host") in seen
    assert ("other", "agent message:queued_command", "") in seen
    assert ("other", "queued_command", "") in seen
    assert ("other", "edited_text_file", "") in seen
    assert ("other", "date_change", "host") in seen
    assert ("other", "instructions", "host") in seen
    assert ("other", "invoked skills", "host") in seen
    assert ("rule_file", "proj/.claude/rules/compass-pipeline.md",
            "instructions") in seen
    assert ("rule_file", "proj/.claude/rules/compass-pipeline.md",
            "nested_memory") in seen
    assert ("skill_body", "build", "invoked_skills") in seen
    assert ("hook_text", "Compass conventions for some/file.py:", "") in seen


def test_a_skill_body_carries_the_skill_name(rich):
    namer = Namer()
    read_by_folder(rich, label=namer)
    seen = set(namer.seen)
    assert ("skill_body", "build", "skill_call") in seen
    assert ("skill_body", "compass:plan", "command") in seen
    assert ("skill_body", "obsidian", "preload") in seen


def test_a_measured_command_result_is_measured_whatever_the_labels_are(rich):
    old = read_by_folder(rich)
    assert old.command_results["measured"] >= 1
    new = read_by_folder(rich, label=Namer(group="not compass at all"))
    assert new.command_results == old.command_results
    held = sum(r["measured_tokens"] for r in new.by_part)
    assert held == pytest.approx(sum(r["measured_tokens"] for r in old.by_part))
    assert any(r["measured_tokens"] > 0 and "compass coverage" in r["part"]
               for r in new.by_part)


def test_text_a_label_function_leaves_out_gets_no_part(rich):
    def leave_out_tool_calls(kind, name, how):
        if name.startswith("tool call"):
            return None
        return parts.Label("g", kind)

    reading = read_by_folder(rich, label=leave_out_tool_calls)
    assert not any(r["part"] == "tool call" for r in reading.by_part)
    assert_adds_up(reading)


def test_the_default_label_is_the_shipped_one(rich):
    assert read_by_folder(rich, label=None).as_dict() == read_by_folder(rich).as_dict()


# ----- parts.label gives a name with a detail the label of the name without it

@pytest.mark.parametrize("bare,detailed", [
    ("tool call", "tool call:Bash"),
    ("tool call", "tool call:mcp__x__y"),
    ("tool result", "tool result:Grep"),
    ("file read", "file read:Read"),
    ("tool definitions", "tool definitions:Bash"),
    ("listing", "listing:skill_listing"),
    ("agent message", "agent message:queued_command"),
])
@pytest.mark.parametrize("how", ["", "host"])
@pytest.mark.parametrize("agent", ["", "builder", "general-purpose"])
def test_a_name_with_a_detail_has_the_label_of_its_bare_name(
        bare, detailed, how, agent):
    assert parts.label(parts.Item("other", detailed, 5, how, agent)) \
        == parts.label(parts.Item("other", bare, 5, how, agent))


def test_a_name_that_only_looks_like_a_detail_is_not_cut():
    plain = parts.label(parts.Item("other", "file:x", 5))
    assert plain == parts.Label(OTHER, parts.OTHER)
    assert parts.label(parts.Item("other", "message:x", 5)) == plain


def test_the_shell_tool_in_how_does_not_change_a_command_label():
    for command in ("compass review x", "ls", ""):
        base = parts.label(parts.Item("command_output", command, 5))
        for tool in ("Bash", "PowerShell"):
            assert parts.label(parts.Item("command_output", command, 5, tool)) \
                == base


# ----- the position of the file and the last skill of its session

def sort_requests(reading):
    return sorted(reading.requests, key=lambda r: r.timestamp)


def list_skills(reading, kind=None):
    return [r.skill for r in sort_requests(reading)
            if kind is None or r.kind == kind]


def test_the_skill_is_empty_before_the_first_one_is_loaded(world):
    write_main_file(world, [
        say("m1", 90, [text(5), skill_use("sk1", "build")], inp=5, out=2,
            write=100),
        result("sk1", 10, 85),
        say("m2", 80, [text(5)], inp=5, out=2, read=100, write=10)])
    assert list_skills(read_by_folder(world)) == ["", "build"]


def test_a_skill_call_is_the_skill_of_the_requests_after_it(world):
    write_main_file(world, [
        say("m1", 90, [skill_use("sk1", "build")], inp=5, out=2, write=100),
        say("m2", 80, [skill_use("sk2", "compass:plan")], inp=5, out=2,
            read=100, write=10),
        say("m3", 70, [text(5)], inp=5, out=2, read=110, write=10)])
    assert list_skills(read_by_folder(world)) == ["", "build", "compass:plan"]


@pytest.mark.parametrize("meta", [False, True])
def test_a_typed_command_is_the_skill_of_the_requests_after_it(world, meta):
    write_main_file(world, [
        command_tag("compass:build", 95, meta=meta),
        say("m1", 90, [text(5)], inp=5, out=2, write=100)])
    assert list_skills(read_by_folder(world)) == ["compass:build"]


def test_a_preload_is_the_skill_of_a_subagent_session(world):
    write_main_file(world, [say("m1", 90, [agent_use("tx", "my-agent")], inp=5,
                          out=2, write=20)])
    write_agent_file(world["folder"], "x", "my-agent", "tx", [
        shape(), api_call(), command_tag("obsidian", 95, meta=True),
        say("xm", 80, [text(5)], inp=10, out=5, write=100)])
    reading = read_by_folder(world)
    assert list_skills(reading, "main") == [""]
    assert list_skills(reading, "subagent") == ["obsidian"]


def test_a_read_of_a_skill_file_is_the_skill_of_the_requests_after_it(world):
    write_main_file(world, [
        say("m1", 90, [tool_use("r1", "Read", {
            "file_path": "C:\\proj\\.claude\\skills\\build\\SKILL.md"})],
            inp=5, out=2, write=100),
        result("r1", 30, 85),
        say("m2", 80, [tool_use("r2", "Read", {
            "file_path": "/home/x/.claude/skills/obsidian/SKILL.md"})],
            inp=5, out=2, read=100, write=30),
        result("r2", 30, 75),
        say("m3", 70, [text(5)], inp=5, out=2, read=130, write=30)])
    assert list_skills(read_by_folder(world)) == ["", "build", "obsidian"]


@pytest.mark.parametrize("path", [
    ".claude/skills/build/NOTES.md", ".claude/skills/build/SKILL.md.bak",
    "plugin/skills/build/SKILL.md", ".claude/skills/SKILL.md",
    "build/SKILL.md", ""])
def test_a_read_of_any_other_file_is_not_a_skill(world, path):
    write_main_file(world, [
        say("m1", 90, [tool_use("r1", "Read", {"file_path": path})], inp=5,
            out=2, write=100),
        result("r1", 30, 85),
        say("m2", 80, [text(5)], inp=5, out=2, read=100, write=30)])
    assert list_skills(read_by_folder(world)) == ["", ""]


def test_the_skill_is_the_response_that_made_the_request_not_the_one_after(world):
    write_main_file(world, [
        say("m1", 90, [skill_use("sk1", "build")], inp=5, out=2, write=100)])
    assert list_skills(read_by_folder(world)) == [""]


def test_a_built_in_command_leaves_the_skill_as_it_was(world):
    write_main_file(world, [
        command_tag("compass:build", 96),
        command_tag("model", 94),
        say("m1", 90, [text(5)], inp=5, out=2, write=100)])
    assert list_skills(read_by_folder(world)) == ["compass:build"]


def test_a_compaction_keeps_the_skill_of_the_session(world):
    write_main_file(world, [
        say("m1", 90, [skill_use("sk1", "build")], inp=5, out=2, write=100),
        compaction(85),
        say("m2", 80, [text(5)], inp=5, out=2, write=100)])
    assert list_skills(read_by_folder(world)) == ["", "build"]


def test_the_skill_of_one_session_is_not_the_skill_of_another(world):
    write_main_file(world, [
        say("m1", 90, [skill_use("sk1", "build")], inp=5, out=2, write=100),
        say("m2", 80, [text(5)], inp=5, out=2, read=100, write=10)], "s1")
    write_main_file(world, [
        say("n1", 70, [text(5)], inp=5, out=2, write=100)], "s2")
    by_session = {}
    for request in read_by_folder(world).requests:
        by_session.setdefault(request.session, []).append(request.skill)
    assert sorted(by_session.values()) == [[""], ["", "build"]]


def test_the_session_is_the_position_of_the_file_in_the_reading(world):
    write_main_file(world, [say("m1", 90, [agent_use("tg")], inp=5, out=2,
                          write=100)], "s1")
    write_agent_file(world["folder"], "a", "general-purpose", "tg", [
        shape(), api_call(), say("a1", 80, [text(5)], inp=5, out=2, write=50)])
    write_main_file(world, [say("n1", 70, [text(5)], inp=5, out=2, write=100,
                          days=0)], "s2")
    reading = read_by_folder(world)
    positions = {r.file.name: r.session for r in reading.requests}
    assert positions == {"s1.jsonl": 0, "agent-a.jsonl": 1, "s2.jsonl": 2}
    assert reading.files == 3


def test_a_request_of_a_file_has_the_session_of_its_file(rich):
    reading = read_by_folder(rich)
    by_file = {}
    for request in reading.requests:
        by_file.setdefault(request.file, set()).add(request.session)
    assert all(len(found) == 1 for found in by_file.values())
    assert len({next(iter(found)) for found in by_file.values()}) \
        == len(by_file)


def test_read_project_gives_each_request_its_session_and_skill_too(rich):
    old = read_by_project(rich).requests
    new = read_by_folder(rich).requests
    assert [(r.session, r.skill) for r in old] == [(r.session, r.skill) for r in new]


# ----- the link of a general-purpose agent follows the last skill since the last compaction, without Reads

def write_gp_session(world, before, call_extra=None):
    """A main session whose records `before` come first, then a call that
    starts one general-purpose agent."""
    write_main_file(world, [
        *before,
        say("m9", 40, [agent_use("tg")], inp=5, out=2, read=100, write=20,
            extra=call_extra)])
    write_agent_file(world["folder"], "a", "general-purpose", "tg", [
        shape(), api_call(), typed(40, 30),
        say("g1", 20, [text(10)], inp=50, out=20, write=300)])


def list_links(reading):
    return [r["part"] for r in reading.by_part
            if r["part"].startswith("general-purpose agents started")]


def test_a_read_of_a_shipped_skill_file_gives_no_general_purpose_link(world):
    write_gp_session(world, [
        say("m1", 90, [tool_use("r1", "Read", {
            "file_path": ".claude/skills/build/SKILL.md"})], inp=5, out=2,
            write=100),
        result("r1", 30, 85)])
    reading = read_by_folder(world)
    assert list_links(reading) == []
    assert reading.agent_links["unlinked"] == 1
    assert list_skills(reading, "subagent") == [""]


def test_a_skill_call_gives_the_upper_bound_link(world):
    write_gp_session(world, [
        say("m1", 90, [skill_use("sk1", "build")], inp=5, out=2, write=100),
        result("sk1", 30, 85)])
    reading = read_by_folder(world)
    assert list_links(reading) == [
        "general-purpose agents started under skill build (upper bound)"]


def test_a_skill_call_before_a_compaction_gives_no_link_after_it(world):
    write_gp_session(world, [
        say("m1", 90, [skill_use("sk1", "build")], inp=5, out=2, write=100),
        compaction(85)])
    reading = read_by_folder(world)
    assert list_links(reading) == []
    assert [r.skill for r in sort_requests(reading) if r.kind == "main"] \
        == ["", "build"]


def test_an_attributed_call_is_the_exact_link(world):
    write_gp_session(world, [], call_extra={"attributionSkill": "compass:build"})
    assert list_links(read_by_folder(world)) == [BUILD_LINK]


def test_a_skill_that_is_not_shipped_is_the_skill_of_the_request_not_a_link(world):
    write_gp_session(world, [
        say("m1", 90, [skill_use("sk1", "my-notes")], inp=5, out=2, write=100),
        result("sk1", 30, 85)])
    reading = read_by_folder(world)
    assert list_links(reading) == []
    assert "my-notes" in list_skills(reading, "main")
    assert "my-notes" not in json.dumps(reading.as_dict())


# ----- what a caller's label function is told beside the name

FILE_CALLS = (("Read", {"file_path": "proj/.compass/specs/SPEC-1.md"}),
              ("Write", {"file_path": "proj/.claude/skills/x/SKILL.md"}),
              ("Edit", {"file_path": "src/main.py"}),
              ("MultiEdit", {"path": "src/other.py"}),
              ("Read", {"file_path": "host"}),
              ("Grep", {"pattern": "p", "path": "src"}))


def say_meta(body, seconds=0):
    return {"type": "user", "isMeta": True, "timestamp": stamp(seconds),
            "message": {"role": "user", "content": body}}


def write_marked(world):
    """A session with a result of each file tool, a Grep result and a plain,
    a meta, an agent's meta and a notice's meta message."""
    calls = [tool_use("f%d" % index, name, given)
             for index, (name, given) in enumerate(FILE_CALLS)]
    sizes = (40, 50, 60, 70, 80, 90)
    write_main_file(world, [
        typed(200, 90),
        say("m1", 80, calls, inp=10, out=20, write=900),
        *[result("f%d" % index, size, 70) for index, size in enumerate(sizes)],
        say_meta("m" * 110, 60),
        say_meta("<task-notification>" + "n" * 120, 55),
        say_meta("<system-reminder>" + "s" * 130, 50),
        say("m2", 40, [text(10)], inp=7, out=5, read=900, write=800),
        say("m3", 30, [text(3)], inp=3, out=2, read=1700, write=40),
    ])


def test_a_label_function_is_told_the_path_of_a_file_tools_result(world):
    write_marked(world)
    named = Namer()

    read_by_folder(world, label=named)

    told = {(name, how) for _, name, how in named.seen
            if name.startswith(("file read", "tool result"))}
    assert told == {("file read:Read", "proj/.compass/specs/SPEC-1.md"),
                    ("tool result:Write", "proj/.claude/skills/x/SKILL.md"),
                    ("tool result:Edit", "src/main.py"),
                    ("tool result:MultiEdit", "src/other.py"),
                    ("file read:Read", ""),
                    ("tool result:Grep", "")}


def test_a_label_function_is_told_which_messages_are_meta(world):
    write_marked(world)
    named = Namer()

    read_by_folder(world, label=named)

    told = {(name, how) for _, name, how in named.seen
            if name.startswith(("message", "agent message", "system message"))}
    assert told == {("message", ""), ("message", "meta"),
                    ("agent message", "meta"),
                    ("system message:meta", "host")}


# The part rows of the marked session: tokens of each kind.
SHIPPED_PARTS = {
    (OTHER, "Claude Code notices"):
        [1.046796, 0.000000, 172.582873, 119.633774],
    (OTHER, "Claude Code's system prompt"):
        [2.150538, 0.000000, 310.951702, 193.548387],
    (OTHER, "file reads"):
        [0.854527, 0.000000, 140.883978, 97.660224],
    (OTHER, "task and agent messages"):
        [0.989827, 0.000000, 163.190608, 113.123093],
    (OTHER, "the model's own output"):
        [3.000000, 27.000000, 0.000000, 40.000000],
    (OTHER, "tool calls"):
        [1.402848, 0.000000, 231.284530, 160.325534],
    (OTHER, "tool definitions"):
        [3.548387, 0.000000, 513.070308, 319.354839],
    (OTHER, "tool results"):
        [1.922686, 0.000000, 316.988950, 219.735504],
    (OTHER, "your messages"):
        [5.084392, 0.000000, 751.047050, 476.618646],
}


def test_the_default_labels_give_each_part_its_tokens_whatever_paths_and_marks_say(world):
    write_marked(world)

    rows = read_by_folder(world).by_part

    found = {(row["group"], row["part"]): [
        row["tokens"][kind]
        for kind in ("input", "output", "cache_read", "cache_write")]
        for row in rows}
    assert found.keys() == SHIPPED_PARTS.keys()
    for key, expected in SHIPPED_PARTS.items():
        assert found[key] == pytest.approx(expected, abs=1e-5), key


# ----- a caller's view of each request

def hear_requests(world, **kwargs):
    calls = []
    reading = read_by_folder(
        world, on_request=lambda request, shares: calls.append((request, shares)),
        **kwargs)
    return reading, calls


def test_a_listener_hears_each_request_of_the_reading_once(rich):
    reading, calls = hear_requests(rich)

    assert sorted(request.response_id for request, _ in calls) == sorted(
        request.response_id for request in reading.requests)
    assert reading.unsplit_requests >= 1


def test_the_shares_a_listener_hears_add_up_to_each_requests_exact_tokens(rich):
    _, calls = hear_requests(rich)

    for request, shares in calls:
        summed = [sum(kinds[index] for kinds in shares.values())
                  for index in range(4)]
        assert summed == pytest.approx([
            request.input_tokens, request.output_tokens,
            request.cache_read_tokens,
            request.cache_write_tokens + request.cache_write_1h_tokens]), request


def test_the_shares_a_listener_hears_add_up_to_the_part_rows(rich):
    reading, calls = hear_requests(rich, label=Namer())

    summed = {}
    for _, shares in calls:
        for label, kinds in shares.items():
            total = summed.setdefault((label.group, label.part), [0.0] * 4)
            for index, value in enumerate(kinds):
                total[index] += value
    rows = {(row["group"], row["part"]): [
        row["tokens"][kind]
        for kind in ("input", "output", "cache_read", "cache_write")]
        for row in reading.by_part}
    assert summed.keys() == rows.keys()
    for key in rows:
        assert summed[key] == pytest.approx(rows[key]), key


def test_a_listener_hears_nothing_of_a_request_outside_the_period(world):
    write_main_file(world, [
        say("old", 10, [text(5)], inp=4, out=2, write=30, days=400),
        say("new", 10, [text(5)], inp=4, out=2, write=30)])

    _, calls = hear_requests(world)

    assert [request.response_id for request, _ in calls] == ["new"]
