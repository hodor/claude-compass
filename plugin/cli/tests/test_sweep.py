"""Tests for `compass sweep` - the active.md done-task sweep (ADR-014).

Adversarial by design: fenced fake tasks, unchecked descendants under a
checked parent, CRLF input, idempotence, day-heading reuse, and the
dry-run/apply split are each a class of defect the sweep must survive.
"""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import vaultlib  # noqa: E402
from commands import sweep as sweep_cmd  # noqa: E402
from commands import sync as sync_cmd  # noqa: E402


FRONT = "---\ntitle: Active Tasks\nupdated: 2026-08-24\n---\n"

ACTIVE = FRONT + """
# Active Tasks

Preamble prose stays.

- [x] preamble done item with a [[WIKI-link]]
- [ ] preamble open item

## Shipped

- [x] [[PLAN-001]] - first
- [x] [[PLAN-002]] - second

## Mixed initiative

Context prose for the initiative.

- [x] done leaf
- [ ] open leaf
- [x] done parent with open child
  - [ ] the open child
- [x] done parent with done child
  - [x] the done child
  continuation prose of the done parent

## Prose only

No tasks here, just words.

## Fenced

- [ ] real open task

```markdown
- [x] fake task inside a fence
## fake heading inside a fence
```
"""


class SweepFixture(unittest.TestCase):
    def setUp(self):
        tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, tmp, True)
        self.root = tmp / ".compass"
        self.root.mkdir(parents=True)
        (self.root / "active.md").write_text(ACTIVE, encoding="utf-8")

    def sweep(self, apply=True, today="2026-08-28"):
        return sweep_cmd.sweep_active(self.root, apply=apply, today=today)

    def active(self):
        return (self.root / "active.md").read_text(encoding="utf-8")

    def done(self):
        return (self.root / "archive" / "done.md").read_text(encoding="utf-8")


class SweepEngineTests(SweepFixture):
    def test_done_items_leave_active_and_land_verbatim_in_done(self):
        self.sweep()
        self.assertNotIn("- [x] done leaf", self.active())
        self.assertIn("- [x] done leaf", self.done())
        self.assertIn("- [x] preamble done item with a [[WIKI-link]]", self.done())

    def test_open_items_and_preamble_prose_stay(self):
        self.sweep()
        text = self.active()
        self.assertIn("- [ ] preamble open item", text)
        self.assertIn("- [ ] open leaf", text)
        self.assertIn("Preamble prose stays.", text)
        self.assertIn("# Active Tasks", text)

    def test_checked_parent_with_unchecked_child_is_not_done(self):
        self.sweep()
        text = self.active()
        self.assertIn("- [x] done parent with open child", text)
        self.assertIn("- [ ] the open child", text)
        self.assertNotIn("done parent with open child", self.done())

    def test_done_parent_block_moves_with_children_and_continuation(self):
        self.sweep()
        self.assertNotIn("done parent with done child", self.active())
        done = self.done()
        self.assertIn("- [x] done parent with done child", done)
        self.assertIn("  - [x] the done child", done)
        self.assertIn("  continuation prose of the done parent", done)

    def test_all_done_section_moves_wholesale_with_heading_demoted(self):
        self.sweep()
        text = self.active()
        self.assertNotIn("## Shipped", text)
        self.assertNotIn("[[PLAN-001]]", text)
        done = self.done()
        self.assertIn("### Shipped", done)
        self.assertIn("- [x] [[PLAN-001]] - first", done)
        self.assertIn("- [x] [[PLAN-002]] - second", done)

    def test_mixed_section_keeps_heading_and_prose(self):
        self.sweep()
        text = self.active()
        self.assertIn("## Mixed initiative", text)
        self.assertIn("Context prose for the initiative.", text)

    def test_prose_only_section_untouched(self):
        self.sweep()
        self.assertIn("## Prose only", self.active())
        self.assertIn("No tasks here, just words.", self.active())
        self.assertNotIn("Prose only", self.done())

    def test_fenced_fake_tasks_and_headings_never_swept(self):
        self.sweep()
        text = self.active()
        self.assertIn("- [x] fake task inside a fence", text)
        self.assertIn("## fake heading inside a fence", text)
        self.assertIn("- [ ] real open task", text)
        self.assertNotIn("fake task", self.done())

    def test_frontmatter_preserved(self):
        self.sweep()
        self.assertTrue(self.active().startswith(FRONT))

    def test_report_counts(self):
        report = self.sweep()
        # items: preamble done, done leaf, done parent with done child = 3
        # sections wholesale: Shipped = 1
        self.assertEqual(report["sections"], 1)
        self.assertEqual(report["items"], 3)

    def test_idempotent_second_run_is_a_noop(self):
        self.sweep()
        after_first = self.active()
        done_first = self.done()
        report = self.sweep()
        self.assertEqual((report["items"], report["sections"]), (0, 0))
        self.assertEqual(self.active(), after_first)
        self.assertEqual(self.done(), done_first)

    def test_dry_run_touches_nothing(self):
        report = self.sweep(apply=False)
        self.assertEqual(report["items"], 3)
        self.assertEqual(report["sections"], 1)
        self.assertEqual(self.active(), ACTIVE)
        self.assertFalse((self.root / "archive" / "done.md").exists())

    def test_missing_active_is_a_noop(self):
        (self.root / "active.md").unlink()
        report = self.sweep()
        self.assertEqual((report["items"], report["sections"]), (0, 0))

    def test_crlf_input_survives(self):
        crlf = ACTIVE.replace("\n", "\r\n")
        (self.root / "active.md").write_bytes(crlf.encode("utf-8"))
        self.sweep()
        self.assertIn("- [ ] open leaf", self.active())
        self.assertIn("- [x] done leaf", self.done())

    def test_uppercase_x_counts_as_done(self):
        (self.root / "active.md").write_text(
            FRONT + "\n## S\n\n- [X] shouted done\n- [ ] open\n", encoding="utf-8"
        )
        self.sweep()
        self.assertNotIn("shouted done", self.active())
        self.assertIn("- [X] shouted done", self.done())

    def test_day_heading_reused_within_a_day_and_new_on_a_new_day(self):
        (self.root / "active.md").write_text(
            FRONT + "\n## A\n\n- [x] one\n- [ ] keep\n", encoding="utf-8"
        )
        self.sweep(today="2026-08-28")
        (self.root / "active.md").write_text(
            FRONT + "\n## A\n\n- [x] two\n- [ ] keep\n", encoding="utf-8"
        )
        self.sweep(today="2026-08-28")
        self.assertEqual(self.done().count("## 2026-08-28"), 1)
        (self.root / "active.md").write_text(
            FRONT + "\n## A\n\n- [x] three\n- [ ] keep\n", encoding="utf-8"
        )
        self.sweep(today="2026-08-29")
        self.assertEqual(self.done().count("## 2026-08-29"), 1)


