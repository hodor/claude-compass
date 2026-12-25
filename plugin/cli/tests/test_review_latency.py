"""Tests for how long the review service, the waiter and the review commands
take to notice and pass on a change.

What they pin.

    push         a reply written to a review's notes reaches its open page within
                 a few milliseconds.
    waiter       `review --wait` prints a send as soon as the send file is there,
                 and sleeps through the files that hold nothing for it.
    commands     `--reply` and `--progress` are carried out by the running
                 service, the command loading none of the review library, with
                 the same output and exit code.
    dead port    a `serve.json` whose service is gone is judged without waiting
                 for the system to refuse a connection.
"""

import contextlib
import json
import os
import re
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from commands import review  # noqa: E402
from tests.test_review_notes import NotesProject, make_message, make_note  # noqa: E402
from tests.test_review_serve import (COMPASS, EventStream, ServeProject, free_start_port,  # noqa: E402
                                     http_request)


def dead_pid():
    """The pid of a process that has ended."""
    process = subprocess.Popen([sys.executable, "-c", "pass"])
    process.wait()
    return process.pid


def open_note():
    return make_note("n1", "comment", "Intro", "make this clearer", [make_message("human", "please rework", 1)])


@contextlib.contextmanager
def hold_reads_for(name, thread, seconds):
    """For the block, reads of the file `name` on `thread` are refused the way
    Windows refuses a file another process holds open, until `seconds` after
    the first of them."""
    real = Path.read_text
    free_at = []

    def read_text(path, *args, **kwargs):
        if path.name == name and threading.current_thread() is thread:
            free_at.append(time.monotonic() + seconds)
            if time.monotonic() < free_at[0]:
                raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    with mock.patch.object(Path, "read_text", read_text):
        yield


class Push(ServeProject):
    def test_a_reply_whose_notes_file_is_held_a_moment_still_reaches_the_page(self):
        """Adversarial where: the refused read counts as no notes, and the page
        hears of the reply only when something else changes."""
        self.write_notes(self.rid, [open_note()], index=1, file="specs/SPEC-001-x.html")
        service = self.serve()
        self.get_page(service)
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        with hold_reads_for(f"{self.rid}.notes.1.json", service.thread, 1.5):
            reviewlib.reply(self.request_path(self.rid), "n1", "held reply")
            found = stream.wait_for(lambda m: m.get("type") == "replies" and "held reply" in json.dumps(m), 10)
        self.assertIsNotNone(found, "the page never heard of the reply")

    def test_a_reply_written_while_a_save_holds_the_page_still_reaches_it(self):
        """Adversarial where: the notes count as told once read, so a reply
        read while the page is locked is never sent."""
        self.write_notes(self.rid, [open_note()], index=1, file="specs/SPEC-001-x.html")
        service = self.serve()
        self.get_page(service)
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        heard = lambda m: m.get("type") == "replies" and "locked reply" in json.dumps(m)
        with service.page(self.rid, 1).lock:
            reviewlib.reply(self.request_path(self.rid), "n1", "locked reply")
            self.assertIsNone(stream.wait_for(heard, reviewserve.PAGE_WAIT_SECONDS + 0.5))
        self.assertIsNotNone(stream.wait_for(heard, 5), "the page never heard of the reply")

    def test_a_reply_reaches_the_open_page_within_milliseconds(self):
        """Adversarial where: the service holds a changed file back for a timed
        wait before it reads it, which lasts a whole timer tick or more."""
        self.write_notes(self.rid, [open_note()], index=1, file="specs/SPEC-001-x.html")
        service = self.serve()
        self.get_page(service)
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        request_path = self.request_path(self.rid)
        delays = []
        for round_number in range(12):
            text = f"reply {round_number}"
            began = time.monotonic()
            reviewlib.reply(request_path, "n1", text)
            written = time.monotonic()
            found = stream.wait_for(lambda m: m.get("type") == "replies" and text in json.dumps(m), 5)
            self.assertIsNotNone(found, f"the page never heard of {text}")
            delays.append(found[0] - min(written, found[0]))
            self.assertLess(found[0] - began, 2)
            time.sleep(0.1)
        self.assertLess(statistics.median(delays), 0.012, delays)


