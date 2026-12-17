"""Tests for which environment names a dispatched child receives when it runs
the researcher agent.

Adversarial themes: both research keys vanishing from a researcher child, the
keys reaching a child that runs another agent, the exception widening into
every credential name, another family's credential or an unrelated secret
riding along with the keys, a lookalike agent name or lookalike variable name
sharing the exception, the exception holding for only one model family, and a
helper called without an agent still passing the keys.

Each child is a fixture CLI that records its complete environment, so the
assertions read what a real child process would see. Both keys are sentinel
values set with monkeypatch over a cleared environment; no real key is read
and no connection is made.
"""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dispatchlib  # noqa: E402
from test_dispatch_isolation import (  # noqa: E402
    calls, dispatch_args, invoke, make_project, work_root,  # noqa: F401
)

OPENALEX_ENV = "OPENALEX_API_KEY"
SEMANTIC_ENV = "SEMANTIC_SCHOLAR_API_KEY"
OPENALEX_VALUE = "sentinel-openalex-4f9c1d7e"
SEMANTIC_VALUE = "sentinel-semantic-8b2a6e03"

FAMILIES = [
    ("deepseek", "dsh"),
    ("claude", "claude"),
    ("kimi", "kimi"),
    ("chatgpt", "codex"),
]

AGENT_FILE = "---\nname: {name}\ntools: Read, Grep\n---\n\nBody.\n"


def start_project(work_root, monkeypatch, family, cli):
    """A git project with one fixture CLI for `family`, a builder, a
    researcher and a lookalike researcher agent, and both research keys set
    in the parent process."""
    root, vault, plan, envfile, _head = make_project(
        work_root, monkeypatch, repo=True, clis=(cli,),
        routing=([family], [family]))
    agents = root / ".claude" / "agents"
    for name in ("researcher", "researcher-lite"):
        (agents / f"{name}.md").write_text(
            AGENT_FILE.format(name=name), encoding="utf-8")
    monkeypatch.setenv(OPENALEX_ENV, OPENALEX_VALUE)
    monkeypatch.setenv(SEMANTIC_ENV, SEMANTIC_VALUE)
    return root, vault, plan, envfile


def child_environment(plan, envfile, agent):
    """Dispatch `agent` and return the environment its one child recorded."""
    code, _out, err = invoke([agent, "--task", "TASK-2", "--plan", str(plan)])
    assert code == 0, err
    recorded = calls(envfile)
    assert len(recorded) == 1
    return recorded[0]["env"]


@pytest.fixture(autouse=True)
def no_real_credentials(monkeypatch):
    """No credential this machine holds can reach a recorded child."""
    for name in list(os.environ):
        upper = name.upper()
        if any(word in upper for word in ("KEY", "TOKEN", "SECRET",
                                          "PASSWORD")):
            monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize("family,cli", FAMILIES)
def test_a_researcher_child_receives_both_research_keys(
        family, cli, work_root, monkeypatch):
    """Adversarial where: the sensitive-name filter drops both keys, so a
    dispatched researcher runs keyless, or the exception holds for one model
    family only."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, family, cli)
    env = child_environment(plan, envfile, "researcher")
    assert env.get(OPENALEX_ENV) == OPENALEX_VALUE
    assert env.get(SEMANTIC_ENV) == SEMANTIC_VALUE


@pytest.mark.parametrize("family,cli", FAMILIES)
def test_a_builder_child_receives_neither_research_key(
        family, cli, work_root, monkeypatch):
    """Adversarial where: the keys pass to every dispatched child instead of
    the researcher alone."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, family, cli)
    env = child_environment(plan, envfile, "builder")
    assert OPENALEX_ENV not in env
    assert SEMANTIC_ENV not in env