class SweepCliTests(SweepFixture):
    def run_cli(self, args):
        import contextlib
        import io

        cwd = os.getcwd()
        os.chdir(self.root.parent)
        buf = io.StringIO()
        try:
            with contextlib.redirect_stdout(buf):
                code = sweep_cmd.run(args)
        finally:
            os.chdir(cwd)
        return code, buf.getvalue()

    def test_default_is_dry_run(self):
        code, out = self.run_cli([])
        self.assertEqual(code, 0)
        self.assertIn("would sweep", out)
        self.assertEqual(self.active(), ACTIVE)

    def test_apply_sweeps(self):
        code, out = self.run_cli(["--apply"])
        self.assertEqual(code, 0)
        self.assertIn("swept", out)
        self.assertNotIn("- [x] done leaf", self.active())


class SweepSyncIntegrationTests(SweepFixture):
    def setUp(self):
        super().setUp()
        (self.root / "meta").mkdir()
        (self.root / "index.md").write_text(
            "# Index\n\n## Specs\n\n## Lessons\n", encoding="utf-8"
        )
        (self.root / "meta" / "lessons-catalog.yaml").write_text(
            "lessons:\n", encoding="utf-8"
        )

    def test_sync_runs_the_sweep(self):
        report = sync_cmd.sync(self.root)
        self.assertEqual(report["active_swept"]["items"], 3)
        self.assertEqual(report["active_swept"]["sections"], 1)
        self.assertNotIn("- [x] done leaf", self.active())

    def test_sync_report_names_the_sweep_only_when_it_moved_something(self):
        text = sync_cmd.format_report(sync_cmd.sync(self.root))
        self.assertIn("active.md swept", text)
        text = sync_cmd.format_report(sync_cmd.sync(self.root))
        self.assertNotIn("active.md swept", text)


class ValidateDriftWarningTests(SweepFixture):
    def test_validate_warns_on_lingering_done_items(self):
        from commands import validate as validate_cmd

        (self.root / "meta").mkdir()
        (self.root / "index.md").write_text("# Index\n", encoding="utf-8")
        errors, warnings = validate_cmd.check_vault(self.root)
        self.assertTrue(any(w.startswith("active_done:") for w in warnings))

    def test_no_warning_when_clean(self):
        from commands import validate as validate_cmd

        self.sweep()
        (self.root / "meta").mkdir()
        (self.root / "index.md").write_text("# Index\n", encoding="utf-8")
        errors, warnings = validate_cmd.check_vault(self.root)
        self.assertFalse(any(w.startswith("active_done:") for w in warnings))


