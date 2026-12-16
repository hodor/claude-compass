"""Tests for `dispatchlib`, the headless launcher behind `compass dispatch`.

Adversarial themes: an argv shape that drifts from the published one for a
family, the prompt split into several arguments, an `inherit` model passed to
a CLI as a model name, a failing child whose coded failure is read as success
or as no code at all, a codex usage-limit line with a curly apostrophe
slipping past, a dispatcher argument error handed to another model, a child
that inherits an open stdin, a timeout recorded as a plain failure, a route
row missing one of the recorded fields or holding more, the report holding an
earlier attempt's message, and any of the readers raising on a corrupt file.

The interface pinned here: `build_argv(family, model, prompt, launch, tools)`,
`classify(returncode, stdout, stderr, timed_out)` returning
`(outcome, failure)`, `load_config` and `timeout_seconds`, `agent_tools`,
`final_message`, `write_report` plus `report_relpath`, `append_route_row`
plus `read_route_rows`, `run(...)` returning the attempts and the report, and
`probe()` returning one row per family.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dispatchlib  # noqa: E402
import routinglib  # noqa: E402

PLAN = """---
title: "Fixture plan"
type: plan
status: active
summary: "fixture"
tags: [x]
---

# Fixture plan

## Wave 1

- [ ] TASK-1: a small thing - complexity: S, depends_on: none, files: [a.py]
- [ ] TASK-2: a medium thing - complexity: M, depends_on: none, files: [b.py]
- [ ] TASK-3: a large thing - complexity: L, depends_on: none, files: [c.py]
"""

ROUTE_KEYS = {
    "dispatch_id", "ts", "agent", "task", "family", "model", "attempt",
    "outcome", "failure", "report",
}

# The real git, resolved before a test replaces PATH with its fixture bin.
GIT = shutil.which("git") or "git"

# The fixture CLI body. Behavior is environment driven so one body serves
# every scenario: COMPASS_STUB_<FAMILY>_<SETTING> wins over
# COMPASS_STUB_<SETTING>, and the
# family is the body file's second name segment.
STUB_BODY = '''import json
import os
import sys
import time

FAMILY = os.path.basename(__file__).split("_")[1]
PREFIX = "COMPASS_STUB_" + FAMILY.upper() + "_"


def setting(name):
    value = os.environ.get(PREFIX + name)
    if value is None:
        value = os.environ.get("COMPASS_STUB_" + name)
    return value


def record():
    marker = os.environ.get("COMPASS_STUB_MARKER")
    if not marker:
        return
    try:
        stdin_data = sys.stdin.read()
    except Exception:
        stdin_data = "<unreadable>"
    with open(marker, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({
            "family": FAMILY,
            "argv": sys.argv[1:],
            "cwd": os.getcwd(),
            "stdin": stdin_data,
        }) + "\\n")


record()
sleep = setting("SLEEP")
if sleep:
    time.sleep(float(sleep))
stdout_text = setting("STDOUT") or ""
if stdout_text:
    sys.stdout.write(stdout_text)
stderr_text = setting("STDERR") or ""
if stderr_text:
    sys.stderr.write(stderr_text)
sys.exit(int(setting("EXIT") or "0"))
'''


# ---------------------------------------------------------------------------
# Fixtures and helpers
# ---------------------------------------------------------------------------


def set_env(test_case, name, value):
    old = os.environ.get(name)
    os.environ[name] = value
    test_case.addCleanup(
        lambda: os.environ.__setitem__(name, old) if old is not None
        else os.environ.pop(name, None))


def with_env(test_case, name, value):
    set_env(test_case, name, value)


def tree_root(test_case, prefix):
    """A temp directory created with mode 0777, so a project tree can be
    nested under it on every machine."""
    root = Path(tempfile.gettempdir()) / f"{prefix}-{uuid.uuid4().hex}"
    root.mkdir()
    test_case.addCleanup(shutil.rmtree, root, True)
    return root


def init_repo(root):
    """Make `root` a git repository with one commit, so every run has a
    worktree to give its child. A dispatch refuses a project outside git."""
    commands = (
        ("init", "-q"),
        ("config", "user.email", "fixture@example.invalid"),
        ("config", "user.name", "Fixture"),
        ("add", "-A"),
        ("commit", "-q", "-m", "initial"),
    )
    for args in commands:
        proc = subprocess.run(
            [GIT, "-C", str(root), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        assert proc.returncode == 0, (args, proc.stderr)


def make_bin(test_case, *families):
    """A bin directory holding one fixture CLI per requested family."""
    root = tree_root(test_case, "dispatch-bin")
    for family in families:
        body = root / f"stub_{family}_body.py"
        body.write_text(STUB_BODY, encoding="utf-8")
        if os.name == "nt":
            launcher = root / f"{family}.bat"
            launcher.write_text(
                '@echo off\r\n"' + sys.executable + '" "' + str(body)
                + '" %*\r\n', encoding="utf-8")
        else:
            launcher = root / family
            launcher.write_text(
                '#!/bin/sh\nexec "' + sys.executable + '" "' + str(body)
                + '" "$@"\n', encoding="utf-8")
            launcher.chmod(0o755)
    return root


def clear_model_env(test_case):
    saved = {key: value for key, value in os.environ.items()
             if key.startswith(("COMPASS_MODEL_", "COMPASS_EFFORT_"))}
    for key in saved:
        os.environ.pop(key)

    def restore():
        for key in [key for key in os.environ
                    if key.startswith(("COMPASS_MODEL_", "COMPASS_EFFORT_"))]:
            os.environ.pop(key)
        os.environ.update(saved)

    test_case.addCleanup(restore)


def clear_stub_env(test_case):
    saved = {key: value for key, value in os.environ.items()
             if key.startswith("COMPASS_STUB_")}
    for key in saved:
        os.environ.pop(key)

    def restore():
        for key in [key for key in os.environ if key.startswith("COMPASS_STUB_")]:
            os.environ.pop(key)
        os.environ.update(saved)

    test_case.addCleanup(restore)


def add_git_shim(bin_dir):
    """Put the real git on the fixture PATH, which otherwise holds only the
    fixture CLIs, so the dispatcher can create its own worktree."""
    found = GIT
    if not found or found == "git":
        return
    if os.name == "nt":
        launcher = bin_dir / "git.bat"
        launcher.write_text(
            '@echo off\r\n"' + found + '" %*\r\n', encoding="utf-8")
    else:
        launcher = bin_dir / "git"
        launcher.write_text(
            '#!/bin/sh\nexec "' + found + '" "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)


def make_project(test_case, clis=("dsh", "claude"), tools="Read, Write, Edit"):
    """A temp git project with one commit, a plan, a fixture CLI per family
    on PATH, an empty harness home, and no ambient model overrides. Every
    run takes a worktree of this repository, so the project must be one."""
    root = tree_root(test_case, "dispatch-project")
    vault = root / ".compass"
    (vault / "meta").mkdir(parents=True)
    (vault / "plans").mkdir()
    plan = vault / "plans" / "PLAN-001-fixture.md"
    plan.write_text(PLAN, encoding="utf-8")
    if tools is not None:
        agents = root / ".claude" / "agents"
        agents.mkdir(parents=True)
        (agents / "builder.md").write_text(
            "---\nname: builder\ntools: " + tools + "\n---\n\nBuilder body.\n",
            encoding="utf-8")
    init_repo(root)
    bin_dir = make_bin(test_case, *clis)
    add_git_shim(bin_dir)
    set_env(test_case, "CLAUDE_PROJECT_DIR", str(root))
    set_env(test_case, "DSH_HOME", str(root / "harness-home-without-entry"))
    set_env(test_case, "PATH", str(bin_dir))
    set_env(test_case, "PATHEXT", ".COM;.EXE;.BAT;.CMD")
    clear_model_env(test_case)
    clear_stub_env(test_case)
    return root, vault, plan, bin_dir


def marker_rows(path):
    """Every invocation the fixture CLIs recorded."""
    if not Path(path).is_file():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8")
            .splitlines() if line.strip()]


def route_rows(vault):
    return dispatchlib.read_route_rows(vault)


def config(timeout=30):
    return {"timeout_seconds": timeout}


# ---------------------------------------------------------------------------
# build_argv: one shape per family
# ---------------------------------------------------------------------------


class BuildArgvTests(unittest.TestCase):
    PROMPT = "Run Compass task TASK-1 as the builder agent."

    def test_each_family_gets_its_published_argv_shape(self):
        """Adversarial where: a family's flags drift from the published
        shape, so a live CLI rejects the run or runs under another model."""
        self.assertEqual(
            dispatchlib.build_argv("deepseek", "deepseek-flash", self.PROMPT,
                                   launch=["dsh"]),
            ["dsh", "--profile", "headless", self.PROMPT])
        self.assertEqual(
            dispatchlib.build_argv("claude", "sonnet", self.PROMPT,
                                   launch=["claude"], tools="Read, Write"),
            ["claude", "-p", self.PROMPT, "--output-format", "json",
             "--strict-mcp-config", "--model", "sonnet",
             "--allowedTools", "Read, Write"])
        self.assertEqual(
            dispatchlib.build_argv("kimi", "kimi-for-coding", self.PROMPT,
                                   launch=["kimi"]),
            ["kimi", "-p", self.PROMPT, "--output-format", "stream-json",
             "--model", "kimi-for-coding"])
        self.assertEqual(
            dispatchlib.build_argv("chatgpt", "gpt-6-astra", self.PROMPT,
                                   launch=["codex"]),
            ["codex", "exec", "--json", "-s", "workspace-write",
             "-m", "gpt-6-astra", self.PROMPT])

    def test_the_prompt_is_exactly_one_argument_on_every_family(self):
        """Adversarial where: the prompt is split on whitespace or passed
        through the shell, so a child receives only its first word."""
        prompt = "Run task TASK-1 and read the plan before writing anything."
        for family, launch in (("deepseek", ["dsh"]), ("claude", ["claude"]),
                               ("gemini", ["gemini"]),
                               ("kimi", ["kimi"]), ("chatgpt", ["codex"])):
            with self.subTest(family=family):
                argv = dispatchlib.build_argv(
                    family, "sonnet", prompt, launch=launch)
                self.assertEqual(argv.count(prompt), 1)
                self.assertIn(prompt, argv)

    def test_an_inherit_model_omits_the_model_flag(self):
        """Adversarial where: the word `inherit` is passed as a model name,
        which no CLI accepts, so a family the model policy does not name can
        never run."""
        self.assertNotIn("--model", dispatchlib.build_argv(
            "claude", "inherit", self.PROMPT, launch=["claude"]))
        self.assertNotIn("--model", dispatchlib.build_argv(
            "kimi", "inherit", self.PROMPT, launch=["kimi"]))
        self.assertNotIn("-m", dispatchlib.build_argv(
            "chatgpt", "inherit", self.PROMPT, launch=["codex"]))
        self.assertNotIn("inherit", dispatchlib.build_argv(
            "deepseek", "inherit", self.PROMPT, launch=["dsh"]))

    def test_the_deepseek_prefix_can_be_the_node_harness_entry(self):
        """Adversarial where: the harness-home route loses its `node <entry
        script>` prefix and the dispatcher tries to execute the script
        itself."""
        entry = r"C:\harness\profiles\node_modules\@deepseek-ai\dsh\lib\bin.js"
        argv = dispatchlib.build_argv(
            "deepseek", "deepseek-flash", self.PROMPT,
            launch=["node", entry])
        self.assertEqual(argv[:3], ["node", entry, "--profile"])
        self.assertEqual(argv[3:], ["headless", self.PROMPT])

    def test_a_bad_argv_is_a_dispatcher_error_not_a_model_failure(self):
        """Adversarial where: an unknown family, an unrunnable family, an
        empty prompt, a multi-line prompt or a non-string tools value is
        passed to the child instead of stopping the dispatch as our bug."""
        cases = {
            "unknown family": dict(
                family="unknown-family", prompt=self.PROMPT,
                launch=["unknown-family"]),
            "unrunnable family": dict(
                family="kimi", prompt=self.PROMPT, launch=[]),
            "empty prompt": dict(
                family="kimi", prompt="", launch=["kimi"]),
            "blank prompt": dict(
                family="kimi", prompt="   ", launch=["kimi"]),
            "multi-line prompt": dict(
                family="kimi", prompt="one\ntwo", launch=["kimi"]),
            "non-string prompt": dict(
                family="kimi", prompt=None, launch=["kimi"]),
            "non-string tools": dict(
                family="claude", prompt=self.PROMPT, launch=["claude"],
                tools=object()),
            "malformed launch": dict(
                family="claude", prompt=self.PROMPT, launch=["claude", ""]),
        }
        for name, kwargs in cases.items():
            with self.subTest(name=name):
                prompt = kwargs.pop("prompt")
                family = kwargs.pop("family")
                with self.assertRaises(dispatchlib.DispatcherError):
                    dispatchlib.build_argv(family, "m", prompt, **kwargs)

    def test_the_launch_command_is_resolved_when_none_is_given(self):
        """Adversarial where: a caller that passes no launch prefix by hand
        gets an argv without its command, or a missing family raises
        something other than a dispatcher error."""
        self.assertEqual(
            dispatchlib.build_argv(
                "deepseek", "m", self.PROMPT, which=lambda name: "/bin/dsh"),
            ["dsh", "--profile", "headless", self.PROMPT])
        with self.assertRaises(dispatchlib.DispatcherError):
            dispatchlib.build_argv(
                "kimi", "m", self.PROMPT, which=lambda name: None)


# ---------------------------------------------------------------------------
# classify: failure is a code
# ---------------------------------------------------------------------------


class ClassifyTests(unittest.TestCase):
    def test_exit_zero_is_success_with_no_failure_code(self):
        """Adversarial where: a clean run carries a failure code, so the
        route log reads a success as a failure."""
        self.assertEqual(dispatchlib.classify(0, "done", ""),
                         (dispatchlib.OUTCOME_OK, None))

    def test_every_dsh_terminal_code_hands_the_task_on(self):
        """Adversarial where: one dsh terminal code is missed, so an
        exhausted or refused family stalls the walk."""
        codes = ("QUOTA", "AUTH", "MISSING_CREDENTIAL", "INVALID_CREDENTIAL",
                 "NO_ADAPTER", "CONTEXT_WINDOW_EXCEEDED")
        for code in codes:
            with self.subTest(code=code):
                stderr = f"dsh: {code}: something the message says"
                self.assertEqual(
                    dispatchlib.classify(1, "", stderr),
                    (dispatchlib.OUTCOME_FAILED, code))

    def test_a_non_terminal_dsh_code_still_hands_the_task_on(self):
        """Adversarial where: a code dsh retried in process (RATE_LIMIT,
        SERVER, TIMEOUT) is dropped from the record, so the reader cannot
        see why the family failed."""
        for code in ("RATE_LIMIT", "SERVER", "TIMEOUT", "TRANSPORT"):
            with self.subTest(code=code):
                self.assertEqual(
                    dispatchlib.classify(1, "", f"dsh: {code}: gave up"),
                    (dispatchlib.OUTCOME_FAILED, code))

    def test_the_dsh_code_line_is_read_from_stdout_too(self):
        """Adversarial where: a CLI build that writes its failure line to
        stdout loses the code."""
        self.assertEqual(
            dispatchlib.classify(1, "dsh: NO_ADAPTER: no route", ""),
            (dispatchlib.OUTCOME_FAILED, "NO_ADAPTER"))

    def test_the_codex_usage_limit_line_hands_the_task_on(self):
        """Adversarial where: the line uses a curly apostrophe, or the line
        is read as a plain failure without the quota code."""
        straight = ("ERROR: You've hit your usage limit. Visit the usage page "
                    "to purchase more credits.")
        curly = ("ERROR: You\u2019ve hit your usage limit. Visit the usage "
                 "page to purchase more credits.")
        for name, text in (("straight", straight), ("curly", curly)):
            with self.subTest(name=name):
                self.assertEqual(
                    dispatchlib.classify(1, text, ""),
                    (dispatchlib.OUTCOME_FAILED, "usage_limit_exceeded"))
                self.assertEqual(
                    dispatchlib.classify(1, "", text),
                    (dispatchlib.OUTCOME_FAILED, "usage_limit_exceeded"))

    def test_the_codex_error_info_field_hands_the_task_on(self):
        """Adversarial where: codex's quota code lives only in the run
        record's `codex_error_info` field and the printed line is absent."""
        stdout = json.dumps({"type": "task_complete", "error": {
            "message": "quota", "codex_error_info": "usage_limit_exceeded"}})
        self.assertEqual(
            dispatchlib.classify(1, stdout, ""),
            (dispatchlib.OUTCOME_FAILED, "usage_limit_exceeded"))

    def test_every_kimi_error_title_hands_the_task_on(self):
        """Adversarial where: one Kimi title is missed, so a family that
        needs a login stalls the pipeline."""
        for title in ("Login required", "No model configured",
                      "Provider rate limit", "Provider authentication error"):
            with self.subTest(title=title):
                stderr = f"error: failed to run prompt: {title}. See log: x"
                self.assertEqual(
                    dispatchlib.classify(1, "", stderr),
                    (dispatchlib.OUTCOME_FAILED, title))

    def test_exit_two_is_a_dispatcher_bug(self):
        """Adversarial where: our own argument error is handed to another
        model, hiding the bug, or is recorded as a model failure."""
        self.assertEqual(dispatchlib.classify(2, "", "unexpected argument"),
                         (dispatchlib.OUTCOME_DISPATCHER,
                          dispatchlib.FAILURE_DISPATCHER))

    def test_an_unmarked_nonzero_exit_is_still_a_failure(self):
        """Adversarial where: a child that fails without one of the known
        markers is recorded as success and its empty output becomes the
        report."""
        self.assertEqual(dispatchlib.classify(1, "", "boom"),
                         (dispatchlib.OUTCOME_FAILED,
                          dispatchlib.FAILURE_EXIT))
        self.assertEqual(dispatchlib.classify(127, "", ""),
                         (dispatchlib.OUTCOME_FAILED,
                          dispatchlib.FAILURE_EXIT))

    def test_a_timeout_wins_over_the_exit_code(self):
        """Adversarial where: a killed child's missing exit code reads as a
        plain failure, hiding that the family hung."""
        self.assertEqual(dispatchlib.classify(None, "", "", timed_out=True),
                         (dispatchlib.OUTCOME_TIMEOUT,
                          dispatchlib.FAILURE_TIMEOUT))


