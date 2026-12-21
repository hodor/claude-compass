"""Tests for pricing a Claude row whose model is a bare family name.

The model policy names a Claude model by its family (`sonnet`, `opus`,
`haiku`). A row that carries the family name and no result envelope has to be
priced from the rate table, or say plainly why it cannot be. Adversarial
themes: every Claude row printing `unpriced` because the family name has no
table row, a family alias resolving to the wrong model, a family with no
priced model priced at some other family's rate, an unpriced row printed with
no reason, and a family alias priced at zero.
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
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import pricelib  # noqa: E402

TUESDAY_PEAK = "2026-12-01T02:00:00Z"
USAGE = {"input": 1_000_000, "output": 100_000}


def make_project(test_case):
    root = Path(tempfile.gettempdir()) / f"routing-alias-{uuid.uuid4().hex}"
    root.mkdir()
    test_case.addCleanup(shutil.rmtree, root, True)
    (root / ".compass" / "meta").mkdir(parents=True)
    old = os.environ.get("CLAUDE_PROJECT_DIR")
    os.environ["CLAUDE_PROJECT_DIR"] = str(root)
    test_case.addCleanup(
        lambda: os.environ.__setitem__("CLAUDE_PROJECT_DIR", old)
        if old is not None else os.environ.pop("CLAUDE_PROJECT_DIR", None))
    return root / ".compass"


def run_routing(vault, rows, *argv):
    (vault / "meta" / "route-log.jsonl").write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n", encoding="utf-8")
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = maincli.main(["routing", *argv])
    return code, out.getvalue()


def without_haiku_alias():
    """The family alias table with no `haiku` row, so the family name has no
    priced model."""
    aliases = {name: key for name, key in pricelib.CLAUDE_FAMILY_ALIASES.items()
               if "haiku" not in name}
    return mock.patch.object(pricelib, "CLAUDE_FAMILY_ALIASES", aliases)


def claude_row(model, task="TASK-1"):
    return {"family": "claude", "model": model, "agent": "builder",
            "task": task, "ts": TUESDAY_PEAK, "usage": dict(USAGE)}


class FamilyAliasPriceTests(unittest.TestCase):
    def test_sonnet_resolves_to_the_priced_sonnet_row(self):
        priced = pricelib.price("claude", "sonnet", USAGE, TUESDAY_PEAK)
        full = pricelib.price("claude", "claude-sonnet-5-5", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_PRICED)
        self.assertEqual(priced["model_key"], "claude-sonnet-5-5")
        self.assertAlmostEqual(priced["usd"], full["usd"])
        self.assertAlmostEqual(priced["usd"], 2.0 + 1.0)

    def test_opus_resolves_to_the_priced_opus_row_not_sonnet(self):
        priced = pricelib.price("claude", "opus", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["model_key"], "claude-opus-5-5")
        self.assertAlmostEqual(priced["usd"], 4.0 + 2.0)

    def test_a_family_name_is_matched_without_regard_to_case_and_space(self):
        priced = pricelib.price("claude", "  Sonnet ", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["model_key"], "claude-sonnet-5-5")

    def test_a_family_name_with_a_context_suffix_resolves(self):
        priced = pricelib.price("claude", "sonnet[1m]", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["model_key"], "claude-sonnet-5-5")

    def test_haiku_resolves_to_the_priced_haiku_row(self):
        priced = pricelib.price("claude", "haiku", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_PRICED)
        self.assertEqual(priced["model_key"], "claude-haiku-5-5")
        # 1M input is a prompt over 100,000 tokens: the long column.
        self.assertAlmostEqual(priced["usd"], 0.50 + 0.25)

    def test_a_family_with_no_priced_model_is_not_priced_at_another_rate(self):
        with without_haiku_alias():
            priced = pricelib.price("claude", "haiku", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_UNPRICED)
        self.assertIsNone(priced["usd"])
        self.assertIn("haiku", priced["reason"])
        self.assertIn("no priced", priced["reason"])

    def test_an_unknown_name_keeps_the_generic_reason(self):
        priced = pricelib.price("claude", "claude-imaginary-9", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_UNPRICED)
        self.assertIn("not in the rate table", priced["reason"])

    def test_a_family_name_does_not_price_a_non_claude_family(self):
        priced = pricelib.price("kimi", "sonnet", USAGE, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_UNPRICED)


class RoutingReportTests(unittest.TestCase):
    def test_a_sonnet_row_prints_dollars_and_not_unpriced(self):
        vault = make_project(self)
        _code, out = run_routing(vault, [claude_row("sonnet")])
        line = [l for l in out.splitlines() if l.startswith("routing: family=")][0]
        self.assertIn("usd=3.000000", line)
        self.assertIn("unpriced=none", out)
        self.assertNotIn("usd=unpriced", out)

    def test_a_sonnet_row_and_a_full_id_row_are_two_models_of_one_price(self):
        vault = make_project(self)
        _code, out = run_routing(vault, [
            claude_row("sonnet", "TASK-1"), claude_row("claude-sonnet-5-5", "TASK-2")])
        totals = [l for l in out.splitlines() if l.startswith("routing: totals")][0]
        self.assertIn("usd=6.000000", totals)
        self.assertIn("unpriced=none", totals)

    def test_a_family_row_with_no_priced_model_prints_the_reason_plainly(self):
        vault = make_project(self)
        with without_haiku_alias():
            _code, out = run_routing(vault, [claude_row("haiku")])
        reason_lines = [l for l in out.splitlines() if l.startswith("routing: unpriced ")]
        self.assertEqual(len(reason_lines), 1)
        self.assertIn("model=haiku", reason_lines[0])
        self.assertIn("no priced", reason_lines[0])
        self.assertNotIn("usd=0", out)

    def test_every_unpriced_model_gets_one_reason_line(self):
        vault = make_project(self)
        with without_haiku_alias():
            _code, out = run_routing(vault, [
                claude_row("haiku", "TASK-1"),
                claude_row("claude-imaginary-9", "TASK-2"),
                claude_row("claude-imaginary-9", "TASK-3")])
        reason_lines = [l for l in out.splitlines() if l.startswith("routing: unpriced ")]
        self.assertEqual(len(reason_lines), 2)

    def test_a_fully_priced_log_prints_no_reason_line(self):
        vault = make_project(self)
        _code, out = run_routing(vault, [claude_row("sonnet")])
        self.assertEqual(
            [l for l in out.splitlines() if l.startswith("routing: unpriced ")], [])

    def test_json_carries_the_reason_of_an_unpriced_group(self):
        vault = make_project(self)
        with without_haiku_alias():
            _code, out = run_routing(vault, [claude_row("haiku")], "--json")
        row = json.loads(out)["rows"][0]
        self.assertEqual(row["state"], "unpriced")
        self.assertIn("no priced", row["reason"])


if __name__ == "__main__":
    unittest.main()
