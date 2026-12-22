"""Tests for `compassapi.parts`: the list of Compass's own names stays equal to
the files that ship, and each kind of context item is labelled as Compass text,
work inside Compass's agents, or everything else."""

import json
import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
from compassapi import parts  # noqa: E402
from compassapi.parts import Item  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[2]

INVENTED = {
    "skills": ["build", "obsidian"],
    "agents": {"worker": {"skills": ["obsidian"], "body_chars": 1000}},
    "rules": ["house-rules.md"],
    "commands": ["review", "sync"],
}


def label(kind, name, chars=10, **fields):
    return parts.label(Item(kind, name, chars, **fields), INVENTED)


# ----- the list of names against the files that ship

def test_the_shipped_list_matches_every_skill_agent_rule_and_command():
    manifest = parts.load_manifest()
    assert parts.check_manifest(manifest, PLUGIN) == []
    assert manifest == parts.manifest_from_plugin(PLUGIN)


def test_the_shipped_list_names_the_real_commands_and_skills():
    manifest = parts.load_manifest()
    assert manifest["commands"] == sorted(
        name for name, _ in maincli.COMMAND_SPECS)
    assert "build" in manifest["skills"] and "obsidian" in manifest["skills"]
    assert manifest["agents"]["builder"]["body_chars"] > 1000
    assert "compass-pipeline.md" in manifest["rules"]


@pytest.fixture
def tree(tmp_path):
    for skill in ("alpha", "beta"):
        (tmp_path / "skills" / skill).mkdir(parents=True)
        (tmp_path / "skills" / skill / "SKILL.md").write_text(
            "---\nname: %s\n---\nBody.\n" % skill, encoding="utf-8")
    (tmp_path / "skills" / "notes").mkdir()
    (tmp_path / "skills" / "notes" / "extra.md").write_text(
        "not a skill", encoding="utf-8")
    agents = tmp_path / "templates" / "agents"
    agents.mkdir(parents=True)
    (agents / "worker.md").write_text(
        "---\nname: worker\nskills: alpha, beta\nmodel: sonnet\n---\n\n"
        "You work.\n\nSecond paragraph.\n", encoding="utf-8")
    (agents / "lister.md").write_text(
        "---\nname: lister\nskills:\n  - alpha\n---\nShort.\n",
        encoding="utf-8")
    rules = tmp_path / "templates" / "rules"
    rules.mkdir(parents=True)
    (rules / "house.md").write_text("Rule.\n", encoding="utf-8")
    return tmp_path


def test_the_list_is_built_from_the_folders(tree):
    manifest = parts.manifest_from_plugin(tree, commands=["sync", "guard"])
    assert manifest["skills"] == ["alpha", "beta"]
    assert manifest["rules"] == ["house.md"]
    assert manifest["commands"] == ["guard", "sync"]
    assert manifest["agents"]["worker"] == {
        "skills": ["alpha", "beta"],
        "body_chars": len("You work.\n\nSecond paragraph."),
    }
    assert manifest["agents"]["lister"]["skills"] == ["alpha"]


def test_a_list_built_from_the_folders_has_no_problem(tree):
    manifest = parts.manifest_from_plugin(tree, commands=["sync"])
    assert parts.check_manifest(manifest, tree, commands=["sync"]) == []


def test_a_new_skill_agent_rule_and_command_are_each_reported(tree):
    manifest = parts.manifest_from_plugin(tree, commands=["sync"])
    (tree / "skills" / "gamma").mkdir()
    (tree / "skills" / "gamma" / "SKILL.md").write_text("x", encoding="utf-8")
    (tree / "templates" / "agents" / "newcomer.md").write_text(
        "---\nname: newcomer\n---\nHi.\n", encoding="utf-8")
    (tree / "templates" / "rules" / "fresh.md").write_text(
        "R", encoding="utf-8")
    problems = parts.check_manifest(manifest, tree, commands=["sync", "new"])
    assert sorted(problems) == [
        "agent newcomer ships but is not in parts.json",
        "command new ships but is not in parts.json",
        "rule fresh.md ships but is not in parts.json",
        "skill gamma ships but is not in parts.json",
    ]


