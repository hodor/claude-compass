"""A page and its review bar tell the layer what the page can know of its own state.

The layer draws the character in the look of the state it is told: it needs `send-saved` when a
send was written, `connection` when the event stream is lost and back, and `page` when the page
file changed and when the page is about to reload.
"""
import json
import os
import shutil
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402

HARNESS = PAGE_IN_BAR + r"""
const page = pageInBar({ host: process.env.HOST_SCRIPT, relay: process.env.RELAY_SCRIPT, state: { finished: false },
  fetch: () => {
    const ok = process.env.SEND_OK !== "no";
    return Promise.resolve({ status: ok ? 200 : 503, ok,
      json: () => Promise.resolve(ok ? { type: "saved", rev: null } : { error: "no" }) });
  } });
(async () => {
  await settle();
  const source = page.sources[0];
  for (const step of JSON.parse(process.env.STEPS)) {
    if (step.post) page.layer.post(step.post);
    if (step.open) source.onopen();
    if (step.error) source.onerror();
    if (step.message) source.onmessage({ data: JSON.stringify(step.message) });
    await settle();
  }
  for (const timer of page.pageTimers.splice(0)) timer.fn();
  console.log(JSON.stringify({ delivered: page.delivered, reloads: page.reloads, closed: source.closed }));
})();
"""


def run_host(steps, send_ok=True):
    env = dict(os.environ, HOST_SCRIPT=reviewserve.HOST_SCRIPT, RELAY_SCRIPT=web.RELAY_SCRIPT, STEPS=json.dumps(steps),
               SEND_OK="yes" if send_ok else "no")
    done = subprocess.run([shutil.which("node"), "-e", HARNESS], env=env, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def of_type(result, kind):
    return [m for m in result["delivered"] if m.get("type") == kind]


@unittest.skipUnless(shutil.which("node"), "node is needed to run the host script")
class HostTellsTheLayerItsState(unittest.TestCase):
    def test_a_written_send_is_reported_with_its_number(self):
        """Adversarial where: the layer is never told its send was saved so its character stays
        in the sending look, the number is the host's own instead of the page's, or a note
        message is reported as a send."""
        result = run_host([{"post": {"type": "send", "n": 3, "at": "t", "notes": []}},
                           {"post": {"type": "notes", "rev": 1, "notes": []}}])
        self.assertEqual(of_type(result, "send-saved"), [{"type": "send-saved", "n": 3}])

    def test_a_refused_send_is_failed_and_never_saved(self):
        """Adversarial where: a send the service refused is also reported as saved."""
        result = run_host([{"post": {"type": "send", "n": 1, "at": "t", "notes": []}}], send_ok=False)
        self.assertEqual(of_type(result, "send-saved"), [])
        self.assertEqual([m["n"] for m in of_type(result, "send-failed")], [1])

    def test_a_lost_stream_and_its_return_are_reported_once_each(self):
        """Adversarial where: the first open of the stream is reported as a return, each retry
        of a lost stream is reported again, or the return is never reported."""
        result = run_host([{"open": True}, {"error": True}, {"error": True}, {"open": True}, {"open": True}])
        self.assertEqual([m["state"] for m in of_type(result, "connection")], ["reconnecting", "connected"])

    def test_a_changed_page_is_reported_stale_then_reloading_once_it_is_saved(self):
        """Adversarial where: the page is reported reloading while a reload waits on unsaved
        text, or never reported stale."""
        result = run_host([{"message": {"type": "page-changed"}}])
        self.assertEqual([m["state"] for m in of_type(result, "page")], ["stale", "reloading"])
        self.assertEqual(result["reloads"], 1)
        self.assertTrue(result["closed"])
