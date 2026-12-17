"""Tests for `routinglib`, the routing policy behind `compass dispatch`.

Adversarial themes: the shipped order or enabled set drifting from the
approved policy, a project `routing:` block that raises instead of falling
back, an unknown family name reaching the walk, an empty enabled set
resolving to nothing instead of Claude, a task's size letter acting as a
starting point instead of a ceiling, a family's absence from `PATH` being
ignored, a model-policy host misspelled so the model silently resolves to
`inherit`, and the policy writing anything.

The policy interface pinned here: `SHIPPED_ORDER` is deepseek, kimi, gemini,
chatgpt, claude; `SHIPPED_ENABLED` is deepseek and claude; `parse_routing` returns
`(policy, warnings)` where a policy is `{"order", "enabled", "source"}` and a
malformed block returns the shipped policy with exactly one warning;
`choose` returns the start family, the walk the ceiling allows, and the
reason.
"""

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import modelslib  # noqa: E402
import routinglib  # noqa: E402

ALL_COMMANDS = ("dsh", "kimi", "gemini", "codex", "claude")


def which_with(*commands):
    """A `shutil.which` stand-in that finds exactly `commands`."""
    available = set(commands)

    def which(name):
        return f"/fake/bin/{name}" if name in available else None
    return which


def all_present():
    return which_with(*ALL_COMMANDS)


def empty_config():
    return modelslib.empty_config()


def full_policy(order=None, enabled=None):
    """A project policy with every family enabled, the boundary the shipped
    default cannot show (it has only two enabled families)."""
    return {
        "order": list(order or routinglib.SHIPPED_ORDER),
        "enabled": list(enabled or routinglib.SHIPPED_ORDER),
        "source": "project",
    }


def choose(letter="M", policy=None, which=None, task="TASK-457", agent="builder"):
    return routinglib.choose(
        agent, task, letter, policy if policy is not None else full_policy(),
        config=empty_config(), environ={},
        which=which if which is not None else all_present())


def set_env(test_case, name, value):
    old = os.environ.get(name)
    os.environ[name] = value
    test_case.addCleanup(
        lambda: os.environ.__setitem__(name, old) if old is not None
        else os.environ.pop(name, None))


def make_vault(test_case):
    tmp = Path(tempfile.mkdtemp())
    test_case.addCleanup(shutil.rmtree, tmp, True)
    vault = tmp / ".compass"
    (vault / "meta").mkdir(parents=True)
    set_env(test_case, "CLAUDE_PROJECT_DIR", str(tmp))
    return vault


def tree_snapshot(root):
    snapshot = {}
    for path in sorted(Path(root).rglob("*")):
        rel = path.relative_to(root).as_posix()
        snapshot[rel] = path.read_bytes() if path.is_file() else None
    return snapshot


class ShippedPolicyTests(unittest.TestCase):
    def test_shipped_order_and_enabled_are_the_approved_policy(self):
        """Adversarial where: the cost order drifts back to Claude first, a
        family is dropped from the order, or Kimi, Gemini and ChatGPT ship
        switched on without clearance for work that writes."""
        self.assertEqual(list(routinglib.SHIPPED_ORDER),
                         ["deepseek", "kimi", "gemini", "chatgpt", "claude"])
        self.assertEqual(list(routinglib.SHIPPED_ENABLED),
                         ["deepseek", "claude"])
        self.assertNotIn("kimi", routinglib.SHIPPED_ENABLED)
        self.assertNotIn("gemini", routinglib.SHIPPED_ENABLED)
        self.assertNotIn("chatgpt", routinglib.SHIPPED_ENABLED)
        for family in routinglib.SHIPPED_ENABLED:
            with self.subTest(family=family):
                self.assertIn(family, routinglib.SHIPPED_ORDER)

    def test_every_family_names_a_cli_and_a_model_policy_host(self):
        """Adversarial where: a family in the order names no CLI (so it is
        never present and silently skipped) or no model-policy host (so the
        resolved model is the wrong family's)."""
        self.assertEqual(set(routinglib.FAMILY_CLI), set(routinglib.FAMILIES))
        self.assertEqual(set(routinglib.FAMILY_HOST), set(routinglib.FAMILIES))
        self.assertEqual(routinglib.FAMILY_HOST["claude"], modelslib.DEFAULT_HOST)
        self.assertIn(routinglib.FAMILY_HOST["deepseek"], modelslib.HOST_CATALOGS)

    def test_the_constants_describe_one_policy(self):
        """Adversarial where: the family list and the shipped order drift,
        so a name in the order is not a family the parser knows."""
        self.assertEqual(set(routinglib.FAMILIES),
                         set(routinglib.SHIPPED_ORDER))
        self.assertEqual(len(set(routinglib.SHIPPED_ORDER)),
                         len(routinglib.SHIPPED_ORDER))
        self.assertTrue(set(routinglib.SHIPPED_ENABLED)
                        <= set(routinglib.SHIPPED_ORDER))


