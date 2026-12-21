"""`merge_settings` owns hooks one by one: it replaces the hooks Compass
registers and keeps every other hook, matcher group and settings key as the
project wrote it, in place."""

import copy
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands import self_update  # noqa: E402

HOOKS_JSON = Path(__file__).resolve().parents[2] / "hooks" / "hooks.json"

PROJECT_STARTUP_HOOK = {
    "type": "command",
    "timeout": 20,
    "command": 'python "$CLAUDE_PROJECT_DIR/tools/session_brief.py" --hook',
}


def manifest_hooks():
    return json.loads(HOOKS_JSON.read_text(encoding="utf-8"))["hooks"]


def manifest_group(event, matcher):
    for g in manifest_hooks()[event]:
        if g.get("matcher") == matcher:
            return copy.deepcopy(g)
    raise AssertionError(f"no {event} group with matcher {matcher!r}")


def commands(groups):
    return [h.get("command") for g in groups for h in g.get("hooks", [])]


class OwnershipFixture(unittest.TestCase):
    def setUp(self):
        self.project = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.project, True)
        (self.project / ".claude").mkdir()
        self.path = self.project / ".claude" / "settings.json"

    def write(self, settings, text=None):
        self.path.write_text(
            text if text is not None else json.dumps(settings, indent=2) + "\n",
            encoding="utf-8",
        )

    def merge(self):
        self_update.merge_settings(self.project, HOOKS_JSON)
        return json.loads(self.path.read_text(encoding="utf-8"))

    def installed(self):
        """Settings as a clean install writes them."""
        return self.merge()


class ForeignHookInCompassGroupTests(OwnershipFixture):
    def test_project_hook_in_the_startup_group_survives_update(self):
        # Adversarial where: the merge drops a whole group because one of
        # its hooks is Compass's, taking the project's hook with it.
        settings = self.installed()
        startup = next(
            g for g in settings["hooks"]["SessionStart"] if g.get("matcher") == "startup"
        )
        startup["hooks"].append(PROJECT_STARTUP_HOOK)
        self.write(settings)

        after = self.merge()
        groups = [g for g in after["hooks"]["SessionStart"] if g.get("matcher") == "startup"]
        self.assertEqual(len(groups), 1)
        self.assertIn(PROJECT_STARTUP_HOOK, groups[0]["hooks"])
        shipped = manifest_group("SessionStart", "startup")["hooks"]
        for h in shipped:
            self.assertEqual(groups[0]["hooks"].count(h), 1)

    def test_project_hook_survives_when_compass_hooks_change(self):
        # Adversarial where: replacing stale Compass hooks in a shared group
        # rewrites or drops the project's hook beside them.
        stale = 'python3 "$CLAUDE_PROJECT_DIR/.claude/cli/compass" self-update --hook'
        self.write({
            "hooks": {
                "SessionStart": [
                    {
                        "matcher": "startup",
                        "hooks": [
                            PROJECT_STARTUP_HOOK,
                            {"type": "command", "command": stale},
                        ],
                    }
                ]
            }
        })
        after = self.merge()
        start = after["hooks"]["SessionStart"]
        self.assertNotIn(stale, commands(start))
        startup = [g for g in start if g.get("matcher") == "startup"]
        self.assertEqual(len(startup), 1)
        self.assertEqual(startup[0]["hooks"][0], PROJECT_STARTUP_HOOK)
        self.assertEqual(
            startup[0]["hooks"][1:], manifest_group("SessionStart", "startup")["hooks"]
        )

    def test_foreign_hooks_naming_compass_or_hook_survive_in_shared_groups(self):
        # Adversarial where: ownership is decided by a "--hook" or "compass"
        # substring rather than by the command Compass registers.
        foreign = [
            "python scripts/compass_check.py --hook",
            'bash "$CLAUDE_PROJECT_DIR/.claude/hooks/compass-notes.sh" --hook',
            "node .claude/cli/compass-lint --hook",
            'python3 "$CLAUDE_PROJECT_DIR/.claude/cli/compass" validate --strict',
            "echo compass --hook",
            "compass --hook",
        ]
        settings = self.installed()
        for event, groups in settings["hooks"].items():
            for g in groups:
                g["hooks"].extend({"type": "command", "command": c} for c in foreign)
        self.write(settings)
        after = self.merge()
        for event, groups in after["hooks"].items():
            got = commands(groups)
            for c in foreign:
                self.assertEqual(got.count(c), len(settings["hooks"][event]), (event, c))

    def test_foreign_group_without_matcher_is_kept_whole(self):
        # Adversarial where: a group with no matcher is taken for Compass's
        # unmatched group (SessionStart and PostToolUse both ship one).
        own = {"hooks": [{"type": "command", "command": "echo project start"}]}
        own_post = {"hooks": [{"type": "command", "command": "./lint.sh --hook"}]}
        self.write({"hooks": {"SessionStart": [own], "PostToolUse": [own_post]}})
        after = self.merge()
        self.assertEqual(after["hooks"]["SessionStart"][0], own)
        self.assertEqual(after["hooks"]["PostToolUse"][0], own_post)
        self.assertEqual(
            commands(after["hooks"]["SessionStart"]).count("echo project start"), 1
        )

    def test_foreign_group_with_a_compass_matcher_gets_no_compass_hooks(self):
        # Adversarial where: Compass hooks are merged into a project group
        # only because it shares the matcher.
        own = {"matcher": "startup", "hooks": [PROJECT_STARTUP_HOOK]}
        self.write({"hooks": {"SessionStart": [own]}})
        after = self.merge()
        self.assertEqual(after["hooks"]["SessionStart"][0], own)

    def test_stale_compass_group_with_a_retired_matcher_keeps_foreign_hooks(self):
        # Adversarial where: a group no manifest group claims is dropped
        # whole, or kept with the retired Compass hook still in it.
        stale = 'python3 "$CLAUDE_PLUGIN_ROOT/cli/compass" sync'
        self.write({
            "hooks": {
                "PostToolUse": [
                    {
                        "matcher": "Write",
                        "hooks": [
                            {"type": "command", "command": stale},
                            {"type": "command", "command": "prettier --write"},
                        ],
                    },
                    {"matcher": "Edit", "hooks": [{"type": "command", "command": stale}]},
                ]
            }
        })
        post = self.merge()["hooks"]["PostToolUse"]
        self.assertNotIn(stale, commands(post))
        self.assertEqual(
            post[0], {"matcher": "Write", "hooks": [{"type": "command", "command": "prettier --write"}]}
        )
        self.assertFalse(any(g.get("matcher") == "Edit" for g in post))

    def test_non_command_hooks_are_kept(self):
        prompt = {"type": "prompt", "prompt": "Check the compass vault --hook"}
        settings = self.installed()
        settings["hooks"]["Stop"][0]["hooks"].append(prompt)
        self.write(settings)
        self.assertIn(prompt, self.merge()["hooks"]["Stop"][0]["hooks"])


