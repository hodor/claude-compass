"""Every `compass dispatch` command a shipped skill tells the orchestrator to
run is one the dispatch command accepts.

The research, conventions and build skills spell out dispatch command lines.
Each line is lifted from the skill text, its placeholders filled with
concrete values, and handed to `commands.dispatch.run`: the `--explain` form
runs for real and must print a choice, and the run form must reach the run
step carrying the brief and the declared files, with the child launch
replaced so no model starts.

Adversarial themes: a skill naming a flag dispatch rejects, a brief or files
list dropped between the skill's command and the run, and a skill command
that combines `--files` with `--plan`.
"""

import io
import os
import re
import shlex
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

CLI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI_DIR))

from commands import dispatch  # noqa: E402

SKILLS = CLI_DIR.parent / "skills"
SKILL_FILES = ("research", "conventions", "build")
COMMAND = re.compile(r"`(compass dispatch [^`]+)`")


def skill_commands(name):
    text = (SKILLS / name / "SKILL.md").read_text(encoding="utf-8")
    return [m.group(1) for m in COMMAND.finditer(text)]


def fill(command, plan_path):
    """The command with each placeholder replaced by a concrete value."""
    command = re.sub(r'"<[^>]*>"', '"one line of instruction"', command)
    command = re.sub(
        r"--files <[^>]*>",
        "--files .compass/research/RESEARCH-001-alpha.md,.compass/x.md",
        command,
    )
    command = command.replace("<plan file>", plan_path)
    command = command.replace("<axis>", "alpha")
    command = command.replace("TASK-NNN", "TASK-001")
    command = command.replace("<agent>", "builder")
    leftover = re.search(r"<[^>]*>", command)
    if leftover:
        raise AssertionError(f"unfilled placeholder {leftover.group()} in {command}")
    return command


class SkillDispatchCommandsParse(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp()) / "a project dir"
        self.tmp.mkdir()
        self.addCleanup(shutil.rmtree, self.tmp.parent, True)
        (self.tmp / ".compass" / "meta").mkdir(parents=True)
        self.plan = self.tmp / "PLAN-001.md"
        self.plan.write_text(
            "- [ ] TASK-001 [M] do it files: [src/a.py]\n", encoding="utf-8"
        )
        env = mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.tmp)})
        env.start()
        self.addCleanup(env.stop)

    def run_dispatch(self, command):
        args = shlex.split(command)[2:]
        out, err = io.StringIO(), io.StringIO()
        seen = {}

        def fake_run_path(options, choice, config, warnings):
            seen.update(options)
            return 0

        with mock.patch.object(dispatch, "_run_path", fake_run_path), \
                redirect_stdout(out), redirect_stderr(err):
            code = dispatch.run(args)
        return code, out.getvalue(), err.getvalue(), seen

    def commands(self):
        found = []
        for name in SKILL_FILES:
            for raw in skill_commands(name):
                found.append((name, raw, fill(raw, shlex.quote(self.plan.as_posix()))))
        return found

    def test_the_skills_name_dispatch_commands_to_check(self):
        names = {name for name, _, _ in self.commands()}
        self.assertEqual(names, set(SKILL_FILES))
        runs = [c for _, c, _ in self.commands() if "--explain" not in c]
        self.assertTrue(any("--brief" in c and "--files" in c for c in runs))

    def test_every_skill_dispatch_command_is_accepted(self):
        for name, raw, command in self.commands():
            with self.subTest(skill=name, command=raw):
                code, out, err, seen = self.run_dispatch(command)
                self.assertEqual(code, 0, f"{command}\n{err}")
                self.assertNotIn("unknown argument", err)
                if "--explain" in command:
                    self.assertTrue(out.startswith("explain: "), out)
                    self.assertEqual(seen, {}, "an explain run must not run")
                else:
                    self.assertEqual(seen.get("agent"), shlex.split(command)[2])

    def test_a_brief_run_reaches_the_run_step_with_its_brief_and_files(self):
        for name, raw, command in self.commands():
            if "--explain" in command or "--brief" not in command:
                continue
            with self.subTest(skill=name, command=raw):
                code, _, err, seen = self.run_dispatch(command)
                self.assertEqual(code, 0, err)
                self.assertEqual(seen["brief"], "one line of instruction")
                self.assertEqual(
                    seen["files"],
                    [".compass/research/RESEARCH-001-alpha.md", ".compass/x.md"],
                )
                self.assertIsNone(seen["plan"])

    def test_no_skill_command_declares_files_twice(self):
        for name, raw, _ in self.commands():
            with self.subTest(skill=name, command=raw):
                self.assertFalse("--files" in raw and "--plan" in raw, raw)

    def test_the_parser_still_rejects_an_unknown_flag(self):
        code, _, err, seen = self.run_dispatch(
            "compass dispatch researcher --task research-alpha --bogus x")
        self.assertEqual(code, 1)
        self.assertIn("unknown argument --bogus", err)
        self.assertEqual(seen, {})

    def test_files_with_plan_is_refused_before_the_run_step(self):
        code, _, err, seen = self.run_dispatch(
            f"compass dispatch builder --task TASK-001 --plan {shlex.quote(self.plan.as_posix())} "
            f"--brief x --files a.py")
        self.assertEqual(code, 1)
        self.assertIn("give one of them", err)
        self.assertEqual(seen, {})


if __name__ == "__main__":
    unittest.main()