def test_a_listed_name_that_is_gone_is_reported(tree):
    manifest = parts.manifest_from_plugin(tree, commands=["sync", "old"])
    (tree / "skills" / "beta" / "SKILL.md").unlink()
    (tree / "templates" / "agents" / "lister.md").unlink()
    (tree / "templates" / "rules" / "house.md").unlink()
    problems = parts.check_manifest(manifest, tree, commands=["sync"])
    assert sorted(problems) == [
        "agent lister is listed in parts.json but no longer ships",
        "command old is listed in parts.json but no longer ships",
        "rule house.md is listed in parts.json but no longer ships",
        "skill beta is listed in parts.json but no longer ships",
    ]


def test_an_agent_body_that_changed_size_is_reported(tree):
    manifest = parts.manifest_from_plugin(tree, commands=[])
    agent = tree / "templates" / "agents" / "worker.md"
    agent.write_text(agent.read_text(encoding="utf-8") + "More words.\n",
                     encoding="utf-8")
    problems = parts.check_manifest(manifest, tree, commands=[])
    assert len(problems) == 1
    assert problems[0].startswith("agent worker body is ")
    assert "characters but parts.json lists 28" in problems[0]


def test_an_agent_whose_preloaded_skills_changed_is_reported(tree):
    manifest = parts.manifest_from_plugin(tree, commands=[])
    agent = tree / "templates" / "agents" / "lister.md"
    agent.write_text("---\nname: lister\nskills: alpha, beta\n---\nShort.\n",
                     encoding="utf-8")
    assert parts.check_manifest(manifest, tree, commands=[]) == [
        "agent lister preloads alpha, beta but parts.json lists alpha"]


def test_line_endings_do_not_change_the_body_size(tree):
    unix = parts.manifest_from_plugin(tree, commands=[])
    agent = tree / "templates" / "agents" / "worker.md"
    text = agent.read_text(encoding="utf-8")
    agent.write_bytes(text.replace("\n", "\r\n").encode("utf-8"))
    assert parts.manifest_from_plugin(tree, commands=[]) == unix


def test_writing_the_list_round_trips_and_is_stable(tree, tmp_path):
    manifest = parts.manifest_from_plugin(tree, commands=["sync"])
    target = tmp_path / "out" / "parts.json"
    parts.write_manifest(manifest, target)
    first = target.read_text(encoding="utf-8")
    assert json.loads(first) == manifest
    parts.write_manifest(json.loads(first), target)
    assert target.read_text(encoding="utf-8") == first
    assert first.endswith("\n")


def test_a_folder_with_nothing_gives_an_empty_list(tmp_path):
    manifest = parts.manifest_from_plugin(tmp_path, commands=[])
    assert manifest == {"skills": [], "agents": {}, "rules": [],
                        "commands": [], "slash_commands": []}


# ----- slash commands

def test_the_shipped_list_names_every_slash_command_file():
    """Adversarial where: a run without Compass removes the slash commands of
    this list, so a shipped file missing from it stays in that run."""
    shipped = sorted(
        path.name for path in (PLUGIN / "templates" / "commands").glob("*.md"))
    assert "tree.md" in shipped
    assert parts.load_manifest().get("slash_commands") == shipped


def test_the_list_takes_the_markdown_files_of_the_commands_folder(tree):
    """Adversarial where: a name is listed with its `.md`, another file of the
    folder is not a slash command, and a command of the CLI stays apart."""
    folder = tree / "templates" / "commands"
    folder.mkdir()
    for name in ("sync.md", "draw.md", "notes.txt"):
        (folder / name).write_text("x", encoding="utf-8")
    manifest = parts.manifest_from_plugin(tree, commands=["guard"])
    assert manifest.get("slash_commands") == ["draw.md", "sync.md"]
    assert manifest["commands"] == ["guard"]


@pytest.mark.parametrize("listed,present,differs", [
    (["draw.md"], ["draw.md", "extra.md"], "extra.md"),
    (["draw.md", "gone.md"], ["draw.md"], "gone.md")],
    ids=["not-listed", "no-longer-ships"])
