"""Tests for `pricelib`, the cost of one dispatched route row.

Adversarial themes: a DeepSeek run priced at the wrong hour or on the wrong
day, a cache hit charged as a cache miss, a Kimi row reported as zero dollars
instead of subscription quota, an unknown model charged zero instead of named
under unpriced, a row with no usage report shown as zero tokens, a codex
cumulative total added to itself or a last-turn total read as cumulative, a
Kimi incremental usage count double counted, a Claude envelope's own cost
replaced by a recomputed figure, an alias of a retired DeepSeek model priced
as an unknown model, and a dsh zstd session that no helper can read becoming
a zero instead of unknown.

The interface pinned here: `price(family, model, usage, ts)` returns
`family`, `model`, `model_key`, `tokens`, `usd`, `state` and `reason`;
`price_row(row, node, base_dir)` reads the usage a row carries;
`read_dsh_session(path)` sums a dsh zstd log through `node`; the parsers
return a normalized usage or None; and `summarize(rows)` groups priced rows.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import uuid
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pricelib  # noqa: E402

# A Tuesday inside DeepSeek's peak windows and one outside them, and a
# Saturday at a peak clock hour, which is still off-peak.
TUESDAY_PEAK = "2026-12-01T02:00:00Z"
TUESDAY_OFF = "2026-12-01T05:00:00Z"
SATURDAY_PEAK_HOUR = "2026-12-05T02:00:00Z"

CLAUDE_ENVELOPE = {
    "type": "result",
    "subtype": "success",
    "is_error": False,
    "result": "done",
    "total_cost_usd": 0.1571374,
    "num_turns": 2,
    "duration_ms": 1500,
    "modelUsage": {
        "claude-sonnet-5-5": {
            "inputTokens": 1000,
            "outputTokens": 200,
            "cacheReadInputTokens": 5000,
            "cacheCreationInputTokens": 0,
        }
    },
}

CODEX_LINES = (
    {"type": "event_msg", "payload": {
        "type": "turn_context", "model": "gpt-6-astra"}},
    {"type": "event_msg", "payload": {
        "type": "token_count", "info": {
            "total_token_usage": {
                "input_tokens": 1000, "cached_input_tokens": 500,
                "output_tokens": 100, "total_tokens": 1100,
            },
            "last_token_usage": {
                "input_tokens": 1000, "cached_input_tokens": 500,
                "output_tokens": 100, "total_tokens": 1100,
            },
        }}},
    {"type": "event_msg", "payload": {
        "type": "token_count", "info": {
            "total_token_usage": {
                "input_tokens": 2000, "cached_input_tokens": 1000,
                "output_tokens": 200, "total_tokens": 2200,
            },
        }}},
)

KIMI_LINES = (
    {"role": "meta", "type": "system.version", "version": "1"},
    {"role": "assistant", "model": "kimi-code/kimi-for-coding",
     "usage": {"inputOther": 1000, "output": 50, "inputCacheRead": 200,
               "inputCacheCreation": 0}},
    {"role": "assistant", "model": "kimi-code/kimi-for-coding",
     "usage": {"inputOther": 10, "output": 5, "inputCacheRead": 0,
               "inputCacheCreation": 0}},
)


def jsonl(events):
    """The JSON lines of `events`."""
    return "\n".join(json.dumps(event) for event in events) + "\n"


def temp_root(test_case, prefix="pricelib"):
    """A temp directory a child process may also write into."""
    root = Path(tempfile.gettempdir()) / f"{prefix}-{uuid.uuid4().hex}"
    root.mkdir()
    test_case.addCleanup(shutil.rmtree, root, True)
    return root


class DeepSeekRateTests(unittest.TestCase):
    def test_flash_input_is_the_peak_and_off_peak_figure(self):
        """Adversarial where: the hour is read as the rate window, so a peak
        run is billed at the off-peak half or the reverse."""
        peak = pricelib.price(
            "deepseek", "deepseek-flash", {"input": 1_000_000}, TUESDAY_PEAK)
        off = pricelib.price(
            "deepseek", "deepseek-flash", {"input": 1_000_000}, TUESDAY_OFF)
        self.assertEqual(peak["state"], pricelib.STATE_PRICED)
        self.assertAlmostEqual(peak["usd"], 0.30, places=9)
        self.assertAlmostEqual(off["usd"], 0.15, places=9)

    def test_cache_hit_and_output_use_their_own_rows(self):
        """Adversarial where: every input token is charged as a cache miss, so
        a long cached prompt is overbilled by two orders of magnitude."""
        usage = {"input": 1_000_000, "cache_read": 1_000_000,
                 "output": 1_000_000}
        priced = pricelib.price(
            "deepseek", "deepseek-flash", usage, TUESDAY_PEAK)
        self.assertAlmostEqual(priced["usd"], 0.30 + 0.006 + 1.20, places=9)

    def test_pro_reads_the_pro_row(self):
        """Adversarial where: both DeepSeek models share one row, so a pro run
        is reported at the flash price."""
        usage = {"input": 1_000_000}
        peak = pricelib.price(
            "deepseek", "deepseek-v4-pro", usage, TUESDAY_PEAK)
        off = pricelib.price(
            "deepseek", "deepseek-v4-pro", usage, TUESDAY_OFF)
        self.assertAlmostEqual(peak["usd"], 1.32, places=9)
        self.assertAlmostEqual(off["usd"], 0.66, places=9)

    def test_weekend_clock_hours_are_off_peak(self):
        """Adversarial where: the clock hour alone picks the rate, so a
        Saturday run pays the weekday peak."""
        priced = pricelib.price(
            "deepseek", "deepseek-flash", {"input": 1_000_000},
            SATURDAY_PEAK_HOUR)
        self.assertAlmostEqual(priced["usd"], 0.15, places=9)

    def test_the_window_edges_are_half_open(self):
        """Adversarial where: 04:00 or 10:00 stays in the peak window, or
        01:00 or 06:00 falls outside it."""
        cases = (
            ("2026-12-01T01:00:00Z", "peak"),
            ("2026-12-01T03:59:59Z", "peak"),
            ("2026-12-01T04:00:00Z", "off_peak"),
            ("2026-12-01T05:59:59Z", "off_peak"),
            ("2026-12-01T06:00:00Z", "peak"),
            ("2026-12-01T09:59:59Z", "peak"),
            ("2026-12-01T10:00:00Z", "off_peak"),
        )
        for ts, expected in cases:
            with self.subTest(ts=ts):
                self.assertEqual(pricelib.deepseek_window(ts), expected)

    def test_a_timestamp_that_cannot_be_read_is_unknown_not_cheap(self):
        """Adversarial where: a missing timestamp silently prices a DeepSeek
        run at the cheaper window."""
        for ts in (None, "", "not a date", 17):
            with self.subTest(ts=ts):
                priced = pricelib.price(
                    "deepseek", "deepseek-flash", {"input": 1_000_000}, ts)
                self.assertEqual(priced["state"], pricelib.STATE_UNKNOWN)
                self.assertIsNone(priced["usd"])
                self.assertIn("timestamp", priced["reason"])

    def test_a_retired_alias_reads_the_flash_row(self):
        """Adversarial where: the model policy's provider-prefixed name is
        treated as a model outside the table and no cost is reported."""
        usage = {"input": 1_000_000}
        plain = pricelib.price(
            "deepseek", "deepseek-flash", usage, TUESDAY_PEAK)
        old = pricelib.price(
            "deepseek", "deepseek-official/deepseek-v4-flash", usage,
            TUESDAY_PEAK)
        self.assertEqual(old["model_key"], "deepseek-flash")
        self.assertAlmostEqual(old["usd"], plain["usd"], places=9)


class VendorRateTests(unittest.TestCase):
    def test_openai_short_and_long_context_columns(self):
        """Adversarial where: a long context request is billed at the short
        column, or the 272K boundary lands on the wrong side."""
        short = pricelib.price(
            "chatgpt", "gpt-6-astra", {"input": 272_000}, TUESDAY_PEAK)
        long = pricelib.price(
            "chatgpt", "gpt-6-astra", {"input": 272_001}, TUESDAY_PEAK)
        self.assertAlmostEqual(short["usd"], 2.72, places=9)
        self.assertAlmostEqual(long["usd"], 272_001 * 20.0 / 1_000_000,
                               places=9)
        self.assertIn("short", short["reason"])
        self.assertIn("long", long["reason"])

    def test_openai_short_cache_write_reads_the_30m_column(self):
        """Adversarial where: a cache write is charged at the plain input
        rate, so a write heavy run is billed at $10.00 instead of $12.50."""
        priced = pricelib.price(
            "chatgpt", "gpt-6-astra",
            {"input": 1000, "cache_write": 200_000}, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_PRICED)
        self.assertIn("short", priced["reason"])
        self.assertAlmostEqual(priced["usd"], 2.50 + 0.01, places=9)

    def test_a_long_context_cache_write_is_unknown_not_input(self):
        """Adversarial where: the long context column publishes no write
        price, so the write is charged as fresh input at $20.00."""
        priced = pricelib.price(
            "chatgpt", "gpt-6-astra",
            {"input": 300_000, "cache_write": 1000}, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_UNKNOWN)
        self.assertIsNone(priced["usd"])
        self.assertIn("cache_write", priced["reason"])

    def test_anthropic_counts_use_the_cache_columns(self):
        """Adversarial where: cache reads and writes are charged at the fresh
        input rate, so a cached Claude run is overbilled."""
        usage = {"input": 1_000_000, "output": 1_000_000,
                 "cache_read": 1_000_000, "cache_write": 1_000_000}
        opus = pricelib.price("claude", "claude-opus-5-5", usage, TUESDAY_PEAK)
        sonnet = pricelib.price(
            "claude", "claude-sonnet-5-5", usage, TUESDAY_PEAK)
        self.assertAlmostEqual(opus["usd"], 4.0 + 20.0 + 0.20 + 5.0,
                               places=9)
        self.assertAlmostEqual(sonnet["usd"], 2.0 + 10.0 + 0.10 + 2.50,
                               places=9)

    def test_a_context_suffix_is_the_same_model(self):
        """Adversarial where: the session reader's `[1m]` suffix turns a
        priced Claude model into an unpriced one."""
        priced = pricelib.price(
            "claude", "claude-sonnet-5-5[1m]", {"input": 1_000_000},
            TUESDAY_PEAK)
        self.assertEqual(priced["model_key"], "claude-sonnet-5-5")
        self.assertAlmostEqual(priced["usd"], 2.0, places=9)


class UnpricedAndUnknownTests(unittest.TestCase):
    def test_kimi_is_unpriced_and_never_zero(self):
        """Adversarial where: a Kimi row is charged zero dollars, which reads
        as free work rather than subscription quota."""
        priced = pricelib.price(
            "kimi", "kimi-code/kimi-for-coding",
            {"input": 10_000, "output": 1_000}, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_UNPRICED)
        self.assertIsNone(priced["usd"])
        self.assertNotEqual(priced["usd"], 0)
        self.assertIn("subscription", priced["reason"])
        self.assertEqual(priced["tokens"], 11_000)

    def test_an_unknown_model_is_unpriced_and_named(self):
        """Adversarial where: a model outside the table is charged zero and
        never appears in the report's unpriced list."""
        usage = {"input": 1000, "output": 100}
        priced = pricelib.price(
            "claude", "claude-imaginary-9", usage, TUESDAY_PEAK)
        self.assertEqual(priced["state"], pricelib.STATE_UNPRICED)
        self.assertIsNone(priced["usd"])
        summary = pricelib.summarize([
            {"family": "claude", "model": "claude-imaginary-9",
             "agent": "builder", "task": "TASK-1", "usage": usage},
        ])
        self.assertEqual(summary["totals"]["unpriced"],
                         ["claude-imaginary-9"])

    def test_no_usage_is_unknown_not_zero(self):
        """Adversarial where: a row with no token report is shown as zero
        tokens or zero dollars."""
        priced = pricelib.price_row({
            "family": "claude", "model": "claude-sonnet-5-5",
            "agent": "builder", "task": "TASK-1", "ts": TUESDAY_PEAK,
        })
        self.assertEqual(priced["state"], pricelib.STATE_UNKNOWN)
        self.assertIsNone(priced["tokens"])
        self.assertIsNone(priced["usd"])
        self.assertIn("no token usage", priced["reason"])

    def test_a_zero_token_report_is_a_real_zero(self):
        """Adversarial where: a reported zero usage is confused with no
        report at all."""
        priced = pricelib.price(
            "claude", "claude-sonnet-5-5",
            {"input": 0, "output": 0}, TUESDAY_PEAK)
        self.assertEqual(priced["tokens"], 0)
        self.assertEqual(priced["state"], pricelib.STATE_PRICED)
        self.assertAlmostEqual(priced["usd"], 0.0, places=9)