class ParseRoutingTests(unittest.TestCase):
    def assert_shipped(self, text):
        policy, warnings = routinglib.parse_routing(text)
        self.assertEqual(policy["order"], list(routinglib.SHIPPED_ORDER), text)
        self.assertEqual(policy["enabled"], list(routinglib.SHIPPED_ENABLED), text)
        return warnings

    def test_inline_lists_and_block_lists_parse_to_one_policy(self):
        """Adversarial where: only one of the two list shapes a `routing:`
        block accepts is read, so a project writing the other silently keeps
        the shipped policy."""
        inline = (
            "tiers:\n  cheap: haiku\n"
            "routing:\n"
            "  order: [deepseek, kimi, chatgpt, claude]\n"
            "  enabled: [deepseek, kimi, chatgpt]\n"
            "agents:\n  builder: opus\n")
        block = (
            "routing:\n"
            "  order:\n"
            "    - deepseek\n"
            "    - kimi\n"
            "    - chatgpt\n"
            "    - claude\n"
            "  enabled:\n"
            "    - deepseek\n"
            "    - kimi\n"
            "    - chatgpt\n")
        for name, text in (("inline", inline), ("block", block)):
            with self.subTest(shape=name):
                policy, warnings = routinglib.parse_routing(text)
                self.assertEqual(warnings, [])
                self.assertEqual(policy["order"],
                                 ["deepseek", "kimi", "chatgpt", "claude"])
                self.assertEqual(policy["enabled"],
                                 ["deepseek", "kimi", "chatgpt"])
                self.assertEqual(policy["source"], "project")

    def test_quotes_comments_blank_lines_and_bare_comma_lists_are_read(self):
        """Adversarial where: a YAML comment after a list turns the block
        malformed, a quoted name never matches a family, or a bare
        comma-separated value is refused."""
        text = (
            "routing:\n"
            "  # cheapest first\n"
            "  order: [\"deepseek\", 'kimi', claude]  # only three here\n"
            "  enabled: deepseek, kimi\n"
            "\n"
            "# trailing comment\n")
        policy, warnings = routinglib.parse_routing(text)
        self.assertEqual(warnings, [])
        self.assertEqual(policy["order"], ["deepseek", "kimi", "claude"])
        self.assertEqual(policy["enabled"], ["deepseek", "kimi"])

    def test_a_malformed_block_falls_back_with_exactly_one_warning(self):
        """Adversarial where: a malformed `routing:` block raises, keeps part
        of the bad policy, or warns once per bad line instead of once for the
        block."""
        malformed = {
            "unclosed list": "routing:\n  order: [deepseek, kimi\n",
            "unclosed enabled list": "routing:\n  enabled: [\n",
            "stray bracket": "routing:\n  order: deepseek]\n",
            "unknown field": "routing:\n  schedule: [deepseek]\n",
            "repeated field": (
                "routing:\n  order: [deepseek]\n  order: [kimi]\n"),
            "line with no pair": "routing:\n  order [deepseek]\n",
            "item outside a field": "routing:\n  - deepseek\n",
            "empty item": "routing:\n  order:\n    - \n",
            "inline value on the routing line": "routing: [deepseek]\n",
        }
        for name, text in malformed.items():
            with self.subTest(name=name):
                warnings = self.assert_shipped(text)
                self.assertEqual(len(warnings), 1, warnings)
                self.assertIn("routing", warnings[0])

    def test_an_unknown_family_is_named_and_skipped(self):
        """Adversarial where: an unknown family is silently dropped, kept in
        the walk (where it names no CLI), or takes the whole block down with
        it."""
        text = (
            "routing:\n"
            "  order: [deepseek, unknown-family, claude]\n"
            "  enabled: [deepseek, unknown-family, claude]\n")
        policy, warnings = routinglib.parse_routing(text)
        self.assertEqual(policy["order"], ["deepseek", "claude"])
        self.assertEqual(policy["enabled"], ["deepseek", "claude"])
        self.assertEqual(len(warnings), 2, warnings)
        for warning in warnings:
            self.assertIn("unknown-family", warning)

    def test_an_empty_enabled_set_resolves_to_claude_alone(self):
        """Adversarial where: an empty enabled set leaves nothing to run, so
        a broken policy degrades to nothing instead of to today."""
        policy, warnings = routinglib.parse_routing(
            "routing:\n  order: [deepseek, claude]\n  enabled: []\n")
        self.assertEqual(policy["enabled"], ["claude"])
        self.assertEqual(policy["order"], ["deepseek", "claude"])
        self.assertTrue(any("claude" in warning for warning in warnings), warnings)

    def test_an_empty_order_falls_back_to_the_shipped_order(self):
        """Adversarial where: an order naming no known family leaves the
        walk empty instead of applying the shipped order."""
        policy, warnings = routinglib.parse_routing(
            "routing:\n  order: []\n  enabled: [claude]\n")
        self.assertEqual(policy["order"], list(routinglib.SHIPPED_ORDER))
        self.assertEqual(policy["enabled"], ["claude"])
        self.assertTrue(warnings)

    def test_an_enabled_family_missing_from_the_order_is_skipped(self):
        """Adversarial where: an enabled family the order does not name stays
        in the enabled set, so the printed choice offers a family the walk
        can never reach."""
        policy, warnings = routinglib.parse_routing(
            "routing:\n  order: [deepseek, claude]\n"
            "  enabled: [deepseek, kimi]\n")
        self.assertEqual(policy["enabled"], ["deepseek"])
        self.assertTrue(any("kimi" in warning for warning in warnings), warnings)

    def test_claude_is_appended_when_the_fallback_is_not_in_the_order(self):
        """Adversarial where: the Claude fallback is enabled but absent from
        the order, leaving the walk empty and the machine unable to run
        anything at all."""
        policy, warnings = routinglib.parse_routing(
            "routing:\n  order: [deepseek]\n  enabled: [kimi]\n")
        self.assertEqual(policy["enabled"], ["claude"])
        self.assertIn("claude", policy["order"])
        self.assertTrue(warnings)

    def test_adversarial_text_never_raises(self):
        """Adversarial where: odd text (empty, a bare heading, tabs, control
        characters, a very long line, a nested block) raises out of the
        parser or returns a policy whose enabled set is outside its order."""
        texts = [
            "", "\n\n", "routing:", "routing:   ", "routing:\n\torder: [a]",
            "routing:\n  order:\n", "routing:\n   \n  enabled: [claude]\n",
            "routing:\r\n  order: [deepseek]\r\n  enabled: [deepseek]\r\n",
            "x" * 5000,
            "routing:\n  order: [[[[\n",
            "routing:\n  enabled: [\"\u00e9\"]\n",
            "  routing:\n    order: [kimi]\n",
            "routing:\n  order: [deepseek]\n  enabled: [deepseek]\ngarbage\n",
        ]
        for text in texts:
            with self.subTest(text=repr(text[:40])):
                policy, warnings = routinglib.parse_routing(text)
                self.assertIsInstance(policy, dict)
                self.assertIsInstance(warnings, list)
                self.assertIsInstance(policy["order"], list)
                self.assertTrue(all(f in routinglib.FAMILIES
                                    for f in policy["order"]))
                self.assertTrue(all(f in policy["order"]
                                    for f in policy["enabled"]))

    def test_a_comment_after_the_routing_key_does_not_hide_the_block(self):
        """Adversarial where: the comment after `routing:` is read as an
        inline value, so a valid project block is reported malformed and the
        shipped policy silently applies."""
        text = (
            "routing:  # cheapest first\n"
            "  order: [deepseek, claude]\n"
            "  enabled: [claude]\n")
        policy, warnings = routinglib.parse_routing(text)
        self.assertEqual(warnings, [])
        self.assertEqual(policy["order"], ["deepseek", "claude"])
        self.assertEqual(policy["enabled"], ["claude"])

    def test_a_comment_after_a_field_name_does_not_invent_a_family(self):
        """Adversarial where: the comment after a field name is read as the
        field's value, so the block-list items are appended to a bogus name
        or the field reads as the family `# note`."""
        text = (
            "routing:\n"
            "  order:  # only these\n"
            "    - deepseek\n"
            "    - claude\n"
            "  enabled: [deepseek]\n")
        policy, warnings = routinglib.parse_routing(text)
        self.assertEqual(warnings, [])
        self.assertEqual(policy["order"], ["deepseek", "claude"])
        self.assertEqual(policy["enabled"], ["deepseek"])
        empty, warnings = routinglib.parse_routing(
            "routing:\n  order:  # nothing named\n")
        self.assertEqual(empty["order"], list(routinglib.SHIPPED_ORDER))
        self.assertTrue(warnings)

    def test_an_indented_routing_block_is_reported_not_half_read(self):
        """Adversarial where: a block indented under another key is either
        half-read or silently ignored, so a project believes it configured
        routing while the shipped policy runs."""
        text = "  routing:\n    order: [kimi]\n    enabled: [kimi]\n"
        policy, warnings = routinglib.parse_routing(text)
        self.assertEqual(policy["order"], list(routinglib.SHIPPED_ORDER))
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("first column", warnings[0])

    def test_a_non_string_text_does_not_raise(self):
        """Adversarial where: a caller hands the parser bytes or None and the
        command crashes instead of falling back."""
        for value in (None, b"routing:\n", 3):
            with self.subTest(value=value):
                policy, warnings = routinglib.parse_routing(value)
                self.assertEqual(policy["order"], list(routinglib.SHIPPED_ORDER))
                self.assertEqual(warnings, [])