# ---------------------------------------------------------------------------
# final_message, config, agent tools, report path
# ---------------------------------------------------------------------------


class FinalMessageTests(unittest.TestCase):
    def test_a_claude_result_envelope_yields_its_result_text(self):
        """Adversarial where: the report holds the whole JSON envelope
        instead of the child's answer."""
        stdout = json.dumps({"type": "result", "result": "the final answer"})
        self.assertEqual(
            dispatchlib.final_message("claude", stdout), "the final answer")

    def test_a_plain_stdout_is_the_final_message(self):
        """Adversarial where: a family that prints plain text gets an empty
        report, or the stderr noise leaks into it."""
        self.assertEqual(
            dispatchlib.final_message("deepseek", "  the answer  ", "noise"),
            "the answer")

    def test_an_empty_run_yields_an_empty_message(self):
        """Adversarial where: a failed child's absent output crashes the
        report writer or invents text."""
        for family in ("deepseek", "claude", "kimi", "gemini", "chatgpt"):
            with self.subTest(family=family):
                self.assertEqual(dispatchlib.final_message(family, "", ""), "")
                self.assertEqual(
                    dispatchlib.final_message(family, None, None), "")


class ConfigTests(unittest.TestCase):
    def test_the_shipped_default_timeout_applies_with_no_file(self):
        """Adversarial where: a project with no dispatch config has no
        timeout at all, so a hung child blocks the dispatch forever."""
        root = tree_root(self, "dispatch-config")
        (root / ".compass" / "meta").mkdir(parents=True)
        config = dispatchlib.load_config(root / ".compass")
        self.assertEqual(config["timeout_seconds"],
                         dispatchlib.DEFAULT_CONFIG["timeout_seconds"])
        self.assertGreater(dispatchlib.timeout_seconds(config), 0)

    def test_a_project_file_overrides_the_timeout(self):
        """Adversarial where: the project's own timeout is ignored in favor
        of the shipped one."""
        root = tree_root(self, "dispatch-config")
        meta = root / ".compass" / "meta"
        meta.mkdir(parents=True)
        (meta / "dispatch.json").write_text(
            '{"timeout_seconds": 7}', encoding="utf-8")
        config = dispatchlib.load_config(root / ".compass")
        self.assertEqual(config["timeout_seconds"], 7)
        self.assertEqual(dispatchlib.timeout_seconds(config), 7.0)

    def test_a_partial_or_corrupt_file_falls_back_without_raising(self):
        """Adversarial where: a corrupt config crashes the dispatch or
        leaves the timeout unset, and one bad field takes the others down."""
        root = tree_root(self, "dispatch-config")
        meta = root / ".compass" / "meta"
        meta.mkdir(parents=True)
        path = meta / "dispatch.json"
        cases = {
            "corrupt": b"\xff\xfe not json",
            "array": b"[1, 2]",
            "null": b"null",
            "partial": b'{"other": 1}',
        }
        for name, raw in cases.items():
            with self.subTest(name=name):
                path.write_bytes(raw)
                config = dispatchlib.load_config(root / ".compass")
                self.assertEqual(
                    config["timeout_seconds"],
                    dispatchlib.DEFAULT_CONFIG["timeout_seconds"])

    def test_an_unusable_timeout_reads_as_the_default(self):
        """Adversarial where: a zero, negative, boolean or string timeout is
        passed to the child, which would never be killed or would fail to
        start."""
        rows = {
            "zero": 0, "negative": -5, "boolean": True,
            "string": "30", "null": None, "list": [1],
        }
        for name, value in rows.items():
            with self.subTest(name=name):
                self.assertEqual(
                    dispatchlib.timeout_seconds({"timeout_seconds": value}),
                    float(dispatchlib.DEFAULT_CONFIG["timeout_seconds"]))
        self.assertEqual(dispatchlib.timeout_seconds(None), 1800.0)


