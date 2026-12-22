"""What the review service gives to whom.

    /ping?nonce=<n>                  `proof` is HMAC-SHA256 of the secret over
                                     `ping NUL compass-review NUL <n>`; with no
                                     nonce there is no proof
    /r/<id>/<token>/waiting          ids and titles, no token of another review
    /r/<id>/<token>?go=<other>       303 to the bar of `<other>`, for the holder
                                     of the token of `<id>`
    /r/<id>/<i>/<token>              a page that runs in an origin of its own,
                                     so its script holds no authority of the bar
    web.RELAY_SCRIPT                 the bar's side of a page's messages
    serve.json                       readable by its owner only

Adversarial themes: a program that takes the freed port and replays a proof, a
public ping proof used as a review token through a NUL in the address, one
review's token reaching the others through a list, a live answer or a link, a
page script that posts a verdict, forges a message, or speaks for another frame.
"""

import contextlib
import getpass
import hashlib
import hmac
import http.server
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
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
from tests.test_review_serve import http_request  # noqa: E402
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
        what the service said and `--stop` or an arrival hands it the secret."""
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
        self.assertIn(b'href="' + own + b"?go=" + self.second.encode() + b'"', body)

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
        status, headers, _ = self.ask(self.build_bar_path(self.third, f"?go={self.first}"))
        self.assertEqual(status, 303)
        self.assertEqual(headers["location"], self.build_bar_path(self.first))
        self.assertEqual(headers["cache-control"], "no-store")
        self.assertEqual(headers["referrer-policy"], "no-referrer")

    def test_the_redirect_refuses_a_bad_token(self):
        for name, token in (("zeros", "0" * 64), ("the token of the target", self.token(self.first)),
                            ("a short one", self.token(self.third)[:63]), ("none", "")):
            with self.subTest(name):
                status, headers, _ = self.ask(f"/r/{self.third}/{token}?go={self.first}")
                self.assertIn(status, (403, 404))
                self.assertNotIn("location", headers)

    def test_the_redirect_refuses_a_target_that_is_not_an_open_review(self):
        closed = self.second
        self.end(closed)
        own = self.build_bar_path(self.third)
        for name, target in (("unknown", "20200101T000000-zzzzzz"), ("closed", closed), ("a path", "..%2F..%2Fserve"),
                             ("a line break", "x%0D%0ASet-Cookie:%20a"), ("two parts", f"{self.first}%2Fx")):
            with self.subTest(name):
                status, headers, _ = self.ask(self.build_bar_path(self.third, f"?go={target}"))
                self.assertEqual((status, headers.get("location")), (303, own))
                self.assertNotIn("set-cookie", headers)

    def test_the_redirect_takes_a_get_of_this_host_only(self):
        path = self.build_bar_path(self.third, f"?go={self.first}")
        self.assertEqual(self.ask(path, host="evil.test")[0], 403)
        status, headers, _ = self.ask(path, method="POST", body={})
        self.assertEqual(status, 404)
        self.assertNotIn("location", headers)


class Permissions(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.vault = self.base / ".compass"
        self.info = {"port": 12345, "pid": 1, "secret": "s" * 43}

    def assert_owner_only(self):
        path = reviewserve.info_path(self.vault)
        self.assertEqual(reviewserve.read_info(self.vault), self.info)
        if sys.platform != "win32":
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            return
        listed = subprocess.run(["icacls", str(path)], capture_output=True, text=True, check=True,
                                creationflags=subprocess.CREATE_NO_WINDOW).stdout
        entries = [line.replace(str(path), "").strip() for line in listed.splitlines()]
        entries = [line for line in entries if ":(" in line]
        self.assertEqual(len(entries), 1, listed)
        self.assertEqual(entries[0].split(":(")[0].split("\\")[-1].lower(), getpass.getuser().lower(), listed)
        self.assertNotIn("(I)", entries[0])

    def test_serve_json_is_for_its_owner_alone(self):
        reviewserve.write_info(self.vault, self.info)
        self.assert_owner_only()

    def test_a_file_others_could_read_is_replaced_by_a_private_one(self):
        path = reviewserve.info_path(self.vault)
        path.parent.mkdir(parents=True)
        path.write_text("{}", encoding="utf-8")
        if sys.platform != "win32":
            path.chmod(0o666)
        reviewserve.write_info(self.vault, self.info)
        self.assert_owner_only()
        self.assertEqual(sorted(p.name for p in path.parent.iterdir()), ["serve.json"])


if __name__ == "__main__":
    unittest.main()