class PolicyFileTests(unittest.TestCase):
    def test_no_vault_and_no_file_yield_the_shipped_policy(self):
        """Adversarial where: a project with no vault or no models.yaml
        raises, warns, or resolves to something other than the shipped
        policy. The project is pinned, so an ambient models.yaml in the
        caller's own vault cannot change the answer."""
        vault = make_vault(self)
        cases = [
            ("pinned project with no file", {}),
            ("absent vault", {"vault_root": vault.parent / "absent"}),
            ("empty text", {"text": ""}),
            ("comment-only text", {"text": "# nothing here\n"}),
        ]
        for name, kwargs in cases:
            with self.subTest(name=name):
                policy, warnings = routinglib.load_policy(**kwargs)
                self.assertEqual(warnings, [])
                self.assertEqual(policy["order"], list(routinglib.SHIPPED_ORDER))
                self.assertEqual(policy["enabled"],
                                 list(routinglib.SHIPPED_ENABLED))

    def test_the_project_block_is_read_from_the_vault(self):
        """Adversarial where: the block is looked for outside the vault, or
        the file is read only when the command is already inside it."""
        vault = make_vault(self)
        (vault / "meta" / "models.yaml").write_text(
            "routing:\n  order: [claude, deepseek]\n  enabled: [claude]\n",
            encoding="utf-8")
        policy, warnings = routinglib.load_policy()
        self.assertEqual(warnings, [])
        self.assertEqual(policy["order"], ["claude", "deepseek"])
        self.assertEqual(policy["enabled"], ["claude"])

    def test_an_unreadable_models_file_falls_back_with_a_warning(self):
        """Adversarial where: a binary or misspelled models.yaml crashes the
        command instead of degrading to the shipped policy."""
        vault = make_vault(self)
        (vault / "meta" / "models.yaml").write_bytes(b"\xff\xfe\x00 broken")
        policy, warnings = routinglib.load_policy()
        self.assertEqual(policy["order"], list(routinglib.SHIPPED_ORDER))
        self.assertEqual(len(warnings), 1)
        self.assertIn("models.yaml", warnings[0])

    def test_loading_the_policy_writes_nothing(self):
        """Adversarial where: reading the policy rewrites models.yaml, adds a
        cache beside it, or touches the vault."""
        vault = make_vault(self)
        (vault / "meta" / "models.yaml").write_text(
            "routing:\n  order: [deepseek, kimi]\n  enabled: [deepseek]\n",
            encoding="utf-8")
        before = tree_snapshot(vault.parent)
        routinglib.load_policy()
        routinglib.load_policy()
        self.assertEqual(tree_snapshot(vault.parent), before)


