"""Tests for the web surface's vault lookup and the bar's poll spacing.

Adversarial themes: a request file whose vault sits under a path of any shape
(not named `.compass`, nested deeper than a fixed number of parents from the
review folder), and a bar left open for a long wait that polls at a steady
3 s for ever, or never returns to 3 s after the page changes.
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

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
from tests.test_review_web import serve_module, web_module  # noqa: E402

NODE = shutil.which("node")

DELAY_HARNESS = r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
function el(attrs) {
  return { disabled: false, textContent: "", attrs, getAttribute(n) { return n in this.attrs ? this.attrs[n] : null; },
    hasAttribute(n) { return n in this.attrs; }, addEventListener() {} };
}
const done = el({ "data-action": "done" });
done.disabled = true;
const note = el({});
let fetches = 0;
const timers = [];
const delays = [];
global.location = { pathname: "/r/abc/tok", reload() {} };
global.document = {
  querySelector(s) { return s === "[data-action=done]" ? done : s === ".done-note" ? note : null; },
  querySelectorAll(s) { return s === "[data-action]" ? [done] : []; },
  getElementById() { return null; },
  body: { hasAttribute() { return false; } },
};
global.fetch = () => {
  const answer = cfg.responses[Math.min(fetches, cfg.responses.length - 1)];
  fetches += 1;
  return answer === null ? Promise.reject(new Error("down")) : Promise.resolve({ text: () => Promise.resolve(answer) });
};
global.setTimeout = (f, ms) => { timers.push(f); delays.push(ms); return timers.length; };
new Function(cfg.script)();
(async () => {
  const flush = async () => { for (let i = 0; i < 12; i++) await new Promise((r) => setImmediate(r)); };
  for (let round = 0; round < cfg.rounds; round++) {
    await flush();
    timers.splice(0).forEach((f) => f());
  }
  await flush();
  console.log(JSON.stringify({ delays }));
})();
"""


def poll_delays(responses, rounds):
    """The milliseconds the bar script asked of `setTimeout`, in order."""
    config = {"script": web_module().BAR_SCRIPT, "responses": responses, "rounds": rounds}
    done = subprocess.run([NODE, "-e", DELAY_HARNESS], input=json.dumps(config), capture_output=True, text=True,
                          encoding="utf-8", timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)["delays"]


class VaultOfRequest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def request_in(self, vault):
        folder = reviewlib.review_dir(vault)
        folder.mkdir(parents=True)
        path = folder / "20260101T000000-abc123.request.json"
        path.write_text("{}", encoding="utf-8")
        return path

    def test_deliver_starts_the_service_for_the_vault_that_holds_the_request_file(self):
        """Adversarial where: a vault under a deep path and one not named
        `.compass`; the service must start for exactly the folder
        `review_dir` was built from, whatever sits above it."""
        web, serve = web_module(), serve_module()
        for vault in (self.tmp / "one" / ".compass", self.tmp / "a" / "b" / "c" / "d" / "vault-with-another-name"):
            with self.subTest(vault=vault.as_posix()):
                request = self.request_in(vault)
                opened = []
                with mock.patch.object(serve, "start_detached", return_value={"port": 1234, "secret": "s"}) as start, \
                        mock.patch.object(web, "open_browser", opened.append):
                    web.deliver({}, request)
                self.assertEqual(start.call_args.args[0], vault)
                self.assertEqual(len(opened), 1)
                self.assertTrue(opened[0].startswith("http://127.0.0.1:1234/r/20260101T000000-abc123/"), opened)

    def test_the_vault_of_a_request_is_the_folder_review_dir_was_built_from(self):
        vault = self.tmp / "v"
        request = self.request_in(vault)
        self.assertEqual(reviewlib.vault_of_request(request), vault)
        self.assertEqual(reviewlib.review_dir(reviewlib.vault_of_request(request)), request.parent)


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class BarBackoff(unittest.TestCase):
    def test_the_poll_doubles_from_3_s_to_30_s_and_returns_to_3_s_when_the_page_changes(self):
        """Adversarial where: a steady 3 s poll (a bar left open for an hour
        asks 1200 times), a backoff that grows past 30 s, or one that stays
        slow after the page changed."""
        waiting, other = "<button data-action=done disabled>Finish review</button>", "<button data-action=done disabled>Finish review</button>x"
        delays = poll_delays([waiting] * 6 + [other] * 3, 8)
        self.assertEqual(delays[:8], [3000, 6000, 12000, 24000, 30000, 30000, 3000, 6000])

    def test_a_failed_fetch_backs_off_too(self):
        """Adversarial where: a service that is down is asked again every 3 s."""
        delays = poll_delays([None], 5)
        self.assertEqual(delays[:5], [3000, 6000, 12000, 24000, 30000])


if __name__ == "__main__":
    unittest.main()
