"""Tests for `compass dispatch --explain`, the read-only routing surface.

Adversarial themes: the size letter acting as a starting point instead of a
ceiling, a small task walked up the cost order after its attempts are spent,
a malformed `routing:` block crashing or warning more than once, an unknown
family name reaching the choice, an empty enabled set resolving to nothing,
a missing `dsh` still offering DeepSeek, `--explain` writing a route row, a
report or a usage record, and a usage error exiting 2 (which the hook
runtime would read as a block).

The printed interface pinned here: one line starting `explain: `, then
`agent=`, `task=`, `size=`, `enabled=` (comma joined, cheapest first),
`start=`, `host=`, `model=`, `walk=` (the families the ceiling allows) and
finally `reason=` to the end of the line. Warnings go to stderr.
"""

import io
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[3]
CLI_DIR = Path(__file__).resolve().parents[1]

FIELD = re.compile(r"([a-z]+)=([^ ]*)")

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
- [ ] TASK-4: a thing with no size - depends_on: none, files: [d.py]
"""

ALL_COMMANDS = ("dsh", "kimi", "gemini", "codex", "claude")


def parse_line(line):
    """The fields of one `explain:` line. Fails loudly on another shape."""
    if not line.startswith("explain: "):
        raise AssertionError(f"not an explain line: {line!r}")
    head, _separator, reason = line.partition(" reason=")
    fields = dict(FIELD.findall(head[len("explain: "):]))
    fields["reason"] = reason
    return fields


def set_env(test_case, name, value):
    old = os.environ.get(name)
    os.environ[name] = value
    test_case.addCleanup(
        lambda: os.environ.__setitem__(name, old) if old is not None
        else os.environ.pop(name, None))


def clear_model_env(test_case):
    """No test's expectation may depend on the machine's model overrides."""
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


def pin_clis(test_case, *commands):
    """Make `shutil.which` find exactly this machine's CLIs."""
    available = set(commands)
    real_which = shutil.which

    def which(name, *args, **kwargs):
        if Path(str(name)).stem.lower() in {c.lower() for c in available}:
            return f"/fake/bin/{name}"
        return None

    test_case.addCleanup(setattr, shutil, "which", real_which)
    shutil.which = which


def make_project(test_case):
    """A temp project with a fixture plan, pointed at by the environment."""
    tmp = Path(tempfile.mkdtemp())
    test_case.addCleanup(shutil.rmtree, tmp, True)
    vault = tmp / ".compass"
    (vault / "meta").mkdir(parents=True)
    (vault / "plans").mkdir()
    (vault / "plans" / "PLAN-001-fixture.md").write_text(PLAN, encoding="utf-8")
    set_env(test_case, "CLAUDE_PROJECT_DIR", str(tmp))
    clear_model_env(test_case)
    return tmp, vault


def write_routing(vault, text):
    (vault / "meta" / "models.yaml").write_text(text, encoding="utf-8")


def plan_path(vault):
    return str(vault / "plans" / "PLAN-001-fixture.md")


def run_explain(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["dispatch"] + list(argv))
    return code, out.getvalue(), err.getvalue()


def explain(task, plan=None, extra=()):
    argv = ["--explain", "builder", "--task", task]
    if plan is not None:
        argv += ["--plan", plan]
    return run_explain(argv + list(extra))


def one_line(output):
    lines = [line for line in output.splitlines() if line.strip()]
    if len(lines) != 1:
        raise AssertionError(f"expected one line, got {lines!r}")
    return parse_line(lines[0])


def stderr_lines(text):
    return [line for line in text.splitlines() if line.strip()]


def tree_snapshot(root):
    snapshot = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root).as_posix()
        snapshot[rel] = path.read_bytes() if path.is_file() else None
    return snapshot


class CeilingTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_a_small_task_starts_on_deepseek_and_never_leaves_it(self):
        """Adversarial where: the start family is chosen from the size
        letter, or a small task is walked up the order after its attempts are
        spent instead of being handed to the reader who can judge whether
        the letter was wrong."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-1", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["size"], "S")
        self.assertEqual(fields["start"], "deepseek")
        self.assertEqual(fields["walk"], "deepseek")
        self.assertEqual(fields["enabled"], "deepseek,claude")
        self.assertEqual(fields["model"], "deepseek-official/deepseek-v4-flash")
        self.assertIn("may not leave it", fields["reason"])
        self.assertIn("goes to you", fields["reason"])

    def test_a_medium_task_climbs_one_family(self):
        """Adversarial where: a medium task is treated as small (no climb) or
        as large (walks the whole order)."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["size"], "M")
        self.assertEqual(fields["walk"], "deepseek,claude")
        self.assertIn("may climb one family to claude", fields["reason"])

    def test_a_large_task_climbs_two_and_never_past_the_last(self):
        """Adversarial where: a large task reaches Claude while cheaper
        families are still unused, or the walk runs off the end of the order
        when fewer families are enabled."""
        write_routing(self.vault, (
            "routing:\n"
            "  order: [deepseek, kimi, chatgpt, claude]\n"
            "  enabled: [deepseek, kimi, chatgpt, claude]\n"))
        pin_clis(self, *ALL_COMMANDS)
        code, out, err = explain("TASK-3", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["size"], "L")
        self.assertEqual(fields["walk"], "deepseek,kimi,chatgpt")
        self.assertNotIn("claude", fields["walk"])
        self.assertIn("may climb two families to kimi then chatgpt",
                      fields["reason"])

        write_routing(self.vault, (
            "routing:\n"
            "  order: [deepseek, kimi, chatgpt, claude]\n"
            "  enabled: [deepseek, claude]\n"))
        code, out, err = explain("TASK-3", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        self.assertEqual(one_line(out)["walk"], "deepseek,claude")


class PolicyFallbackTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_a_malformed_routing_block_exits_zero_with_one_warning(self):
        """Adversarial where: a malformed `routing:` block crashes the
        command, exits non-zero, applies half of the bad block, or warns once
        per bad line."""
        write_routing(self.vault,
                      "routing:\n  order: [deepseek, kimi\n")
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["enabled"], "deepseek,claude")
        self.assertEqual(fields["start"], "deepseek")
        warnings = stderr_lines(err)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("routing", warnings[0])
        self.assertIn("malformed", warnings[0])

    def test_an_unknown_family_is_named_in_a_warning(self):
        """Adversarial where: an unknown family name is dropped silently, or
        the whole policy falls back instead of the offending name only."""
        write_routing(self.vault, (
            "routing:\n"
            "  order: [deepseek, unknown-family, claude]\n"
            "  enabled: [deepseek, unknown-family, claude]\n"))
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        self.assertIn("unknown-family", err)
        fields = one_line(out)
        self.assertEqual(fields["enabled"], "deepseek,claude")
        self.assertEqual(fields["start"], "deepseek")

    def test_an_empty_enabled_set_resolves_to_claude(self):
        """Adversarial where: an empty enabled set leaves the choice with no
        family at all, so a broken policy degrades to nothing instead of to
        today."""
        write_routing(self.vault,
                      "routing:\n  order: [deepseek, claude]\n  enabled: []\n")
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["enabled"], "claude")
        self.assertEqual(fields["start"], "claude")
        self.assertEqual(fields["model"], "sonnet")

    def test_an_absent_dsh_removes_deepseek_from_the_choice(self):
        """Adversarial where: a family whose CLI is not on PATH stays in the
        printed choice, so the dispatcher offers a route this machine cannot
        run."""
        pin_clis(self, "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        self.assertNotIn("deepseek", out)
        fields = one_line(out)
        self.assertEqual(fields["enabled"], "claude")
        self.assertEqual(fields["start"], "claude")
        self.assertEqual(fields["walk"], "claude")
        self.assertEqual(fields["host"], "claude-code")
        self.assertEqual(fields["model"], "sonnet")
        self.assertIn("dsh", err)


class SizeReadingTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_complexity_overrides_the_plan_read(self):
        """Adversarial where: `--complexity` is ignored in favor of the plan,
        or an ad-hoc size is read as an unknown letter instead of a
        letter."""
        pin_clis(self, *ALL_COMMANDS)
        write_routing(self.vault, (
            "routing:\n"
            "  order: [deepseek, kimi, chatgpt, claude]\n"
            "  enabled: [deepseek, kimi, chatgpt, claude]\n"))
        code, out, err = explain("TASK-1", plan_path(self.vault),
                                 extra=["--complexity", "L"])
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["size"], "L")
        self.assertEqual(fields["walk"], "deepseek,kimi,chatgpt")
        code, out, err = explain("TASK-1", plan_path(self.vault),
                                 extra=["--complexity", "xs"])
        self.assertEqual(code, 0, err)
        self.assertEqual(one_line(out)["size"], "XS")

    def test_a_task_missing_from_the_plan_is_medium_with_a_warning(self):
        """Adversarial where: a task id the plan does not carry crashes, or
        starts no walk without saying why."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-999", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["size"], "M")
        self.assertEqual(fields["walk"], "deepseek,claude")
        self.assertIn("TASK-999", err)
        self.assertIn("medium", err)

    def test_a_task_line_without_a_size_is_medium_with_a_warning(self):
        """Adversarial where: a task line carrying no `complexity:` field is
        read as a letter, or read as no climb instead of medium."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-4", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        self.assertEqual(one_line(out)["size"], "M")
        self.assertIn("TASK-4", err)
        self.assertIn("medium", err)

    def test_no_plan_and_no_size_is_medium_with_a_warning(self):
        """Adversarial where: an ad-hoc explanation without a plan file fails
        rather than naming the size it assumed."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2")
        self.assertEqual(code, 0, err)
        self.assertEqual(one_line(out)["size"], "M")
        self.assertIn("medium", err)

    def test_an_unreadable_plan_file_exits_one_and_names_it(self):
        """Adversarial where: a misspelled plan path is reported as a medium
        task, so the reader never learns the size was never read."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", "no-such-plan.md")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("cannot read", err)
        self.assertIn("no-such-plan.md", err)

    def test_an_unusable_complexity_value_falls_back_to_medium(self):
        """Adversarial where: a size outside XS, S, M and L is taken as
        written, fails the command, or is silently reported as if no size had
        been supplied at all."""
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault),
                                 extra=["--complexity", "XL"])
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["size"], "M")
        self.assertIn("XL", fields["reason"])
        self.assertIn("XL", err)


class ReadOnlyTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_explain_writes_nothing_to_the_vault_or_the_logs(self):
        """Adversarial where: the read-only surface records a route row, a
        report, a usage row or a cache file, so an explanation costs a write
        into the project the human has not seen."""
        pin_clis(self, "dsh", "claude")
        for routing in (
                "routing:\n  order: [deepseek, claude]\n"
                "  enabled: [deepseek, claude]\n",
                "routing:\n  order: [deepseek, kimi\n"):
            with self.subTest(routing=routing.splitlines()[-1]):
                write_routing(self.vault, routing)
                before = tree_snapshot(self.project)
                code, out, err = explain("TASK-2", plan_path(self.vault))
                self.assertEqual(code, 0, err)
                self.assertEqual(tree_snapshot(self.project), before)
                for path in ("meta/route-log.jsonl", "meta/usage.yaml",
                             "meta/station-log.jsonl"):
                    self.assertFalse((self.vault / path).exists(), path)
                self.assertFalse((self.vault / "tmp").exists())

    def test_explain_records_no_usage_row(self):
        """Adversarial where: the invocation record counts an explanation as
        a dispatch, or the record write happens before the command knows it
        is read-only."""
        pin_clis(self, "dsh", "claude")
        code, _, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        self.assertFalse((self.vault / "meta" / "usage.yaml").exists())


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_usage_errors_exit_one_and_never_two(self):
        """Adversarial where: a malformed invocation exits 2, which the hook
        runtime reads as a block, or reports success with no agent."""
        cases = {
            "no arguments": [],
            "no agent": ["--explain", "--task", "TASK-1"],
            "no task": ["--explain", "builder"],
            "unknown flag": ["--explain", "builder", "--task", "TASK-1",
                             "--nope"],
            "flag without a value": ["--explain", "builder", "--task"],
            "two agents": ["--explain", "builder", "tester", "--task",
                           "TASK-1"],
            "task id with whitespace": ["--explain", "builder", "--task",
                                        "TASK 1"],
            "agent name with whitespace": ["--explain", "the builder",
                                           "--task", "TASK-1"],
        }
        for name, argv in cases.items():
            with self.subTest(name=name):
                code, out, err = run_explain(argv)
                self.assertEqual(code, 1, err)
                self.assertNotEqual(code, 2)
                self.assertEqual(out, "")
                self.assertIn("compass dispatch", err)

    def test_a_run_with_no_family_present_exits_one_and_writes_nothing(self):
        """Adversarial where: the run path, with no enabled family's command
        on this machine, spawns something, records a route row or leaves a
        report behind instead of refusing."""
        pin_clis(self)
        code, out, err = run_explain(["builder", "--task", "TASK-1",
                                      "--plan", plan_path(self.vault)])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("nothing can run", err)
        self.assertFalse((self.vault / "meta" / "route-log.jsonl").exists())
        self.assertFalse((self.vault / "tmp").exists())

    def test_the_help_flag_prints_the_usage(self):
        """Adversarial where: `compass dispatch --help` reports an unknown
        argument instead of the usage, leaving the flags undiscoverable."""
        code, out, err = run_explain(["--help"])
        self.assertEqual(code, 0, err)
        self.assertIn("usage: compass dispatch", out)
        self.assertEqual(err, "")

    def test_the_command_is_registered_once_and_reachable(self):
        """Adversarial where: `dispatch` is missing from `COMMAND_SPECS`, is
        registered twice, or its module is not the one dispatch reaches."""
        names = [name for name, _ in maincli.COMMAND_SPECS]
        self.assertEqual(names.count("dispatch"), 1)
        self.assertIn("dispatch", maincli.VALID_COMMANDS)
        pin_clis(self, "dsh", "claude")
        code, out, err = explain("TASK-2", plan_path(self.vault))
        self.assertEqual(code, 0, err)
        self.assertEqual(one_line(out)["task"], "TASK-2")

    def test_inline_flag_values_are_read(self):
        """Adversarial where: only the space-separated flag form is parsed,
        so `--task=...` reaches the command as an unknown argument."""
        pin_clis(self, "dsh", "claude")
        code, out, err = run_explain([
            "--explain", "builder", "--task=TASK-1",
            f"--plan={plan_path(self.vault)}"])
        self.assertEqual(code, 0, err)
        fields = one_line(out)
        self.assertEqual(fields["task"], "TASK-1")
        self.assertEqual(fields["size"], "S")


