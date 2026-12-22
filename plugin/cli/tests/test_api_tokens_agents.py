"""Tests for the link from a general-purpose agent to the Compass skill or agent
that started it, in `compassapi.tokens`. The subagent file of such an agent
names, in its `.meta.json`, the tool call that started it; the reader finds that
call in the session's own file or in a sibling subagent file and moves the
agent's work to a part named after the shipped skill or agent behind the call.
A link that is certain (the call carries an attribution to a shipped skill, or
it is made inside a Compass agent, or inside a linked agent) puts the work in
"work inside Compass's agents"; a link that rests on the last skill loaded in
the calling session stays in "everything else", named as an upper bound. Every
session file here is invented in a temporary folder."""

import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import sessionslib  # noqa: E402
from compassapi import parts, tokens  # noqa: E402

NOW = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)
SONNET = "claude-sonnet-5-5"

COMPASS = parts.GROUP_COMPASS
AGENTS = parts.GROUP_AGENTS
OTHER = parts.GROUP_OTHER

EXACT_BUILD = "general-purpose agents started by skill build"
EXACT_PLAN = "general-purpose agents started by skill plan"
UPPER_BUILD = "general-purpose agents started under skill build (upper bound)"
UPPER_OBSIDIAN = ("general-purpose agents started under skill obsidian "
                  "(upper bound)")
BY_BUILDER = "general-purpose agents started by agent builder"
BY_WORKER = "general-purpose agents started by agent capture-worker"

# One request of a general-purpose agent: 50 input, 20 output, 300 cache write.
GP_TOKENS = 370
GP_REQUEST = dict(inp=50, out=20, write=300)