class AgentToolsTests(unittest.TestCase):
    def test_the_installed_definition_supplies_the_tools_line(self):
        """Adversarial where: Claude is handed no `--allowedTools`, so the
        child loses the agent's tool list."""
        root, _vault, _plan, _bin = make_project(self)
        self.assertEqual(dispatchlib.agent_tools("builder", root),
                         "Read, Write, Edit")

    def test_a_tools_mention_in_the_body_is_not_the_frontmatter_line(self):
        """Adversarial where: a `tools:` example in the agent's prose becomes
        the allowed-tools list."""
        root = tree_root(self, "dispatch-agent")
        agents = root / ".claude" / "agents"
        agents.mkdir(parents=True)
        (agents / "builder.md").write_text(
            "---\nname: builder\n---\n\ntools: Everything\n",
            encoding="utf-8")
        self.assertIsNone(dispatchlib.agent_tools("builder", root))

    def test_an_absent_definition_yields_no_tools(self):
        """Adversarial where: a missing agent definition invents a tool list
        or crashes the dispatch."""
        root = tree_root(self, "dispatch-agent")
        self.assertIsNone(dispatchlib.agent_tools("no-such-agent", root))
        self.assertIsNone(dispatchlib.agent_tools("", root))
        self.assertIsNone(dispatchlib.agent_tools("../builder", root))

    def test_the_shipped_templates_serve_a_checkout_without_an_install(self):
        """Adversarial where: running the dispatcher in a fresh checkout
        finds no agent definition at all, though the shipped templates hold
        one."""
        root = tree_root(self, "dispatch-agent")
        tools = dispatchlib.agent_tools("builder", root)
        self.assertIsNotNone(tools)
        self.assertIn("Read", tools)