class SubprocessVaultTests(unittest.TestCase):
    def test_explain_reads_a_plans_task_and_writes_nothing(self):
        """Adversarial where: the command run as a subprocess fails on a
        plan file inside a vault, the letter is not read from the plan, or
        the explanation writes into the vault's meta folder."""
        project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, project, True)
        meta = project / ".compass" / "meta"
        meta.mkdir(parents=True)
        plan = project / ".compass" / "plans" / "PLAN-001-fixture.md"
        plan.parent.mkdir(parents=True)
        plan.write_text(PLAN, encoding="utf-8")
        env = dict(os.environ)
        env["CLAUDE_PROJECT_DIR"] = str(project)

        def snapshot():
            return sorted((p.relative_to(meta).as_posix(), p.read_bytes())
                          for p in meta.rglob("*") if p.is_file())

        before = snapshot()
        proc = subprocess.run(
            [sys.executable, str(CLI_DIR / "compass"), "dispatch", "--explain",
             "builder", "--task", "TASK-2", "--plan", str(plan)],
            cwd=project, env=env, capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        fields = parse_line(proc.stdout.strip())
        self.assertEqual(fields["task"], "TASK-2")
        self.assertEqual(fields["size"], "M")
        self.assertEqual(snapshot(), before)


if __name__ == "__main__":
    unittest.main()