def test_a_lookalike_researcher_agent_receives_neither_key(
        work_root, monkeypatch):
    """Adversarial where: the agent test is a substring match, so any agent
    whose name contains `researcher` receives the keys."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, "deepseek", "dsh")
    env = child_environment(plan, envfile, "researcher-lite")
    assert OPENALEX_ENV not in env
    assert SEMANTIC_ENV not in env


def test_a_researcher_child_still_loses_every_other_sensitive_name(
        work_root, monkeypatch):
    """Adversarial where: the exception lifts the whole sensitive-name
    filter for a researcher, so another family's credential, a token, a
    secret, a password and a third `*_API_KEY` ride along with the two
    research keys."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, "deepseek", "dsh")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "deepseek-fixture-value")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "anthropic-fixture-value")
    monkeypatch.setenv("KIMI_API_KEY", "kimi-fixture-value")
    monkeypatch.setenv("OPENAI_API_KEY", "openai-fixture-value")
    monkeypatch.setenv("CROSSREF_API_KEY", "third-key-fixture-value")
    monkeypatch.setenv("GITHUB_TOKEN", "token-fixture-value")
    monkeypatch.setenv("SOMETHING_SECRET", "secret-fixture-value")
    monkeypatch.setenv("DB_PASSWORD", "password-fixture-value")
    env = child_environment(plan, envfile, "researcher")
    assert env.get(OPENALEX_ENV) == OPENALEX_VALUE
    assert env.get(SEMANTIC_ENV) == SEMANTIC_VALUE
    assert env.get("DEEPSEEK_API_KEY") == "deepseek-fixture-value"
    for name in ("ANTHROPIC_API_KEY", "KIMI_API_KEY", "OPENAI_API_KEY",
                 "CROSSREF_API_KEY", "GITHUB_TOKEN", "SOMETHING_SECRET",
                 "DB_PASSWORD"):
        assert name not in env, name


@pytest.mark.parametrize("name", [
    "OPENALEX_API_KEY_2",
    "MY_OPENALEX_API_KEY",
    "OPENALEX_KEY",
    "SEMANTIC_SCHOLAR_API_KEY_OLD",
    "SEMANTIC_SCHOLAR_KEY",
    "COMPASS_SEMANTIC_SCHOLAR_API_KEY",
])
def test_a_lookalike_variable_name_is_still_dropped_for_a_researcher(
        name, work_root, monkeypatch):
    """Adversarial where: the exception matches names by prefix, suffix or
    substring, so a variable that merely resembles a research key passes."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, "deepseek", "dsh")
    monkeypatch.setenv(name, "lookalike-fixture-value")
    env = child_environment(plan, envfile, "researcher")
    assert name not in env
    assert env.get(OPENALEX_ENV) == OPENALEX_VALUE
    assert env.get(SEMANTIC_ENV) == SEMANTIC_VALUE


def test_a_researcher_child_gets_no_key_variable_when_the_parent_has_none(
        work_root, monkeypatch):
    """Adversarial where: the exception adds the two names to the child with
    an empty value when the parent never set them."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, "deepseek", "dsh")
    monkeypatch.delenv(OPENALEX_ENV)
    monkeypatch.delenv(SEMANTIC_ENV)
    env = child_environment(plan, envfile, "researcher")
    assert OPENALEX_ENV not in env
    assert SEMANTIC_ENV not in env


def test_a_researcher_child_receives_only_the_key_that_is_set(
        work_root, monkeypatch):
    """Adversarial where: the exception passes both names as a pair, so one
    set key brings a blank or copied second key with it."""
    _root, _vault, plan, envfile = start_project(
        work_root, monkeypatch, "deepseek", "dsh")
    monkeypatch.delenv(SEMANTIC_ENV)
    env = child_environment(plan, envfile, "researcher")
    assert env.get(OPENALEX_ENV) == OPENALEX_VALUE
    assert SEMANTIC_ENV not in env


@pytest.mark.parametrize("family", ["deepseek", "claude", "kimi", "chatgpt"])
def test_the_environment_helper_called_without_an_agent_drops_both_keys(
        family):
    """Adversarial where: the exception is applied inside the helper
    unconditionally, so any caller that names no agent passes both keys."""
    base = {
        "PATH": "/fixture/bin",
        OPENALEX_ENV: OPENALEX_VALUE,
        SEMANTIC_ENV: SEMANTIC_VALUE,
    }
    env = dispatchlib.build_environment(family, base)
    assert OPENALEX_ENV not in env
    assert SEMANTIC_ENV not in env
    assert env["PATH"] == "/fixture/bin"
