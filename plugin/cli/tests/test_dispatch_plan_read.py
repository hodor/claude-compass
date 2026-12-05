"""Tests for `compass dispatch --explain` reading a plan file that cannot be
decoded, and for the module docstring describing only what the code does.

Adversarial themes: a non-UTF-8 plan escaping the read error, so maincli's
catch-all records a bug under `.compass/tmp/compass-bugs` and writes into the
vault the explanation promised to leave alone; a docstring claiming that a run
path which the code never reaches is "not built yet".
"""

import io
import os
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
from commands import dispatch  # noqa: E402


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


def make_project(test_case):
    """A temp project with no plan, pointed at by the environment."""
    tmp = Path(tempfile.mkdtemp())
    test_case.addCleanup(shutil.rmtree, tmp, True)
    vault = tmp / ".compass"
    (vault / "meta").mkdir(parents=True)
    (vault / "plans").mkdir()
    set_env(test_case, "CLAUDE_PROJECT_DIR", str(tmp))
    clear_model_env(test_case)
    return tmp, vault


def run_dispatch(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["dispatch"] + list(argv))
    return code, out.getvalue(), err.getvalue()


def tree_snapshot(root):
    snapshot = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root).as_posix()
        snapshot[rel] = path.read_bytes() if path.is_file() else None
    return snapshot


class UndecodablePlanTests(unittest.TestCase):
    def setUp(self):
        self.project, self.vault = make_project(self)

    def test_an_undecodable_plan_exits_one_and_writes_nothing(self):
        """Adversarial where: an invalid UTF-8 byte raises past the read error,
        so maincli's catch-all captures a bug record under `.compass/tmp` and
        the read-only explanation writes into the vault it promised to leave
        alone."""
        plan = self.vault / "plans" / "PLAN-002-bytes.md"
        plan.write_bytes(b"---\ntitle: \xff\xfe broken\n---\n")
        before = tree_snapshot(self.vault)
        code, out, err = run_dispatch(
            ["--explain", "builder", "--task", "TASK-1", "--plan", str(plan)])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("cannot read the plan file", err)
        self.assertIn("PLAN-002-bytes.md", err)
        self.assertEqual(tree_snapshot(self.vault), before)
        self.assertFalse((self.vault / "tmp").exists())
        self.assertFalse((self.vault / "tmp" / "compass-bugs").exists())

    def test_a_plan_with_a_bom_is_still_read(self):
        """Adversarial where: catching the decode error also swallows a plan
        that only carries the BOM a Windows editor writes."""
        plan = self.vault / "plans" / "PLAN-003-bom.md"
        plan.write_text(
            "\ufeff---\ntitle: bom\n---\n\n"
            "- [ ] TASK-1: a small thing - complexity: S\n",
            encoding="utf-8")
        code, out, err = run_dispatch(
            ["--explain", "builder", "--task", "TASK-1", "--plan", str(plan)])
        self.assertEqual(code, 0, err)
        self.assertIn("size=S", out)


class DocstringTests(unittest.TestCase):
    def test_the_docstring_does_not_claim_a_run_path_is_missing(self):
        """Adversarial where: the module docstring promises a build state the
        code does not expose, instead of describing the message and exit 1 a
        dispatch without `--explain` actually produces."""
        doc = dispatch.__doc__ or ""
        self.assertNotIn("not built", doc.lower())
        self.assertIn("exits 1", doc)


if __name__ == "__main__":
    unittest.main()
