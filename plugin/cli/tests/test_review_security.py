"""What the review service gives to whom.

    /ping?nonce=<n>                  `proof` is HMAC-SHA256 of the secret over
                                     `ping NUL compass-review NUL <n>`; with no
                                     nonce there is no proof
    /r/<id>/<token>/waiting          ids and titles, no token of another review
    /r/<id>/<token>?go=<other>       303 to the bar of `<other>`, for a browser
                                     that navigates with the token of `<id>`
    /r/<id>/<i>/<token>              a page that runs in an origin of its own,
                                     so its script holds no authority of the bar
    web.RELAY_SCRIPT                 the bar's side of a page's messages

Adversarial themes: a program that takes the freed port and replays a proof, a
public ping proof used as a review token through a NUL in the address, one
review's token reaching the others through a list, a live answer or a link, a
page script that posts a verdict, forges a message, or speaks for another frame.
"""

import contextlib
import hashlib
import hmac
import http.server
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import quote

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.page_in_bar import PAGE_IN_BAR  # noqa: E402
from tests.test_review_serve import NAVIGATION, http_request  # noqa: E402
from tests.test_review_waiting_list import Waiting  # noqa: E402

NODE = shutil.which("node")
NONCE = "0123456789abcdef0123456789abcdef"


def compute_proof(secret, nonce):
    """The proof the contract defines, computed without the module under test."""
    return hmac.new(secret.encode("utf-8"), b"ping\x00compass-review\x00" + nonce.encode("ascii"),
                    hashlib.sha256).hexdigest()


class Impostor:
    """A program on a freed port that answers every request with one recorded
    body and keeps what it was sent."""

    def __init__(self, answer):
        seen = self.seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def reply(self):
                length = int(self.headers.get("Content-Length") or 0)
                seen.append((self.command, self.path, self.rfile.read(length)))
                self.send_response(200)
                self.send_header("Content-Length", str(len(answer)))
                self.end_headers()
                self.wfile.write(answer)

            def log_message(self, *args):
                pass

        Handler.do_GET = Handler.do_POST = Handler.reply
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Secure(Waiting):
    def setUp(self):
        super().setUp()
        self.first, self.second, self.third = self.send_three()

    def ask(self, path, method="GET", **options):
        return http_request(self.service.port, method, path, **options)

    def build_bar_path(self, rid, tail=""):
        return f"/r/{rid}/{self.token(rid)}{tail}"

    def end(self, rid):
        path = reviewlib.review_dir(self.vault) / f"{rid}.request.json"
        reviewlib.closed_path(path).write_bytes(b"")

    def build_page_path(self, rid):
        request = reviewlib.read_json(reviewlib.review_dir(self.vault) / f"{rid}.request.json")
        index = next(i for i, name in enumerate(reviewlib.request_files(request)) if name.endswith(".html"))
        return f"/r/{rid}/{index}/{self.token(rid)}"

    def assert_no_token_of(self, data, *rids):
        for rid in rids:
            self.assertNotIn(self.token(rid).encode(), data, f"the token of {rid} is in the answer")