class ReportTests(unittest.TestCase):
    def test_the_report_path_is_the_dispatch_tmp_folder(self):
        """Adversarial where: reports of two dispatches share one path, or
        a report lands outside the dispatch folder."""
        first = dispatchlib.report_relpath("d-1")
        second = dispatchlib.report_relpath("d-2")
        self.assertEqual(first, ".compass/tmp/dispatch/d-1/report.md")
        self.assertNotEqual(first, second)

    def test_the_report_holds_the_given_text(self):
        """Adversarial where: the report is empty though the child answered,
        or a stray carriage return reaches it."""
        root = tree_root(self, "dispatch-report")
        vault = root / ".compass"
        vault.mkdir()
        path = dispatchlib.write_report(vault, "d-1", "answer\r\nsecond")
        self.assertTrue(path.is_file())
        self.assertEqual(path.read_text(encoding="utf-8"),
                         "answer\nsecond")

    def test_the_dispatch_id_is_time_stamped_and_unique(self):
        """Adversarial where: two dispatches in one second share an id, so
        their route rows and reports cannot be told apart."""
        first = dispatchlib.dispatch_id()
        second = dispatchlib.dispatch_id()
        self.assertRegex(first, r"^d-\d{8}T\d{6}Z-[0-9a-f]{6}$")
        self.assertNotEqual(first, second)


