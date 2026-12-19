"""Edges of the widget store, the layer's type probe and the card file's options.

Themes: a key built from two free strings, a refused message that still writes,
a record of a type nobody registered, a notes file written by an older layer,
a probe that runs Node from the page serve, and a card file edited by hand.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import cardsourcelib  # noqa: E402
import reviewlib  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_answers import AnswerProject  # noqa: E402

BUILT_IN = ["note", "mark", "answer", "choice", "waiting", "verdict", "done"]


def widget_message(record, **extra):
    return {"type": "widget", "record": record, **extra}


class WidgetStoreEdges(AnswerProject):
    def notes_files(self):
        return sorted(p.name for p in reviewlib.review_dir(self.vault).glob(f"{self.rid}.notes.*.json"))

    def test_records_whose_type_and_id_split_a_joined_key_differently_are_both_kept(self):
        """Adversarial where: the store key joins type and id with a colon, so the
        record of type `a:b` with id `c` and the record of type `a` with id `b:c`
        share one slot and the second silently replaces the first."""
        service = self.serve()
        self.get_page(service)
        first = {"type": "a:b", "id": "c", "mark": 1}
        second = {"type": "a", "id": "b:c", "mark": 2}
        self.assertEqual(self.post(service, widget_message(first))[0], 200)
        self.assertEqual(self.post(service, widget_message(second))[0], 200)
        records = self.page_state(self.get_page(service)[2])["saved"]["widgets"]
        self.assertEqual(sorted(r["mark"] for r in records), [1, 2])

    def test_a_refused_widget_message_writes_nothing(self):
        """Adversarial where: a message that fails a check after an earlier part
        of the same message was written (the answer shaped half before the widget
        half), a body over the cap, a rev that is a boolean or negative, or a
        pick the page does not offer leaves a notes file behind."""
        service = self.serve()
        self.get_page(service)
        big = "x" * (4 * 1024 * 1024 + 1024)
        rows = {
            "huge text": widget_message({"type": "note", "id": "n", "text": big}),
            "rev is a boolean": widget_message({"type": "note", "id": "n", "text": "t"}, rev=True),
            "rev is negative": widget_message({"type": "note", "id": "n", "text": "t"}, rev=-1),
            "answer text is a number": widget_message({"type": "answer", "id": "q3", "choice": "yes", "text": 5}),
            "pick not offered by the page": widget_message({"type": "choice", "id": "q3", "picked": "removed-option", "text": "t"}),
            "answer-shaped, id is a list": widget_message({"type": "answer", "id": ["q3"], "choice": "yes", "text": "t"}),
        }
        for label, message in rows.items():
            with self.subTest(label):
                status = self.post(service, message)[0]
                self.assertIn(status, (400, 410, 413), label)
                self.assertEqual(self.notes_files(), [], label)

    def test_a_lone_surrogate_in_a_record_is_refused_or_stored_whole_never_a_server_error(self):
        """Adversarial where: text that JSON can carry but UTF-8 cannot (a lone
        surrogate) reaches the file write, which fails after the key was
        chosen: the page serve answers 500 or leaves a half-written notes file."""
        service = self.serve()
        self.get_page(service)
        status = self.post(service, widget_message({"type": "note", "id": "n", "text": "\ud800"}))[0]
        self.assertIn(status, (200, 400), status)
        for name in self.notes_files():
            json.loads((reviewlib.review_dir(self.vault) / name).read_text(encoding="utf-8"))

    def test_a_record_of_an_unregistered_type_comes_back_whole_after_every_other_kind_of_write(self):
        """Adversarial where: a record the layer cannot draw is dropped or
        trimmed to known fields when a note, a draft, an answer or a send
        rewrites the notes file, or when the page is read again."""
        service = self.serve()
        self.get_page(service)
        odd = {"type": "hologram-2", "id": "h\u00e9/1", "nested": {"a": [1, 2.5, None, {"b": "\u2028"}]}, "flag": False}
        self.assertEqual(self.post(service, widget_message(odd))[0], 200)
        self.post(service, {"type": "draft", "note": "n1", "text": "half"})
        self.post(service, {"type": "answer", "id": "q3", "choice": "yes", "text": "a"})
        self.post(service, {"type": "notes", "rev": 1, "notes": []})
        self.post_send(service)
        records = self.page_state(self.get_page(service)[2])["saved"]["widgets"]
        self.assertEqual(records, [odd])

    def test_a_notes_file_with_damaged_widgets_is_served_with_none_and_takes_the_next_save(self):
        """Adversarial where: a notes file whose `widgets` holds a list, a string,
        or entries of the wrong shape (one good entry among them) breaks the page
        state or refuses the next widget save instead of keeping the good entry."""
        service = self.serve()
        self.post(service, {"type": "draft", "note": "n1", "text": "t"})
        (name,) = self.notes_files()
        path = reviewlib.review_dir(self.vault) / name
        good = {"type": "mark", "id": "m1", "kind": "good"}
        stamp = "2026-01-01T00:00:00+00:00"
        for label, damaged in (("a list", ["x", 3]), ("a string", "x"),
                               ("mixed entries", {"mark:m1": {"record": good, "at": stamp}, "bad:1": "x",
                                                  "bad:2": {"record": "x", "at": stamp}, "bad:3": {"at": stamp}})):
            with self.subTest(label):
                body = json.loads(path.read_text(encoding="utf-8"))
                body["widgets"] = damaged
                path.write_text(json.dumps(body), encoding="utf-8")
                records = self.page_state(self.get_page(service)[2])["saved"]["widgets"]
                self.assertEqual(records, [good] if label == "mixed entries" else [])
                self.assertEqual(self.post(service, widget_message({"type": "note", "id": "n", "text": "new"}))[0], 200)
                self.assertIn({"type": "note", "id": "n", "text": "new"},
                              self.page_state(self.get_page(service)[2])["saved"]["widgets"])


class RegistryProbeFailures(unittest.TestCase):
    def failing_run(self, **how):
        return mock.patch.object(web.subprocess, "run", **how)

    def test_a_probe_that_cannot_run_or_does_not_finish_gives_no_types_and_the_scan_names_them(self):
        """Adversarial where: Node missing, a run that times out, a launch error
        or a layer that throws (non-zero exit with a list on stdout) is taken as
        an answer or raises into the page serve instead of falling back."""
        rows = {
            "timeout": dict(side_effect=subprocess.TimeoutExpired("node", 20)),
            "launch error": dict(side_effect=PermissionError("denied")),
            "layer throws": dict(return_value=mock.Mock(returncode=1, stdout='["note"]')),
        }
        for label, how in rows.items():
            with self.subTest(label), mock.patch.object(web, "_TYPES_SEEN", {}), self.failing_run(**how):
                self.assertIsNone(web.registry_types())
                self.assertEqual(web.widget_layer()[1], BUILT_IN)
        with mock.patch.object(web, "_TYPES_SEEN", {}), mock.patch.object(web.shutil, "which", return_value=None):
            self.assertIsNone(web.registry_types())
            self.assertEqual(web.widget_layer()[1], BUILT_IN)

    def test_the_probe_is_bounded_and_a_failed_probe_is_not_run_again_for_the_same_files(self):
        """Adversarial where: a slow Node costs the full timeout on every page
        serve (a failure is not remembered), or the run has no timeout at all."""
        with mock.patch.object(web, "_TYPES_SEEN", {}), mock.patch.object(web.shutil, "which", return_value="node"), \
                self.failing_run(side_effect=subprocess.TimeoutExpired("node", 20)) as run:
            web.registry_types()
            web.registry_types()
            timeout = run.call_args.kwargs.get("timeout")
            self.assertTrue(isinstance(timeout, (int, float)) and 0 < timeout <= 30, timeout)
            self.assertEqual(run.call_count, 1, "a probe that timed out was started again")


@unittest.skipUnless(shutil.which("node"), "node is needed to parse the script")
class ServedScript(unittest.TestCase):
    def test_script_text_leaves_no_script_end_or_comment_opener_and_the_served_script_parses(self):
        """Adversarial where: the layer's text goes inside a script element with
        a closing tag (any case) or a comment opener left in it, or the escape
        for them breaks the script the page then fails to parse."""
        escaped = web.script_text("a</SCRIPT>b</script >c<!--d")
        self.assertIsNone(re.search(r"</script", escaped, re.IGNORECASE))
        self.assertNotIn("<!--", escaped)
        layer, _ = web.widget_layer()
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "served.js")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(layer + "\n" + web.BAR_SCRIPT)
            done = subprocess.run([shutil.which("node"), "--check", path], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)


class CardFileOptions(unittest.TestCase):
    def doc(self, options):
        return {"record": "a.md", "title": "t", "round": 1, "commit": "x", "used_ids": [],
                "cards": [{"id": "c-1", "part": "question", "headline": "H", "text": ["p"], "sources": [],
                           "options": options}]}

    def test_options_with_line_separator_characters_round_trip_on_one_line(self):
        """Adversarial where: JSON written with non-ASCII kept raw carries a
        character that a line splitter treats as a break (U+2028, U+0085, vertical
        tab, form feed, file separator), so the option line is cut in two."""
        for name, mark in (("line separator", "\u2028"), ("next line", "\x85"), ("vertical tab", "\x0b"),
                           ("form feed", "\x0c"), ("file separator", "\x1c"), ("paragraph separator", "\u2029"),
                           ("newline", "\n"), ("carriage return", "\r")):
            with self.subTest(name):
                doc = self.doc([{"id": "a", "kind": "text", "text": "x" + mark + "y", "label": "L" + mark}])
                text = cardsourcelib.render_markdown(doc)
                self.assertEqual(cardsourcelib.read_markdown(text), doc)

    def test_the_reader_refuses_an_option_line_that_is_not_an_option(self):
        """Adversarial where: a hand-edited option line that is valid JSON but not
        an option (a string, a list, null, an unknown kind) is read as an option
        and fails later in the build instead of being refused as a file the
        writer could not have written."""
        text = cardsourcelib.render_markdown(self.doc([{"id": "a", "kind": "text", "text": "x"}]))
        line = 'option: {"id":"a","kind":"text","text":"x"}'
        self.assertIn(line, text)
        for bad in ('"str"', "[1]", "null", '{"id":"a","kind":"audio","src":"x"}', '{"kind":"text","text":"x"}'):
            with self.subTest(bad):
                with self.assertRaises(ValueError):
                    cardsourcelib.read_markdown(text.replace(line, "option: " + bad))


if __name__ == "__main__":
    unittest.main()