class OpenTaskFixture(SweepFixture):
    def write_active(self, body):
        (self.root / "active.md").write_text(FRONT + body, encoding="utf-8")


# An open task under each list marker markdown allows, bare and quoted.
OPEN_MARKERS = ("- [ ] B", "* [ ] B", "+ [ ] B", "1. [ ] B", "12) [ ] B", "- [ ]", "> - [ ] B")


class OpenTaskKeepsItsSectionTests(OpenTaskFixture):
    """Adversarial where: an open task sits somewhere the item grammar does not
    attach to a top-level task, so its section reads as all done."""

    def assert_section_stays(self, open_line):
        report = self.sweep()
        self.assertEqual((report["items"], report["sections"]), (1, 0), self.active())
        self.assertIn("## Next Up", self.active())
        self.assertIn(open_line, self.active().split("\n"))
        self.assertNotIn(open_line, self.done().split("\n"))
        self.assertNotIn("- [x] A", self.active())

    def test_an_open_task_under_a_plain_bullet_keeps_its_section(self):
        self.write_active("\n## Next Up\n\n- [x] A\n- Group\n  - [ ] B\n")
        self.assert_section_stays("  - [ ] B")
        self.assertIn("- Group", self.active())

    def test_a_tab_indented_open_task_keeps_its_section(self):
        self.write_active("\n## Next Up\n\n- [x] A\n- Group\n\t- [ ] B\n")
        self.assert_section_stays("\t- [ ] B")

    def test_an_open_task_of_any_marker_at_any_indent_keeps_its_section(self):
        for task in OPEN_MARKERS:
            for indent in ("", "    "):
                with self.subTest(task=task, indent=indent):
                    self.write_active(f"\n## Next Up\n\n- [x] A\n- Group\n{indent}{task}\n")
                    self.assert_section_stays(indent + task)


class DoneParentWithOpenDescendantTests(OpenTaskFixture):
    def assert_parent_stays(self, block):
        body = "\n## S\n\n- [x] A\n" + block
        self.write_active(body)
        report = self.sweep()
        self.assertEqual((report["items"], report["sections"]), (0, 0), self.active())
        self.assertEqual(self.active(), FRONT + body)
        self.assertFalse((self.root / "archive" / "done.md").exists())

    def test_a_done_parent_stays_while_a_child_of_any_marker_is_open(self):
        for task in OPEN_MARKERS:
            for indent in ("  ", "\t"):
                with self.subTest(task=task, indent=indent):
                    self.assert_parent_stays(f"{indent}{task}\n")

    def test_a_done_parent_stays_while_a_grandchild_under_a_plain_bullet_is_open(self):
        self.assert_parent_stays("  - Group\n\n    * [ ] B\n")

    def test_a_done_parent_stays_while_a_child_after_an_indented_fence_is_open(self):
        self.assert_parent_stays("  ```\n  code\n  ```\n  - [ ] B\n")


class FencedOpenTaskTests(OpenTaskFixture):
    def test_an_open_task_in_a_fence_does_not_keep_a_done_section(self):
        self.write_active("\n## S\n\n- [x] A\n\n```\n- [ ] sample\n  * [ ] sample\n```\n")
        report = self.sweep()
        self.assertEqual(report["sections"], 1)
        self.assertNotIn("## S", self.active())
        self.assertIn("- [ ] sample", self.done())

    def test_an_indented_fence_moves_with_its_done_parent(self):
        fence = "  ```\n  - [ ] sample\n\n  1. [ ] sample\n  ```\n"
        self.write_active("\n## S\n\n- [x] A\n" + fence + "- [ ] keep\n")
        report = self.sweep()
        self.assertEqual(report["items"], 1, self.active())
        self.assertEqual(self.active(), FRONT + "\n## S\n\n- [ ] keep\n")
        self.assertIn("- [x] A\n" + fence, self.done())