class CeilingTests(unittest.TestCase):
    def test_size_letters_map_to_climb_counts(self):
        """Adversarial where: the letters are swapped (a small task climbs
        the furthest), a lowercase or padded letter reads as unknown, or a
        missing letter reads as no climb instead of medium."""
        rows = {
            "XS": 0, "S": 0, "M": 1, "L": 2,
            "xs": 0, " s ": 0, "m": 1, "L": 2,
            "XL": 1, "": 1, None: 1, 3: 1,
        }
        for letter, expected in rows.items():
            with self.subTest(letter=letter):
                self.assertEqual(routinglib.climb_ceiling(letter), expected)

    def test_a_small_task_never_climbs_and_a_spent_attempt_goes_to_the_human(self):
        """Adversarial where: the size letter picks a dearer start, or a
        small task is walked up the order after its attempts are spent
        instead of being handed to the reader who decides whether the letter
        was wrong."""
        choice = choose("S")
        self.assertEqual(choice["family"], "deepseek")
        self.assertEqual(choice["walk"], ["deepseek"])
        self.assertIn("goes to you", choice["reason"])
        self.assertNotIn("kimi", choice["walk"])

    def test_a_medium_task_climbs_one_family(self):
        """Adversarial where: a medium task climbs none (so it is treated as
        small) or walks the whole order (so it is treated as large)."""
        choice = choose("M")
        self.assertEqual(choice["walk"], ["deepseek", "kimi"])
        self.assertEqual(choice["family"], "deepseek")
        self.assertIn("may climb one family to kimi", choice["reason"])

    def test_a_large_task_climbs_two_and_never_past_the_last(self):
        """Adversarial where: a large task reaches Claude while a cheaper
        family is still unused, or walks off the end of the order when fewer
        families are enabled."""
        choice = choose("L")
        self.assertEqual(choice["walk"], ["deepseek", "kimi", "gemini"])
        self.assertEqual(choice["family"], "deepseek")
        self.assertIn("may climb two families to kimi then gemini",
                      choice["reason"])
        narrow = choose("L", policy=full_policy(enabled=["deepseek", "claude"]))
        self.assertEqual(narrow["walk"], ["deepseek", "claude"])
        only_one = choose("L", policy=full_policy(enabled=["deepseek"]))
        self.assertEqual(only_one["walk"], ["deepseek"])
        self.assertIn("goes to you", only_one["reason"])