class Ping(Secure):
    def test_the_proof_answers_the_nonce_it_was_asked_about(self):
        """Adversarial where: the proof is one fixed value, so a recorded one
        answers every later probe."""
        proofs = []
        for nonce in (NONCE, "f" * 32):
            status, _, body = self.ask(f"/ping?nonce={nonce}")
            self.assertEqual(status, 200)
            proofs.append(json.loads(body)["proof"])
            self.assertEqual(proofs[-1], compute_proof(self.secret(), nonce))
        self.assertNotEqual(*proofs)

    def test_a_ping_with_no_nonce_proves_nothing(self):
        status, _, body = self.ask("/ping")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"service": "compass-review"})

    def test_a_nonce_of_the_wrong_shape_is_refused(self):
        for query in ("nonce=", "nonce=abc", "nonce=" + "a" * 200, "nonce=%00" + "a" * 31,
                      f"nonce={NONCE}&nonce={NONCE}"):
            with self.subTest(query[:40]):
                status, _, body = self.ask(f"/ping?{query}")
                self.assertEqual(status, 400)
                self.assertNotIn(b"proof", body)

    def test_an_impostor_that_replays_a_recorded_proof_is_sent_no_secret(self):
        """Adversarial where: the program that takes the freed port replays
        what the service said and is taken for it by `--stop` or an arrival."""
        secret = self.secret()
        _, _, recorded = self.ask(f"/ping?nonce={NONCE}")
        fixed = json.dumps({"service": "compass-review", "proof": hmac.new(
            secret.encode(), b"ping\x00compass-review", hashlib.sha256).hexdigest()}).encode()
        for name, answer in (("a proof of an earlier nonce", recorded), ("a fixed proof", fixed)):
            with self.subTest(name):
                impostor = Impostor(answer)
                self.addCleanup(impostor.close)
                info = {"port": impostor.port, "pid": 1, "secret": secret}
                self.assertFalse(reviewserve.probe_service(info))
                held = self.serve_json.read_text(encoding="utf-8")
                self.serve_json.write_text(json.dumps(info), encoding="utf-8")
                try:
                    self.assertIsNone(reviewserve.find_running(self.vault))
                    with contextlib.redirect_stdout(None):
                        reviewserve.stop_running(self.vault)
                finally:
                    self.serve_json.write_text(held, encoding="utf-8")
                self.assertTrue(impostor.seen)
                for method, path, body in impostor.seen:
                    self.assertEqual((method, path.split("?")[0]), ("GET", "/ping"))
                    self.assertNotIn(secret.encode(), path.encode() + body)

    def test_each_probe_sends_a_nonce_of_its_own(self):
        impostor = Impostor(b"{}")
        self.addCleanup(impostor.close)
        info = {"port": impostor.port, "pid": 1, "secret": self.secret()}
        for _ in range(3):
            reviewserve.probe_service(info)
        self.assertEqual(len({path for _, path, _ in impostor.seen}), 3)

    def test_the_real_service_still_proves_itself(self):
        self.assertTrue(reviewserve.probe_service(reviewserve.read_info(self.vault)))

    def test_no_answer_holds_the_secret(self):
        secret = self.secret()
        for path in (f"/ping?nonce={NONCE}", self.build_bar_path(self.first), self.build_bar_path(self.first, "/waiting?after=0"),
                     self.build_bar_path(self.first, f"?go={self.second}")):
            _, headers, body = self.ask(path)
            self.assertNotIn(secret, body.decode("utf-8") + str(headers), path)

    def test_no_public_value_opens_a_review(self):
        """Adversarial where: the address decodes to an id holding NUL, the
        ping proof is the HMAC of that id, and anyone lists the reviews with
        their tokens without ever holding one."""
        _, _, body = self.ask(f"/ping?nonce={NONCE}")
        proof = json.loads(body)["proof"]
        forged = quote(f"ping\x00compass-review\x00{NONCE}", safe="")
        for tail in ("", "/waiting?after=0", "/live?page=abcdefgh12", "/record?document=0", f"?go={self.first}",
                     "/0"):
            with self.subTest(tail):
                status, headers, answer = self.ask(f"/r/{forged}/{proof}{tail}")
                self.assertIn(status, (403, 404))
                self.assertNotIn("location", headers)
                self.assert_no_token_of(answer, self.first, self.second, self.third)
        status, _, _ = self.ask(f"/r/{forged}/0/{proof}")
        self.assertEqual(status, 403)


