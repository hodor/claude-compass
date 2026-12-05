"""Tests for `compass routing`, the report of what ran and what it cost.

Adversarial themes: an empty log crashing or exiting nonzero, an unpriced
model reported as zero dollars, an unknown model never named, a row with no
usage shown as zero tokens, a malformed line emptying the report, groups
printed out of cost order, a totals line that does not add up, `--json` that
does not parse or loses a row, a usage error exiting 2 (which the hook
runtime reads as a block), and a report that rewrites the log it reads.

The printed interface pinned here: one line starting `routing: ` per family,
model and agent with `family=`, `model=`, `agent=`, `tasks=`, `tokens=` and
`usd=`, then one `routing: totals ` line. `--json` prints one object with
`log`, `rows` and `totals`.
"""

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
import uuid
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402

TUESDAY_PEAK = "2026-12-01T02:00:00Z"


def set_env(test_case, name, value):
    old = os.environ.get(name)
    os.environ[name] = value
    test_case.addCleanup(
        lambda: os.environ.__setitem__(name, old) if old is not None
        else os.environ.pop(name, None))


def make_project(test_case):
    """A temp project with an empty `.compass/meta` folder."""
    root = Path(tempfile.gettempdir()) / f"routing-{uuid.uuid4().hex}"
    root.mkdir()
    test_case.addCleanup(shutil.rmtree, root, True)
    vault = root / ".compass"
    (vault / "meta").mkdir(parents=True)
    set_env(test_case, "CLAUDE_PROJECT_DIR", str(root))
    return root, vault


def write_log(vault, rows, text=None):
    """Write route rows as JSON lines, or the raw `text`."""
    path = vault / "meta" / "route-log.jsonl"
    if text is not None:
        path.write_text(text, encoding="utf-8")
        return path
    path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    return path


def run_routing(argv=()):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["routing"] + list(argv))
    return code, out.getvalue(), err.getvalue()


def report_lines(output):
    return [line for line in output.splitlines() if line.strip()]


def fields(line):
    """The key=value fields of one report line."""
    prefix = "routing: totals " if line.startswith("routing: totals ") \
        else "routing: "
    if not line.startswith(prefix):
        raise AssertionError(f"not a routing line: {line!r}")
    body = line[len(prefix):]
    parsed = {}
    for part in body.split(" "):
        if "=" not in part:
            continue
        key, _separator, value = part.partition("=")
        parsed[key] = value
    return parsed


def group_lines(output):
    return [line for line in report_lines(output)
            if line.startswith("routing: family=")]


def totals_line(output):
    found = [line for line in report_lines(output)
             if line.startswith("routing: totals ")]
    if len(found) != 1:
        raise AssertionError(f"expected one totals line, got {found!r}")
    return found[0]


def deepseek_row(task="TASK-1", agent="builder", ts=TUESDAY_PEAK,
                 input_tokens=1_000_000):
    return {
        "dispatch_id": "d-1", "ts": ts, "agent": agent, "task": task,
        "family": "deepseek", "model": "deepseek-flash", "attempt": 1,
        "outcome": "ok", "failure": None,
        "report": ".compass/tmp/dispatch/d-1/report.md",
        "usage": {"inputTokens": input_tokens},
    }


class EmptyAndArgumentsTests(unittest.TestCase):
    def test_a_missing_log_prints_one_line_and_exits_zero(self):
        """Adversarial where: a project with no dispatch yet is an error, or
        the report prints nothing at all."""
        make_project(self)
        code, out, err = run_routing()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        lines = report_lines(out)
        self.assertEqual(len(lines), 1)
        self.assertIn("no route log rows", lines[0])

    def test_an_empty_log_prints_one_line_and_exits_zero(self):
        """Adversarial where: an empty route log crashes the report."""
        _root, vault = make_project(self)
        write_log(vault, [], text="")
        code, out, err = run_routing()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(len(report_lines(out)), 1)
        self.assertIn("no route log rows", report_lines(out)[0])

    def test_a_bad_argument_exits_one_never_two(self):
        """Adversarial where: a usage error exits 2 and the hook runtime
        blocks the write that ran it."""
        make_project(self)
        code, out, err = run_routing(["--nonsense"])
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("unknown argument", err)
        self.assertIn("usage:", err)

    def test_help_prints_the_usage(self):
        """Adversarial where: the command has no usage text and --help
        crashes through to the argument parser."""
        make_project(self)
        code, out, err = run_routing(["--help"])
        self.assertEqual(code, 0)
        self.assertIn("usage: compass routing", out)
        self.assertEqual(err, "")