def stamp(seconds=0):
    return (NOW - timedelta(days=1, seconds=seconds)).isoformat().replace(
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


def read(world, **kwargs):
    kwargs.setdefault("now", NOW)
    return tokens.read_project(world["project"], **kwargs)


# ----- record builders

def shape(shape_hash="h1", system_chars=100):
    return {"type": "api-request-shape", "shapeHash": shape_hash,
            "timestamp": stamp(100),
            "shape": {"system": [{"type": "text", "text": "s" * system_chars}],
                      "tools": []}}


def api_call(request_id="q1", shape_hash="h1"):
    return {"type": "api-request", "id": request_id, "shapeHash": shape_hash,
            "timestamp": stamp(100)}


def say(msg, seconds, blocks=None, ref="q1", extra=None, model=SONNET, inp=0,
        out=0, read=0, write=0):
    record = {
        "type": "assistant", "timestamp": stamp(seconds),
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
    return tool_use(block_id, "Agent", {"subagent_type": kind,
                                        "prompt": "go"})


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


def main_file(world, records, name="s1"):
    """A top-level session file: one request shape, then `records`."""
    return write_lines(world["folder"] / (name + ".jsonl"),
                       [shape(), api_call(), *records])


def agent_file(world, name, agent_type, tool_id, records, session="s1"):
    """A subagent file of `session` and its `.meta.json`; `tool_id` is the
    call that started it (None leaves the field out)."""
    folder = world["folder"] / session / "subagents"
    path = write_lines(folder / ("agent-%s.jsonl" % name), records)
    meta = {"agentType": agent_type}
    if tool_id is not None:
        meta["toolUseId"] = tool_id
    (folder / ("agent-%s.meta.json" % name)).write_text(
        json.dumps(meta), encoding="utf-8")
    return path


def gp_records(tag, calls=(), shaped=True, **tokens_given):
    """One request of a general-purpose agent: a system prompt, a typed
    message, a text reply and any tool calls. `tag` makes its response id."""
    request = dict(GP_REQUEST)
    request.update(tokens_given)
    records = [shape(), api_call()] if shaped else []
    records.append(typed(40, 90))
    records.append(say("gm-" + tag, 80, [text(10), *calls],
                       ref="q1" if shaped else None, **request))
    return records


def gp_file(world, name, tool_id, calls=(), shaped=True, **tokens_given):
    return agent_file(world, name, "general-purpose", tool_id,
                      gp_records(name, calls, shaped, **tokens_given))


def builder_file(world, name, tool_id, calls=()):
    return agent_file(world, name, "builder", tool_id, [
        shape(), api_call(), typed(30, 90),
        say("bm-" + name, 80, [text(10), *calls], inp=10, out=5, write=100)])


# ----- reading the split

def part_of(reading, group, part):
    for row in reading.by_part:
        if row["group"] == group and row["part"] == part:
            return row
    return None


def tokens_of(reading, group, part):
    row = part_of(reading, group, part)
    return row["tokens"]["total"] if row else 0


def linked_parts(reading):
    return [(r["group"], r["part"]) for r in reading.by_part
            if r["part"].startswith("general-purpose agents started")]


def links_of(reading):
    return reading.as_dict()["agent_links"]


def assert_adds_up(reading):
    totals = reading.totals
    exact = {"input": totals["input"], "output": totals["output"],
             "cache_read": totals["cache_read"],
             "cache_write": totals["cache_write"] + totals["cache_write_1h"]}
    for kind, value in exact.items():
        assert sum(r["tokens"][kind] for r in reading.by_part) == pytest.approx(value)
        assert sum(g["tokens"][kind] for g in reading.by_group.values()) \
            == pytest.approx(value)
    if reading.cost_usd is not None:
        assert sum(r["cost_usd"] or 0 for r in reading.by_part) \
            == pytest.approx(reading.cost_usd)
        assert sum(g["cost_usd"] or 0 for g in reading.by_group.values()) \
            == pytest.approx(reading.cost_usd)


def after_skill(name, call_id="tg", extra=None):
    """Main-file records: a `Skill` call to `name`, then the call that
    starts a general-purpose agent."""
    return [say("m1", 90, [skill_use("sk1", name)], out=5, write=100),
            result("sk1", 20, 85),
            say("m2", 80, [agent_use(call_id)], out=5, read=100, write=20,
                extra=extra)]


# ----- the last skill: an upper bound

def test_a_call_after_a_skill_call_is_an_upper_bound_in_everything_else(world):
    main_file(world, after_skill("build"))
    gp_file(world, "a", "tg")
    reading = read(world)
    assert tokens_of(reading, OTHER, UPPER_BUILD) == GP_TOKENS
    assert linked_parts(reading) == [(OTHER, UPPER_BUILD)]
    assert_adds_up(reading)


def test_an_upper_bound_never_enters_work_inside_compass_agents(world):
    main_file(world, after_skill("build"))
    gp_file(world, "a", "tg")
    reading = read(world)
    assert tokens_of(reading, AGENTS, UPPER_BUILD) == 0
    assert tokens_of(reading, AGENTS, EXACT_BUILD) == 0
    assert reading.by_group[AGENTS]["tokens"]["total"] == pytest.approx(0)


@pytest.mark.parametrize("meta", [False, True])
def test_a_typed_command_is_the_last_skill(world, meta):
    main_file(world, [
        command_tag("compass:build", 95, meta=meta),
        say("m2", 80, [agent_use("tg")], out=5, write=20)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert tokens_of(reading, OTHER, UPPER_BUILD) == GP_TOKENS
    assert_adds_up(reading)


def test_a_skill_a_subagent_preloads_is_the_last_skill_of_that_subagent(world):
    main_file(world, [say("m1", 90, [agent_use("tx", "my-agent")], out=5,
                          write=20)])
    agent_file(world, "x", "my-agent", "tx", [
        shape(), api_call(), command_tag("obsidian", 95, meta=True),
        say("xm", 80, [agent_use("tg")], inp=10, out=5, write=100)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert tokens_of(reading, OTHER, UPPER_OBSIDIAN) == GP_TOKENS
    assert_adds_up(reading)


@pytest.mark.parametrize("builtin", ["model", "clear", "compact", "usage"])
@pytest.mark.parametrize("meta", [False, True])
def test_a_built_in_command_typed_after_a_skill_leaves_the_last_skill_as_it_was(
        world, builtin, meta):
    main_file(world, [
        command_tag("compass:build", 96),
        command_tag(builtin, 94, meta=meta),
        say("m2", 80, [agent_use("tg")], out=5, write=20)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == [(OTHER, UPPER_BUILD)]
    assert_adds_up(reading)


def test_a_built_in_command_alone_gives_no_link(world):
    main_file(world, [
        command_tag("model", 94),
        say("m2", 80, [agent_use("tg")], out=5, write=20)])
    gp_file(world, "a", "tg")
    assert linked_parts(read(world)) == []


def test_a_command_with_a_plugin_prefix_is_not_a_built_in_command(world):
    main_file(world, [
        command_tag("compass:build", 96),
        command_tag("someplugin:model", 94),
        say("m2", 80, [agent_use("tg")], out=5, write=20)])
    gp_file(world, "a", "tg")
    assert linked_parts(read(world)) == []


def test_no_built_in_command_is_the_name_of_a_shipped_skill():
    assert not tokens.BUILTIN_COMMANDS & set(parts.load_manifest()["skills"])


def test_the_last_of_two_skills_is_the_one_that_links(world):
    main_file(world, [
        say("m1", 95, [skill_use("sk1", "build")], out=5, write=100),
        say("m2", 90, [skill_use("sk2", "obsidian")], out=5, read=100),
        say("m3", 80, [agent_use("tg")], out=5, read=100, write=20)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == [(OTHER, UPPER_OBSIDIAN)]


def test_a_skill_called_after_the_agent_is_started_is_not_its_link(world):
    main_file(world, [
        say("m1", 90, [agent_use("tg")], out=5, write=100),
        say("m2", 80, [skill_use("sk1", "build")], out=5, read=100)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert links_of(reading)["unlinked"] == 1


def test_a_skill_call_before_a_compaction_gives_no_link_after_it(world):
    main_file(world, [
        say("m1", 95, [skill_use("sk1", "build")], out=5, write=100),
        result("sk1", 20, 92),
        compaction(90),
        say("m2", 80, [agent_use("tg")], out=5, write=20)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert links_of(reading) == {"agents": 1, "calls_found": 1, "exact": 0,
                                 "upper_bound": 0, "unlinked": 1}
    assert_adds_up(reading)


def test_a_skill_called_after_a_compaction_links_again(world):
    main_file(world, [
        say("m1", 95, [skill_use("sk1", "build")], out=5, write=100),
        compaction(92),
        say("m2", 90, [skill_use("sk2", "build")], out=5, write=20),
        say("m3", 80, [agent_use("tg")], out=5, read=100)])
    gp_file(world, "a", "tg")
    assert linked_parts(read(world)) == [(OTHER, UPPER_BUILD)]


def test_a_skill_that_is_not_shipped_gives_no_link(world):
    main_file(world, after_skill("my-notes"))
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert "my-notes" not in json.dumps(reading.as_dict())
    assert links_of(reading)["unlinked"] == 1
    assert_adds_up(reading)


def test_an_own_skill_after_a_shipped_one_takes_the_link_away(world):
    main_file(world, [
        say("m1", 95, [skill_use("sk1", "build")], out=5, write=100),
        say("m2", 90, [skill_use("sk2", "my-notes")], out=5, read=100),
        say("m3", 80, [agent_use("tg")], out=5, read=100, write=20)])
    gp_file(world, "a", "tg")
    assert linked_parts(read(world)) == []


def test_the_last_skill_of_the_calling_session_only_counts(world):
    main_file(world, [
        say("m1", 95, [skill_use("sk1", "build")], out=5, write=100),
        say("m2", 90, [agent_use("tx", "Explore")], out=5, read=100)])
    agent_file(world, "x", "Explore", "tx", [
        shape(), api_call(), typed(30, 95),
        say("xm", 80, [agent_use("tg")], inp=10, out=5, write=100)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert_adds_up(reading)


# ----- an attribution on the call: exact

@pytest.mark.parametrize("given", ["compass:build", "build"])
def test_a_call_attributed_to_a_shipped_skill_is_exact_work_inside_compass_agents(
        world, given):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": given})])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert tokens_of(reading, AGENTS, EXACT_BUILD) == GP_TOKENS
    assert linked_parts(reading) == [(AGENTS, EXACT_BUILD)]
    assert links_of(reading)["exact"] == 1
    assert_adds_up(reading)


def test_an_attribution_beats_the_last_skill(world):
    main_file(world, after_skill("obsidian",
                                 extra={"attributionSkill": "compass:build"}))
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == [(AGENTS, EXACT_BUILD)]


def test_an_attribution_to_a_skill_that_is_not_shipped_falls_through(world):
    main_file(world, after_skill("build",
                                 extra={"attributionSkill": "my-notes"}))
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == [(OTHER, UPPER_BUILD)]
    assert "my-notes" not in json.dumps(reading.as_dict())


# ----- a call made inside a Compass agent: exact

def test_a_call_inside_a_builder_file_is_started_by_agent_builder(world):
    main_file(world, [say("m1", 90, [agent_use("tb", "builder")], out=5,
                          write=20)])
    builder_file(world, "b", "tb", [agent_use("tg")])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert tokens_of(reading, AGENTS, BY_BUILDER) == GP_TOKENS
    assert linked_parts(reading) == [(AGENTS, BY_BUILDER)]
    assert_adds_up(reading)


def test_a_file_that_sorts_before_the_file_that_started_it_is_still_linked(world):
    main_file(world, [say("m1", 90, [agent_use("tb", "builder")], out=5,
                          write=20)])
    gp_file(world, "a-first", "tg")
    builder_file(world, "z-last", "tb", [agent_use("tg")])
    reading = read(world)
    assert tokens_of(reading, AGENTS, BY_BUILDER) == GP_TOKENS
    assert links_of(reading)["unlinked"] == 0
    assert_adds_up(reading)


def test_a_call_inside_the_lesson_capture_worker_is_started_by_its_agent(world):
    head = tokens.CAPTURE_PROMPT_HEAD
    write_lines(world["folder"] / "s2.jsonl", [
        shape(), api_call(),
        {"type": "user", "timestamp": stamp(95),
         "message": {"role": "user", "content": head + "x"}},
        say("w1", 90, [agent_use("tg")], out=5, write=20)])
    agent_file(world, "a", "general-purpose", "tg", gp_records("a"),
               session="s2")
    reading = read(world)
    assert tokens_of(reading, AGENTS, BY_WORKER) == GP_TOKENS
    assert_adds_up(reading)


def test_a_call_inside_an_agent_that_is_not_shipped_is_not_certain(world):
    main_file(world, [say("m1", 90, [agent_use("tx", "my-agent")], out=5,
                          write=20)])
    agent_file(world, "x", "my-agent", "tx", [
        shape(), api_call(), typed(30, 90),
        say("xm", 80, [agent_use("tg")], inp=10, out=5, write=100)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert "my-agent" not in json.dumps(reading.as_dict())


# ----- a call made inside a linked general-purpose agent

@pytest.mark.parametrize("parent,child", [("a-parent", "b-child"),
                                          ("b-parent", "a-child")])
def test_an_agent_started_by_a_linked_agent_takes_its_exact_link(
        world, parent, child):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": "compass:build"})])
    gp_file(world, parent, "tg", [agent_use("tc")])
    gp_file(world, child, "tc")
    reading = read(world)
    assert tokens_of(reading, AGENTS, EXACT_BUILD) == 2 * GP_TOKENS
    assert linked_parts(reading) == [(AGENTS, EXACT_BUILD)]
    assert links_of(reading)["exact"] == 2
    assert_adds_up(reading)


@pytest.mark.parametrize("parent,child", [("a-parent", "b-child"),
                                          ("b-parent", "a-child")])
def test_an_agent_started_by_an_upper_bound_agent_takes_the_upper_bound(
        world, parent, child):
    main_file(world, after_skill("build"))
    gp_file(world, parent, "tg", [agent_use("tc")])
    gp_file(world, child, "tc")
    reading = read(world)
    assert tokens_of(reading, OTHER, UPPER_BUILD) == 2 * GP_TOKENS
    assert links_of(reading)["upper_bound"] == 2
    assert_adds_up(reading)


def test_an_attribution_inside_a_linked_agent_beats_the_link_it_would_take(world):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": "build"})])
    parent = gp_records("parent")
    parent[-1] = say("gm-parent", 80, [text(10), agent_use("tc")],
                     extra={"attributionSkill": "compass:plan"}, **GP_REQUEST)
    agent_file(world, "parent", "general-purpose", "tg", parent)
    gp_file(world, "z-child", "tc")
    reading = read(world)
    assert tokens_of(reading, AGENTS, EXACT_BUILD) == GP_TOKENS
    assert tokens_of(reading, AGENTS, EXACT_PLAN) == GP_TOKENS
    assert_adds_up(reading)


# ----- a call that is never found

def test_a_call_that_is_never_found_leaves_the_agent_unlinked(world):
    main_file(world, after_skill("build"))
    gp_file(world, "a", "toolu_never")
    reading = read(world)
    assert linked_parts(reading) == []
    assert links_of(reading) == {"agents": 1, "calls_found": 0, "exact": 0,
                                 "upper_bound": 0, "unlinked": 1}
    assert tokens_of(reading, OTHER, parts.YOUR_MESSAGES) > 0
    assert_adds_up(reading)


def test_a_file_with_no_tool_use_id_is_unlinked(world):
    main_file(world, after_skill("build"))
    gp_file(world, "a", None)
    reading = read(world)
    assert linked_parts(reading) == []
    assert links_of(reading)["calls_found"] == 0


def test_an_unlinked_agent_reads_as_it_did_without_a_link(world):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20)])
    gp_file(world, "a", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert tokens_of(reading, OTHER, parts.YOUR_MESSAGES) > 0
    assert tokens_of(reading, OTHER, parts.SYSTEM_PROMPT) > 0
    assert links_of(reading) == {"agents": 1, "calls_found": 1, "exact": 0,
                                 "upper_bound": 0, "unlinked": 1}


def test_two_agents_that_wait_on_each_other_are_read_unlinked(world):
    main_file(world, after_skill("build"))
    gp_file(world, "a", "tb", [agent_use("ta")])
    gp_file(world, "b", "ta", [agent_use("tb")])
    reading = read(world)
    assert linked_parts(reading) == []
    assert links_of(reading)["agents"] == 2
    assert_adds_up(reading)


# ----- what the link moves

def test_compass_text_inside_a_linked_agent_keeps_its_own_part(world):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": "compass:build"})])
    call = {"command": "python .claude/cli/compass review notes"}
    agent_file(world, "a", "general-purpose", "tg", [
        shape(), api_call(), typed(40, 95),
        say("g1", 90, [text(10), tool_use("c1", "Bash", call)],
            inp=50, out=7, write=200),
        result("c1", 400, 85),
        api_call("q2"),
        say("g2", 80, [text(10)], ref="q2", inp=20, out=3, read=200,
            write=117)])
    reading = read(world)
    review = tokens_of(reading, COMPASS, "command review")
    kept = tokens_of(reading, AGENTS, EXACT_BUILD)
    assert review > 0 and kept > 0
    assert review + kept == pytest.approx(50 + 7 + 200 + 20 + 3 + 200 + 117)
    assert linked_parts(reading) == [(AGENTS, EXACT_BUILD)]
    assert_adds_up(reading)


def test_the_agents_system_prompt_messages_and_output_all_move(world):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": "build"})])
    gp_file(world, "a", "tg")
    reading = read(world)
    # only the general-purpose agent has a typed message in context
    assert tokens_of(reading, OTHER, parts.YOUR_MESSAGES) == 0
    row = part_of(reading, AGENTS, EXACT_BUILD)
    assert row["tokens"]["total"] == GP_TOKENS
    assert row["tokens"]["output"] == pytest.approx(GP_REQUEST["out"])
    assert row["requests"] == 1


def test_a_linked_agent_that_cannot_be_split_stays_one_unsplit_line(world):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": "build"})])
    gp_file(world, "a", "tg", shaped=False)
    reading = read(world)
    assert tokens_of(reading, OTHER, tokens.UNSPLIT) == GP_TOKENS
    assert tokens_of(reading, AGENTS, EXACT_BUILD) == 0
    assert reading.unsplit_requests == 1
    assert_adds_up(reading)


def test_a_linked_agent_adds_its_cost_to_the_part(world):
    main_file(world, [say("m2", 80, [agent_use("tg")], out=5, write=20,
                          extra={"attributionSkill": "build"})])
    gp_file(world, "a", "tg")
    reading = read(world)
    gp_cost = [r.cost_usd for r in reading.requests
               if r.response_id == "gm-a"]
    assert gp_cost and gp_cost[0] is not None and gp_cost[0] > 0
    assert part_of(reading, AGENTS, EXACT_BUILD)["cost_usd"] == pytest.approx(
        gp_cost[0])


# ----- counts

def test_the_reading_counts_each_kind_of_link(world):
    main_file(world, [
        say("m1", 95, [skill_use("sk1", "build")], out=5, write=100),
        say("m2", 90, [agent_use("ta")], out=5, read=100),
        say("m3", 85, [agent_use("tb")], out=5, read=100,
            extra={"attributionSkill": "compass:plan"})])
    gp_file(world, "a", "ta")
    gp_file(world, "b", "tb")
    gp_file(world, "c", "toolu_never")
    reading = read(world)
    assert links_of(reading) == {"agents": 3, "calls_found": 2, "exact": 1,
                                 "upper_bound": 1, "unlinked": 1}
    assert tokens_of(reading, OTHER, UPPER_BUILD) == GP_TOKENS
    assert tokens_of(reading, AGENTS, EXACT_PLAN) == GP_TOKENS
    assert_adds_up(reading)


def test_a_subagent_of_another_type_is_not_a_general_purpose_agent(world):
    main_file(world, after_skill("build"))
    builder_file(world, "b", "tg")
    reading = read(world)
    assert linked_parts(reading) == []
    assert links_of(reading) == {"agents": 0, "calls_found": 0, "exact": 0,
                                 "upper_bound": 0, "unlinked": 0}


def test_a_reading_with_no_subagent_has_zero_link_counts(world):
    main_file(world, [say("m1", 90, [text(5)], out=5, write=20)])
    assert links_of(read(world)) == {"agents": 0, "calls_found": 0, "exact": 0,
                                     "upper_bound": 0, "unlinked": 0}


def test_an_agent_with_no_request_in_the_period_is_not_counted(world):
    main_file(world, after_skill("build"))
    agent_file(world, "a", "general-purpose", "tg", [
        shape(), api_call(), typed(40, 90),
        {**say("gm-old", 80, [text(10)], **GP_REQUEST),
         "timestamp": (NOW - timedelta(days=30)).isoformat()}])
    reading = read(world)
    assert links_of(reading)["agents"] == 0
    assert linked_parts(reading) == []


def test_a_response_two_sibling_files_hold_is_counted_once_in_either_order(world):
    main_file(world, [
        say("m2", 80, [agent_use("t1"), agent_use("t2")], out=5, write=20,
            extra={"attributionSkill": "compass:build"})])
    for name, tool_id in (("a", "t1"), ("b", "t2")):
        agent_file(world, name, "general-purpose", tool_id,
                   gp_records("same"))
    reading = read(world)
    assert reading.totals["requests"] == 2
    assert tokens_of(reading, AGENTS, EXACT_BUILD) == GP_TOKENS
    assert links_of(reading)["agents"] == 1
    assert_adds_up(reading)


def test_the_totals_do_not_depend_on_the_link(world):
    main_file(world, after_skill("build"))
    gp_file(world, "a", "tg", [agent_use("tc")])
    gp_file(world, "b", "tc")
    linked = read(world).totals
    (world["folder"] / "s1" / "subagents" / "agent-a.meta.json").write_text(
        json.dumps({"agentType": "general-purpose"}), encoding="utf-8")
    (world["folder"] / "s1" / "subagents" / "agent-b.meta.json").write_text(
        json.dumps({"agentType": "general-purpose"}), encoding="utf-8")
    assert read(world).totals == linked


# ----- the number of the method and the shape of the reading

def test_the_counting_method_number_is_three(world):
    main_file(world, after_skill("build"))
    assert tokens.METHOD == 3
    assert read(world).as_dict()["method"] == 3


def test_the_json_reading_carries_the_link_counts_and_no_private_name(world):
    main_file(world, after_skill("my-notes"))
    gp_file(world, "a", "tg")
    data = read(world).as_dict()
    assert sorted(data["agent_links"]) == [
        "agents", "calls_found", "exact", "unlinked", "upper_bound"]
    encoded = json.dumps(data)
    for private in ("my-notes", "secret-project-5521", "toolu"):
        assert private not in encoded