def test_a_slash_command_that_differs_from_the_list_is_reported(
        tree, listed, present, differs):
    """Adversarial where: the check must compare this list too, in both
    directions, or a new slash command ships unnoticed."""
    folder = tree / "templates" / "commands"
    folder.mkdir()
    for name in present:
        (folder / name).write_text("x", encoding="utf-8")
    manifest = parts.manifest_from_plugin(tree, commands=[])
    manifest["slash_commands"] = listed
    problems = parts.check_manifest(manifest, tree, commands=[])
    assert len(problems) == 1 and differs in problems[0], problems


# ----- groups and the item

def test_the_three_groups_have_their_fixed_names():
    assert parts.GROUP_COMPASS == "Compass text"
    assert parts.GROUP_AGENTS == "work inside Compass's agents"
    assert parts.GROUP_OTHER == "everything else"
    assert parts.OWN == "your own"


def test_a_label_unpacks_to_group_and_part():
    group, part = label("skill_body", "build")
    assert (group, part) == (parts.GROUP_COMPASS, "skill build")


# ----- skills

@pytest.mark.parametrize("name", ["compass:build", "build", "/compass:build",
                                  " build ", "/build"])
@pytest.mark.parametrize("kind,how", [
    ("skill_list_line", ""), ("skill_body", "skill_call"),
    ("skill_body", "command"), ("skill_body", "invoked_skills"),
    ("skill_body", "preload")])
def test_a_compass_skill_is_one_part_however_it_arrived(kind, how, name):
    assert label(kind, name, how=how) == (parts.GROUP_COMPASS, "skill build")


def test_the_real_shipped_skill_is_found_with_and_without_the_prefix():
    prefixed = parts.label(Item("skill_body", "compass:build", 1000))
    bare = parts.label(Item("skill_body", "build", 1000))
    assert prefixed == bare == (parts.GROUP_COMPASS, "skill build")


def test_a_persons_own_skill_is_your_own_text_in_everything_else():
    assert label("skill_body", "my-notes") == (parts.GROUP_OTHER, "your own")
    assert label("skill_list_line", "my-notes") == (
        parts.GROUP_OTHER, "your own")


def test_a_skill_from_another_plugin_with_a_shipped_name_is_your_own():
    assert label("skill_body", "other:build") == (
        parts.GROUP_OTHER, "your own")


def test_a_skill_name_that_only_contains_a_shipped_name_is_your_own():
    assert label("skill_body", "build-notes") == (
        parts.GROUP_OTHER, "your own")
    assert label("skill_body", "compass:") == (parts.GROUP_OTHER, "your own")


def test_a_compass_skill_inside_a_compass_agent_stays_compass_text():
    item = Item("skill_body", "obsidian", 900, how="preload", agent="worker")
    assert parts.label(item, INVENTED) == (parts.GROUP_COMPASS,
                                           "skill obsidian")


# ----- agents

def test_an_agent_list_line_is_the_agent_part_with_or_without_the_prefix():
    for name in ("worker", "compass:worker"):
        assert label("agent_list_line", name) == (
            parts.GROUP_COMPASS, "agent worker")
    assert label("agent_list_line", "Explore") == (
        parts.GROUP_OTHER, "your own")


def test_a_shipped_agent_prompt_is_compass_text_and_the_rest_is_not():
    assert label("agent_prompt", "worker", how="body") == (
        parts.GROUP_COMPASS, "agent worker")
    assert label("agent_prompt", "worker") == (
        parts.GROUP_COMPASS, "agent worker")
    assert label("agent_prompt", "worker", how="rest",
                 agent="worker") == (parts.GROUP_OTHER, "Claude Code's system prompt")
    assert label("agent_prompt", "general-purpose") == (
        parts.GROUP_OTHER, "your own")


def test_the_agent_prompt_splits_into_body_preloads_and_the_rest():
    items = parts.split_agent_prompt(
        "worker", 2000, preloaded=[("obsidian", 300)], manifest=INVENTED)
    assert [(i.kind, i.name, i.chars, i.how) for i in items] == [
        ("agent_prompt", "worker", 1000, "body"),
        ("skill_body", "obsidian", 300, "preload"),
        ("agent_prompt", "worker", 700, "rest"),
    ]
    assert sum(i.chars for i in items) == 2000
    assert all(i.agent == "worker" for i in items)