class ReportTests(unittest.TestCase):
    def test_one_line_per_group_names_the_figure(self):
        """Adversarial where: a priced DeepSeek row is not printed, or its
        dollar figure is rounded to zero."""
        _root, vault = make_project(self)
        write_log(vault, [deepseek_row()])
        code, out, _err = run_routing()
        self.assertEqual(code, 0)
        lines = group_lines(out)
        self.assertEqual(len(lines), 1)
        parsed = fields(lines[0])
        self.assertEqual(parsed["family"], "deepseek")
        self.assertEqual(parsed["model"], "deepseek-flash")
        self.assertEqual(parsed["agent"], "builder")
        self.assertEqual(parsed["tasks"], "1")
        self.assertEqual(parsed["tokens"], "1000000")
        self.assertEqual(parsed["usd"], "0.300000")
        totals = fields(totals_line(out))
        self.assertEqual(totals["rows"], "1")
        self.assertEqual(totals["tasks"], "1")
        self.assertEqual(totals["tokens"], "1000000")
        self.assertEqual(totals["usd"], "0.300000")

    def test_two_tasks_in_one_group_are_counted_as_two(self):
        """Adversarial where: a family that ran three tasks reports one
        attempt as its task count."""
        _root, vault = make_project(self)
        write_log(vault, [deepseek_row("TASK-1"), deepseek_row("TASK-2")])
        _code, out, _err = run_routing()
        parsed = fields(group_lines(out)[0])
        self.assertEqual(parsed["tasks"], "2")
        self.assertEqual(parsed["tokens"], "2000000")
        self.assertEqual(parsed["usd"], "0.600000")

    def test_a_kimi_row_is_unpriced_and_never_zero(self):
        """Adversarial where: Kimi's subscription work is reported as zero
        dollars, which reads as free."""
        _root, vault = make_project(self)
        write_log(vault, [{
            "family": "kimi", "model": "kimi-code/kimi-for-coding",
            "agent": "builder", "task": "TASK-1", "ts": TUESDAY_PEAK,
            "usage": {"inputOther": 1000, "output": 100,
                      "inputCacheRead": 200},
        }])
        _code, out, _err = run_routing()
        parsed = fields(group_lines(out)[0])
        self.assertEqual(parsed["usd"], "unpriced")
        self.assertNotEqual(parsed["usd"], "0.000000")
        self.assertEqual(parsed["tokens"], "1300")
        totals = fields(totals_line(out))
        self.assertEqual(totals["unpriced"], "kimi-code/kimi-for-coding")

    def test_an_unknown_model_is_named_under_unpriced(self):
        """Adversarial where: a model outside the table disappears from the
        report instead of being named."""
        _root, vault = make_project(self)
        write_log(vault, [{
            "family": "claude", "model": "claude-imaginary-9",
            "agent": "builder", "task": "TASK-1", "ts": TUESDAY_PEAK,
            "usage": {"input": 1000, "output": 100},
        }])
        _code, out, _err = run_routing()
        parsed = fields(group_lines(out)[0])
        self.assertEqual(parsed["usd"], "unpriced")
        totals = fields(totals_line(out))
        self.assertEqual(totals["unpriced"], "claude-imaginary-9")
        self.assertEqual(totals["usd"], "unpriced")

    def test_a_row_with_no_usage_is_unknown_not_zero(self):
        """Adversarial where: a run nobody measured is shown as zero tokens
        and zero dollars."""
        _root, vault = make_project(self)
        write_log(vault, [{
            "family": "claude", "model": "claude-sonnet-5-5",
            "agent": "builder", "task": "TASK-1", "ts": TUESDAY_PEAK,
        }])
        _code, out, _err = run_routing()
        parsed = fields(group_lines(out)[0])
        self.assertEqual(parsed["tokens"], "unknown")
        self.assertEqual(parsed["usd"], "unknown")
        totals = fields(totals_line(out))
        self.assertEqual(totals["tokens"], "unknown")
        self.assertEqual(totals["usd"], "unknown")

    def test_a_mixed_group_keeps_the_known_figure(self):
        """Adversarial where: one unknown attempt hides the known tokens and
        dollars of the same family."""
        _root, vault = make_project(self)
        write_log(vault, [
            deepseek_row("TASK-1"),
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-2", "ts": TUESDAY_PEAK},
        ])
        _code, out, _err = run_routing()
        parsed = fields(group_lines(out)[0])
        self.assertEqual(parsed["tokens"], "1000000+unknown")
        self.assertEqual(parsed["usd"], "0.300000+unknown")

    def test_the_totals_line_marks_an_unknown_price(self):
        """Adversarial where: a known token attempt with no readable price is
        dropped from the totals marker, so $0.300000 reads as complete."""
        _root, vault = make_project(self)
        write_log(vault, [deepseek_row("TASK-1"),
                          deepseek_row("TASK-2", ts=None)])
        _code, out, _err = run_routing()
        totals = fields(totals_line(out))
        self.assertEqual(totals["tokens"], "2000000")
        self.assertEqual(totals["usd"], "0.300000+unknown")

    def test_the_totals_line_marks_an_unknown_token_attempt(self):
        """Adversarial where: an attempt with no usage report is dropped from
        the totals marker, so the dollars read as complete."""
        _root, vault = make_project(self)
        write_log(vault, [
            deepseek_row("TASK-1"),
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-2", "ts": TUESDAY_PEAK},
        ])
        _code, out, _err = run_routing()
        totals = fields(totals_line(out))
        self.assertEqual(totals["tokens"], "1000000+unknown")
        self.assertEqual(totals["usd"], "0.300000+unknown")

    def test_groups_follow_the_cost_order(self):
        """Adversarial where: the report sorts families alphabetically, so a
        Claude row appears before a cheaper DeepSeek one."""
        _root, vault = make_project(self)
        write_log(vault, [
            {"family": "claude", "model": "claude-sonnet-5-5",
             "agent": "builder", "task": "TASK-3", "ts": TUESDAY_PEAK,
             "usage": {"input": 1000}},
            {"family": "kimi", "model": "kimi-code/kimi-for-coding",
             "agent": "builder", "task": "TASK-2", "ts": TUESDAY_PEAK,
             "usage": {"input": 1000}},
            deepseek_row("TASK-1"),
        ])
        _code, out, _err = run_routing()
        order = [fields(line)["family"] for line in group_lines(out)]
        self.assertEqual(order, ["deepseek", "kimi", "claude"])

    def test_a_damaged_line_costs_only_itself(self):
        """Adversarial where: one malformed line empties the whole report."""
        _root, vault = make_project(self)
        write_log(vault, None, text=(
            "not json\n"
            + json.dumps(deepseek_row()) + "\n"
            + "{\"family\": 1}\n"))
        code, out, err = run_routing()
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        self.assertEqual(len(group_lines(out)), 1)

    def test_the_totals_add_the_groups(self):
        """Adversarial where: the totals line reports another number than the
        groups above it."""
        _root, vault = make_project(self)
        write_log(vault, [
            deepseek_row("TASK-1", agent="builder"),
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "tester", "task": "TASK-2", "ts": TUESDAY_PEAK,
             "usage": {"input": 500_000}},
            {"family": "kimi", "model": "kimi-code/kimi-for-coding",
             "agent": "builder", "task": "TASK-3", "ts": TUESDAY_PEAK,
             "usage": {"input": 1000}},
        ])
        _code, out, _err = run_routing()
        totals = fields(totals_line(out))
        self.assertEqual(totals["rows"], "3")
        self.assertEqual(totals["families"], "2")
        self.assertEqual(totals["models"], "2")
        self.assertEqual(totals["agents"], "2")
        self.assertEqual(totals["tasks"], "3")
        self.assertEqual(totals["tokens"], "1501000")
        self.assertEqual(totals["usd"], "0.450000")
        self.assertEqual(totals["unpriced"], "kimi-code/kimi-for-coding")