class ChildUsageParserTests(unittest.TestCase):
    def test_claude_envelope_keeps_its_reported_cost(self):
        """Adversarial where: Claude's own total_cost_usd is replaced by a
        recomputed figure, or its modelUsage tokens are dropped."""
        text = json.dumps(CLAUDE_ENVELOPE)
        usage = pricelib.parse_claude(text)
        self.assertEqual(pricelib.total_tokens(usage), 6200)
        priced = pricelib.price_row({
            "family": "claude", "model": "claude-sonnet-5-5",
            "agent": "builder", "task": "TASK-1", "stdout": text,
            "ts": TUESDAY_PEAK,
        })
        self.assertEqual(priced["state"], pricelib.STATE_PRICED)
        self.assertAlmostEqual(priced["usd"], 0.1571374, places=9)
        self.assertEqual(priced["tokens"], 6200)
        self.assertIn("reported", priced["reason"])

    def test_an_envelope_without_cost_is_unknown(self):
        """Adversarial where: a partial Claude envelope is read as a usable
        result and priced from a missing cost."""
        partial = dict(CLAUDE_ENVELOPE)
        partial.pop("total_cost_usd")
        self.assertIsNone(pricelib.parse_claude(json.dumps(partial)))
        self.assertIsNone(pricelib.parse_claude("not an envelope"))

    def test_codex_uses_the_last_cumulative_total(self):
        """Adversarial where: cumulative token_count events are added, so the
        first turn's tokens are counted twice."""
        usage = pricelib.parse_codex(jsonl(CODEX_LINES))
        self.assertEqual(usage["input"], 1000)
        self.assertEqual(usage["cache_read"], 1000)
        self.assertEqual(usage["output"], 200)
        self.assertEqual(usage["total"], 2200)
        self.assertEqual(usage["model"], "gpt-6-astra")

    def test_codex_last_turn_totals_are_summed_only_without_a_total(self):
        """Adversarial where: a run whose events carry only last_token_usage
        reports the final turn as the whole run."""
        lines = (
            {"type": "token_count", "info": {"last_token_usage": {
                "input_tokens": 10, "cached_input_tokens": 0,
                "output_tokens": 2, "total_tokens": 12}}},
            {"type": "token_count", "info": {"last_token_usage": {
                "input_tokens": 20, "cached_input_tokens": 0,
                "output_tokens": 3, "total_tokens": 23}}},
        )
        usage = pricelib.parse_codex(jsonl(lines))
        self.assertEqual(usage["input"], 30)
        self.assertEqual(usage["output"], 5)

    def test_kimi_incremental_records_are_summed(self):
        """Adversarial where: only the last Kimi usage record is kept, or a
        stream-json line without usage is an error."""
        usage = pricelib.parse_kimi(jsonl(KIMI_LINES))
        self.assertEqual(usage["input"], 1010)
        self.assertEqual(usage["output"], 55)
        self.assertEqual(usage["cache_read"], 200)
        self.assertEqual(usage["model"], "kimi-code/kimi-for-coding")

    def test_a_structured_output_without_usage_is_none(self):
        """Adversarial where: an event stream with no usage event is read as
        a zero token run."""
        self.assertIsNone(pricelib.parse_codex(
            jsonl([{"type": "event_msg", "payload": {"type": "turn_context"}}])))
        self.assertIsNone(pricelib.parse_kimi(
            jsonl([{"role": "meta", "type": "system.version"}])))
        self.assertIsNone(pricelib.parse_claude(""))
        self.assertIsNone(pricelib.parse_dsh_text(""))