def test_a_prompt_shorter_than_the_body_is_cut_to_its_size():
    items = parts.split_agent_prompt(
        "worker", 600, preloaded=[("obsidian", 300)], manifest=INVENTED)
    assert [(i.how, i.chars) for i in items] == [("body", 600)]


def test_preloads_larger_than_the_prompt_leave_no_negative_rest():
    items = parts.split_agent_prompt(
        "worker", 1200, preloaded=[("obsidian", 900)], manifest=INVENTED)
    assert [(i.how, i.chars) for i in items] == [
        ("body", 1000), ("preload", 200)]


def test_an_agent_outside_the_list_is_all_rest():
    items = parts.split_agent_prompt("general-purpose", 500,
                                     manifest=INVENTED)
    assert [(i.how, i.chars) for i in items] == [("rest", 500)]
    assert parts.label(items[0], INVENTED) == (
        parts.GROUP_OTHER, "Claude Code's system prompt")


def test_the_listed_skills_and_body_size_of_an_agent_come_from_the_list():
    assert parts.agent_skills("worker", INVENTED) == ["obsidian"]
    assert parts.agent_body_chars("worker", INVENTED) == 1000
    assert parts.agent_skills("nobody", INVENTED) == []
    assert parts.agent_body_chars("nobody", INVENTED) == 0
    assert parts.agent_skills("compass:worker", INVENTED) == ["obsidian"]


# ----- rules

@pytest.mark.parametrize("path", [
    "/work/proj/.claude/rules/house-rules.md",
    "C:\\work\\proj\\.claude\\rules\\house-rules.md",
    ".claude/rules/house-rules.md",
])
@pytest.mark.parametrize("how", ["instructions", "nested_memory"])
def test_a_shipped_rule_under_the_rules_folder_is_compass_text(path, how):
    assert label("rule_file", path, how=how) == (
        parts.GROUP_COMPASS, "rule house-rules")


def test_a_rule_with_a_shipped_name_outside_the_rules_folder_is_not_compass():
    assert label("rule_file", "/work/proj/docs/house-rules.md") == (
        parts.GROUP_OTHER, "your own")
    assert label("rule_file", "/work/proj/.claude/other/house-rules.md") == (
        parts.GROUP_OTHER, "your own")


def test_a_persons_own_rule_and_claude_md_are_everything_else():
    assert label("rule_file", "/work/proj/.claude/rules/mine.md") == (
        parts.GROUP_OTHER, "your own")
    assert label("rule_file", "/work/proj/CLAUDE.md") == (
        parts.GROUP_OTHER, "your own")
    assert label("rule_file", "/work/user/.claude/CLAUDE.md") == (
        parts.GROUP_OTHER, "your own")


def test_a_shipped_rule_of_the_real_list_is_compass_text():
    item = Item("rule_file", "/work/proj/.claude/rules/compass-pipeline.md",
                12000)
    assert parts.label(item) == (parts.GROUP_COMPASS, "rule compass-pipeline")


# ----- hook text

def test_the_text_compass_hooks_add_is_named_by_its_first_line():
    assert label("hook_text", "Compass conventions for src/app.py:") == (
        parts.GROUP_COMPASS, "hook conventions")
    assert label("hook_text", "Compass session state (after compaction)") == (
        parts.GROUP_COMPASS, "hook session state")
    assert label("hook_text", "Capture opportunity ready at x - spawn") == (
        parts.GROUP_COMPASS, "hook capture")
    assert label("hook_text", "The detached capture worker for x could") == (
        parts.GROUP_COMPASS, "hook capture")


def test_text_a_persons_own_hook_adds_is_everything_else():
    assert label("hook_text", "Remember to run the linter") == (
        parts.GROUP_OTHER, "your own")


@pytest.mark.parametrize("first_line", [
    "Compass conventions for src/app.py:", "anything", ""])
def test_hook_success_text_is_never_labelled(first_line):
    assert label("hook_success", first_line) is None