class Waiter(NotesProject):
    def test_a_send_is_printed_as_soon_as_its_file_is_there(self):
        """Adversarial where: the waiter pauses a fixed time after it is woken,
        so every answer reaches the agent that much later."""
        delays = []
        for _ in range(3):
            rid = self.start_review([open_note()])
            process = self.run_compass("--wait", rid)
            lines = []
            reader = threading.Thread(target=lambda: lines.append((time.monotonic(), process.stdout.readline())),
                                      daemon=True)
            reader.start()
            time.sleep(1.5)
            began = time.monotonic()
            self.write_send(rid)
            reader.join(20)
            self.assertTrue(lines and lines[0][1].startswith("sent "), lines)
            delays.append(lines[0][0] - began)
            process.wait(20)
        self.assertLess(statistics.median(delays), 0.12, delays)

    def test_files_that_hold_nothing_for_a_waiter_leave_it_asleep(self):
        """Adversarial where: a lock, a turn mark or a half written file wakes
        the waiter, which reads every file of its review."""

        class Changes:
            closed = False

            def __init__(self):
                self.batches = [[("f", "r1.turn")], [("f", "r1.notes.0.json.lock")], [("f", "r1.notes.0.json.9.tmp")]]

            def wait(self, timeout=None):
                if self.batches:
                    return self.batches.pop(0)
                time.sleep(timeout or 0)
                return []

        changes = Changes()
        began = time.monotonic()
        review._wait_for_news(changes, "r1", time.monotonic() + 0.2)
        self.assertGreaterEqual(time.monotonic() - began, 0.19)
        self.assertEqual(changes.batches, [])


class Commands(ServeProject):
    def run_traced(self, *args):
        """`compass review` with every import it makes listed on stderr."""
        return subprocess.run([sys.executable, "-X", "importtime", str(COMPASS), "review", *args], cwd=self.tmp,
                              capture_output=True, text=True, encoding="utf-8", timeout=60)

    def imported(self, done):
        return {line.rsplit("|", 1)[1].strip() for line in done.stderr.splitlines()
                if line.startswith("import time:") and "|" in line}

    def own_errors(self, done):
        return [line for line in done.stderr.splitlines() if not line.startswith("import time:")]

    def test_a_reply_and_a_progress_are_written_by_the_running_service(self):
        """Adversarial where: the command loads the whole review library for
        one line, or writes something other than the command without a service
        does."""
        self.write_notes(self.rid, [open_note()], index=1, file="specs/SPEC-001-x.html")
        self.serve()
        # The entry a service writes when it starts for its project; the shared one moved here from another.
        reviewserve.reserve_port(self.vault, reviewserve.read_info(self.vault)["port"])
        done = self.run_traced("--reply", self.rid, "n1", "the path stays clear: é, \"quoted\"")
        self.assertEqual((done.returncode, done.stdout, self.own_errors(done)), (0, "", []))
        self.assertNotIn("reviewlib", self.imported(done))
        said = self.notes_body()["notes"][0]["messages"][-1]
        self.assertEqual((said["author"], said["text"]), ("compass", "the path stays clear: é, \"quoted\""))
        done = self.run_traced("--progress", self.rid, "working", "Reading", "--step", "1", "--of", "2")
        self.assertEqual((done.returncode, self.own_errors(done)), (0, []))
        self.assertNotIn("reviewlib", self.imported(done))
        status = self.notes_body()["status"]
        self.assertEqual((status["state"], status["text"], status["step"], status["of"]), ("working", "Reading", 1, 2))

    def test_a_refused_command_reads_the_same_with_and_without_the_service(self):
        """Adversarial where: the service's refusal reaches the command as
        success, or in other words than the command's own."""
        self.write_notes(self.rid, [open_note()], index=1, file="specs/SPEC-001-x.html")
        cases = [("--reply", self.rid, "n9", "text"), ("--reply", "nosuchreview", "n1", "text"),
                 ("--progress", self.rid, "resting", "text")]
        alone = [(done.returncode, done.stderr) for done in (self.command(*args) for args in cases)]
        self.serve()
        served = [(done.returncode, done.stderr) for done in (self.command(*args) for args in cases)]
        self.assertEqual(served, alone)
        self.assertEqual([code for code, _ in served], [1, 1, 1])

    def test_a_service_that_cannot_prove_the_secret_is_given_nothing_to_write(self):
        """Adversarial where: another program on the project's port answers
        yes, and the command reports a reply that was never written."""
        self.write_notes(self.rid, [open_note()], index=1, file="specs/SPEC-001-x.html")
        listener = socket.socket()
        self.addCleanup(listener.close)
        listener.bind(("127.0.0.1", 0))
        listener.listen(4)
        heard = []

        def answer():
            while True:
                try:
                    connection, _ = listener.accept()
                except OSError:
                    return
                with connection:
                    heard.append(connection.recv(65536))
                    connection.sendall(b"HTTP/1.0 200 OK\r\nContent-Length: 24\r\n\r\n{\"code\":0,\"message\":\"\"}\n")

        threading.Thread(target=answer, daemon=True).start()
        secret = "s" * 43
        self.serve_json.write_text(json.dumps({"port": listener.getsockname()[1], "pid": os.getpid(),
                                               "secret": secret}), encoding="utf-8")
        done = self.command("--reply", self.rid, "n1", "kept")
        self.serve_json.unlink()
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(self.notes_body()["notes"][0]["messages"][-1]["text"], "kept")
        self.assertNotIn(secret.encode("ascii"), b"".join(heard))