class Waits(Secure):
    def test_the_waiting_route_answers_ids_and_titles(self):
        status, _, body = self.ask(self.build_bar_path(self.third, "/waiting?after=0"))
        self.assertEqual(status, 200)
        found = json.loads(body)
        self.assertEqual([rid for rid, _ in found["items"]], [self.second, self.first])
        self.assertEqual(found["count"], 2)
        self.assert_no_token_of(body, self.first, self.second)
        self.assertNotIn(b"/r/", body)

    def test_the_bar_holds_no_token_of_another_review(self):
        status, _, body = self.ask(self.build_bar_path(self.third))
        self.assertEqual(status, 200)
        self.assert_no_token_of(body, self.first, self.second)
        own = self.build_bar_path(self.third).encode()
        self.assertIn(b'href="' + own + b"?go=" + self.second.encode() + b'#first-question"', body)

    def test_the_live_answer_holds_no_token_of_another_review(self):
        for seen in ("0", "999999"):
            with self.subTest(seen=seen):
                status, _, body = self.ask(self.build_bar_path(self.third, f"/live?page=abcdefgh{seen[:4]}&seen={seen}"))
                self.assertEqual(status, 200)
                self.assertIn(self.first.encode(), body)
                self.assert_no_token_of(body, self.first, self.second)

    def test_a_move_holds_no_token_of_the_review_it_moves_to(self):
        """Adversarial where: a token of an old review, held open on `live`, is
        handed the token of every later one."""
        answers = []
        thread = threading.Thread(
            target=lambda: answers.append(self.ask(self.build_bar_path(self.first, "/live?page=moverpage01"))), daemon=True)
        thread.start()
        time.sleep(0.4)
        self.end(self.first)
        fresh = self.send(str(self.page), "--title", "Next one")["id"]
        reviewserve.arrive(reviewserve.read_info(self.vault), fresh)
        thread.join(10)
        move = json.loads(answers[0][2])["move"]
        self.assertEqual(move, self.build_bar_path(self.first, f"?go={fresh}"))

    def test_the_redirect_leads_to_the_bar_of_the_other_review(self):
        status, headers, _ = self.ask(self.build_bar_path(self.third, f"?go={self.first}"), headers=NAVIGATION)
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], self.build_bar_path(self.first))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["referrer-policy"], "no-referrer")

    def test_the_redirect_refuses_a_bad_token(self):
        for name, token in (("zeros", "0" * 64), ("the token of the target", self.token(self.first)),
                            ("a short one", self.token(self.third)[:63]), ("none", "")):
            with self.subTest(name):
                status, headers, _ = self.ask(f"/r/{self.third}/{token}?go={self.first}", headers=NAVIGATION)
                self.assertIn(status, (403, 404))
                self.assertNotIn("location", headers)

    def test_the_redirect_refuses_a_target_that_is_not_an_open_review(self):
        closed = self.second
        self.end(closed)
        own = self.build_bar_path(self.third)
        for name, target in (("unknown", "20200101T000000-zzzzzz"), ("closed", closed), ("a path", "..%2F..%2Fserve"),
                             ("a line break", "x%0D%0ASet-Cookie:%20a"), ("two parts", f"{self.first}%2Fx")):
            with self.subTest(name):
                status, headers, _ = self.ask(self.build_bar_path(self.third, f"?go={target}"), headers=NAVIGATION)
                self.assertEqual((status, headers.get("location")), (303, own))
                self.assertNotIn("set-cookie", headers)

    def test_the_redirect_takes_a_get_of_this_host_only(self):
        path = self.build_bar_path(self.third, f"?go={self.first}")
        self.assertEqual(self.ask(path, host="evil.test")[0], 403)
        status, headers, _ = self.ask(path, method="POST", body={})
        self.assertEqual(status, 404)
        self.assertNotIn("location", headers)


