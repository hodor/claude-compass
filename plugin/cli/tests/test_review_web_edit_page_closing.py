"""Tests for the page side of "Edit here" at the two edges the script's own
branches create: the review closing under the page while the human holds
unsaved text (seen by the poll, not by the Finish button), and a record whose
line ends are mixed.

Adversarial themes: a poll that sees the review finished and reloads the page
over unsaved text, a reload that is skipped when nothing is unsaved, and a save
of a record with mixed line ends that rewrites every line end.
"""

import json
import os
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_review_web import WebProject, web_module  # noqa: E402
from tests.test_review_web_edit_page import HARNESS, RECORD  # noqa: E402

FINISHED_BAR = '<html><body data-finished><p class="review-state" data-state="closed">closed</p></body></html>'


def polling(harness):
    """The page harness with the Finish button disabled at start (so the script
    polls the bar at once) and the bar fetch left pending until a step of
    `click: "poll"` answers it with `reply.text`."""
    swaps = (
        (
            "buttons.push(done);",
            "buttons.push(done);\ndone.disabled = true;\nlet pending = null;",
        ),
        (
            'function fetch(url, options) {\n  const post = options && options.method === "POST";',
            'function fetch(url, options) {\n  const post = options && options.method === "POST";\n'
            '  if (!post && url === "/r/id/token") return new Promise((r) => { pending = r; });',
        ),
        (
            "return Promise.resolve({ status: reply.status, json: () => Promise.resolve(reply.body || {}) });",
            "return Promise.resolve({ status: reply.status, json: () => Promise.resolve(reply.body || {}) });",
        ),
        (
            "    const before = calls.length;\n",
            "    const before = calls.length;\n"
            '    if (step.click === "poll") {\n'
            "      pending({ status: 200, text: () => Promise.resolve(step.reply.text) });\n"
            "      for (let i = 0; i < 8; i++) await tick();\n"
            "      log.push({ calls: [], look: look() });\n      continue;\n    }\n",
        ),
    )
    for old, new in swaps:
        assert old in harness, old
        harness = harness.replace(old, new)
    return harness


class EditPageClosing(WebProject):
    def run_steps(self, steps, harness_text=HARNESS):
        node = shutil.which("node")
        if node is None:
            self.skipTest("node is not installed")
        script = self.base / "bar.js"
        harness = self.base / "harness.js"
        script.write_text(web_module().BAR_SCRIPT, encoding="utf-8")
        harness.write_text(harness_text, encoding="utf-8")
        done = subprocess.run(
            [node, str(harness), str(script), json.dumps({"steps": steps})],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def run_polling(self, steps):
        return self.run_steps(steps, polling(HARNESS))

    def test_a_poll_that_sees_the_review_finished_keeps_unsaved_text_and_reloads_only_when_nothing_is_unsaved(
        self,
    ):
        """Adversarial where: the poll's finished branch reloads the page over
        text the human typed and never saved (only the Finish button was
        guarded), leaves Save enabled for a review that refuses every save, or
        the guard stops the reload when the record is untouched."""
        finished = {"text": FINISHED_BAR}
        with self.subTest("unsaved text"):
            log = self.run_polling(
                [
                    {"click": "edit", "reply": RECORD},
                    {"click": "close-record", "type": "typed in the page, never saved"},
                    {"click": "poll", "reply": finished},
                ]
            )
            look = log[2]["look"]
            self.assertEqual(look["reloads"], 0)
            self.assertEqual(look["text"], "typed in the page, never saved")
            self.assertTrue(look["saveDisabled"] and look["editDisabled"])
            self.assertIn("review is closed", look["line"])
        with self.subTest("nothing unsaved"):
            log = self.run_polling(
                [
                    {"click": "edit", "reply": RECORD},
                    {"click": "poll", "reply": finished},
                ]
            )
            self.assertEqual(log[1]["look"]["reloads"], 1)

    def test_a_save_of_a_record_with_mixed_line_ends_does_not_rewrite_the_line_ends_it_was_not_asked_to(
        self,
    ):
        """Adversarial where: a record with CRLF lines and one bare LF line is
        read back as all LF, so saving it with one word changed (or none)
        rewrites every CRLF line in the diff; only a record with a single kind
        of line end survives the round trip."""
        mixed = "---\r\ntitle: x\r\n---\r\n\r\nbody one\r\nbody two\n"
        record = {
            "status": 200,
            "body": {"type": "record", "document": 0, "text": mixed, "hash": "m1"},
        }
        saved = {"status": 200, "body": {"hash": "m2"}}
        log = self.run_steps(
            [
                {"click": "edit", "reply": record},
                {
                    "click": "save-record",
                    "type": mixed.replace("\r\n", "\n").replace("body two", "body 2"),
                    "reply": saved,
                },
            ]
        )
        self.assertEqual(
            log[1]["calls"][0]["body"]["text"], mixed.replace("body two", "body 2")
        )