class SweepKeepsAFencedBlockWholeTests(OpenTaskFixture):
    """Adversarial where: a fence inside a done item has a line at column 0, so
    the move takes one fence delimiter and leaves the other."""

    FENCES = {
        "content at column 0": "  ```\ncode\n  ```\n",
        "closer at column 0": "  ```\n  code\n```\n",
    }

    def test_a_done_item_moves_its_whole_fence_whatever_the_indent_of_its_lines(self):
        for name, fence in self.FENCES.items():
            with self.subTest(name):
                self.write_active("\n## S\n\n- [x] A\n" + fence + "- [ ] keep\n")
                report = self.sweep()
                self.assertEqual(report["items"], 1, self.active())
                self.assertEqual(self.active(), FRONT + "\n## S\n\n- [ ] keep\n")
                self.assertIn("- [x] A\n" + fence, self.done())

    def test_an_indented_fence_that_never_closes_stays_in_active(self):
        rest = "  ```\n  code\n- [ ] keep\n"
        self.write_active("\n## S\n\n- [x] A\n" + rest + "\n## T\n\n- [ ] other\n")
        self.sweep()
        self.assertIn(rest, self.active())
        self.assertNotIn("keep", self.done())


class QuotedFenceTests(OpenTaskFixture):
    def test_an_open_task_in_a_quoted_fence_does_not_keep_a_done_section(self):
        self.write_active("\n## S\n\n- [x] A\n\n> ```\n> - [ ] sample\n> ```\n")
        self.assertEqual(self.sweep()["sections"], 1)

    def test_a_quoted_fence_that_never_closes_ends_with_its_quote(self):
        self.write_active("\n## S\n\n- [x] A\n\n> ```\n\n- Group\n  - [ ] B\n")
        self.assertEqual(self.sweep()["sections"], 0)
        self.assertIn("  - [ ] B", self.active())


class DoneParentWithAWrappedLineTests(OpenTaskFixture):
    def test_a_done_parent_stays_while_a_child_after_its_wrapped_line_is_open(self):
        for gap in ("", "\n"):
            with self.subTest(gap=gap):
                body = f"\n## S\n\n- [x] A\nwraps here\n{gap}  - [ ] B\n"
                self.write_active(body)
                self.assertEqual(self.sweep()["items"], 0, self.active())
                self.assertEqual(self.active(), FRONT + body)

    def test_a_done_item_leaves_when_the_open_task_belongs_to_a_later_item(self):
        for between in ("- Group\n", "\nprose\n"):
            with self.subTest(between=between):
                self.write_active(f"\n## S\n\n- [x] A\n{between}  - [ ] B\n")
                self.assertEqual(self.sweep()["items"], 1, self.active())
                self.assertNotIn("- [x] A", self.active())


class ValidateOpenTaskInDoneLogTests(SweepFixture):
    DONE = (
        sweep_cmd.DONE_HEADER
        + "\n## 2026-08-28\n\n### Next Up\n- [x] A\n- Group\n  - [ ] B\n\t* [ ] C\n"
        + "1. [ ] D\n```\n- [ ] fenced sample\n```\n"
        + "\n### Next Up\n- [x] A\n- Group\n  - [ ] B\n"
    )

    def warnings(self):
        from commands import validate as validate_cmd

        (self.root / "index.md").write_text("# Index\n", encoding="utf-8")
        errors, warnings = validate_cmd.check_vault(self.root)
        self.assertEqual(errors, [])
        return [w for w in warnings if w.startswith("done_open_task:")]

    def test_validate_names_each_open_task_line_in_the_done_log_and_leaves_it_as_is(self):
        path = self.root / "archive" / "done.md"
        path.parent.mkdir()
        path.write_bytes(self.DONE.encode("utf-8"))
        (self.root / "active.md").write_text(FRONT, encoding="utf-8")
        expected = [
            f"done_open_task: archive/done.md:{number}: {line.strip()}"
            for number, line in enumerate(self.DONE.split("\n"), start=1)
            if "[ ]" in line and "fenced" not in line
        ]
        self.assertEqual(len(expected), 4)
        self.assertEqual(self.warnings(), expected)
        self.assertEqual(path.read_bytes(), self.DONE.encode("utf-8"))

    def test_validate_is_silent_about_a_done_log_that_is_absent_or_holds_no_open_task(self):
        self.assertEqual(self.warnings(), [])
        self.sweep()
        self.assertEqual(self.warnings(), [])