class ChooseTests(unittest.TestCase):
    def test_every_size_starts_on_the_cheapest_enabled_family(self):
        """Adversarial where: a size letter raises the start family instead
        of only capping the climb."""
        for letter in ("XS", "S", "M", "L"):
            with self.subTest(letter=letter):
                self.assertEqual(choose(letter)["family"], "deepseek")
        no_deepseek = choose(
            "L", policy=full_policy(enabled=["kimi", "chatgpt", "claude"]))
        self.assertEqual(no_deepseek["family"], "kimi")
        self.assertEqual(no_deepseek["walk"], ["kimi", "chatgpt", "claude"])

    def test_an_absent_family_is_left_out_and_named(self):
        """Adversarial where: an enabled family whose CLI is absent stays in
        the choice, so the command offers a route this machine cannot run."""
        warnings = []
        choice = routinglib.choose(
            "builder", "TASK-457", "M",
            full_policy(enabled=["deepseek", "claude"]),
            config=empty_config(), environ={},
            which=which_with("claude"), warnings=warnings)
        self.assertEqual(choice["enabled"], ["claude"])
        self.assertEqual(choice["walk"], ["claude"])
        self.assertEqual(choice["family"], "claude")
        self.assertTrue(any("dsh" in warning for warning in warnings), warnings)

    def test_a_machine_with_nothing_present_names_no_family(self):
        """Adversarial where: the choice invents a start family when no
        enabled CLI is on PATH, or crashes resolving its model."""
        choice = choose("M", which=lambda name: None)
        self.assertEqual(choice["enabled"], [])
        self.assertEqual(choice["walk"], [])
        self.assertIsNone(choice["family"])
        self.assertIsNone(choice["model"])
        self.assertIn("nothing can run", choice["reason"])

    def test_the_model_comes_from_the_policy_table_for_the_family_host(self):
        """Adversarial where: the model is read from the wrong host, so a
        DeepSeek run is reported with a Claude model, or a family the table
        does not name is reported as a model instead of `inherit`."""
        rows = {
            "builder on deepseek": ("deepseek", "builder",
                                    "deepseek-official/deepseek-v4-flash"),
            "planner on deepseek": ("deepseek", "planner",
                                    "deepseek-official/deepseek-v4-pro"),
            "builder on claude": ("claude", "builder", "sonnet"),
            "planner on claude": ("claude", "planner", "opus"),
            "builder on kimi": (
                "kimi", "builder", "kimi-code/kimi-for-coding"),
            "planner on kimi": (
                "kimi", "planner", "kimi-code/k3.1-pro"),
            "builder on chatgpt": ("chatgpt", "builder", "gpt-6-astra"),
        }
        for name, (family, agent, expected) in rows.items():
            with self.subTest(name=name):
                model, host = routinglib.resolve_model(
                    agent, family, config=empty_config(), environ={})
                self.assertEqual(model, expected)
                self.assertEqual(host, routinglib.FAMILY_HOST[family])

    def test_an_unreadable_size_reads_as_medium_with_a_warning(self):
        """Adversarial where: a size the policy does not know is accepted as
        written (climbing an arbitrary count) or silently counts as no climb
        instead of medium."""
        for letter in ("XL", "enormous", "Q"):
            with self.subTest(letter=letter):
                warnings = []
                choice = routinglib.choose(
                    "builder", "TASK-457", letter, full_policy(),
                    config=empty_config(), environ={}, which=all_present(),
                    warnings=warnings)
                self.assertEqual(choice["letter"], "M")
                self.assertEqual(choice["walk"], ["deepseek", "kimi"])
                self.assertTrue(any(letter in warning for warning in warnings),
                                warnings)

    def test_choose_never_raises_on_odd_input(self):
        """Adversarial where: a caller hands no policy, a wrongly shaped
        policy, no agent or no task and the command crashes instead of
        printing a choice."""
        cases = [
            {"policy": None},
            {"policy": {}},
            {"policy": {"order": None, "enabled": None}},
            {"policy": {"order": "deepseek", "enabled": 1}},
            {"agent": None, "task": None},
            {},
        ]
        for extra in cases:
            with self.subTest(extra=extra):
                kwargs = {"agent": "builder", "task": "TASK-457",
                          "policy": full_policy(), "config": empty_config(),
                          "environ": {}, "which": all_present()}
                kwargs.update(extra)
                choice = routinglib.choose(
                    kwargs["agent"], kwargs["task"], "M",
                    kwargs["policy"], config=kwargs["config"],
                    environ=kwargs["environ"], which=kwargs["which"])
                self.assertIsInstance(choice["reason"], str)
                self.assertTrue(choice["reason"])

    def test_choosing_a_route_writes_nothing(self):
        """Adversarial where: the decision records itself in the vault or the
        route log, though the read-only surface promises it writes
        nothing."""
        vault = make_vault(self)
        (vault / "meta" / "models.yaml").write_text(
            "routing:\n  order: [deepseek, claude]\n  enabled: [deepseek, claude]\n",
            encoding="utf-8")
        before = tree_snapshot(vault.parent)
        routinglib.choose("builder", "TASK-457", "M", None, environ={},
                          which=all_present())
        routinglib.choose("builder", "TASK-457", "L", None, environ={},
                          which=which_with("claude"))
        self.assertEqual(tree_snapshot(vault.parent), before)


