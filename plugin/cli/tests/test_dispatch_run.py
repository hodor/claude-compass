"""Tests for the `compass dispatch` run path over fixture CLIs on PATH.

Adversarial themes: a success that keeps spending families, a coded failure
that ends the run instead of handing the task on, an exit code 2 handed to
another model instead of stopping the walk, a timeout that blocks the
dispatch or is recorded as a plain failure, an absent binary that still asks
the human something, a route log row missing or duplicated, a report holding
the wrong attempt's message, a child that inherits an open stdin, a run that
writes into the vault when nothing can run, `--probe` hiding an absent family,
and any run-path usage error exiting 2 (which the hook runtime reads as a
block).

The run path is pinned here for its printed header line (one line starting
`dispatch: `, naming the id, agent, task, family, model, attempt count and
reason) and for its report on stdout after that line.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import uuid
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import dispatchlib  # noqa: E402
import maincli  # noqa: E402
import pricelib  # noqa: E402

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
    run takes a worktree of this repository, so the project must be one. The
    invocation marker sits inside the project so a run's child is recorded
    with its argv and its stdin."""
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


def invoke(argv):
    import io
    from contextlib import redirect_stderr, redirect_stdout
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["dispatch"] + list(argv))
    return code, out.getvalue(), err.getvalue()


def marker_rows(path):
    """Every invocation the fixture CLIs recorded."""
    if not Path(path).is_file():
        return []
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8")
            .splitlines() if line.strip()]


def route_rows(vault):
    return dispatchlib.read_route_rows(vault)


def station_rows(vault):
    """Every station row the dispatch log holds."""
    path = Path(vault).joinpath("meta", "station-log.jsonl")
    if not path.is_file():
        return []
    return [json.loads(line) for line in
            path.read_text(encoding="utf-8").splitlines() if line.strip()]


def write_routing(vault, order, enabled):
    (vault / "meta" / "models.yaml").write_text(
        "routing:\n"
        f"  order: [{', '.join(order)}]\n"
        f"  enabled: [{', '.join(enabled)}]\n", encoding="utf-8")


def write_timeout(vault, seconds):
    (vault / "meta" / "dispatch.json").write_text(
        json.dumps({"timeout_seconds": seconds}), encoding="utf-8")


def tree_snapshot(root):
    snapshot = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root).as_posix()
        snapshot[rel] = path.read_bytes() if path.is_file() else None
    return snapshot


def header_fields(line):
    if not line.startswith("dispatch: "):
        raise AssertionError(f"not a dispatch header: {line!r}")
    fields = {}
    for token in line[len("dispatch: "):].split(" "):
        name, separator, value = token.partition("=")
        if separator and name in ("id", "agent", "task", "family", "model",
                                  "attempts", "scope"):
            fields[name] = value
    return fields, line


class RunHarness(unittest.TestCase):
    clis = ("dsh", "claude")

    def setUp(self):
        self.root, self.vault, self.plan, self.bin = make_project(
            self, clis=self.clis)
        self.marker = self.root / "marker.jsonl"
        with_env(self, "COMPASS_STUB_MARKER", str(self.marker))

    def dispatch(self, task="TASK-2", extra=()):
        return invoke(["builder", "--task", task, "--plan", str(self.plan)]
                      + list(extra))

    def all_families(self):
        """A project whose PATH holds a fixture CLI for every family, so a
        routing block naming Kimi or ChatGPT can actually walk there."""
        root, vault, plan, _bin = make_project(
            self, clis=("dsh", "kimi", "codex", "claude"))
        marker = root / "marker.jsonl"
        with_env(self, "COMPASS_STUB_MARKER", str(marker))
        return root, vault, plan, marker


# ---------------------------------------------------------------------------
# Success
# ---------------------------------------------------------------------------


