"""The `compass-usage` skill: its frontmatter, the commands its text tells the
agent to run, and the `compass usage tokens` and `compass usage trial` views
those commands name. The description loads into every session's skill list, so
its size is held down.

Adversarial themes: a command line the person or the agent cannot run as
written, a path form that works in only one kind of install, and a change to the
reading command made while adding to the skill."""

import io
import os
import re
import shlex
import sys
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import sessionslib  # noqa: E402
from commands import usage as usage_cmd  # noqa: E402
from compassapi import parts  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[2]
SKILL = PLUGIN / "skills" / "compass-usage" / "SKILL.md"
DESCRIPTION_LIMIT = 100
FENCE = re.compile(r"```[a-z]*\n(.*?)```", re.DOTALL)
CLI_WORD = re.compile(r'(?:^|\s)(?:\S*/)?compass"?\s+([a-z][a-z-]*)(.*)$')
PLUGIN_FORM = 'python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" '
COPIED_FORM = "python3 .claude/cli/compass "
TRIAL_ACTIONS = ("new", "add", "next", "done", "show")
TRIAL_SYNOPSIS = "usage: compass usage trial"


def read_skill():
    return SKILL.read_text(encoding="utf-8")


def read_frontmatter():
    block = re.match(r"^---\n(.*?)\n---\n", read_skill(), re.DOTALL)
    assert block, "the skill has no frontmatter"
    data = {}
    for line in block.group(1).splitlines():
        key, _, value = line.partition(":")
        data[key.strip()] = value.strip().strip('"')
    return data


@pytest.fixture(scope="module")
def text():
    return read_skill()


def body_of(text):
    return text.split("\n---\n", 1)[1]


def compass_lines(text):
    """(command, rest of the line) of every `compass <command>` line inside a
    fenced block of the skill."""
    found = []
    for block in FENCE.findall(body_of(text)):
        for line in block.splitlines():
            match = CLI_WORD.search(line)
            if match:
                found.append((match.group(1), match.group(2).strip()))
    return found


def command_lines(text, words):
    """Every line of a fenced block that holds `words`, with backslash
    continuations joined."""
    return [line.strip()
            for block in FENCE.findall(body_of(text))
            for line in re.sub(r"\\\n\s*", " ", block).splitlines()
            if words in line]


def trial_arguments(line):
    """The arguments a fenced line gives `usage trial`, with each `<...>`
    placeholder as a value, optional brackets taken off and a trailing shell
    comment dropped."""
    rest = line.split("usage trial", 1)[1]
    rest = re.sub(r"<[^<>]*>", "x", rest)
    rest = re.sub(r"(?<!\S)\[|\](?!\S)", "", rest)
    return shlex.split(rest, comments=True)


# ----- frontmatter

def test_the_frontmatter_names_the_skill_and_its_one_tool():
    """Adversarial where: the skill takes `worth` and its argument hint does
    not offer it, or the edit renames the skill or widens its tools."""
    front = read_frontmatter()
    assert front["name"] == "compass-usage"
    assert front["allowed-tools"] == "[Bash]"
    assert front["argument-hint"] == "[days | worth]"
    assert front["when_to_use"].strip()


def test_the_description_is_one_short_sentence():
    """Adversarial where: the description grows to cover the trial, and every
    session loads the longer line."""
    description = read_frontmatter()["description"].strip()
    assert 0 < len(description) <= DESCRIPTION_LIMIT, description
    assert description.count(". ") == 0 and description.count("\n") == 0
    assert description.endswith(".")


def test_the_plugin_manifest_lists_the_compass_usage_skill():
    assert "compass-usage" in parts.load_manifest()["skills"]


# ----- the commands it runs

def test_the_reading_runs_the_same_command_in_both_path_forms(text):
    """Adversarial where: the trial guide is added and the reading command
    loses `--days 7` or `--page`, loses a path form, or gains a second
    `usage tokens` command."""
    assert sorted(command_lines(text, "usage tokens")) == sorted(
        form + "usage tokens --days 7 --page"
        for form in (PLUGIN_FORM, COPIED_FORM))


def test_every_compass_command_in_the_skill_is_one_the_cli_dispatches(text):
    found = compass_lines(text)
    assert found
    for command, _ in found:
        assert command in maincli.VALID_COMMANDS, command


def test_every_flag_of_a_usage_tokens_line_is_in_the_tokens_help(text):
    """Adversarial where: a `usage tokens` line carries a flag the view does
    not take. `--help` prints the help whatever else the line holds, so the
    flags are read against the synopsis."""
    synopsis = usage_cmd.USAGE.split("\n\n", 1)[0]
    accepted = set(re.findall(r"--[a-z][a-z-]*", synopsis))
    lines = command_lines(text, "usage tokens")
    assert lines
    for line in lines:
        flags = set(re.findall(r"--[a-z][a-z-]*", line))
        assert flags <= accepted, (line, sorted(flags - accepted))


# ----- the trial commands

def test_the_guide_gives_every_trial_step_in_both_path_forms(text):
    """Adversarial where: the guide leaves out a step of the loop, shows the
    comparison without its page, writes a bare `compass` that is not on the
    path, or covers only one kind of install."""
    lines = command_lines(text, "usage trial")
    assert lines, "the skill has no `usage trial` command line"
    unrunnable = [line for line in lines
                  if not line.startswith((PLUGIN_FORM + "usage trial ",
                                          COPIED_FORM + "usage trial "))]
    assert unrunnable == []
    for form in (PLUGIN_FORM, COPIED_FORM):
        given = [trial_arguments(line) for line in lines
                 if line.startswith(form)]
        actions = {arguments[0] for arguments in given if arguments}
        assert actions >= set(TRIAL_ACTIONS), (
            form, sorted(set(TRIAL_ACTIONS) - actions))
        assert any(arguments[0] == "show" and "--page" in arguments
                   for arguments in given if arguments), form


def test_every_trial_command_in_the_skill_is_one_usage_accepts(
        text, tmp_path, monkeypatch):
    """Adversarial where: a line names an action or a flag `usage.py` does not
    take, leaves out a flag `add` needs, or leaves a test command of several
    words unquoted. Each line runs in a folder with no trial, where a line the
    view takes ends without printing its synopsis; inline mentions are held to
    the same actions."""
    lines = command_lines(text, "usage trial")
    assert lines, "the skill has no `usage trial` command line"
    monkeypatch.setattr(sessionslib, "project_key", lambda path: "k")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    monkeypatch.delenv("CLAUDE_PROJECT_DIR", raising=False)
    refused = []
    for number, line in enumerate(lines):
        folder = tmp_path / str(number)
        (folder / "project").mkdir(parents=True)
        monkeypatch.chdir(folder / "project")
        monkeypatch.setenv("COMPASS_HOME", str(folder / "home"))
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(folder / "config"))
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            usage_cmd.run(["trial", *trial_arguments(line)])
        if TRIAL_SYNOPSIS in err.getvalue():
            refused.append((line, err.getvalue().splitlines()[0]))
    assert refused == []
    spans = re.findall(r"`([^`\n]+)`", FENCE.sub("", body_of(text)))
    named = [match.group(1) for match in (
        re.search(r"(?:^|usage )trial ([a-z][a-z-]*)", span)
        for span in spans) if match]
    assert [action for action in named if action not in TRIAL_ACTIONS] == []


# ----- the skill text

def test_the_skill_text_has_no_dash_characters():
    """Adversarial where: the added guide brings in a long dash."""
    text = read_skill()
    assert "\u2014" not in text and "\u2013" not in text
