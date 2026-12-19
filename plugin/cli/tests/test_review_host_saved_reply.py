"""The served page's host script hands the server's `saved` reply back to the layer.

The layer shows Saving until the host answers `saved { rev }`. The script the
note service serves with every page posts each layer message to `/message` and
delivers the reply, for the messages that carry a rev.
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

HARNESS = r"""
const replies = [];
let listener = null;
const posted = [];
global.window = { CompassNotes: { boot(host) { listener = host; host.listen((m) => replies.push(m)); } } };
global.CompassNotes = window.CompassNotes;
global.location = { pathname: "/r/abc/0/token" };
global.document = {
  createElement: () => ({ setAttribute() {}, style: {}, remove() {} }),
  body: { appendChild() {} },
  getElementById: () => ({ textContent: '{"finished": true}' }),
};
global.fetch = (url, init) => {
  const sent = JSON.parse(init.body);
  posted.push(sent);
  const answer = process.env.REPLY_STATUS === "400" ? null : { type: "saved", rev: sent.rev === undefined ? null : sent.rev };
  return Promise.resolve({ status: Number(process.env.REPLY_STATUS || 200), ok: process.env.REPLY_STATUS !== "400", json: () => Promise.resolve(answer) });
};
eval(process.env.HOST_SCRIPT);
const messages = JSON.parse(process.env.MESSAGES);
for (const m of messages) listener.post(m);
setTimeout(() => { console.log(JSON.stringify({ replies, posted })); }, 50);
"""


def run_host(messages, status="200"):
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, MESSAGES=json.dumps(messages), REPLY_STATUS=status)
    done = subprocess.run([shutil.which("node"), "-e", HARNESS], env=env, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


@unittest.skipUnless(shutil.which("node"), "node is needed to run the host script")
class HostDeliversSaved(unittest.TestCase):
    def test_the_saved_reply_reaches_the_layer_for_each_message_that_carries_a_rev(self):
        """Adversarial where: a widget message is posted but its `saved { rev }`
        reply is not handed to the layer, so the layer shows Saving for a widget
        save for good; or a draft (which the layer does not wait on) is delivered a reply."""
        record = {"type": "choice", "id": "q1", "picked": "a", "text": "t"}
        sent = run_host([
            {"type": "widget", "record": record, "rev": 7},
            {"type": "answer", "id": "q1", "choice": "yes", "text": "t", "rev": 8},
            {"type": "notes", "notes": [], "rev": 9},
            {"type": "draft", "note": "n1", "text": "x"},
        ])
        self.assertEqual([m["type"] for m in sent["posted"]], ["widget", "answer", "notes", "draft"])
        self.assertEqual(sent["replies"], [{"type": "saved", "rev": 7}, {"type": "saved", "rev": 8}, {"type": "saved", "rev": 9}])

    def test_a_refused_widget_message_is_not_reported_saved(self):
        """Adversarial where: a 400 for a widget message is delivered as saved,
        so the layer shows Saved for a record the review file never took."""
        sent = run_host([{"type": "widget", "record": {"type": "note", "id": "n"}, "rev": 3}], status="400")
        self.assertEqual(sent["replies"], [])


if __name__ == "__main__":
    unittest.main()