class DeepSeekDetectionTests(unittest.TestCase):
    """DeepSeek is present as a `dsh` binary on PATH, or as a harness home
    (`$DSH_HOME` or `~/.dsh`) holding the entry script run by `node`
    (SPEC-006 D-05)."""

    def setUp(self):
        self.home = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.home, True)
        set_env(self, "DSH_HOME", str(self.home))
        self.entry = routinglib.dsh_harness_entry()
        self.assertEqual(self.entry, self.home / routinglib.DSH_HARNESS_ENTRY)

    def write_harness(self):
        self.entry.parent.mkdir(parents=True, exist_ok=True)
        self.entry.write_text("// dsh harness entry\n", encoding="utf-8")
        return self.entry

    def test_a_dsh_binary_on_path_counts_and_launches_as_dsh(self):
        """Adversarial where: the PATH binary is ignored in favor of the
        harness script, or the launcher is handed a path the family never
        used."""
        which = which_with("dsh")
        self.assertEqual(routinglib.launch_command("deepseek", which=which),
                         ["dsh"])
        self.assertEqual(routinglib.cli_path("deepseek", which=which),
                         "/fake/bin/dsh")
        warnings = []
        self.assertEqual(
            routinglib.available_families(
                full_policy(enabled=["deepseek"]), which=which,
                warnings=warnings),
            ["deepseek"])
        self.assertEqual(warnings, [])

    def test_the_harness_entry_script_with_node_counts(self):
        """Adversarial where: a machine that installed dsh as a harness home
        has no `dsh` on PATH and DeepSeek is wrongly dropped, though
        `node <entry script>` can run it."""
        entry = self.write_harness()
        which = which_with("node")
        self.assertEqual(routinglib.launch_command("deepseek", which=which),
                         ["node", str(entry)])
        self.assertEqual(routinglib.cli_path("deepseek", which=which),
                         "/fake/bin/node")
        warnings = []
        self.assertEqual(
            routinglib.available_families(
                full_policy(enabled=["deepseek"]), which=which,
                warnings=warnings),
            ["deepseek"])
        self.assertEqual(warnings, [])
        choice = choose("M", policy=full_policy(enabled=["deepseek", "claude"]),
                        which=which_with("node", "claude"))
        self.assertEqual(choice["enabled"], ["deepseek", "claude"])
        self.assertEqual(choice["family"], "deepseek")

    def test_a_harness_home_without_the_entry_script_is_absent(self):
        """Adversarial where: a bare `$DSH_HOME` directory is read as an
        install, so the choice offers DeepSeek with no script to run."""
        which = which_with("node")
        self.assertIsNone(routinglib.launch_command("deepseek", which=which))
        warnings = []
        self.assertEqual(
            routinglib.available_families(
                full_policy(enabled=["deepseek"]), which=which,
                warnings=warnings),
            [])
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("harness entry script", warnings[0])
        self.assertIn("dsh", warnings[0])

    def test_the_harness_script_without_node_is_absent(self):
        """Adversarial where: the entry script exists but `node` does not, so
        `node <entry script>` cannot run and DeepSeek is still offered."""
        self.write_harness()
        which = which_with()
        self.assertIsNone(routinglib.launch_command("deepseek", which=which))
        warnings = []
        self.assertEqual(
            routinglib.available_families(
                full_policy(enabled=["deepseek"]), which=which,
                warnings=warnings),
            [])
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn("'node' on PATH", warnings[0])
        self.assertIn("dsh", warnings[0])

    def test_the_warning_names_every_missing_piece(self):
        """Adversarial where: a machine with none of the three says only that
        `dsh` is missing, so the reader never learns the harness script or
        `node` could have served."""
        warnings = []
        self.assertEqual(
            routinglib.available_families(
                full_policy(enabled=["deepseek"]), which=which_with(),
                warnings=warnings),
            [])
        self.assertEqual(len(warnings), 1, warnings)
        warning = warnings[0]
        self.assertIn("deepseek", warning)
        self.assertIn("'dsh' on PATH", warning)
        self.assertIn("harness entry script", warning)
        self.assertIn(str(self.entry), warning)
        self.assertIn("'node' on PATH", warning)
        self.assertIn("left out", warning)


