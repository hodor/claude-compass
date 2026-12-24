"""Who may make a call to the review service, and who may follow its `?go` links.

    /ping?nonce=<n>               besides `proof`, a one-time `challenge`
    POST /stop /arrive /state     `X-Compass-Challenge` and `X-Compass-Proof`, the
    POST /command                 HMAC-SHA256 of the secret over
                                  `<name> NUL <port> NUL <challenge> NUL <body>`;
                                  each challenge opens one call
    GET  /r/<id>/<token>?go=<o>   answered to a browser's navigation only

Adversarial themes: a program that takes the port between the probe and the call
and keeps what it is sent, a recorded call sent again (to the same service or a
restarted one), a proof of one call used for another, a proof relayed from a
program on another port, a recorded answer played back to the command line, and a
script that asks `?go` for another review's address.
"""

import contextlib
import hashlib
import hmac
import http.client
import http.server
import io
import json
import os
import sys
import threading
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewpost  # noqa: E402
import reviewserve  # noqa: E402
from tests import test_review_security as security  # noqa: E402
from tests.test_review_serve import NAVIGATION, ask_challenge, build_call, http_request  # noqa: E402

CALLS = ("stop", "arrive", "state", "command")


class Takeover:
    """A program holding a port in place of a service: it answers `/ping` with a
    true proof, as the service it replaced did, and keeps every byte sent to it.
    `reply` answers a POST with the raw bytes it returns."""

    def __init__(self, secret, challenge="c" * 64, reply=None):
        heard = self.heard = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def answer_ping(self):
                heard.append((self.requestline.encode("latin-1"), str(self.headers).encode("latin-1"), b""))
                nonce = self.path.partition("nonce=")[2]
                body = {"service": "compass-review",
                        "proof": hmac.new(secret.encode(), b"ping\x00compass-review\x00" + nonce.encode(),
                                          hashlib.sha256).hexdigest()}
                if challenge is not None:
                    body["challenge"] = challenge
                data = json.dumps(body).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def keep_call(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                heard.append((self.requestline.encode("latin-1"), str(self.headers).encode("latin-1"), body))
                if reply is None:
                    self.send_response(403)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                else:
                    self.wfile.write(reply)
                    self.close_connection = True

            def log_message(self, *args):
                pass

        Handler.do_GET, Handler.do_POST = Handler.answer_ping, Handler.keep_call
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def list_requests(self):
        return [line.split(b"?")[0].rsplit(b" HTTP", 1)[0] for line, _, _ in self.heard]

    def join_heard(self):
        return b"".join(part for entry in self.heard for part in entry)

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Calls(security.Secure):
    """A project with open reviews and its running service, and the command
    line's own calls to it."""

    def read_info(self):
        return reviewserve.read_info(self.vault)

    def take_over(self, **options):
        """Put a `Takeover` in the service's place in `serve.json`."""
        program = Takeover(self.secret(), **options)
        self.addCleanup(program.close)
        held = self.serve_json.read_text(encoding="utf-8")
        self.addCleanup(self.serve_json.write_text, held, "utf-8")
        self.serve_json.write_text(json.dumps({"port": program.port, "pid": os.getpid(), "secret": self.secret()}),
                                   encoding="utf-8")
        return program

    def send_command(self, *args):
        with mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(self.vault.parent)}), \
                contextlib.redirect_stderr(io.StringIO()):
            return reviewpost.send(list(args))

    def run_client(self, name):
        """Make the command line's call `name`."""
        if name == "arrive":
            return reviewserve.arrive(self.read_info(), self.first)
        if name == "state":
            return reviewserve.request_state(self.read_info(), self.first)
        if name == "stop":
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                return reviewserve.stop_running(self.vault)
        return self.send_command("--reply", self.first, "n1", "kept")

    @contextlib.contextmanager
    def keep_sent(self):
        """Yield the list of `(path, body, headers)` of every POST the command
        line sends inside the block, to whatever it sends them."""
        sent = []
        real_request = http.client.HTTPConnection.request
        real_exchange = reviewpost.exchange

        def request(connection, method, url, body=None, headers=None, **more):
            if method == "POST":
                sent.append((url, body, dict(headers or {})))
            return real_request(connection, method, url, body=body, headers=headers or {}, **more)

        def exchange(connection, data):
            head, _, body = data.partition(b"\r\n\r\n")
            lines = head.decode("latin-1").split("\r\n")
            if lines[0].startswith("POST "):
                sent.append((lines[0].split()[1], body, dict(line.split(": ", 1) for line in lines[1:])))
            return real_exchange(connection, data)

        with mock.patch.object(http.client.HTTPConnection, "request", request), \
                mock.patch.object(reviewpost, "exchange", exchange):
            yield sent

    def send_again(self, port, sent):
        path, body, headers = sent
        kept = {name: value for name, value in headers.items() if name.startswith("X-Compass")}
        return http_request(port, "POST", path, body=body, headers=kept)