class SuccessTests(RunHarness):
    def test_a_model_policy_warning_prints_once_on_the_run_path(self):
        """Adversarial where: the run path prints a model-policy warning once
        from the family choice and again from the launcher's own resolve."""
        (self.vault / "meta" / "models.yaml").write_text(
            "agents:\n  builder:\n    effort: no-such-effort\n", encoding="utf-8")
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        lines = [line for line in err.splitlines() if "no-such-effort" in line]
        self.assertTrue(lines, err)
        self.assertEqual(len(lines), len(set(lines)), err)

    def test_a_successful_run_prints_the_header_the_report_and_stops(self):
        """Adversarial where: a finished run keeps spending families, prints
        the report before the header, or leaves no route row."""
        with_env(self, "COMPASS_STUB_STDOUT", "the built thing")
        code, out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        lines = [line for line in out.splitlines() if line.strip()]
        fields, header = header_fields(lines[0])
        self.assertEqual(fields["family"], "deepseek")
        self.assertEqual(fields["model"], "deepseek-official/deepseek-v4-flash")
        self.assertEqual(fields["attempts"], "1")
        self.assertIn("reason=deepseek exited 0 on attempt 1", header)
        self.assertEqual("\n".join(lines[1:]), "the built thing")
        self.assertNotIn("ended", err)
        self.assertEqual([row["family"] for row in marker_rows(self.marker)],
                         ["dsh"])
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]), ROUTE_KEYS)
        report = Path(self.root / rows[0]["report"]).resolve()
        self.assertTrue(report.is_file())
        self.assertEqual(report.read_text(encoding="utf-8"), "the built thing")

    def test_the_deepseek_child_runs_the_headless_profile(self):
        """Adversarial where: the DeepSeek argv loses `--profile headless`,
        so the child answers interactively or reads another profile."""
        root, vault, plan, _bin = make_project(self, clis=("dsh",))
        with_env(self, "COMPASS_STUB_MARKER", str(root / "marker.jsonl"))
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        argv = marker_rows(root / "marker.jsonl")[0]["argv"]
        self.assertEqual(argv[0], "--profile")
        self.assertEqual(argv[1], "headless")
        self.assertEqual(len(argv), 3)
        self.assertIn("TASK-2", argv[2])