class PreservationTests(OwnershipFixture):
    def test_current_settings_keep_their_exact_bytes(self):
        # Adversarial where: an update with nothing to change still rewrites
        # the file (reformatting, reordering keys or groups).
        self.installed()
        settings = json.loads(self.path.read_text(encoding="utf-8"))
        settings = {"model": "x", **settings, "permissions": {"allow": ["Bash(ls:*)"]}}
        settings["hooks"] = {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "a"}]}], **settings["hooks"]}
        settings["hooks"]["SessionStart"].insert(0, {"matcher": "resume", "hooks": [PROJECT_STARTUP_HOOK]})
        text = json.dumps(settings, indent=4, ensure_ascii=False) + "\n"
        self.write(None, text=text)
        before = self.path.read_bytes()
        self.merge()
        self.assertEqual(self.path.read_bytes(), before)

    def test_order_of_groups_and_keys_is_kept(self):
        # Adversarial where: the merge moves Compass groups or foreign groups
        # to the end, or reorders top-level keys.
        settings = self.installed()
        start = settings["hooks"]["SessionStart"]
        start.insert(1, {"matcher": "resume", "hooks": [PROJECT_STARTUP_HOOK]})
        start.append({"matcher": "clear", "hooks": [{"type": "command", "command": "b"}]})
        settings = {"permissions": {"deny": []}, **settings, "zeta": 1}
        # One Compass hook is stale, so the merge has something to do.
        start[0]["hooks"][0] = dict(start[0]["hooks"][0], timeout=1)
        self.write(settings)
        after = self.merge()
        self.assertEqual(list(after), list(settings))
        self.assertEqual(list(after["hooks"]), list(settings["hooks"]))
        self.assertEqual(
            [g.get("matcher") for g in after["hooks"]["SessionStart"]],
            [g.get("matcher") for g in settings["hooks"]["SessionStart"]],
        )
        self.assertEqual(after["hooks"]["SessionStart"][0]["hooks"][0]["timeout"], 60)

    def test_non_ascii_text_is_kept_as_written(self):
        self.write({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo olá"}]}]}})
        self.merge()
        self.assertIn("echo olá", self.path.read_text(encoding="utf-8"))

    def test_second_update_is_idempotent(self):
        settings = self.installed()
        settings["hooks"]["SessionStart"][0]["hooks"].insert(1, PROJECT_STARTUP_HOOK)
        settings["hooks"]["PreToolUse"].insert(0, {"hooks": [{"type": "command", "command": "c --hook"}]})
        self.write(settings)
        self.merge()
        first = self.path.read_bytes()
        self.merge()
        self.assertEqual(self.path.read_bytes(), first)

    def test_fresh_install_matches_the_manifest(self):
        after = self.installed()
        for event, groups in manifest_hooks().items():
            self.assertEqual(set(commands(after["hooks"][event])), set(commands(groups)))


if __name__ == "__main__":
    unittest.main()