class SecretStaysHome(Calls):
    def test_no_client_call_puts_the_secret_on_a_socket_a_takeover_reads(self):
        """Adversarial where: a program takes the port after the probe and reads
        the secret out of the call that follows."""
        for name in CALLS:
            with self.subTest(name):
                program = self.take_over()
                self.run_client(name)
                self.assertIn(b"POST /" + name.encode(), program.list_requests())
                self.assertNotIn(self.secret().encode(), program.join_heard())

    def test_a_service_that_hands_out_no_challenge_is_sent_nothing_but_the_ping(self):
        """Adversarial where: a client falls back to sending the secret when the
        service it proved offers no challenge."""
        for name in CALLS:
            with self.subTest(name):
                program = self.take_over(challenge=None)
                self.run_client(name)
                self.assertEqual(set(program.list_requests()), {b"GET /ping"})
                self.assertNotIn(self.secret().encode(), program.join_heard())

    def test_stop_names_the_process_of_a_service_that_takes_no_proof(self):
        self.take_over(challenge=None)
        said = io.StringIO()
        with contextlib.redirect_stderr(said):
            self.assertEqual(reviewserve.stop_running(self.vault), 1)
        self.assertIn(str(os.getpid()), said.getvalue())

    def test_the_body_that_holds_the_secret_opens_no_route(self):
        for name in ("stop", "arrive", "state"):
            with self.subTest(name), mock.patch.object(self.service, "stop") as stop:
                status, _, _ = self.ask(f"/{name}", method="POST",
                                        body={"secret": self.secret(), "review": self.first})
                self.assertEqual(status, 403)
                stop.assert_not_called()


class Replay(Calls):
    def test_each_call_of_the_command_line_is_refused_when_sent_again(self):
        """Adversarial where: the program on the port keeps a call and sends it
        to the service later."""
        for name in CALLS:
            with self.subTest(name), mock.patch.object(self.service, "stop") as stop, \
                    mock.patch.object(reviewserve, "STOP_SECONDS", 0):
                with self.keep_sent() as sent:
                    self.run_client(name)
                self.assertEqual([path for path, _, _ in sent], [f"/{name}"])
                status, _, _ = self.send_again(self.service.port, sent[0])
                self.assertEqual(status, 403)
                self.assertEqual(stop.call_count, 1 if name == "stop" else 0)

    def test_each_call_is_refused_by_a_restarted_service_that_holds_the_same_secret(self):
        """Adversarial where: the proof is fresh only against a record the
        service loses when it restarts."""
        restarted = reviewserve.Service(self.vault, port=0, idle_seconds=None)
        restarted.start()
        self.addCleanup(restarted.stop)
        self.assertEqual(restarted.secret, self.secret())
        for name in CALLS:
            with self.subTest(name):
                body = {"args": ["--reply", self.first, "n1", "x"]} if name == "command" else {"review": self.first}
                challenge = ask_challenge(self.service.port)
                data, headers = build_call(restarted.port, self.secret(), name, body, challenge)
                status, _, _ = http_request(restarted.port, "POST", f"/{name}", body=data, headers=headers)
                self.assertEqual(status, 403)