class RowUsageTests(unittest.TestCase):
    def test_a_row_usage_object_is_read_with_its_aliases(self):
        """Adversarial where: a row's dsh style `inputTokens` usage is missed
        because only one spelling of a count is read."""
        row = {
            "family": "deepseek", "model": "deepseek-flash",
            "agent": "builder", "task": "TASK-1", "ts": TUESDAY_PEAK,
            "usage": {"inputTokens": 1000, "outputTokens": 100,
                      "cacheReadTokens": 200, "reasoningTokens": 9},
        }
        usage = pricelib.usage_of(row)
        self.assertEqual(usage["input"], 1000)
        self.assertEqual(usage["output"], 100)
        self.assertEqual(usage["cache_read"], 200)
        self.assertEqual(pricelib.total_tokens(usage), 1300)

    def test_a_bare_token_count_is_a_total(self):
        """Adversarial where: a row carrying only `tokens` loses its count and
        reports unknown."""
        row = {"family": "deepseek", "model": "deepseek-flash",
               "ts": TUESDAY_PEAK, "tokens": 1_000_000}
        priced = pricelib.price_row(row)
        self.assertEqual(priced["tokens"], 1_000_000)
        self.assertAlmostEqual(priced["usd"], 0.30, places=9)

    def test_a_report_file_supplies_structured_usage(self):
        """Adversarial where: a codex report holding the child's JSON lines is
        never read, so its tokens stay unknown."""
        root = temp_root(self, "pricelib-report")
        report = root / ".compass" / "tmp" / "dispatch" / "d-1" / "report.md"
        report.parent.mkdir(parents=True)
        report.write_text(jsonl(CODEX_LINES), encoding="utf-8")
        row = {"family": "chatgpt", "model": "gpt-6-astra",
               "ts": TUESDAY_PEAK,
               "report": ".compass/tmp/dispatch/d-1/report.md"}
        priced = pricelib.price_row(row, base_dir=root)
        self.assertEqual(priced["tokens"], 2200)
        self.assertAlmostEqual(priced["usd"], 0.021, places=9)

    def test_a_damaged_field_costs_only_itself(self):
        """Adversarial where: one negative count makes the whole usage
        unusable or raises."""
        usage = pricelib.normalize_usage(
            {"input": -5, "output": 5, "cache_read": "many"})
        self.assertNotIn("input", usage)
        self.assertNotIn("cache_read", usage)
        self.assertEqual(usage["output"], 5)
        self.assertIsNone(pricelib.normalize_usage(
            {"input": float("nan"), "output": True}))
        self.assertIsNone(pricelib.usage_of("not a row"))
        self.assertIsNone(pricelib.price_row(None)["tokens"])

    def test_pricing_does_not_mutate_the_row(self):
        """Adversarial where: pricing a row changes the log record in memory
        and a second report prices it differently."""
        row = {"family": "claude", "model": "claude-sonnet-5-5",
               "usage": {"input": 10, "output": 2}, "ts": TUESDAY_PEAK}
        before = deepcopy(row)
        pricelib.price_row(row)
        self.assertEqual(row, before)


