"""Tests for what the review bar says after an answer: it never tells the
human to reload.

What they pin (builds on `test_review_web_feedback.py`).

    A 200 answer to Approve or Needs changes sets the status line to
    "<You approved this document | You asked for changes>. Sent to Compass."
    and nothing more: no sentence that sends the human to reload the page.
    The bar polls and shows each document's new state itself, so a reload
    is never the way to see an answer. The same holds for an answer that
    covers a pair of documents, and in the script and the served page the
    bar is made of.

Adversarial themes: a reload instruction that returns on one verdict only, on
a pair's answer, in a message built for a refusal, or in a string of the
served page that no scripted click reaches.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402
from tests.test_review_web_feedback import HARNESS  # noqa: E402

RELOAD_PHRASE = re.compile(r"reload\s+(?:the\s+page|to\s+see)", re.IGNORECASE)
ANY_RELOAD = re.compile(r"reload", re.IGNORECASE)


class AnswerMessage(unittest.TestCase):
    def run_script(self, panels, steps):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        with tempfile.TemporaryDirectory() as raw:
            script = Path(raw) / "bar.js"
            harness = Path(raw) / "harness.js"
            script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
            harness.write_text(HARNESS, encoding="utf-8")
            done = subprocess.run(
                [node, str(harness), str(script), json.dumps({"panels": panels, "steps": steps, "finished": False})],
                capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_an_answer_never_tells_the_human_to_reload(self):
        """Adversarial where: the status line or the aside of an answered
        document still ends with "Reload the page to see every document's
        state", for one verdict only, for the second document of a pair, or
        after the human changed an earlier answer, or when the 200 answer
        carries no list of documents (the script's error path)."""
        rows = [
            ("approve, one document", [{"id": 0}], [{"panel": 0, "click": "approve", "reply": {"status": 200, "body": {"documents": [0]}}}]),
            ("changes, one document", [{"id": 0}], [{"panel": 0, "click": "changes", "note": "rework it", "reply": {"status": 200, "body": {"documents": [0]}}}]),
            ("changes, the second of a pair", [{"id": 0}, {"id": 1}],
             [{"panel": 1, "click": "changes", "note": "rework it", "reply": {"status": 200, "body": {"documents": [0, 1]}}}]),
            ("approve, answer with no document list", [{"id": 0}],
             [{"panel": 0, "click": "approve", "reply": {"status": 200, "body": {}}}]),
            ("changes, answer with no body", [{"id": 0}],
             [{"panel": 0, "click": "changes", "note": "rework it", "reply": {"status": 200, "nullBody": True}}]),
            ("approve after changes", [{"id": 0}],
             [{"panel": 0, "click": "changes", "note": "rework it", "reply": {"status": 200, "body": {"documents": [0]}}},
              {"panel": 0, "click": "approve", "reply": {"status": 200, "body": {"documents": [0]}}}]),
        ]
        for name, panels, steps in rows:
            with self.subTest(name):
                log = self.run_script(panels, steps)
                for entry in log[1:]:
                    after = entry["after"]
                    self.assertIn("Sent to Compass", after["text"])
                    self.assertNotRegex(after["text"], ANY_RELOAD)
                    self.assertNotRegex(after["aside"], ANY_RELOAD)


class ServedPage(WebProject):
    def test_the_bar_script_and_the_served_page_carry_no_reload_instruction(self):
        """Adversarial where: a reload instruction lives in a string no scripted
        click reaches (another verdict path, the page's own markup) and shows
        the first time that path runs."""
        self.start(self.doc)
        status, _, page = self.bar(self.rid)
        self.assertEqual(status, 200)
        for name, text in (("the bar script", web_module().BAR_SCRIPT), ("the served bar page", page)):
            with self.subTest(name):
                self.assertIsNone(RELOAD_PHRASE.search(text), RELOAD_PHRASE.search(text) and RELOAD_PHRASE.search(text).group(0))