class Proofs(Calls):
    def post(self, name, data, headers):
        return http_request(self.service.port, "POST", f"/{name}", body=data, headers=headers)[0]

    def build(self, name, port=None, challenge=None, body=None, secret=None):
        port = port or self.service.port
        return build_call(port, secret or self.secret(), name, body or {"review": self.first},
                          challenge or ask_challenge(self.service.port))

    def test_a_proved_call_is_taken_once(self):
        data, headers = self.build("state")
        self.assertEqual(self.post("state", data, headers), 200)
        self.assertEqual(self.post("state", data, headers), 403)

    def test_a_proof_of_one_call_opens_no_other(self):
        for name, other in (("state", "stop"), ("state", "arrive"), ("arrive", "state"), ("state", "command")):
            with self.subTest(f"{name} sent as {other}"), mock.patch.object(self.service, "stop") as stop:
                data, headers = self.build(name)
                self.assertEqual(self.post(other, data, headers), 403)
                stop.assert_not_called()

    def test_a_proof_made_for_another_port_is_refused(self):
        """Adversarial where: a program on another port passes a client's call on
        to the service."""
        data, headers = self.build("state", port=self.service.port + 1)
        self.assertEqual(self.post("state", data, headers), 403)

    def test_a_challenge_the_service_never_handed_out_is_refused(self):
        data, headers = self.build("state", challenge="a" * 64)
        self.assertEqual(self.post("state", data, headers), 403)

    def test_a_challenge_past_its_time_is_refused(self):
        with mock.patch.object(reviewserve, "CHALLENGE_SECONDS", -1):
            data, headers = self.build("state")
        self.assertEqual(self.post("state", data, headers), 403)

    def test_a_changed_body_is_refused(self):
        _, headers = self.build("state")
        data = json.dumps({"review": self.second}).encode()
        self.assertEqual(self.post("state", data, headers), 403)

    def test_a_proof_of_another_secret_is_refused_and_spends_no_challenge(self):
        challenge = ask_challenge(self.service.port)
        data, headers = self.build("state", challenge=challenge, secret="x" * 43)
        self.assertEqual(self.post("state", data, headers), 403)
        data, headers = self.build("state", challenge=challenge)
        self.assertEqual(self.post("state", data, headers), 200)

    def test_headers_that_are_no_proof_are_refused(self):
        data, good = self.build("state")
        for name, headers in (("none", {}), ("no proof", {"X-Compass-Challenge": good["X-Compass-Challenge"]}),
                              ("no challenge", {"X-Compass-Proof": good["X-Compass-Proof"]}),
                              ("a long challenge", {**good, "X-Compass-Challenge": "a" * 4000}),
                              ("a proof with a byte above ascii", {**good, "X-Compass-Proof": "\xff" * 64}),
                              ("a challenge with a byte above ascii", {**good, "X-Compass-Challenge": "\xff" * 64})):
            with self.subTest(name):
                self.assertEqual(self.post("state", data, headers), 403)

    def test_every_ping_hands_out_a_challenge_of_its_own(self):
        self.assertEqual(len({ask_challenge(self.service.port) for _ in range(5)}), 5)

    def test_pings_keep_nothing_and_leave_an_earlier_challenge_good(self):
        """Adversarial where: a program that pings without end grows the
        service, or pushes out the challenge another caller is about to use."""
        oldest = ask_challenge(self.service.port)
        kept = dict(self.service.challenges.spent)
        for _ in range(1500):
            self.service.challenges.issue()
        self.assertEqual(self.service.challenges.spent, kept)
        data, headers = self.build("state", challenge=oldest)
        self.assertEqual(self.post("state", data, headers), 200)

    def test_a_challenge_with_a_later_deadline_written_into_it_is_refused(self):
        with mock.patch.object(reviewserve, "CHALLENGE_SECONDS", -1):
            late = ask_challenge(self.service.port)
        forged = late[:32] + "f" * 16 + late[48:]
        data, headers = self.build("state", challenge=forged)
        self.assertEqual(self.post("state", data, headers), 403)

    def test_a_recorded_answer_is_not_taken_for_a_later_command(self):
        """Adversarial where: the program on the port plays back the answer to
        the same words, and the command line reports a write nothing made."""
        answers = []
        real = reviewpost.exchange

        def keep(connection, data):
            answers.append(real(connection, data))
            return answers[-1]

        with mock.patch.object(reviewpost, "exchange", keep):
            self.assertIsNotNone(self.send_command("--reply", self.first, "n1", "kept"))
        self.take_over(challenge="d" * 64, reply=answers[-1])
        self.assertIsNone(self.send_command("--reply", self.first, "n1", "kept"))


class Navigation(security.Secure):
    def follow(self, headers):
        return self.ask(self.build_bar_path(self.third, f"?go={self.first}"), headers=headers)

    def test_a_navigation_of_a_window_or_a_frame_is_sent_on(self):
        for dest in ("document", "iframe"):
            with self.subTest(dest):
                status, headers, _ = self.follow({"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": dest})
                self.assertEqual((status, headers["location"]), (303, self.build_bar_path(self.first)))

    def test_anything_but_a_navigation_gets_no_address(self):
        """Adversarial where: a program holding one review's token asks `?go` for
        the token of each other review it can name."""
        cases = {
            "a plain fetch": {},
            "a script's fetch": {"Sec-Fetch-Mode": "cors", "Sec-Fetch-Dest": "empty"},
            "a same-origin fetch": {"Sec-Fetch-Mode": "same-origin", "Sec-Fetch-Dest": "empty"},
            "the mode alone": {"Sec-Fetch-Mode": "navigate"},
            "the destination alone": {"Sec-Fetch-Dest": "document"},
            "a no-cors load": {"Sec-Fetch-Mode": "no-cors", "Sec-Fetch-Dest": "document"},
            "an embedded object": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "object"},
            "an embed": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "embed"},
            "an empty destination": {"Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "empty"},
        }
        for name, headers in cases.items():
            with self.subTest(name):
                status, answer, body = self.follow(headers)
                self.assertEqual(status, 403)
                self.assertNotIn("location", answer)
                self.assert_no_token_of(body + str(answer).encode(), self.first, self.second)

    def test_the_bar_itself_still_answers_a_plain_request(self):
        self.assertEqual(self.ask(self.build_bar_path(self.third))[0], 200)

    def test_the_navigation_headers_the_other_tests_send_are_answered_with_a_redirect(self):
        self.assertEqual(self.follow(NAVIGATION)[0], 303)


if __name__ == "__main__":
    unittest.main()