class Sandbox(Secure):
    def setUp(self):
        super().setUp()
        self.paged = self.send(str(self.page), "--title", "Page question")["id"]

    def list_bar_frames(self, rid):
        _, _, body = self.ask(self.build_bar_path(rid))
        return re.findall(r"<iframe\b[^>]*>", body.decode("utf-8").split("<script", 1)[0])

    def test_a_served_page_runs_in_an_origin_of_its_own(self):
        """Adversarial where: the page opened as a top window or in a popup
        runs at the service's origin, whatever the bar's frame says."""
        status, headers, _ = self.ask(self.build_page_path(self.paged))
        self.assertEqual(status, 200)
        policy = headers["content-security-policy"].split()
        self.assertEqual(policy[0], "sandbox")
        self.assertIn("allow-scripts", policy)
        for word in ("allow-same-origin", "allow-top-navigation", "allow-forms"):
            self.assertNotIn(word, " ".join(policy))

    def test_every_page_frame_of_the_bar_is_sandboxed(self):
        frames = self.list_bar_frames(self.paged)
        self.assertEqual(len(frames), 1)
        for frame in frames:
            words = re.search(r'\ssandbox="([^"]*)"', frame).group(1).split()
            self.assertIn("allow-scripts", words)
            self.assertNotIn("allow-same-origin", words)
            self.assertNotIn("allow-top-navigation", words)
            self.assertIn("autoplay", frame)
            self.assertIn("fullscreen", frame)

    def test_the_tab_of_a_record_and_its_page_keeps_the_key_of_the_page(self):
        """Adversarial where: the tab takes the record's fields, the frame has
        no key and the bar hears nothing its page says."""
        paired = self.send(str(self.doc), str(self.page), "--title", "Pair")["id"]
        frames = self.list_bar_frames(paired)
        self.assertEqual(len(frames), 1)
        key = re.search(r'\sdata-channel="([0-9a-f]{64})"', frames[0]).group(1)
        _, _, page = self.ask(f"/r/{paired}/1/{self.token(paired)}")
        state = re.search(rb'id="compass-notes-state">(.*?)</script>', page, re.DOTALL).group(1)
        self.assertEqual(json.loads(state)["channel"], key)

    def test_the_frame_and_its_page_share_a_channel_key_that_is_no_token(self):
        frame = self.list_bar_frames(self.paged)[0]
        key = re.search(r'\sdata-channel="([0-9a-f]{64})"', frame).group(1)
        _, _, page = self.ask(self.build_page_path(self.paged))
        state = re.search(rb'id="compass-notes-state">(.*?)</script>', page, re.DOTALL).group(1)
        self.assertEqual(json.loads(state)["channel"], key)
        self.assertNotEqual(key, self.token(self.paged))
        status, _, _ = self.ask(f"/r/{self.paged}/{key}/waiting?after=0")
        self.assertEqual(status, 403)

    def test_a_post_from_the_sandboxed_page_is_refused(self):
        for tail, body in (("/verdict", {"document": 0, "verdict": "approved"}), ("/done", {}),
                           ("/record", {"document": 0, "text": "x", "base": "y"}), ("/open", {"document": 0})):
            with self.subTest(tail):
                status, _, _ = self.ask(self.build_bar_path(self.paged, tail), method="POST", body=body, origin="null")
                self.assertEqual(status, 403)
        self.assertFalse(list(reviewlib.review_dir(self.vault).glob(f"{self.paged}.verdict*")))


class Headers(Secure):
    """What every answer says about who may frame it, guess its type and learn
    its address."""

    def setUp(self):
        super().setUp()
        self.paged = self.send(str(self.page), "--title", "Page question")["id"]

    def assert_framed_by_the_service_alone(self, headers):
        directives = [part.strip() for part in headers["content-security-policy"].split(";")]
        self.assertIn("frame-ancestors 'self'", directives)
        self.assertEqual(headers["x-frame-options"], "SAMEORIGIN")
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        self.assertEqual(headers["referrer-policy"], "no-referrer")
        # Nothing limits where a page's pictures, videos, styles and scripts come from.
        for directive in directives:
            self.assertNotIn(directive.split()[0], ("default-src", "script-src", "img-src", "media-src",
                                                    "style-src", "connect-src", "frame-src"))

    def test_no_other_site_can_frame_the_bar(self):
        status, headers, _ = self.ask(self.build_bar_path(self.paged))
        self.assertEqual(status, 200)
        self.assert_framed_by_the_service_alone(headers)
        self.assertNotIn("sandbox", headers["content-security-policy"])

    def test_no_other_site_can_frame_a_page_and_the_page_keeps_its_own_origin(self):
        status, headers, _ = self.ask(self.build_page_path(self.paged))
        self.assertEqual(status, 200)
        self.assert_framed_by_the_service_alone(headers)
        self.assertTrue(headers["content-security-policy"].startswith("sandbox "), headers)

    def test_a_page_to_read_says_the_same(self):
        """Adversarial where: the read-only routes answer from branches of their
        own that miss the headers."""
        code, out, err = self.review(str(self.page), "--read-only", "--title", "To read")
        self.assertEqual(code, 0, (out, err))
        rid = re.search(r"\d{8}T\d{6}-[0-9a-f]{6}", out).group(0)
        for status, headers, _ in (self.ask(self.build_bar_path(rid)), self.ask(self.build_page_path(rid))):
            self.assertEqual(status, 200)
            self.assert_framed_by_the_service_alone(headers)

    def test_an_answer_that_is_no_page_is_neither_sniffed_nor_named_to_others(self):
        answers = {
            "ping": self.ask("/ping"),
            "waiting": self.ask(self.build_bar_path(self.paged, "/waiting?after=0")),
            "state": self.ask(self.build_bar_path(self.paged, "/state")),
            "go": self.ask(self.build_bar_path(self.paged, f"?go={self.first}"), headers=NAVIGATION),
            "go refused": self.ask(self.build_bar_path(self.paged, f"?go={self.first}")),
            "refused": self.ask(f"/r/{self.paged}/{'0' * 64}"),
            "unknown": self.ask("/nothing"),
        }
        for name, (_, headers, _) in answers.items():
            with self.subTest(name):
                self.assertEqual(headers["x-content-type-options"], "nosniff")
                self.assertEqual(headers["referrer-policy"], "no-referrer")