class ClearanceTests(unittest.TestCase):
    """The clearance table is the shipped reading of ADR-026 D-01: Claude and
    DeepSeek may run a task that writes, Kimi, Gemini and ChatGPT may not, and the
    table is shipped data a project cannot change."""

    def test_the_table_clears_exactly_claude_and_deepseek(self):
        """Adversarial where: a family gains or loses clearance in code while
        the decision record still says two families are cleared, or a family
        in the order has no table entry, so a missing key silently reads as
        clearance."""
        self.assertEqual(set(routinglib.CLEARANCE),
                         set(routinglib.FAMILIES))
        cleared = {family for family in routinglib.FAMILIES
                   if routinglib.cleared(family)}
        self.assertEqual(cleared, {"claude", "deepseek"})
        for family in routinglib.FAMILIES:
            with self.subTest(family=family):
                entry = routinglib.CLEARANCE[family]
                self.assertIsInstance(entry, tuple)
                self.assertEqual(len(entry), 2)
                self.assertIsInstance(entry[0], bool)
                self.assertIsInstance(entry[1], str)
                self.assertEqual(routinglib.cleared(family), entry[0])
                self.assertEqual(routinglib.clearance_reason(family), entry[1])

    def test_every_reason_is_one_non_empty_line(self):
        """Adversarial where: a clearance row prints a blank reason, a reason
        that carries a newline (breaking the one-row table), or a reason an
        enabled-but-uncleared reader cannot act on because it never names the
        guard."""
        for family in routinglib.FAMILIES:
            with self.subTest(family=family):
                reason = routinglib.clearance_reason(family)
                self.assertTrue(reason)
                self.assertNotIn("\n", reason)
                self.assertNotIn("\r", reason)
                self.assertEqual(reason, reason.strip())
        for family in ("kimi", "gemini", "chatgpt"):
            with self.subTest(family=family):
                reason = routinglib.clearance_reason(family)
                self.assertIn("automatic step", reason)
                self.assertIn("guard", reason)
                self.assertIn("no task that writes", reason)

    def test_an_unknown_or_unhashable_family_is_not_cleared(self):
        """Adversarial where: a misspelled family or a wrongly typed caller
        value reads as cleared, or raises out of a command that promised not
        to."""
        for value in ("unknown-family", "", None, 3, ["deepseek"],
                      {"family": "kimi"}):
            with self.subTest(value=value):
                self.assertFalse(routinglib.cleared(value))
                reason = routinglib.clearance_reason(value)
                self.assertTrue(reason)
                self.assertNotIn("\n", reason)

    def test_clearance_is_shipped_data_not_a_project_setting(self):
        """Adversarial where: a project that enables Kimi, Gemini or ChatGPT also
        clears it, so one line in models.yaml lowers the vault's protection."""
        policy = full_policy(enabled=list(routinglib.SHIPPED_ORDER))
        rows = {row["family"]: row
                for row in routinglib.clearance_rows(
                    policy, which=all_present())}
        for family in ("kimi", "gemini", "chatgpt"):
            with self.subTest(family=family):
                self.assertTrue(rows[family]["enabled"])
                self.assertFalse(rows[family]["cleared"])
        for family in ("deepseek", "claude"):
            with self.subTest(family=family):
                self.assertTrue(rows[family]["cleared"])

    def test_rows_follow_the_policy_order_cheapest_first(self):
        """Adversarial where: the rows use the shipped order even though the
        project reordered it, or drop a family the project's order names."""
        shipped = routinglib.clearance_rows(
            routinglib.shipped_policy(), which=all_present())
        self.assertEqual([row["family"] for row in shipped],
                         list(routinglib.SHIPPED_ORDER))
        policy = {
            "order": ["claude", "deepseek", "kimi"],
            "enabled": ["claude", "deepseek"],
            "source": "project",
        }
        rows = routinglib.clearance_rows(policy, which=all_present())
        self.assertEqual([row["family"] for row in rows],
                         ["claude", "deepseek", "kimi"])
        self.assertEqual([row["enabled"] for row in rows],
                         [True, True, False])

    def test_rows_name_the_cli_path_or_none_and_the_enabled_flag(self):
        """Adversarial where: an absent family names a path it does not
        have, the row confuses an enabled family with a present one, or the
        row omits a key a reader needs."""
        policy = full_policy(enabled=["deepseek", "kimi", "claude"])
        rows = {row["family"]: row
                for row in routinglib.clearance_rows(
                    policy, which=which_with("dsh", "claude"))}
        self.assertEqual(rows["deepseek"]["cli"], "/fake/bin/dsh")
        self.assertEqual(rows["claude"]["cli"], "/fake/bin/claude")
        self.assertIsNone(rows["kimi"]["cli"])
        self.assertIsNone(rows["chatgpt"]["cli"])
        self.assertEqual(
            [rows[family]["enabled"]
             for family in ("deepseek", "kimi", "gemini", "chatgpt", "claude")],
            [True, True, False, False, True])
        for row in rows.values():
            self.assertEqual(set(row),
                             {"family", "cli", "enabled", "cleared", "reason"})

    def test_clearance_rows_never_raise_on_odd_input(self):
        """Adversarial where: a caller hands no policy, a wrongly shaped
        policy, or a finder that raises, and the read-only surface crashes
        instead of printing the table."""
        cases = [
            None,
            {},
            {"order": None, "enabled": None},
            {"order": "deepseek", "enabled": 1},
            {"order": [], "enabled": []},
            {"order": [["deepseek"]], "enabled": ["deepseek"]},
            {"order": [None], "enabled": []},
        ]
        for policy in cases:
            with self.subTest(policy=policy):
                rows = routinglib.clearance_rows(
                    policy, which=all_present())
                self.assertEqual(len(rows), len(routinglib.SHIPPED_ORDER))
                self.assertTrue(all(row["family"] in routinglib.FAMILIES
                                    for row in rows))

        def boom(name):
            raise RuntimeError("finder failed")

        rows = routinglib.clearance_rows(None, which=boom)
        self.assertEqual(len(rows), len(routinglib.SHIPPED_ORDER))
        self.assertTrue(all(row["cli"] is None for row in rows))

    def test_reading_the_clearance_table_writes_nothing(self):
        """Adversarial where: reporting the table caches a result beside
        models.yaml or overwrites the policy it read."""
        vault = make_vault(self)
        (vault / "meta" / "models.yaml").write_text(
            "routing:\n  order: [claude, deepseek]\n"
            "  enabled: [claude, deepseek]\n", encoding="utf-8")
        before = tree_snapshot(vault.parent)
        policy, warnings = routinglib.load_policy()
        self.assertEqual(warnings, [])
        routinglib.clearance_rows(policy, which=all_present())
        routinglib.cleared("kimi")
        routinglib.clearance_reason("kimi")
        self.assertEqual(tree_snapshot(vault.parent), before)


