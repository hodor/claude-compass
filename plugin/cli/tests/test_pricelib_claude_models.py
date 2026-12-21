"""Tests for the Claude rows of `pricelib`'s rate table.

Each Claude model id a session log carries prices at the Anthropic list rate
of that model, in every token class: input, output, cache reads, 5 minute
cache writes and 1 hour cache writes. Claude Haiku 5.5 has two columns chosen
by prompt length. Adversarial themes: a model id seen in real sessions left
unpriced, a dotted spelling or a context suffix read as a different model, a
1 hour cache write charged at the 5 minute rate, a Haiku prompt of exactly
100,000 tokens charged the long column, cache tokens left out of the Haiku
prompt length, and a Claude model missing from the table priced at zero.
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pricelib  # noqa: E402

# USD per 1M tokens: input, output, cache read, 5 minute write, 1 hour write.
LIST_RATES = {
    "claude-fable-5-2": (8.0, 40.0, 0.20, 10.0, 16.0),
    "claude-opus-5-6": (4.0, 20.0, 0.20, 5.0, 8.0),
    "claude-opus-5-5": (4.0, 20.0, 0.20, 5.0, 8.0),
    "claude-sonnet-5-6": (2.0, 10.0, 0.10, 2.50, 4.0),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10, 2.50, 4.0),
}
HAIKU_SHORT = (0.10, 0.50, 0.01, 0.125, 0.20)
HAIKU_LONG = (0.50, 2.50, 0.05, 0.625, 1.0)

CLASSES = ("input", "output", "cache_read", "cache_write", "cache_write_1h")


def one_class(name, count=1_000_000):
    return {name: count}


class ClaudeRowTests(unittest.TestCase):
    def test_each_model_prices_every_token_class_at_its_list_rate(self):
        for model, rates in LIST_RATES.items():
            for name, rate in zip(CLASSES, rates):
                with self.subTest(model=model, token_class=name):
                    priced = pricelib.price("claude", model, one_class(name))
                    self.assertEqual(priced["state"], pricelib.STATE_PRICED)
                    self.assertEqual(priced["model_key"], model)
                    self.assertAlmostEqual(priced["usd"], rate)

    def test_a_mixed_request_sums_every_class(self):
        usage = {"input": 2_000, "output": 3_000, "cache_read": 400_000,
                 "cache_write": 50_000, "cache_write_1h": 10_000}
        priced = pricelib.price("claude", "claude-fable-5-2", usage)
        expected = (2_000 * 8 + 3_000 * 40 + 400_000 * 0.20
                    + 50_000 * 10 + 10_000 * 16) / 1_000_000
        self.assertAlmostEqual(priced["usd"], expected)

    def test_dotted_and_suffixed_spellings_resolve_to_the_same_row(self):
        for spelling, key in (
                ("claude-fable-5.2", "claude-fable-5-2"),
                ("claude-sonnet-5.6", "claude-sonnet-5-6"),
                ("claude-haiku-5.5", "claude-haiku-5-5"),
                ("claude-sonnet-5-6[1m]", "claude-sonnet-5-6"),
                ("anthropic/claude-fable-5-2", "claude-fable-5-2"),
                ("  Claude-Opus-5-6 ", "claude-opus-5-6")):
            with self.subTest(spelling=spelling):
                priced = pricelib.price("claude", spelling, {"input": 1})
                self.assertEqual(priced["model_key"], key)
                self.assertEqual(priced["state"], pricelib.STATE_PRICED)

    def test_the_reason_cites_the_anthropic_read_date(self):
        priced = pricelib.price("claude", "claude-fable-5-2", {"input": 1})
        self.assertIn(pricelib.ANTHROPIC_PRICES_READ, priced["reason"])
        self.assertIn("anthropic", priced["reason"])


class HaikuPromptLengthTests(unittest.TestCase):
    def test_each_class_prices_at_the_short_rate_up_to_100k(self):
        for name, rate in zip(CLASSES, HAIKU_SHORT):
            with self.subTest(token_class=name):
                priced = pricelib.price(
                    "claude", "claude-haiku-5-5", one_class(name, 100_000))
                self.assertIn("short", priced["reason"])
                self.assertAlmostEqual(priced["usd"], rate * 0.1)

    def test_a_prompt_of_exactly_100k_is_short(self):
        priced = pricelib.price(
            "claude", "claude-haiku-5-5", {"input": 100_000, "output": 0})
        self.assertIn("short", priced["reason"])
        self.assertAlmostEqual(priced["usd"], 0.01)

    def test_one_token_over_100k_prices_every_class_long(self):
        usage = {"input": 100_001, "output": 1_000_000}
        priced = pricelib.price("claude", "claude-haiku-5-5", usage)
        self.assertIn("long", priced["reason"])
        self.assertAlmostEqual(priced["usd"], 100_001 * 0.50 / 1e6 + 2.50)

    def test_cache_tokens_count_toward_the_prompt_length(self):
        # 1,000 fresh input tokens and 150,000 cached ones: over 100,000.
        usage = {"input": 1_000, "cache_read": 150_000, "output": 0}
        priced = pricelib.price("claude", "claude-haiku-5-5", usage)
        self.assertIn("long", priced["reason"])
        self.assertAlmostEqual(
            priced["usd"], (1_000 * 0.50 + 150_000 * 0.05) / 1e6)

    def test_one_hour_writes_count_toward_the_prompt_length(self):
        usage = {"input": 10, "cache_write_1h": 100_000}
        priced = pricelib.price("claude", "claude-haiku-5-5", usage)
        self.assertIn("long", priced["reason"])
        self.assertAlmostEqual(
            priced["usd"], (10 * 0.50 + 100_000 * 1.0) / 1e6)

    def test_output_does_not_count_toward_the_prompt_length(self):
        usage = {"input": 1_000, "output": 500_000}
        priced = pricelib.price("claude", "claude-haiku-5-5", usage)
        self.assertIn("short", priced["reason"])
        self.assertAlmostEqual(
            priced["usd"], (1_000 * 0.10 + 500_000 * 0.50) / 1e6)

    def test_the_long_column_holds_every_class(self):
        base = {"input": 200_000}
        for name, rate in zip(CLASSES, HAIKU_LONG):
            with self.subTest(token_class=name):
                usage = dict(base)
                usage[name] = usage.get(name, 0) + 1_000_000
                priced = pricelib.price("claude", "claude-haiku-5-5", usage)
                self.assertIn("long", priced["reason"])
                extra = 1_000_000 * rate / 1e6
                if name == "input":
                    expected = 1_200_000 * 0.50 / 1e6
                else:
                    expected = 200_000 * 0.50 / 1e6 + extra
                self.assertAlmostEqual(priced["usd"], expected)


class StillUnpricedTests(unittest.TestCase):
    def test_a_claude_model_missing_from_the_table_is_unpriced_with_reason(self):
        for model in ("claude-fable-9-9", "claude-haiku-4-5"):
            with self.subTest(model=model):
                priced = pricelib.price(
                    "claude", model, {"input": 1_000_000, "output": 1})
                self.assertEqual(priced["state"], pricelib.STATE_UNPRICED)
                self.assertIsNone(priced["usd"])
                self.assertIn(model, priced["reason"])
                self.assertIn("not in the rate table", priced["reason"])
                self.assertIn(pricelib.ANTHROPIC_PRICES_READ, priced["reason"])

    def test_an_unpriced_claude_model_is_summarized_as_unpriced(self):
        summary = pricelib.summarize([
            {"family": "claude", "model": "claude-fable-9-9",
             "usage": {"input": 10}},
            {"family": "claude", "model": "claude-fable-5-2",
             "usage": {"input": 1_000_000}}])
        self.assertEqual(summary["totals"]["unpriced"], ["claude-fable-9-9"])


if __name__ == "__main__":
    unittest.main()
