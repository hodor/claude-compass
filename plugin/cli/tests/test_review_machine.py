"""Tests for the review state list (`plugin/obsidian/compass-review/machine.js`)
as the command line reads it: `reviewlib.load_machine()` returns the JSON between
the file's MACHINE markers, refuses a table that names a state, look or action it
does not define, and the service puts the file in its page before the note layer
and in its code signature.

Adversarial themes: Python and Node reading different bytes from one file, a
table with an event aimed at a state that does not exist, a refusal with no
reason, a file with no markers or half a table, a page served without the table
when the file is broken, and a machine file left out of what the Obsidian plugin
installs or what makes a running service stale.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from review_surfaces import obsidian  # noqa: E402
from tests.test_review_serve import ServeProject  # noqa: E402

MACHINE_JS = Path(__file__).resolve().parents[2] / "obsidian" / "compass-review" / "machine.js"


def make_broken_copy(directory, change):
    """A copy of machine.js in `directory` whose table `change` edits first."""
    text = MACHINE_JS.read_text(encoding="utf-8")
    start = text.index("const MACHINE = ") + len("const MACHINE = ")
    end = text.index(";\n  // MACHINE end")
    table = json.loads(text[start:end])
    change(table)
    target = Path(directory) / "machine.js"
    target.write_text(text[:start] + json.dumps(table) + text[end:], encoding="utf-8")
    return target


class LoadMachine(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory()
        self.addCleanup(holder.cleanup)
        self.tmp = Path(holder.name)

    def test_the_default_file_is_the_one_the_obsidian_plugin_ships(self):
        self.assertEqual(reviewlib.MACHINE_FILE, MACHINE_JS)
        machine = reviewlib.load_machine()
        self.assertEqual(sorted(machine["parts"]), ["agent", "answer", "connection", "lifecycle", "next", "page", "send", "tab", "verdict"])
        self.assertGreaterEqual(len(machine["states"]), 40)
        self.assertGreaterEqual(len(machine["events"]), 60)

    @pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
    def test_python_and_node_read_byte_equal_json(self):
        """Adversarial where: the regex cuts the table short or a non-ASCII
        character is escaped by one reader and not the other."""
        done = subprocess.run(
            [shutil.which("node"), "-e", f"process.stdout.write(JSON.stringify(require({json.dumps(str(MACHINE_JS))}).MACHINE))"],
            capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(done.returncode, 0, done.stderr)
        python_side = json.dumps(reviewlib.load_machine(), separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(python_side, done.stdout)
        self.assertEqual(python_side.encode("utf-8"), done.stdout.encode("utf-8"))

    def test_an_event_aimed_at_an_unknown_state_is_refused_naming_the_state(self):
        def aim(table):
            table["events"][0]["to"] = "ghost_state"
        target = make_broken_copy(self.tmp, aim)
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(target)
        self.assertIn("ghost_state", str(raised.exception))

    def test_an_event_that_starts_from_an_unknown_state_is_refused_naming_it(self):
        def start(table):
            table["events"][1]["from"] = ["no_such_origin"]
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(make_broken_copy(self.tmp, start))
        self.assertIn("no_such_origin", str(raised.exception))

    def test_a_refused_action_with_no_reason_is_refused(self):
        def strip(table):
            for state in table["states"]:
                if state["part"] == "lifecycle" and state["id"] == "closed":
                    state.pop("refusal")
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(make_broken_copy(self.tmp, strip))
        self.assertIn("lifecycle.closed refuses", str(raised.exception))

    def test_two_states_that_share_a_look_or_a_message_are_refused(self):
        def share_look(table):
            table["states"][1]["look"] = table["states"][0]["look"]
        def share_message(table):
            table["events"][1]["message"] = table["events"][0]["message"]
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(make_broken_copy(self.tmp, share_look))
        self.assertIn(reviewlib.load_machine()["states"][0]["look"], str(raised.exception))
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(make_broken_copy(self.tmp, share_message))
        self.assertIn(reviewlib.load_machine()["events"][0]["message"], str(raised.exception))

    def test_a_priority_naming_an_unknown_state_or_leaving_one_out_is_refused(self):
        def rename(table):
            table["priority"][0] = "tab.ghost"
        def drop(table):
            table["priority"].remove("send.working")
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(make_broken_copy(self.tmp, rename))
        self.assertIn("tab.ghost", str(raised.exception))
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(make_broken_copy(self.tmp, drop))
        self.assertIn("send.working", str(raised.exception))

    def test_a_missing_file_a_file_with_no_markers_and_half_a_table_are_each_refused(self):
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(self.tmp / "absent.js")
        self.assertIn("absent.js", str(raised.exception))
        bare = self.tmp / "bare.js"
        bare.write_text("// no table here\n", encoding="utf-8")
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(bare)
        self.assertIn("MACHINE markers", str(raised.exception))
        half = self.tmp / "half.js"
        half.write_text("// MACHINE begin\nconst MACHINE = {\"parts\": ;\n// MACHINE end\n", encoding="utf-8")
        with self.assertRaises(reviewlib.MachineError) as raised:
            reviewlib.load_machine(half)
        self.assertIn("not valid JSON", str(raised.exception))

    def test_a_table_that_is_not_an_object_is_refused(self):
        listed = self.tmp / "list.js"
        listed.write_text("// MACHINE begin\nconst MACHINE = [1, 2];\n// MACHINE end\n", encoding="utf-8")
        with self.assertRaises(reviewlib.MachineError):
            reviewlib.load_machine(listed)

    def test_every_state_an_action_governs_has_a_refusal_reason_or_allows_it(self):
        machine = reviewlib.load_machine()
        self.assertEqual(reviewlib.find_machine_problems(machine), [])
        for action_id, action in machine["actions"].items():
            for state in machine["states"]:
                if state["part"] in action["parts"] and action_id not in state["allows"]:
                    self.assertTrue((state.get("refusals") or {}).get(action_id) or state.get("refusal"), (action_id, state["id"]))


class MachineInTheServicePage(ServeProject):
    def test_the_served_page_holds_the_machine_before_the_note_layer(self):
        service = self.serve()
        status, _, text = self.get_page(service)
        self.assertEqual(status, 200)
        begin = text.index("// MACHINE begin")
        self.assertLess(begin, text.index("CompassNotes"), "the machine comes before the note layer")
        self.assertIn("state_send_saved_unheard", text)
        self.assertEqual(text.count("// MACHINE begin"), 1)

    def test_a_machine_that_cannot_be_used_gives_an_error_and_no_page(self):
        service = self.serve()
        module = self.module()
        with mock.patch.object(module, "MACHINE_FILE", Path(self.tmp) / "absent.js"):
            status, _, text = self.get_page(service)
        self.assertEqual(status, 500)
        self.assertIn("the review state list cannot be used", text)
        self.assertIn("absent.js", text)
        self.assertNotIn("// MACHINE begin", text)

    def test_a_table_naming_an_unknown_state_gives_an_error_naming_it(self):
        service = self.serve()
        module = self.module()
        broken = make_broken_copy(self.tmp, lambda table: table["events"][0].update(to="ghost_state"))
        with mock.patch.object(module, "MACHINE_FILE", broken):
            status, _, text = self.get_page(service)
        self.assertEqual(status, 500)
        self.assertIn("ghost_state", text)

    def test_the_machine_file_is_in_the_code_a_running_service_is_stale_without(self):
        module = self.module()
        files = module.list_code_files()
        self.assertIn(module.MACHINE_FILE, files)
        self.assertLess(files.index(module.MACHINE_FILE), files.index(module.LAYER_FILE))
        before = module.read_code_signature([module.MACHINE_FILE])
        changed = Path(self.tmp) / "machine.js"
        changed.write_text(MACHINE_JS.read_text(encoding="utf-8") + "\n// one more line\n", encoding="utf-8")
        self.assertNotEqual(before, module.read_code_signature([changed]))


class MachineInTheObsidianPlugin(unittest.TestCase):
    def test_the_plugin_installs_the_machine_file_and_the_file_exists(self):
        self.assertIn("machine.js", obsidian.PLUGIN_FILES)
        self.assertLess(obsidian.PLUGIN_FILES.index("machine.js"), obsidian.PLUGIN_FILES.index("notes.js"))
        for name in obsidian.PLUGIN_FILES:
            self.assertTrue((MACHINE_JS.parent / name).is_file(), name)