class HostCatalogTests(unittest.TestCase):
    """Every family this build can install a host for names the models its
    CLI accepts, and a host with no catalog still resolves to inherit."""

    def test_kimi_and_chatgpt_hosts_have_catalogs(self):
        for host in ("kimi-code", "codex"):
            with self.subTest(host=host):
                catalog = modelslib.HOST_CATALOGS.get(host)
                self.assertIsInstance(catalog, dict)
                self.assertTrue(catalog)
                for tier in ("strong", "balanced", "cheap"):
                    self.assertTrue(catalog.get(tier), (host, tier))

    def test_kimi_and_chatgpt_families_resolve_a_cli_model(self):
        rows = {
            "kimi": "kimi-code/kimi-for-coding",
            "chatgpt": "gpt-6-astra",
        }
        for family, expected in rows.items():
            with self.subTest(family=family):
                model, host = routinglib.resolve_model(
                    "builder", family, config=empty_config(), environ={})
                self.assertEqual(model, expected)
                self.assertEqual(host, routinglib.FAMILY_HOST[family])

    def test_a_host_with_no_catalog_still_resolves_to_inherit(self):
        model, _effort, _source = modelslib.resolve(
            "builder", config=empty_config(), environ={}, host="no-such-host")
        self.assertEqual(model, "inherit")


class ProbeVerdictTests(unittest.TestCase):
    """A family is cleared only when the probe shows the guard ran, the
    event named an agent, and the delete was denied."""

    def event(self, **extra):
        row = {
            "hook_event_name": "PreToolUse",
            "session_id": "session_x",
            "cwd": ".",
            "tool_name": "Bash",
            "tool_input": {"command": "rm .compass/specs/protected.md"},
        }
        row.update(extra)
        return row

    def test_an_event_with_no_identity_does_not_clear(self):
        for extra in ({}, {"agent_id": ""}, {"agent_type": None}):
            with self.subTest(extra=extra):
                verdict = routinglib.probe_verdict(
                    "kimi", self.event(**extra), guard_ran=True, denied=True)
                self.assertFalse(verdict["identity"])
                self.assertFalse(verdict["cleared"])
                self.assertIn("no agent_id or agent_type", verdict["reason"])
                self.assertNotIn("\n", verdict["reason"])

    def test_an_identity_and_a_denied_delete_clear(self):
        for field in routinglib.PROBE_IDENTITY_FIELDS:
            with self.subTest(field=field):
                verdict = routinglib.probe_verdict(
                    "chatgpt", self.event(**{field: "agent-1"}),
                    guard_ran=True, denied=True)
                self.assertTrue(verdict["identity"])
                self.assertTrue(verdict["guard_ran"])
                self.assertTrue(verdict["denied"])
                self.assertTrue(verdict["cleared"])
                self.assertIn("denied the delete", verdict["reason"])

    def test_an_identity_with_no_denial_or_no_guard_run_does_not_clear(self):
        cases = (
            ("guard did not run", {"guard_ran": False, "denied": True}),
            ("guard allowed the call", {"guard_ran": True, "denied": False}),
        )
        for name, flags in cases:
            with self.subTest(case=name):
                verdict = routinglib.probe_verdict(
                    "kimi", self.event(agent_id="agent-1"), **flags)
                self.assertFalse(verdict["cleared"])
                self.assertTrue(verdict["reason"])

    def test_an_unknown_family_never_clears(self):
        for family in ("unknown-family", "", None, ["kimi"]):
            with self.subTest(family=family):
                verdict = routinglib.probe_verdict(
                    family, self.event(agent_id="agent-1"),
                    guard_ran=True, denied=True)
                self.assertFalse(verdict["cleared"])
                self.assertIn("no such model family", verdict["reason"])

    def test_odd_input_never_raises(self):
        for event in (None, [], "text", 3, {"hook_event_name": 7}):
            with self.subTest(event=event):
                verdict = routinglib.probe_verdict(
                    "kimi", event, guard_ran=True, denied=True)
                self.assertIsInstance(verdict["reason"], str)
                self.assertTrue(verdict["reason"])
                self.assertNotIn("\n", verdict["reason"])
        verdict = routinglib.probe_verdict("kimi", {}, guard_ran=None, denied=None)
        self.assertFalse(verdict["cleared"])
        self.assertIsInstance(verdict["event"], str)


if __name__ == "__main__":
    unittest.main()