class RouteLogTests(unittest.TestCase):
    def test_each_attempt_appends_exactly_one_row(self):
        """Adversarial where: a row is buffered and lost, two rows land on
        one line, or the log's folder is never created."""
        root = tree_root(self, "dispatch-log")
        vault = root / ".compass"
        vault.mkdir()
        row = {key: "x" for key in ROUTE_KEYS}
        dispatchlib.append_route_row(vault, {**row, "attempt": 1})
        dispatchlib.append_route_row(vault, {**row, "attempt": 2})
        lines = (vault / "meta" / "route-log.jsonl").read_text(
            encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual([json.loads(line)["attempt"] for line in lines],
                         [1, 2])

    def test_a_log_without_a_trailing_newline_is_repaired(self):
        """Adversarial where: a previous writer left a partial last line, so
        a new row is glued onto it and the log becomes unreadable."""
        root = tree_root(self, "dispatch-log")
        vault = root / ".compass"
        meta = vault / "meta"
        meta.mkdir(parents=True)
        path = meta / "route-log.jsonl"
        path.write_text('{"attempt": 1}', encoding="utf-8")
        dispatchlib.append_route_row(vault, {"attempt": 2})
        lines = path.read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[1])["attempt"], 2)

    def test_a_corrupt_row_is_skipped_by_the_reader(self):
        """Adversarial where: one corrupt line makes every later row
        unreadable."""
        root = tree_root(self, "dispatch-log")
        vault = root / ".compass"
        meta = vault / "meta"
        meta.mkdir(parents=True)
        (meta / "route-log.jsonl").write_text(
            'not json\n{"attempt": 2}\n[]\n', encoding="utf-8")
        self.assertEqual([row["attempt"] for row in
                          dispatchlib.read_route_rows(vault)], [2])