class GonePage(ServeProject):
    def test_a_page_that_closed_its_request_is_not_waited_for(self):
        """Adversarial where: a page navigated away still counts as live for a
        few seconds, and the next review waits for it to take its move."""
        service = self.serve()
        address = service.bar_address(self.rid) + "/live?page=abcdefgh12345678"
        held = socket.create_connection(("127.0.0.1", service.port), timeout=10)
        held.sendall(f"GET {address} HTTP/1.0\r\nHost: 127.0.0.1:{service.port}\r\n\r\n".encode("ascii"))
        deadline = time.monotonic() + 5
        while service.read_live_state(self.rid)["tabs"] != 1 and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(service.read_live_state(self.rid)["tabs"], 1)
        held.close()
        deadline = time.monotonic() + 1
        while service.read_live_state(self.rid)["tabs"] and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertEqual(service.read_live_state(self.rid)["tabs"], 0)


class BarShell(ServeProject):
    def test_the_bar_is_a_small_page_whose_script_and_style_are_cached_files(self):
        """Adversarial where: every load of a bar sends the layer again, or a
        kept file is sent again when the browser already holds it."""
        service = self.serve()
        status, headers, body = http_request(service.port, "GET", f"/r/{self.rid}/{self.token()}")
        self.assertEqual((status, headers["cache-control"]), (200, "no-store"))
        self.assertLess(len(body), 20_000)
        addresses = re.findall(rb'(?:src|href)="(/static/[0-9a-f]{16}\.(?:js|css))"', body)
        self.assertEqual(len(addresses), 2, addresses)
        for address in addresses:
            status, headers, held = http_request(service.port, "GET", address.decode("ascii"))
            self.assertEqual(status, 200)
            self.assertIn("immutable", headers["cache-control"])
            self.assertGreater(len(held), 1000)
            status, _, again = http_request(service.port, "GET", address.decode("ascii"),
                                            headers={"If-None-Match": headers["etag"]})
            self.assertEqual((status, again), (304, b""))


BASH = shutil.which("bash")
STUB = """import os, sys
seen = os.environ.get("COMPASS_HOOK_HEAD", "").encode() + sys.stdin.buffer.read()
open(os.path.join(os.environ["CLAUDE_PROJECT_DIR"], "ran"), "wb").write(seen)
"""


@unittest.skipUnless(BASH, "the hooks run under bash")
class TurnGate(unittest.TestCase):
    def test_a_tool_call_starts_python_only_for_a_session_that_owns_a_review(self):
        """Adversarial where: every tool call of every session starts Python, or
        the start of the event the shell read never reaches the command."""
        manifest = Path(__file__).resolve().parents[2] / "hooks" / "hooks.json"
        hooks = json.loads(manifest.read_text(encoding="utf-8"))["hooks"]
        command = next(h["command"] for group in hooks["PreToolUse"] for h in group["hooks"]
                       if " turn " in h["command"])
        with tempfile.TemporaryDirectory() as folder:
            project = Path(folder)
            cli = project / ".claude" / "cli"
            (cli / "commands").mkdir(parents=True)
            (cli / "commands" / "turn.py").write_text("", encoding="utf-8")
            (cli / "compass").write_text(STUB, encoding="utf-8")
            review = project / ".compass" / "tmp" / "review"
            review.mkdir(parents=True)
            event = json.dumps({"session_id": "mine-1", "tool_input": {"content": "é" * 4000}},
                               ensure_ascii=False).encode("utf-8")

            def call():
                subprocess.run([BASH, "-c", command], input=event, check=True, timeout=60,
                               env={**os.environ, "CLAUDE_PROJECT_DIR": project.as_posix()})
                return (project / "ran").read_bytes() if (project / "ran").exists() else None

            self.assertIsNone(call())
            reviewlib.mark_owner(review, "another-2")
            self.assertIsNone(call())
            reviewlib.mark_owner(review, "mine-1")
            self.assertEqual(call(), event)


class HeldOpen(NotesProject):
    def test_a_review_that_is_being_read_is_withdrawn_once_it_is_let_go(self):
        """Adversarial where: the service, told of the first removed file, reads
        the request while the command removes it, and the command fails."""
        rid = self.start_review([open_note()])
        path = reviewlib.review_dir(self.vault) / f"{rid}.request.json"
        handle = open(path, "rb")
        self.addCleanup(handle.close)
        threading.Timer(0.2, handle.close).start()
        self.assertTrue(reviewlib.cancel(self.vault, rid))
        self.assertFalse(path.exists())


class DeadPort(ServeProject):
    def test_a_service_that_is_gone_is_judged_at_once(self):
        """Adversarial where: the start connects to the port of an ended
        service and waits for the system to give up on it."""
        port = free_start_port(1)
        self.serve_json.write_text(json.dumps({"port": port, "pid": dead_pid(), "secret": "s" * 43}),
                                   encoding="utf-8")
        began = time.monotonic()
        self.assertIsNone(reviewserve.find_running(self.vault))
        self.assertLess(time.monotonic() - began, 0.5)


if __name__ == "__main__":
    unittest.main()