class ValidateOpenTaskListedAgainTests(SweepFixture):
    warnings = ValidateOpenTaskInDoneLogTests.warnings

    def log(self, *open_lines):
        path = self.root / "archive" / "done.md"
        path.parent.mkdir(exist_ok=True)
        path.write_text(
            sweep_cmd.DONE_HEADER + "\n## 2026-08-28\n\n" + "\n".join(open_lines) + "\n",
            encoding="utf-8")

    def listed(self, name, text):
        (self.root / name).write_text(FRONT + "\n## S\n\n" + text + "\n", encoding="utf-8")

    def test_a_task_listed_again_under_its_id_is_no_longer_warned(self):
        self.log("  - [ ] TASK-012: old words")
        for name in ("active.md", "backlog.md"):
            with self.subTest(name):
                self.listed("active.md", "- [ ] TASK-0120: another task, after TASK-9")
                self.listed("backlog.md", "TASK-012 in prose")
                self.assertEqual(len(self.warnings()), 1)
                self.listed(name, "- [ ] TASK-012: new words")
                self.assertEqual(self.warnings(), [])

    def test_a_task_without_an_id_listed_again_with_its_text_is_no_longer_warned(self):
        self.log("\t* [ ] write   the\tguide", "1. [ ] ship it")
        for name in ("active.md", "backlog.md"):
            with self.subTest(name):
                self.listed("active.md", "```\n- [ ] write the guide\n```")
                self.listed("backlog.md", "- [ ] write the guide book")
                self.assertEqual(len(self.warnings()), 2)
                self.listed(name, "- [ ] write the  guide")
                self.assertEqual(len(self.warnings()), 1)
                self.assertIn("ship it", self.warnings()[0])


class ValidateOpenTaskCheckedInDoneLogTests(SweepFixture):
    warnings = ValidateOpenTaskInDoneLogTests.warnings
    log = ValidateOpenTaskListedAgainTests.log

    def test_a_task_the_done_log_also_holds_checked_is_not_warned(self):
        rows = {
            "by id": ("  - [ ] TASK-012: old words", "- [x] TASK-012: new words"),
            "by text": ("\t* [ ] write   the\tguide", "1. [X] write the guide"),
        }
        for name, (open_line, checked_line) in rows.items():
            with self.subTest(name):
                self.log(open_line, "```", checked_line, "```", "- [x] TASK-9: another")
                self.assertEqual(len(self.warnings()), 1)
                self.log(open_line, checked_line)
                self.assertEqual(self.warnings(), [])

    def test_a_task_listed_again_and_then_swept_stays_silent(self):
        self.log("  - [ ] TASK-012: ship it")
        (self.root / "active.md").write_text(
            FRONT + "\n## S\n\n- [x] TASK-012: ship it\n", encoding="utf-8")
        self.sweep()
        self.assertNotIn("TASK-012", self.active())
        self.assertEqual(self.warnings(), [])


CLI = Path(__file__).resolve().parents[1]

# One `compass sync` in its own process. It waits for the `go` file so every
# process starts together, and holds its rewrite of active.md back by the given
# delay: processes that sweep unserialised have all read active.md before the
# first one rewrites it, and a later one appends to done.md after an earlier one.
SYNC_CHILD = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import vaultlib
from commands import sync
root, ready, go, delay = Path(sys.argv[2]), Path(sys.argv[3]), Path(sys.argv[4]), float(sys.argv[5])
real_write = vaultlib.write_text_lf
def slow_write(path, text):
    if Path(path).name == "active.md":
        time.sleep(delay)
    real_write(path, text)
vaultlib.write_text_lf = slow_write
ready.write_text("", encoding="utf-8")
while not go.exists():
    time.sleep(0.005)
sync.sync(root)
"""


class ConcurrentSyncTests(SweepFixture):
    def test_syncs_run_at_once_sweep_each_block_once(self):
        (self.root / "meta").mkdir()
        scratch = self.root.parent
        go = scratch / "go"
        ready = [scratch / f"ready-{n}" for n in range(3)]
        children = [
            subprocess.Popen(
                [sys.executable, "-c", SYNC_CHILD, str(CLI), str(self.root), str(mark), str(go), str(0.5 * turn)],
                cwd=scratch, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            for turn, mark in enumerate(ready, start=1)
        ]
        for child in children:
            self.addCleanup(child.kill)
        deadline = time.monotonic() + 30
        while not all(mark.exists() for mark in ready) and time.monotonic() < deadline:
            time.sleep(0.01)
        go.write_text("", encoding="utf-8")
        for child in children:
            _, errors = child.communicate(timeout=60)
            self.assertEqual(child.returncode, 0, errors)

        done = self.done()
        for block in ("- [x] done leaf", "### Shipped", "- [x] [[PLAN-001]] - first",
                      "- [x] preamble done item with a [[WIKI-link]]"):
            self.assertEqual(done.count(block), 1, f"{block!r} in done.md:\n{done}")


if __name__ == "__main__":
    unittest.main()