RELAY_HARNESS = r"""
const scenario = JSON.parse(process.env.SCENARIO);
const handlers = [];
const fetched = [];
const sources = [];
const frames = scenario.frames.map((f) => {
  const attrs = { src: f.src, "data-channel": f.channel };
  const frame = { told: [], getAttribute: (n) => (n in attrs ? attrs[n] : null) };
  frame.contentWindow = { postMessage(m) { frame.told.push(m); } };
  return frame;
});
const stranger = { postMessage() {} };
global.window = { addEventListener(t, f) { if (t === "message") handlers.push(f); } };
global.document = { querySelectorAll: (s) => (s === ".stage iframe" ? frames : []) };
global.EventSource = function (url) { this.url = url; this.closed = false; this.close = () => { this.closed = true; }; sources.push(this); };
const replies = scenario.replies || [];
global.fetch = (url, init) => {
  fetched.push({ url, body: init && init.body });
  const reply = replies.length ? replies.shift() : { status: 200, answer: { type: "saved", rev: null } };
  if (reply.throws) return Promise.reject(new TypeError("Failed to fetch"));
  return Promise.resolve({ status: reply.status, ok: reply.status < 300, json: () => Promise.resolve(reply.answer) });
};
eval(process.env.RELAY_SCRIPT);
const tick = () => new Promise((r) => setTimeout(r, 15));
(async () => {
  for (const step of scenario.steps) {
    if (step.drop !== undefined) window.compassDrop(frames[step.drop]);
    else if (step.open !== undefined) sources[step.open].onopen();
    else if (step.error !== undefined) sources[step.error].onerror();
    else if (step.stream !== undefined) sources[step.stream].onmessage({ data: JSON.stringify(step.message) });
    else {
      const source = step.from === null || step.from === undefined ? stranger : frames[step.from].contentWindow;
      for (const h of handlers) h({ source, data: step.data });
    }
    await tick();
  }
  console.log(JSON.stringify({ fetched, told: frames.map((f) => f.told),
    sources: sources.map((s) => ({ url: s.url, closed: s.closed })) }));
})();
"""

PAGE_A = "/r/abc/0/" + "a" * 64
PAGE_B = "/r/abc/1/" + "b" * 64
KEY_A, KEY_B = "1" * 64, "2" * 64
SERVED = "c" * 64
FRAMES = [{"src": PAGE_A, "channel": KEY_A}, {"src": PAGE_B, "channel": KEY_B}]


def run_relay(steps, replies=None):
    env = dict(os.environ, RELAY_SCRIPT=web.RELAY_SCRIPT,
               SCENARIO=json.dumps({"frames": FRAMES, "steps": steps, "replies": replies}))
    done = subprocess.run([NODE, "-e", RELAY_HARNESS], env=env, capture_output=True, text=True, timeout=60)
    if done.returncode != 0:
        raise AssertionError(done.stderr)
    return json.loads(done.stdout)


