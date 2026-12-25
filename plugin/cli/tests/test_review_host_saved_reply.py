"""A page hears the server's `saved` reply through the review bar.

The layer shows Saving until the host answers `saved { rev }`. The script the
note service serves with every page posts each layer message to the bar, which
posts it to `/message` and hands the reply back, for the messages that carry a
rev.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402

HARNESS = PAGE_IN_BAR + r"""
const posted = [];
const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { finished: true },
  fetch: (url, init) => {
    const sent = JSON.parse(init.body);
    posted.push(sent);
    const refused = process.env.REPLY_STATUS === "400";
    const answer = refused ? null : { type: "saved", rev: sent.rev === undefined ? null : sent.rev };
    return Promise.resolve({ status: Number(process.env.REPLY_STATUS), ok: !refused, json: () => Promise.resolve(answer) });
  } });
(async () => {
  for (const m of JSON.parse(process.env.MESSAGES)) page.layer.post(m);
  await settle();
  console.log(JSON.stringify({ replies: page.delivered, posted }));
})();
"""


def run_host(messages, status="200"):
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT, MESSAGES=json.dumps(messages), REPLY_STATUS=status)
    done = subprocess.run([shutil.which("node"), "-e", HARNESS], env=env, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the host script")
class HostDeliversSaved(unittest.TestCase):
    def test_the_saved_reply_reaches_the_layer_for_each_message_that_carries_a_rev(self):
        """Adversarial where: a widget message is posted but its `saved { rev }`
        reply is not handed to the layer, so the layer shows Saving for a widget
        save for good; or the reply to a draft is delivered as `saved`, whose rev counts the saves of notes."""
        record = {"type": "choice", "id": "q1", "picked": "a", "text": "t"}
        sent = run_host([
            {"type": "widget", "record": record, "rev": 7},
            {"type": "answer", "id": "q1", "choice": "yes", "text": "t", "rev": 8},
            {"type": "notes", "notes": [], "rev": 9},
            {"type": "draft", "note": "n1", "text": "x", "rev": 4},
        ])
        self.assertEqual([m["type"] for m in sent["posted"]], ["widget", "answer", "notes", "draft"])
        self.assertEqual(sent["replies"], [{"type": "saved", "rev": 7}, {"type": "saved", "rev": 8}, {"type": "saved", "rev": 9},
                                           {"type": "draft-saved", "note": "n1", "rev": 4}])

    def test_a_refused_widget_message_is_not_reported_saved(self):
        """Adversarial where: a 400 for a widget message is delivered as saved,
        so the layer shows Saved for a record the review file never took."""
        sent = run_host([{"type": "widget", "record": {"type": "note", "id": "n"}, "rev": 3}], status="400")
        self.assertEqual(sent["replies"], [])


if __name__ == "__main__":
    unittest.main()