class JsonTests(unittest.TestCase):
    def test_json_parses_and_carries_the_same_rows(self):
        """Adversarial where: --json prints text, loses a group, or names no
        unpriced model."""
        _root, vault = make_project(self)
        write_log(vault, [
            deepseek_row(),
            {"family": "kimi", "model": "kimi-code/kimi-for-coding",
             "agent": "builder", "task": "TASK-2", "ts": TUESDAY_PEAK,
             "usage": {"input": 1000}},
        ])
        code, out, err = run_routing(["--json"])
        self.assertEqual(code, 0)
        self.assertEqual(err, "")
        data = json.loads(out)
        self.assertEqual(data["log"], ".compass/meta/route-log.jsonl")
        self.assertEqual(len(data["rows"]), 2)
        families = [row["family"] for row in data["rows"]]
        self.assertEqual(families, ["deepseek", "kimi"])
        self.assertEqual(data["totals"]["unpriced"],
                         ["kimi-code/kimi-for-coding"])
        self.assertAlmostEqual(data["totals"]["usd"], 0.30, places=9)

    def test_json_on_an_empty_log_still_parses(self):
        """Adversarial where: --json prints a note instead of a JSON object
        when there are no rows."""
        _root, vault = make_project(self)
        write_log(vault, [], text="")
        code, out, _err = run_routing(["--json"])
        self.assertEqual(code, 0)
        data = json.loads(out)
        self.assertEqual(data["rows"], [])
        self.assertEqual(data["totals"]["rows"], 0)


class ReadOnlyTests(unittest.TestCase):
    def test_the_route_log_is_not_rewritten(self):
        """Adversarial where: printing the report appends or rewrites a route
        row, so the next report counts a run twice."""
        _root, vault = make_project(self)
        path = write_log(vault, [deepseek_row()])
        before = path.read_bytes()
        _code, _out, _err = run_routing()
        self.assertEqual(path.read_bytes(), before)

    def test_the_command_is_registered(self):
        """Adversarial where: the command module exists but `compass routing`
        reports not implemented."""
        self.assertIn("routing", maincli.VALID_COMMANDS)
        source = dict(maincli.COMMAND_SPECS)["routing"]
        self.assertIn("--json", source)


if __name__ == "__main__":
    unittest.main()