class ClaudeArgvTests(unittest.TestCase):
    def test_the_claude_child_gets_the_prompt_json_output_and_its_tools(self):
        """Adversarial where: the Claude child is started without the
        agent's tools or the JSON envelope, or the prompt is split into
        several arguments."""
        root, vault, plan, _bin = make_project(self, clis=("claude",))
        marker = root / "marker.jsonl"
        with_env(self, "COMPASS_STUB_MARKER", str(marker))
        with_env(self, "COMPASS_STUB_STDOUT", json.dumps(
            {"type": "result", "result": "the built thing"}))
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        called = marker_rows(marker)
        self.assertEqual(len(called), 1)
        argv = called[0]["argv"]
        self.assertEqual(argv[0], "-p")
        self.assertEqual(len(argv), 9)
        prompt = argv[1]
        self.assertIn("TASK-2", prompt)
        self.assertIn("builder", prompt)
        self.assertIn("PLAN-001-fixture.md", prompt)
        self.assertEqual(argv[2:], [
            "--output-format", "json", "--strict-mcp-config",
            "--model", "sonnet", "--allowedTools", "Read, Write, Edit"])
        rows = route_rows(vault)
        self.assertEqual(len(rows), 1)
        worktree = (root / ".claude" / "worktrees"
                    / f"dispatch-{rows[0]['dispatch_id']}")
        self.assertEqual(os.path.realpath(called[0]["cwd"]),
                         os.path.realpath(str(worktree)))
        self.assertNotEqual(os.path.realpath(called[0]["cwd"]),
                            os.path.realpath(str(root)))
        self.assertEqual(out.splitlines()[-1], "the built thing")

    def test_an_agent_with_no_definition_anywhere_omits_the_tools_flag(self):
        """Adversarial where: an agent the templates and the project do not
        define gets an invented allowed-tools list, or the dispatch
        refuses to run at all."""
        root, vault, plan, _bin = make_project(self, clis=("claude",),
                                               tools=None)
        marker = root / "marker.jsonl"
        with_env(self, "COMPASS_STUB_MARKER", str(marker))
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = invoke(
            ["mystery-agent", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        argv = marker_rows(marker)[0]["argv"]
        self.assertNotIn("--allowedTools", argv)
        self.assertNotIn("--model", argv)


# ---------------------------------------------------------------------------
# Hand-off up the cost order
# ---------------------------------------------------------------------------


class HandOffTests(RunHarness):
    def test_a_dsh_quota_failure_walks_to_the_next_enabled_family(self):
        """Adversarial where: a family out of quota ends the run instead of
        handing the task on without a question."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "the built thing")
        code, out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        fields, _header = header_fields(out.splitlines()[0])
        self.assertEqual(fields["family"], "claude")
        self.assertEqual(fields["attempts"], "2")
        self.assertIn("QUOTA", err)
        rows = route_rows(self.vault)
        self.assertEqual([row["family"] for row in rows],
                         ["deepseek", "claude"])
        self.assertEqual(rows[0]["failure"], "QUOTA")
        self.assertIsNone(rows[1]["failure"])
        self.assertEqual(out.splitlines()[-1], "the built thing")

    def test_a_dsh_auth_failure_records_its_code(self):
        """Adversarial where: a refused key is recorded as a generic exit,
        so the reader cannot tell a credential problem from a crash."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: AUTH: key rejected")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "done")
        code, _out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        self.assertEqual(route_rows(self.vault)[0]["failure"], "AUTH")

    def test_a_kimi_login_title_walks_to_the_next_family(self):
        """Adversarial where: a Kimi title is read as a plain failure or
        ends the run, though the title names a hand-off."""
        root, vault, plan, marker = self.all_families()
        write_routing(vault, ["kimi", "claude"], ["kimi", "claude"])
        with_env(self, "COMPASS_STUB_KIMI_EXIT", "1")
        with_env(self, "COMPASS_STUB_KIMI_STDERR",
                 "error: failed to run prompt: Login required. See log: x")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "done")
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        rows = route_rows(vault)
        self.assertEqual(rows[0]["family"], "kimi")
        self.assertEqual(rows[0]["failure"], "Login required")
        self.assertEqual(rows[1]["family"], "claude")
        self.assertEqual([row["family"] for row in marker_rows(marker)],
                         ["kimi", "claude"])

    def test_a_codex_usage_limit_line_walks_to_the_next_family(self):
        """Adversarial where: codex's quota line uses a curly apostrophe and
        slips past the detector, ending the run."""
        root, vault, plan, marker = self.all_families()
        write_routing(vault, ["chatgpt", "claude"], ["chatgpt", "claude"])
        with_env(self, "COMPASS_STUB_CODEX_EXIT", "1")
        with_env(self, "COMPASS_STUB_CODEX_STDERR",
                 "ERROR: You\u2019ve hit your usage limit. Visit the usage "
                 "page to purchase more credits.")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "done")
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        rows = route_rows(vault)
        self.assertEqual(rows[0]["family"], "chatgpt")
        self.assertEqual(rows[0]["failure"], "usage_limit_exceeded")
        self.assertEqual(rows[1]["family"], "claude")
        self.assertEqual([row["family"] for row in marker_rows(marker)],
                         ["codex", "claude"])

    def test_a_large_task_climbs_two_families_and_no_further(self):
        """Adversarial where: a large task walks past the ceiling or stops
        at the first failure instead of using the families it may reach."""
        root, vault, plan, marker = self.all_families()
        write_routing(vault, ["deepseek", "kimi", "chatgpt", "claude"],
                      ["deepseek", "kimi", "chatgpt", "claude"])
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_KIMI_EXIT", "1")
        with_env(self, "COMPASS_STUB_KIMI_STDERR",
                 "error: failed to run prompt: Provider rate limit.")
        with_env(self, "COMPASS_STUB_CODEX_STDOUT", "done on chatgpt")
        code, out, err = invoke(
            ["builder", "--task", "TASK-3", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        rows = route_rows(vault)
        self.assertEqual([row["family"] for row in rows],
                         ["deepseek", "kimi", "chatgpt"])
        self.assertEqual([row["failure"] for row in rows],
                         ["QUOTA", "Provider rate limit", None])
        self.assertEqual([row["family"] for row in marker_rows(marker)],
                         ["dsh", "kimi", "codex"])

    def test_a_small_task_spends_one_attempt_and_goes_to_the_human(self):
        """Adversarial where: a small task is walked up to a dearer family
        after its attempt is spent instead of being reported to the reader."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "never reached")
        code, _out, _err = self.dispatch(task="TASK-1")
        self.assertEqual(code, 1)
        self.assertEqual([row["family"] for row in marker_rows(self.marker)],
                         ["dsh"])
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["family"], "deepseek")
        self.assertEqual(rows[0]["failure"], "QUOTA")

    def test_a_walk_that_never_succeeds_exits_one_and_names_each_failure(self):
        """Adversarial where: a run where every family failed exits 0, or
        hides which family failed for what reason."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_CLAUDE_EXIT", "1")
        with_env(self, "COMPASS_STUB_CLAUDE_STDERR", "Error: authentication failed")
        code, out, _err = self.dispatch()
        self.assertEqual(code, 1)
        fields, header = header_fields(out.splitlines()[0])
        self.assertEqual(fields["family"], "claude")
        self.assertEqual(fields["attempts"], "2")
        self.assertIn("no family succeeded", header)
        self.assertIn("QUOTA", header)
        self.assertIn("exit", header)
        self.assertEqual(len(route_rows(self.vault)), 2)


# ---------------------------------------------------------------------------
# Dispatcher bugs, timeouts and absent families
# ---------------------------------------------------------------------------


class FailureTests(RunHarness):
    def test_an_exit_two_stops_the_walk_as_a_dispatcher_bug(self):
        """Adversarial where: our own argument error is handed to another
        model, hiding it, or the command exits 2 and blocks a write."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "2")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "error: unexpected argument found")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "would hide the bug")
        code, out, err = self.dispatch()
        self.assertEqual(code, 1)
        self.assertNotEqual(code, 2)
        self.assertIn("dispatcher", err.lower())
        self.assertIn("dispatcher bug", out)
        self.assertEqual([row["family"] for row in marker_rows(self.marker)],
                         ["dsh"])
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["outcome"], "dispatcher")

    def test_a_timeout_is_recorded_and_the_task_walks(self):
        """Adversarial where: a hung family blocks the dispatch forever, or
        its timeout is recorded as a plain failure without the code."""
        write_timeout(self.vault, 1)
        with_env(self, "COMPASS_STUB_DSH_SLEEP", "10")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "done after the timeout")
        started = time.monotonic()
        code, out, err = self.dispatch()
        elapsed = time.monotonic() - started
        self.assertEqual(code, 0, err)
        self.assertLess(elapsed, 8.0)
        rows = route_rows(self.vault)
        self.assertEqual(rows[0]["outcome"], "timeout")
        self.assertEqual(rows[0]["failure"], "timeout")
        self.assertEqual(rows[1]["family"], "claude")
        self.assertEqual(out.splitlines()[-1], "done after the timeout")

    def test_an_absent_family_is_skipped_without_a_question(self):
        """Adversarial where: a family with no command on this machine is
        attempted or turns into an error instead of being skipped."""
        root, vault, plan, _bin = make_project(self, clis=("claude",))
        with_env(self, "COMPASS_STUB_MARKER", str(root / "marker.jsonl"))
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        fields, _header = header_fields(out.splitlines()[0])
        self.assertEqual(fields["family"], "claude")
        self.assertEqual(fields["attempts"], "1")
        self.assertIn("deepseek", err)
        self.assertIn("left out", err)
        rows = route_rows(vault)
        self.assertEqual([row["family"] for row in rows], ["claude"])

    def test_no_family_present_exits_one_and_writes_nothing(self):
        """Adversarial where: a dispatch with nothing to run still records a
        route row or leaves a report behind."""
        root, vault, plan, _bin = make_project(self, clis=())
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("nothing can run", err)
        self.assertFalse((vault / "meta" / "route-log.jsonl").exists())
        self.assertFalse((vault / "tmp").exists())

    def test_every_attempt_leaves_one_row_and_the_report_is_the_last_message(self):
        """Adversarial where: an attempt leaves no row or two, or the report
        holds the failed attempt's output instead of the last child's
        message."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDOUT", "partial output from the failed run")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "the final answer")
        code, out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["attempt"] for row in rows], [1, 2])
        self.assertEqual(len({row["dispatch_id"] for row in rows}), 1)
        self.assertEqual(len({row["report"] for row in rows}), 1)
        report = Path(self.root / rows[-1]["report"]).resolve()
        self.assertEqual(report.read_text(encoding="utf-8"), "the final answer")
        self.assertIn("the final answer", out)
        self.assertNotIn("partial output", out)

    def test_every_child_sees_its_stdin_at_end_of_file(self):
        """Adversarial where: a child inherits an open stdin, so a CLI that
        waits for pipe input hangs until the timeout."""
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", "done")
        code, _out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        for called in marker_rows(self.marker):
            with self.subTest(family=called["family"]):
                self.assertEqual(called["stdin"], "")