def make_ready(at=0, key=KEY_A, instance="one", **more):
    return {"from": at, "data": {"type": "compass-ready", "channel": key, "instance": instance, "page": SERVED,
                                 "finished": False, **more}}


def post(message, at=0, key=KEY_A):
    return {"from": at, "data": {"type": "compass-post", "channel": key, "message": message}}


NOTES = {"type": "notes", "rev": 4, "notes": []}
SEND = {"type": "send", "n": 2, "at": "t", "notes": []}


def find_told(result, kind, at=0):
    return [m for m in result["told"][at] if m.get("type") == kind]


class PageFiles(Secure):
    """The files beside a page, as a page in an origin of its own reads them."""

    def setUp(self):
        super().setUp()
        self.paged = self.send(str(self.page), "--title", "Page question")["id"]
        (self.page.parent / "beside.json").write_text('{"beds": 1}', encoding="utf-8")

    def build_file_path(self, relative, token=None):
        return f"/r/{self.paged}/0/{token or self.token(self.paged)}/files/{relative}"

    def test_a_file_beside_a_page_may_be_read_by_the_pages_own_origin_alone(self):
        """Adversarial where: the page's fetch and fonts are refused for want of
        a CORS header, or the header lets a named site read the file."""
        status, headers, _ = self.ask(self.build_file_path("beside.json"))
        self.assertEqual((status, headers["access-control-allow-origin"]), (200, "null"))
        self.assertEqual(headers["x-content-type-options"], "nosniff")
        (self.page.parent / "beside.png").write_bytes(b"picture")
        for path in (self.build_bar_path(self.paged), f"/r/{self.paged}/0/{self.token(self.paged)}", "/ping",
                     self.build_file_path("beside.png")):
            self.assertNotIn("access-control-allow-origin", self.ask(path)[1])

    def test_a_page_sent_to_a_fragment_under_its_files_address_is_sent_back_to_itself(self):
        """Adversarial where: a script's jump to a card of its own page resolves
        under the files address and leaves the frame on an error."""
        status, headers, _ = self.ask(self.build_file_path(""), headers={"Sec-Fetch-Mode": "navigate"})
        self.assertEqual((status, headers["location"]), (303, f"/r/{self.paged}/0/{self.token(self.paged)}"))
        self.assertEqual(self.ask(self.build_file_path(""))[0], 404)
        forged = self.build_file_path("", token="0" * 64)
        self.assertEqual(self.ask(forged, headers={"Sec-Fetch-Mode": "navigate"})[0], 403)


PAGE_RUN = PAGE_IN_BAR + r"""
const cfg = JSON.parse(require("fs").readFileSync(0, "utf8"));
const fetched = [];
const page = pageInBar({ host: cfg.host, relay: cfg.relay, state: {}, barLate: true,
  fetch: (url, init) => {
    fetched.push(JSON.parse(init.body).type);
    return Promise.resolve({ ok: true, status: 200, json: () => Promise.resolve({ type: "saved", rev: null }) });
  } });
(async () => {
  await settle();
  page.layer.post({ type: "notes", rev: 1, notes: [] });
  page.layer.post({ type: "send", n: 3, at: "t", notes: [] });
  await settle();
  const early = fetched.slice();
  if (cfg.bar) page.startBar(); else page.pageTimers.forEach((t) => t.fn());
  await settle();
  console.log(JSON.stringify({ early, fetched, delivered: page.delivered, alerts: page.alerts }));
})();
"""