NODE = shutil.which("node")

DSH_SESSION_LINES = (
    {"type": "request/context", "provider": "deepseek-official",
     "model": "deepseek-flash", "contextWindow": 1000000},
    {"type": "assistant/message", "usage": {
        "inputTokens": 1000, "outputTokens": 100,
        "cacheReadTokens": 500, "reasoningTokens": 0,
        "totalTokens": 1600}},
    {"type": "assistant/message", "usage": {
        "inputTokens": 2000, "outputTokens": 200,
        "cacheReadTokens": 1000, "reasoningTokens": 9,
        "totalTokens": 3200}},
)

ZSTD_FRAMES = r"""const fs = require('fs');
const zlib = require('zlib');
const lines = JSON.parse(process.argv[2]);
const frames = lines.map((line) => zlib.zstdCompressSync(Buffer.from(line + '\n')));
fs.writeFileSync(process.argv[1], Buffer.concat(frames));
"""


def write_zstd_session(root):
    """A multi-frame zstd session log built by node."""
    path = root / "session.jsonl.zstd"
    lines = [json.dumps(event) for event in DSH_SESSION_LINES]
    subprocess.run(
        [NODE, "-e", ZSTD_FRAMES, str(path), json.dumps(lines)],
        check=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    return path


@unittest.skipUnless(
    NODE is not None,
    "node is not on PATH, so the zstd dsh session fixture cannot be built")
class DshSessionTests(unittest.TestCase):
    def test_a_multi_frame_session_is_summed_through_node(self):
        """Adversarial where: only the first zstd frame is read, a frame's
        usage is skipped, or the model is lost."""
        root = temp_root(self, "pricelib-dsh")
        path = write_zstd_session(root)
        usage = pricelib.read_dsh_session(path)
        self.assertIsNotNone(usage)
        self.assertEqual(usage["input"], 3000)
        self.assertEqual(usage["output"], 300)
        self.assertEqual(usage["cache_read"], 1500)
        self.assertEqual(usage["model"], "deepseek-flash")
        priced = pricelib.price_row({
            "family": "deepseek", "model": "deepseek-flash",
            "agent": "builder", "task": "TASK-1", "ts": TUESDAY_PEAK,
            "session": str(path),
        })
        self.assertEqual(priced["tokens"], 4800)
        self.assertEqual(priced["state"], pricelib.STATE_PRICED)

    def test_a_run_without_node_is_unknown(self):
        """Adversarial where: no node helper turns a dsh row into zero tokens
        or a guessed count."""
        root = temp_root(self, "pricelib-dsh")
        path = write_zstd_session(root)
        self.assertIsNone(pricelib.read_dsh_session(
            path, node=lambda name: None))
        self.assertIsNone(pricelib.read_dsh_session(
            root / "absent.jsonl.zstd"))

    def test_a_corrupt_session_is_unknown(self):
        """Adversarial where: a damaged log raises through the helper and
        costs the whole report."""
        root = temp_root(self, "pricelib-dsh")
        path = root / "session.jsonl.zstd"
        path.write_bytes(b"not a zstd frame")
        self.assertIsNone(pricelib.read_dsh_session(path))


class SummaryTests(unittest.TestCase):
    def test_groups_carry_tasks_tokens_and_dollars(self):
        """Adversarial where: two tasks are counted as one row, or a known
        token sum is dropped from the total."""
        rows = [
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-1",
             "usage": {"input": 1_000_000}, "ts": TUESDAY_PEAK},
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-2",
             "usage": {"input": 1_000_000}, "ts": TUESDAY_PEAK},
        ]
        summary = pricelib.summarize(rows)
        self.assertEqual(len(summary["rows"]), 1)
        group = summary["rows"][0]
        self.assertEqual(group["tasks"], 2)
        self.assertEqual(group["tokens"], 2_000_000)
        self.assertAlmostEqual(group["usd"], 0.60, places=9)
        self.assertEqual(summary["totals"]["tokens"], 2_000_000)
        self.assertAlmostEqual(summary["totals"]["usd"], 0.60, places=9)

    def test_a_mixed_group_keeps_known_and_unknown_apart(self):
        """Adversarial where: an unknown attempt is treated as zero tokens or
        hides the known ones."""
        rows = [
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-1",
             "usage": {"input": 1_000_000}, "ts": TUESDAY_PEAK},
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-2", "ts": TUESDAY_PEAK},
        ]
        summary = pricelib.summarize(rows)
        group = summary["rows"][0]
        self.assertEqual(group["tokens"], 1_000_000)
        self.assertEqual(group["unknown_tokens"], 1)
        self.assertEqual(group["state"], pricelib.STATE_UNKNOWN)
        self.assertEqual(summary["totals"]["unknown_tokens"], 1)

    def test_unpriced_and_priced_models_stay_separate(self):
        """Adversarial where: a Kimi row is folded into the priced total as
        zero dollars."""
        rows = [
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-1",
             "usage": {"input": 1_000_000}, "ts": TUESDAY_PEAK},
            {"family": "kimi", "model": "kimi-code/kimi-for-coding",
             "agent": "builder", "task": "TASK-2",
             "usage": {"input": 1000, "output": 100}, "ts": TUESDAY_PEAK},
        ]
        summary = pricelib.summarize(rows)
        states = {row["family"]: row["state"] for row in summary["rows"]}
        self.assertEqual(states["kimi"], pricelib.STATE_UNPRICED)
        self.assertEqual(states["deepseek"], pricelib.STATE_PRICED)
        self.assertEqual(summary["totals"]["unpriced"],
                         ["kimi-code/kimi-for-coding"])
        self.assertAlmostEqual(summary["totals"]["usd"], 0.30, places=9)

    def test_a_known_token_attempt_with_an_unknown_price_marks_the_group(self):
        """Adversarial where: a DeepSeek row with no readable timestamp keeps
        its tokens, drops its dollars and still renders the group as priced."""
        rows = [
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-1",
             "usage": {"input": 1_000_000}, "ts": TUESDAY_PEAK},
            {"family": "deepseek", "model": "deepseek-flash",
             "agent": "builder", "task": "TASK-2",
             "usage": {"input": 1_000_000}, "ts": None},
        ]
        summary = pricelib.summarize(rows)
        group = summary["rows"][0]
        self.assertEqual(group["tokens"], 2_000_000)
        self.assertEqual(group["unknown_prices"], 1)
        self.assertEqual(group["state"], pricelib.STATE_UNKNOWN)
        self.assertAlmostEqual(group["usd"], 0.30, places=9)
        self.assertEqual(summary["totals"]["unknown_prices"], 1)

    def test_a_damaged_row_costs_only_itself(self):
        """Adversarial where: one non-object line empties the whole report."""
        rows = ["junk", None, {"family": "deepseek",
                               "model": "deepseek-flash",
                               "agent": "builder", "task": "TASK-1",
                               "usage": {"input": 1_000_000},
                               "ts": TUESDAY_PEAK}]
        summary = pricelib.summarize(rows)
        self.assertEqual(summary["totals"]["rows"], 1)
        self.assertEqual(summary["totals"]["tokens"], 1_000_000)


if __name__ == "__main__":
    unittest.main()