# ---------------------------------------------------------------------------
# Brief runs: work that has no plan task
# ---------------------------------------------------------------------------


BRIEF = "List the files that mention route-log."


class BriefRunTests(RunHarness):
    def brief_dispatch(self, *extra, task="research-probe"):
        return invoke(["builder", "--task", task, "--brief", BRIEF,
                       "--complexity", "S"] + list(extra))

    def test_a_brief_run_prompt_carries_the_brief_and_the_two_rules(self):
        """Adversarial where: a brief run sends the task prompt instead of
        the brief, drops a rule, or splits the prompt over several lines."""
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = self.brief_dispatch("--files", "notes/out.md")
        self.assertEqual(code, 0, err)
        called = marker_rows(self.marker)
        self.assertEqual(len(called), 1)
        prompt = called[0]["argv"][2]
        self.assertIn(BRIEF, prompt)
        self.assertIn("change only the files the task declares", prompt)
        self.assertIn("report section", prompt)
        self.assertNotIn("\n", prompt)
        self.assertNotIn("\r", prompt)
        self.assertNotIn("Read the Compass plan", prompt)
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["task"], "research-probe")
        fields, _line = header_fields(out.splitlines()[0])
        self.assertEqual(fields["task"], "research-probe")
        self.assertEqual(fields["attempts"], "1")

    def test_a_brief_and_a_plan_may_be_given_together(self):
        """Adversarial where: a plan alongside a brief is refused, or the
        brief makes the child ignore the plan that sizes the task."""
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = invoke([
            "builder", "--task", "TASK-2", "--plan", str(self.plan),
            "--brief", BRIEF])
        self.assertEqual(code, 0, err)
        prompt = marker_rows(self.marker)[0]["argv"][2]
        self.assertIn(BRIEF, prompt)
        self.assertIn(str(self.plan), prompt)
        rows = route_rows(self.vault)
        self.assertEqual(rows[0]["task"], "TASK-2")

    def test_an_empty_or_multiline_brief_is_a_dispatcher_error(self):
        """Adversarial where: an empty brief runs a child with no work, or a
        brief carrying a newline is passed as part of a split argument."""
        cases = {
            "empty inline": ["--brief="],
            "empty separate": ["--brief", ""],
            "whitespace only": ["--brief", "   "],
            "newline": ["--brief", "line one\nline two"],
            "carriage return": ["--brief", "line one\rline two"],
        }
        for name, brief_args in cases.items():
            with self.subTest(name=name):
                code, out, err = invoke([
                    "builder", "--task", "research-probe"] + brief_args
                    + ["--files", "notes/out.md", "--complexity", "S"])
                self.assertEqual(code, 1, err)
                self.assertNotEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("brief", err.lower())
                self.assertEqual(marker_rows(self.marker), [])
                self.assertFalse((self.vault / "meta" / "route-log.jsonl")
                                 .exists())

    def test_files_with_a_plan_exits_one_without_running(self):
        """Adversarial where: two declarations of what a run may write are
        accepted, so the scope check can pass on the wrong one."""
        with_env(self, "COMPASS_STUB_STDOUT", "would hide the conflict")
        code, out, err = invoke([
            "builder", "--task", "TASK-2", "--plan", str(self.plan),
            "--brief", BRIEF, "--files", "b.py"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("--files", err)
        self.assertIn("--plan", err)
        self.assertIn("one of them", err)
        self.assertEqual(marker_rows(self.marker), [])
        self.assertEqual(route_rows(self.vault), [])
        self.assertFalse((self.vault / "tmp").exists())

    def test_a_brief_with_no_plan_and_no_files_is_scope_unknown(self):
        """Adversarial where: a brief with no declaration is passed as
        measured, so a run nobody can measure succeeds."""
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, out, err = self.brief_dispatch()
        self.assertEqual(code, 1)
        fields, _line = header_fields(out.splitlines()[0])
        self.assertEqual(fields["scope"], "unknown")
        self.assertEqual(fields["task"], "research-probe")
        self.assertIn("scope unknown", err)
        self.assertIn("cannot be measured", err)
        rows = route_rows(self.vault)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["task"], "research-probe")
        self.assertEqual(rows[0]["scope"], "unknown")

    def test_run_refuses_files_and_a_plan_at_the_library(self):
        """Adversarial where: the library called directly accepts the two
        declarations the command refuses."""
        with self.assertRaises(dispatchlib.DispatcherError) as raised:
            dispatchlib.run(
                "builder", "TASK-2", ["deepseek"],
                config={"timeout_seconds": 30}, vault_root=self.vault,
                project_root=self.root, plan=str(self.plan),
                files=["b.py"])
        self.assertIn("one of them", str(raised.exception))
        self.assertEqual(route_rows(self.vault), [])

    def test_build_prompt_validates_the_brief_and_names_the_plan(self):
        """Adversarial where: the prompt builder accepts a brief the command
        refuses, or drops the plan when both are given."""
        self.assertIn(BRIEF, dispatchlib.build_prompt(
            "builder", "research-probe", brief=BRIEF))
        with_plan = dispatchlib.build_prompt(
            "builder", "TASK-2", plan="PLAN-001-fixture.md", brief=BRIEF)
        self.assertIn(BRIEF, with_plan)
        self.assertIn("PLAN-001-fixture.md", with_plan)
        for brief in ("", "   ", "a\nb", "a\rb"):
            with self.subTest(brief=brief):
                with self.assertRaises(dispatchlib.DispatcherError):
                    dispatchlib.build_prompt(
                        "builder", "research-probe", brief=brief)


# ---------------------------------------------------------------------------
# Station rows: the route beside the task and the verdict
# ---------------------------------------------------------------------------


BUILD_REPORT = (
    "## Build Report\n\n"
    "### Task\nTASK-2 ([[PLAN-001-fixture]] Phase 1)\n\n"
    "### Changes\n- `b.py` - the built thing\n"
)


def claude_envelope(result=BUILD_REPORT, cost=0.03125):
    return json.dumps({
        "type": "result",
        "total_cost_usd": cost,
        "result": result,
        "modelUsage": {"claude-sonnet-5-5": {
            "costUSD": cost, "inputTokens": 10, "outputTokens": 20}},
    })


class StationRowTests(RunHarness):
    def claude_only(self):
        root, vault, plan, _bin = make_project(self, clis=("claude",))
        with_env(self, "COMPASS_STUB_MARKER", str(root / "marker.jsonl"))
        return root, vault, plan

    def test_a_successful_dispatch_writes_one_priced_station_row(self):
        """Adversarial where: a finished dispatch leaves no station row, or
        its row loses the dispatch id, family, model, reason, scope or the
        child's own dollar figure."""
        root, vault, plan = self.claude_only()
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", claude_envelope())
        code, out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        rows = route_rows(vault)
        self.assertEqual(len(rows), 1)
        station = station_rows(vault)
        self.assertEqual(len(station), 1)
        row = station[0]
        self.assertEqual(row["dispatch_id"], rows[0]["dispatch_id"])
        self.assertEqual(row["agent_type"], "builder")
        self.assertEqual(row["station"], "builder")
        self.assertEqual(row["task"], "TASK-2")
        self.assertEqual(row["family"], "claude")
        self.assertEqual(row["model"], rows[0]["model"])
        self.assertEqual(row["outcome"], "ok")
        self.assertEqual(row["scope"], "ok")
        self.assertIn("claude exited 0 on attempt 1", row["reason"])
        self.assertEqual(row["usd"], 0.03125)
        self.assertEqual(row["cost_state"], "priced")
        self.assertIn("family=claude", out.splitlines()[0])

    def test_a_deepseek_run_with_reported_usage_is_priced_from_the_table(self):
        """Adversarial where: a DeepSeek run whose own output carries usage is
        left unknown, or its dollars are not the table's figure for the
        timestamp on its route row."""
        root, vault, plan, _bin = make_project(self, clis=("dsh",))
        with_env(self, "COMPASS_STUB_MARKER", str(root / "marker.jsonl"))
        with_env(self, "COMPASS_STUB_DSH_STDOUT", (
            '{"type": "request/context", "model": "deepseek-flash"}\n'
            '{"type": "assistant/message", "usage": '
            '{"inputTokens": 1000, "outputTokens": 100}}\n'))
        code, _out, err = invoke(
            ["builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        rows = route_rows(vault)
        station = station_rows(vault)
        self.assertEqual(len(station), 1)
        expected = pricelib.price(
            rows[0]["family"], rows[0]["model"],
            {"input": 1000, "output": 100}, rows[0]["ts"])["usd"]
        self.assertIsNotNone(expected)
        self.assertGreater(expected, 0)
        self.assertAlmostEqual(station[0]["usd"], expected, places=12)
        self.assertEqual(station[0]["cost_state"], "priced")

    def test_a_walk_that_never_succeeds_writes_one_unknown_cost_row(self):
        """Adversarial where: a failed walk leaves no station row, invents a
        zero dollar figure, or records a scope it never measured."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        code, _out, _err = self.dispatch(task="TASK-1")
        self.assertEqual(code, 1)
        station = station_rows(self.vault)
        self.assertEqual(len(station), 1)
        row = station[0]
        self.assertEqual(row["family"], "deepseek")
        self.assertEqual(row["outcome"], "failed")
        self.assertIsNone(row["scope"])
        self.assertIsNone(row["usd"])
        self.assertEqual(row["cost_state"], "unknown")

    def test_one_station_row_per_dispatch_not_one_per_attempt(self):
        """Adversarial where: every route attempt gets a station row, so the
        same task is counted twice and the failed family looks like work."""
        with_env(self, "COMPASS_STUB_DSH_EXIT", "1")
        with_env(self, "COMPASS_STUB_DSH_STDERR", "dsh: QUOTA: no balance")
        with_env(self, "COMPASS_STUB_CLAUDE_STDOUT", claude_envelope())
        code, _out, err = self.dispatch()
        self.assertEqual(code, 0, err)
        self.assertEqual(len(route_rows(self.vault)), 2)
        station = station_rows(self.vault)
        self.assertEqual(len(station), 1)
        self.assertEqual(station[0]["family"], "claude")
        self.assertEqual(station[0]["usd"], 0.03125)

    def test_a_brief_run_with_no_plan_task_writes_no_station_row(self):
        """Adversarial where: a brief's synthetic label is joined to a plan,
        leaving a station row no task line owns."""
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, _out, err = invoke([
            "builder", "--task", "research-probe", "--brief", BRIEF,
            "--files", "notes/out.md", "--complexity", "S"])
        self.assertEqual(code, 0, err)
        self.assertEqual(len(route_rows(self.vault)), 1)
        self.assertEqual(station_rows(self.vault), [])

    def test_a_plan_that_names_no_task_line_writes_no_station_row(self):
        """Adversarial where: a run measured against a plan it does not belong
        to still writes a station row for a task id the plan never carries."""
        with_env(self, "COMPASS_STUB_STDOUT", "done")
        code, _out, err = invoke(
            ["builder", "--task", "TASK-99", "--plan", str(self.plan)])
        self.assertEqual(code, 1)
        self.assertIn("scope unknown", err)
        self.assertEqual(len(route_rows(self.vault)), 1)
        self.assertEqual(station_rows(self.vault), [])


# ---------------------------------------------------------------------------
# Probe, help and usage
# ---------------------------------------------------------------------------


class ProbeTests(unittest.TestCase):
    def test_probe_names_an_absent_family_as_absent(self):
        """Adversarial where: a family with no CLI on PATH is hidden from
        the probe or reported with a path that does not exist."""
        root, vault, plan, _bin = make_project(self, clis=("dsh",))
        with_env(self, "COMPASS_STUB_DSH_STDOUT", "dsh 9.9.9")
        code, out, err = invoke(["--probe"])
        self.assertEqual(code, 0, err)
        lines = [line for line in out.splitlines() if line.strip()]
        self.assertEqual(len(lines), 5)
        for line in lines:
            self.assertTrue(line.startswith("probe: family="), line)
        fields = {}
        for line in lines:
            family = line.split("family=")[1].split(" ")[0]
            fields[family] = line
        self.assertIn("version=dsh 9.9.9", fields["deepseek"])
        self.assertIn("dsh", fields["deepseek"].lower())
        for family in ("kimi", "gemini", "chatgpt", "claude"):
            with self.subTest(family=family):
                self.assertIn("cli=absent", fields[family])
                self.assertIn("version=none", fields[family])

    def test_probe_writes_nothing_to_the_vault(self):
        """Adversarial where: asking what is installed records an
        invocation, a route row or a report."""
        root, vault, plan, _bin = make_project(self, clis=("dsh",))
        before = tree_snapshot(root)
        code, out, err = invoke(["--probe"])
        self.assertEqual(code, 0, err)
        self.assertEqual(tree_snapshot(root), before)
        self.assertFalse((vault / "meta" / "route-log.jsonl").exists())
        self.assertFalse((vault / "meta" / "usage.yaml").exists())
        self.assertFalse((vault / "tmp").exists())


class CommandUsageTests(unittest.TestCase):
    def test_run_path_usage_errors_exit_one_and_never_two(self):
        """Adversarial where: a malformed run invocation exits 2, which the
        hook runtime reads as a block, or runs something with no task."""
        root, vault, plan, _bin = make_project(self, clis=("dsh", "claude"))
        cases = {
            "no agent": [],
            "no task": ["builder"],
            "flag without a value": ["builder", "--task"],
            "unknown flag": ["builder", "--task", "TASK-2", "--nope"],
            "two agents": ["builder", "tester", "--task", "TASK-2"],
            "agent with whitespace": ["the builder", "--task", "TASK-2"],
            "task with whitespace": ["builder", "--task", "TASK 2"],
        }
        for name, argv in cases.items():
            with self.subTest(name=name):
                code, out, err = invoke(argv)
                self.assertEqual(code, 1, err)
                self.assertNotEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("compass dispatch", err)
        self.assertFalse((vault / "meta" / "route-log.jsonl").exists())

    def test_the_help_names_both_the_explain_and_the_run_path(self):
        """Adversarial where: the help still says the run path is unbuilt,
        so the flag that runs a task is undiscoverable."""
        make_project(self, clis=())
        code, out, err = invoke(["--help"])
        self.assertEqual(code, 0, err)
        self.assertIn("compass dispatch <agent>", out)
        self.assertIn("--probe", out)

    def test_explain_still_runs_nothing(self):
        """Adversarial where: building the run path turned the read-only
        surface into a run that spawns a child."""
        root, vault, plan, _bin = make_project(self, clis=("dsh", "claude"))
        with_env(self, "COMPASS_STUB_MARKER", str(root / "marker.jsonl"))
        code, out, err = invoke(
            ["--explain", "builder", "--task", "TASK-2", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        self.assertTrue(out.startswith("explain: "))
        self.assertEqual(marker_rows(root / "marker.jsonl"), [])
        self.assertFalse((vault / "meta" / "route-log.jsonl").exists())
        self.assertFalse((vault / "tmp").exists())


if __name__ == "__main__":
    unittest.main()