@unittest.skipUnless(NODE, "node is needed to run the page scripts")
class PostsBeforeTheBar(unittest.TestCase):
    def run_page(self, bar):
        config = {"host": reviewserve.HOST_SCRIPT, "relay": web.RELAY_SCRIPT, "bar": bar}
        done = subprocess.run([NODE, "-e", PAGE_RUN], input=json.dumps(config), capture_output=True, text=True,
                              encoding="utf-8", timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_what_a_page_posts_before_its_bar_listens_is_saved_once_it_does(self):
        """Adversarial where: a message posted to a window with no listener yet
        is lost and nothing says so."""
        out = self.run_page(bar=True)
        self.assertEqual(out["early"], [])
        self.assertEqual(out["fetched"], ["notes", "send"])
        self.assertIn({"type": "send-saved", "n": 3}, out["delivered"])
        self.assertEqual(out["alerts"], [])

    def test_a_page_no_bar_relays_for_says_nothing_is_saved_and_fails_the_send(self):
        """Adversarial where: a bar that does not relay, as one loaded before the
        service changed its code, takes every note in silence."""
        out = self.run_page(bar=False)
        self.assertEqual(out["fetched"], [])
        self.assertEqual(out["alerts"], ["not saved: reload this tab"])
        self.assertEqual([m["n"] for m in out["delivered"] if m["type"] == "send-failed"], [3])


@unittest.skipUnless(NODE, "node is needed to run the relay script")
class Relay(unittest.TestCase):
    def test_a_message_of_the_layer_is_posted_to_the_page_of_its_own_frame(self):
        out = run_relay([make_ready(), make_ready(1, KEY_B), post(NOTES, 1, KEY_B)])
        self.assertEqual(out["fetched"], [{"url": PAGE_B + "/message", "body": json.dumps(NOTES, separators=(",", ":"))}])
        self.assertEqual(find_told(out, "saved", 1), [{"type": "saved", "rev": None}])
        self.assertEqual(find_told(out, "saved", 0), [])

    def test_a_page_that_says_it_is_there_is_told_the_bar_relays_for_it(self):
        """Adversarial where: the page never learns whether what it posts is
        heard."""
        out = run_relay([make_ready(), make_ready()])
        self.assertTrue(find_told(out, "compass-relay"))
        self.assertEqual(find_told(out, "compass-relay", 1), [])

    def test_only_the_layers_message_types_are_relayed(self):
        """Adversarial where: a page script names a route of the bar, or a
        property every object holds, and the bar calls it."""
        kinds = ["verdict", "done", "record", "open", "close", "constructor", "__proto__", "toString", "", None]
        out = run_relay([make_ready()] + [post({"type": kind, "document": 0, "verdict": "approved"}) for kind in kinds]
                        + [post("notes"), post(None), {"from": 0, "data": "notes"}, {"from": 0, "data": None}])
        self.assertEqual(out["fetched"], [])

    def test_a_message_never_names_its_own_address(self):
        out = run_relay([make_ready(), {"from": 0, "data": {
            "type": "compass-post", "channel": KEY_A, "url": "/r/abc/" + "a" * 64 + "/verdict", "tail": "verdict",
            "message": {"type": "notes", "rev": 1, "notes": [], "url": "/r/x/y/verdict"}}}])
        self.assertEqual([f["url"] for f in out["fetched"]], [PAGE_A + "/message"])

    def test_a_window_that_is_no_page_frame_is_not_heard(self):
        out = run_relay([make_ready(None), post(NOTES, None)])
        self.assertEqual((out["fetched"], out["sources"]), ([], []))

    def test_a_frame_without_its_channel_key_is_not_heard(self):
        """Adversarial where: a link in a page takes the frame to another site,
        which then writes notes and sends them to Compass."""
        for key in (None, "", KEY_B, KEY_A[:-1], [KEY_A]):
            with self.subTest(key=str(key)[:8]):
                out = run_relay([make_ready(0, key), post(SEND, 0, key)])
                self.assertEqual((out["fetched"], out["sources"], out["told"][0]), ([], [], [{"type": "compass-hello"}]))

    def test_the_stream_of_a_frame_is_opened_once_and_reaches_only_that_frame(self):
        out = run_relay([make_ready(), make_ready(), {"stream": 0, "message": {"type": "replies", "notes": []}}])
        self.assertEqual(out["sources"], [{"url": f"{PAGE_A}/events?page={SERVED}", "closed": False}])
        self.assertEqual(find_told(out, "replies"), [{"type": "replies", "notes": []}])
        self.assertEqual(find_told(out, "replies", 1), [])

    def test_a_page_hash_that_is_no_hash_does_not_reach_the_address(self):
        out = run_relay([make_ready(page="x&page=y/../verdict")])
        self.assertEqual(out["sources"][0]["url"], PAGE_A + "/events")

    def test_a_finished_page_opens_no_stream(self):
        self.assertEqual(run_relay([make_ready(finished=True)])["sources"], [])

    def test_a_page_that_left_is_told_nothing_more(self):
        """Adversarial where: the frame now shows another site and receives
        the replies to the human's notes."""
        out = run_relay([make_ready(), {"from": 0, "data": {"type": "compass-bye", "channel": KEY_A}},
                         {"stream": 0, "message": {"type": "replies", "notes": []}}])
        self.assertTrue(out["sources"][0]["closed"])
        self.assertEqual(find_told(out, "replies"), [])

    def test_a_new_copy_of_the_page_gets_a_stream_of_its_own(self):
        out = run_relay([make_ready(), make_ready(instance="two")])
        self.assertEqual([s["closed"] for s in out["sources"]], [True, False])

    def test_a_dropped_frame_closes_its_stream(self):
        out = run_relay([make_ready(), {"drop": 0}])
        self.assertTrue(out["sources"][0]["closed"])

    def test_a_send_is_told_saved_or_failed_with_its_number(self):
        out = run_relay([make_ready(), post(SEND)])
        self.assertEqual(find_told(out, "send-saved"), [{"type": "send-saved", "n": 2}])
        for reply, error in (({"status": 409, "answer": {"error": "no"}}, "no"),
                             ({"status": 503, "answer": None}, "the service answered 503"),
                             ({"throws": True}, "the review service did not answer")):
            with self.subTest(error):
                out = run_relay([make_ready(), post(SEND)], [reply])
                self.assertEqual(find_told(out, "send-failed"), [{"type": "send-failed", "n": 2, "error": error}])
                self.assertEqual(find_told(out, "send-saved"), [])

    def test_a_refused_message_is_not_told_saved(self):
        out = run_relay([make_ready(), post(NOTES)], [{"status": 400, "answer": {"type": "saved", "rev": 4}}])
        self.assertEqual(find_told(out, "saved"), [])

    def test_a_refusal_that_loses_the_service_shows_the_notice(self):
        for status, show in ((200, False), (400, False), (403, True), (410, True), (500, True)):
            with self.subTest(status):
                out = run_relay([make_ready(), post(NOTES)], [{"status": status, "answer": {"type": "saved", "rev": 4}}])
                self.assertEqual(find_told(out, "compass-notice")[-1]["show"], show)

    def test_a_lost_stream_and_its_return_are_told_once_each(self):
        out = run_relay([make_ready(), {"open": 0}, {"error": 0}, {"error": 0}, {"open": 0}, {"open": 0}])
        self.assertEqual([m["state"] for m in find_told(out, "connection")], ["reconnecting", "connected"])

    def test_a_finished_frame_is_passed_on_and_the_stream_closed(self):
        out = run_relay([make_ready(), {"stream": 0, "message": {"type": "finished"}}])
        self.assertEqual(find_told(out, "finished"), [{"type": "finished"}])
        self.assertTrue(out["sources"][0]["closed"])

    def test_a_changed_page_reloads_once_what_it_posted_is_saved(self):
        out = run_relay([make_ready(), post(NOTES), {"stream": 0, "message": {"type": "page-changed"}}])
        kinds = [m["type"] for m in out["told"][0]]
        self.assertEqual(kinds.count("compass-reload-now"), 1)
        self.assertLess(kinds.index("saved"), kinds.index("compass-reload-now"))
        self.assertLess(kinds.index("page-changed"), kinds.index("compass-reload-now"))
        self.assertTrue(out["sources"][0]["closed"])

    def test_a_changed_page_whose_last_post_failed_stays(self):
        out = run_relay([make_ready(), post(NOTES), {"stream": 0, "message": {"type": "page-changed"}}],
                        [{"status": 500, "answer": None}])
        self.assertEqual(find_told(out, "page-changed"), [{"type": "page-changed"}])
        self.assertEqual(find_told(out, "compass-reload-now"), [])


if __name__ == "__main__":
    unittest.main()