# ----- command output

@pytest.mark.parametrize("command", [
    "python .claude/cli/compass review x",
    'python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" sync',
    "compass review x",
    "python -I .claude/cli/compass sync --apply",
    "cd /work/proj && python .claude/cli/compass sync",
    "FOO=1 python3 .claude/cli/compass sync",
    "python C:\\work\\proj\\.claude\\cli\\compass review x",
    'python "C:\\work\\proj\\.claude\\cli\\compass" review',
    "git status; python .claude/cli/compass review",
    "python .claude/cli/compass review | head -5",
    "python3.12 .claude/cli/compass review x",
    "python -X utf8 .claude/cli/compass sync",
    "python -W ignore .claude/cli/compass sync",
    "if true; then compass sync; fi",
    "(compass sync)",
    "$(compass review)",
    "timeout 60 compass review",
    "nohup python .claude/cli/compass sync",
    "{ compass sync; }",
    "cat > notes.md <<EOF\nhello\nEOF\ncompass review",
    "cat <<'EOF' | head\ntext\nEOF\ncompass sync",
])
def test_a_command_that_runs_a_listed_compass_command_is_compass_text(command):
    group, part = label("command_output", command)
    assert group == parts.GROUP_COMPASS
    assert part in ("command review", "command sync")


@pytest.mark.parametrize("command", [
    'git commit -m "fix compass review"',
    "echo compass",
    "echo compass review",
    'git commit -m "x; compass review"',
    "grep compass review notes.txt",
    'python3 "$CLAUDE_PLUGIN_ROOT/cli/compass"',
    "python -c 'import x' .claude/cli/compass review",
    "python -m compass review",
    "cat > notes.md <<EOF\ncompass review\nEOF",
    "cat > notes.md << 'EOF'\ncompass review\nEOF",
    "cat <<-EOF\n  python .claude/cli/compass sync\nEOF",
    "cat .claude/cli/compass review",
    "python tools/compass review",
    "ls",
    "",
])
def test_any_other_command_is_not_compass_text(command):
    assert label("command_output", command) == (
        parts.GROUP_OTHER, "tool results")


def test_a_subcommand_outside_the_list_is_your_own():
    assert label("command_output", "python .claude/cli/compass nonsense") == (
        parts.GROUP_OTHER, parts.OWN)
    assert label("command_output", "compass nonsense", agent="worker") == (
        parts.GROUP_OTHER, parts.OWN)


def test_a_command_line_names_the_compass_command_it_runs():
    assert parts.compass_command("cd x && python .claude/cli/compass sync") \
        == "sync"
    assert parts.compass_command("echo compass review") == ""


def test_the_real_list_names_review_as_a_compass_command():
    item = Item("command_output", "python .claude/cli/compass review x", 5)
    assert parts.label(item) == (parts.GROUP_COMPASS, "command review")


# ----- work inside agents and the rest

# Text with no Compass name is named by its kind, in plain words.
PLAIN_PARTS = [
    ("tool result", "tool results"),
    ("file read", "file reads"),
    ("message", "your messages"),
    ("command", "your messages"),
    ("text", "the model's own output"),
    ("response", "the model's own output"),
    ("compaction summary", "the model's own output"),
    ("thinking", "the model's thinking"),
    ("tool call", "tool calls"),
    ("media", "images and files"),
]


@pytest.mark.parametrize("name,part", PLAIN_PARTS)
def test_unnamed_text_in_a_compass_agent_session_is_named_by_its_kind(name, part):
    for agent in ("worker", "capture-worker"):
        assert label("other", name, agent=agent) == (parts.GROUP_AGENTS, part)
    assert label("command_output", "ls", agent="worker") == (
        parts.GROUP_AGENTS, "tool results")


@pytest.mark.parametrize("name,part", PLAIN_PARTS)
def test_unnamed_text_outside_a_compass_agent_session_is_named_by_its_kind(name, part):
    assert label("other", name) == (parts.GROUP_OTHER, part)
    assert label("other", name, agent="general-purpose") == (
        parts.GROUP_OTHER, part)