# ---------------------------------------------------------------------------
# run: the walk
# ---------------------------------------------------------------------------


class RunTests(unittest.TestCase):
    def setUp(self):
        self.root, self.vault, self.plan, self.bin = make_project(self)
        self.marker = self.root / "marker.jsonl"
        with_env(self, "COMPASS_STUB_MARKER", str(self.marker))

    def run_dispatch(self, walk=("deepseek", "claude"), **kwargs):
        options = dict(config=config(), vault_root=self.vault,
                       project_root=self.root, plan=str(self.plan))
        options.update(kwargs)
        return dispatchlib.run("builder", "TASK-2", list(walk), **options)

    def test_a_success_stops_the_walk_and_records_one_row(self):
        """Adversarial where: the walk keeps spending families after a
        success, so a completed task is paid for twice."""
        with_env(self, "COMPASS_STUB_STDOUT", "the built thing")
        result = self.run_dispatch()
        self.assertEqual(result["outcome"], dispatchlib.OUTCOME_OK)
        self.assertEqual(len(result["attempts"]), 1)
        self.assertEqual(result["family"], "deepseek")
        self.assertEqual(result["model"],
                         "deepseek-official/deepseek-v4-flash")
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), ROUTE_KEYS)
        self.assertEqual(rows[0]["outcome"], dispatchlib.OUTCOME_OK)
        self.assertIsNone(rows[0]["failure"])
        self.assertEqual([called["family"] for called in
                          marker_rows(self.marker)], ["dsh"])
        self.assertEqual(result["report"], "the built thing")

    def test_a_coded_failure_hands_on_and_the_report_is_the_last_message(self):
        """Adversarial where: a family that ran out of quota ends the run, or
        the report keeps the failed attempt's output instead of the last
        child's message."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT",
                 json.dumps({"type": "result", "result": "the built thing"}))
        result = self.run_dispatch()
        self.assertEqual(result["outcome"], dispatchlib.OUTCOME_OK)
        self.assertEqual([row["family"] for row in result["attempts"]],
                         ["deepseek", "claude"])
        self.assertEqual([row["attempt"] for row in result["attempts"]],
                         [1, 2])
        self.assertEqual(result["attempts"][0]["failure"], "QUOTA")
        self.assertEqual(result["family"], "claude")
        self.assertEqual(result["report"], "the built thing")
        report_file = Path(self.root / result["report_path"]).resolve()
        self.assertTrue(report_file.is_file())
        self.assertEqual(report_file.read_text(encoding="utf-8"),
                         "the built thing")
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 2)
        self.assertTrue(all(row["dispatch_id"] == result["id"] for row in rows))
        self.assertTrue(all(row["report"] == result["report_path"]
                            for row in rows))

    def test_an_absent_family_is_recorded_and_skipped(self):
        """Adversarial where: a family with no command on this machine is
        attempted anyway, crashing the walk instead of being skipped."""
        result = dispatchlib.run(
            "builder", "TASK-2", ["deepseek", "claude"], config=config(),
            vault_root=self.vault, project_root=self.root,
            plan=str(self.plan), which=lambda name: None)
        self.assertEqual(result["outcome"], dispatchlib.OUTCOME_ABSENT)
        self.assertEqual([row["outcome"] for row in result["attempts"]],
                         [dispatchlib.OUTCOME_ABSENT] * 2)
        self.assertEqual(result["attempts"][0]["failure"], "absent")
        self.assertEqual(marker_rows(self.marker), [])
        self.assertEqual(len(route_rows(self.vault)), 2)

    def test_a_dispatcher_bug_stops_the_walk_at_once(self):
        """Adversarial where: our own argv error is handed to the next
        family, which hides the bug behind a passing run."""
        with EnvRaiseDispatcher():
            result = self.run_dispatch()
        self.assertEqual(len(result["attempts"]), 1)
        self.assertEqual(result["attempts"][0]["outcome"],
                         dispatchlib.OUTCOME_DISPATCHER)
        self.assertIsNotNone(result["dispatcher_error"])
        self.assertIn("dispatcher bug", result["reason"])
        self.assertEqual(marker_rows(self.marker), [])

    def test_every_child_receives_a_closed_stdin(self):
        """Adversarial where: a child inherits the parent's stdin, so a CLI
        that waits for pipe input hangs until the timeout."""
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        self.run_dispatch()
        called = marker_rows(self.marker)
        self.assertEqual(len(called), 1)
        self.assertEqual(called[0]["stdin"], "")

    def test_an_empty_walk_records_nothing_and_writes_no_report(self):
        """Adversarial where: a dispatch with nothing to run still leaves a
        route log or an empty report behind."""
        result = dispatchlib.run(
            "builder", "TASK-2", [], config=config(), vault_root=self.vault,
            project_root=self.root, plan=str(self.plan))
        self.assertEqual(result["attempts"], [])
        self.assertIsNone(result["report_path"])
        self.assertEqual(route_rows(self.vault), [])
        self.assertFalse((self.vault / "tmp").exists())


class EnvRaiseDispatcher:
    """Patch `build_argv` so the first attempt is refused as a dispatcher
    bug, the shape a malformed argv takes in the walk."""

    def __enter__(self):
        self._patch = mock.patch.object(
            dispatchlib, "build_argv",
            side_effect=dispatchlib.DispatcherError("bad argv"))
        self._patch.start()

    def __exit__(self, *exc_info):
        self._patch.stop()
        return False


class ProbeTests(unittest.TestCase):
    def test_probe_names_each_family_and_an_absent_one_as_absent(self):
        """Adversarial where: a family whose CLI is absent is hidden from
        the probe, or its line claims a path that does not exist."""
        root, _vault, _plan, _bin = make_project(self, clis=("dsh",))
        with_env(self, "COMPASS_STUB_DSH_STDOUT", "dsh 9.9.9")
        rows = {row["family"]: row for row in dispatchlib.probe()}
        self.assertEqual(set(rows), set(routinglib.SHIPPED_ORDER))
        self.assertTrue(rows["deepseek"]["present"])
        self.assertTrue(rows["deepseek"]["cli"].lower().endswith(
            ("dsh.bat", "dsh")))
        self.assertEqual(rows["deepseek"]["version"], "dsh 9.9.9")
        for family in ("kimi", "gemini", "chatgpt", "claude"):
            with self.subTest(family=family):
                self.assertFalse(rows[family]["present"])
                self.assertIsNone(rows[family]["cli"])
                self.assertIsNone(rows[family]["version"])


if __name__ == "__main__":
    unittest.main()