@pytest.mark.parametrize("name,part", [
    ("file", "file reads"),
    ("edited_text_file", "file reads"),
    ("compact_file_reference", "file reads"),
    ("queued_command", "your messages"),
    ("diagnostics", "tool results"),
])
def test_attachments_that_carry_work_are_named_by_what_they_hold(name, part):
    assert label("other", name) == (parts.GROUP_OTHER, part)
    assert label("other", name, agent="worker") == (parts.GROUP_AGENTS, part)


def test_text_the_host_supplies_is_everything_else_in_any_session():
    prompt = "Claude Code's system prompt"
    assert label("other", "system prompt", how="host", agent="worker") == (
        parts.GROUP_OTHER, prompt)
    assert label("other", "system prompt", how="host") == (
        parts.GROUP_OTHER, prompt)
    assert label("other", "tool definitions", how="host") == (
        parts.GROUP_OTHER, "tool definitions")
    for name in ("instructions", "listing", "invoked skills", "date_change"):
        assert label("other", name, how="host", agent="worker") == (
            parts.GROUP_OTHER, "Claude Code notices")


def test_a_name_that_is_a_kind_of_work_stays_work_when_the_host_marks_it():
    assert label("other", "tool result", how="host") == (
        parts.GROUP_OTHER, "tool results")


def test_an_unknown_kind_is_treated_as_other_text():
    assert label("something_new", "x") == (parts.GROUP_OTHER, parts.OTHER)
    assert label("something_new", "x", agent="worker") == (
        parts.GROUP_AGENTS, parts.OTHER)
    assert label("other", "something_new") == (parts.GROUP_OTHER, parts.OTHER)


def test_the_plain_part_names_are_constants_of_the_module():
    assert parts.TOOL_RESULTS == "tool results"
    assert parts.FILE_READS == "file reads"
    assert parts.YOUR_MESSAGES == "your messages"
    assert parts.MODEL_OUTPUT == "the model's own output"
    assert parts.MODEL_THINKING == "the model's thinking"
    assert parts.TOOL_CALLS == "tool calls"
    assert parts.MEDIA == "images and files"


def test_the_item_keeps_its_fields_in_order():
    item = Item("skill_body", "compass:build", 1000)
    assert (item.kind, item.name, item.chars, item.how, item.agent) == (
        "skill_body", "compass:build", 1000, "", "")


# ----- the shipped file

def test_a_file_changed_at_the_same_time_stamp_is_read_again(tmp_path):
    path = tmp_path / "parts.json"
    stamp = 10 ** 18
    path.write_text(json.dumps(dict(INVENTED, rules=["aaaa.md"])),
                    encoding="utf-8")
    os.utime(path, ns=(stamp, stamp))
    assert parts.load_manifest(path)["rules"] == ["aaaa.md"]
    path.write_text(json.dumps(dict(INVENTED, rules=["bbbbbbbb.md"])),
                    encoding="utf-8")
    os.utime(path, ns=(stamp, stamp))
    assert parts.load_manifest(path)["rules"] == ["bbbbbbbb.md"]


def test_loading_reads_the_file_at_the_path_it_is_given(tmp_path):
    other = tmp_path / "parts.json"
    other.write_text(json.dumps(INVENTED), encoding="utf-8")
    assert parts.load_manifest(other) == INVENTED


# ----- general-purpose agents linked to the Compass skill or agent that started them

def link_of(kind, name, exact=True):
    return parts.link_to(kind, name, exact, INVENTED)


def test_a_link_to_a_shipped_skill_or_agent_names_the_part_from_the_shipped_name():
    assert parts.link_label(link_of("skill", "build")) == (
        parts.GROUP_AGENTS, "general-purpose agents started by skill build")
    assert parts.link_label(link_of("agent", "worker")) == (
        parts.GROUP_AGENTS, "general-purpose agents started by agent worker")
    assert parts.link_label(link_of("skill", "build", exact=False)) == (
        parts.GROUP_OTHER,
        "general-purpose agents started under skill build (upper bound)")


def test_a_link_takes_the_name_with_or_without_the_plugin_prefix():
    assert link_of("skill", "compass:build") == link_of("skill", "build")
    assert link_of("agent", "compass:worker") == link_of("agent", "worker")


def test_a_name_that_is_not_shipped_gives_no_link():
    assert link_of("skill", "my-notes") is None
    assert link_of("agent", "my-agent") is None
    assert link_of("skill", "worker") is None
    assert link_of("agent", "build") is None
    assert link_of("skill", "") is None
    assert link_of("tool", "build") is None


def test_the_lesson_capture_worker_is_an_agent_a_link_can_name():
    assert parts.link_label(link_of("agent", parts.CAPTURE_WORKER)) == (
        parts.GROUP_AGENTS,
        "general-purpose agents started by agent capture-worker")


def test_an_upper_bound_part_is_told_from_a_certain_one_by_its_name():
    exact = parts.link_label(link_of("skill", "build")).part
    bound = parts.link_label(link_of("skill", "build", exact=False)).part
    assert parts.is_upper_bound(bound)
    assert not parts.is_upper_bound(exact)
    assert not parts.is_upper_bound("skill build")
    assert not parts.is_upper_bound(parts.TOOL_RESULTS)


def linked(kind, name, **fields):
    return parts.label(Item(kind, name, 10, agent="general-purpose", **fields),
                       INVENTED, link_of("skill", "build"))


def test_a_link_moves_every_item_that_is_not_compass_text_to_its_part():
    moved = (parts.GROUP_AGENTS, "general-purpose agents started by skill build")
    assert linked("other", "tool result") == moved
    assert linked("other", "message") == moved
    assert linked("other", "response") == moved
    assert linked("other", "system prompt", how="host") == moved
    assert linked("other", "tool definitions", how="host") == moved
    assert linked("agent_prompt", "general-purpose", how="rest") == moved
    assert linked("command_output", "ls") == moved
    assert linked("skill_body", "my-notes") == moved


def test_a_link_leaves_compass_text_in_its_own_part():
    assert linked("command_output", "compass review x") == (
        parts.GROUP_COMPASS, "command review")
    assert linked("skill_body", "build", how="skill_call") == (
        parts.GROUP_COMPASS, "skill build")
    assert linked("skill_list_line", "obsidian") == (
        parts.GROUP_COMPASS, "skill obsidian")
    assert linked("rule_file", "/p/.claude/rules/house-rules.md",
                  how="instructions") == (parts.GROUP_COMPASS, "rule house-rules")
    assert linked("hook_text", "Compass conventions for x.py") == (
        parts.GROUP_COMPASS, "hook conventions")


def test_a_link_never_labels_text_the_model_never_saw():
    assert parts.label(Item("hook_success", "x", 5), INVENTED,
                       link_of("skill", "build")) is None


def test_an_upper_bound_link_keeps_the_work_in_everything_else():
    bound = parts.label(Item("other", "message", 10, agent="general-purpose"),
                        INVENTED, link_of("skill", "build", exact=False))
    assert bound == (
        parts.GROUP_OTHER,
        "general-purpose agents started under skill build (upper bound)")


def test_without_a_link_the_label_is_the_one_of_the_agent_alone():
    item = Item("other", "message", 10, agent="general-purpose")
    assert parts.label(item, INVENTED) == (parts.GROUP_OTHER, "your messages")
    assert parts.label(item, INVENTED, None) == (
        parts.GROUP_OTHER, "your messages")


def test_the_general_purpose_type_is_a_constant_of_the_module():
    assert parts.GENERAL_PURPOSE == "general-purpose"


def test_a_shipped_skill_or_agent_is_found_by_its_bare_or_prefixed_name():
    assert parts.shipped_skill("compass:build", INVENTED) == "build"
    assert parts.shipped_skill("/build", INVENTED) == "build"
    assert parts.shipped_skill("my-notes", INVENTED) is None
    assert parts.shipped_skill("", INVENTED) is None
    assert parts.shipped_agent("compass:worker", INVENTED) == "worker"
    assert parts.shipped_agent(parts.CAPTURE_WORKER, INVENTED) == "capture-worker"
    assert parts.shipped_agent("general-purpose", INVENTED) is None
    assert parts.shipped_agent("", INVENTED) is None
