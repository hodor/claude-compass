"""Post-build probes of TASK-576: the `_is_last_open_row` withdraw rule of
`compass review`, and the service branches the implementation introduced (page
sessions kept per review, the stale-rev answer, the start lock's takeover of a
stale lock, the event stream's thread life, the ping proof, the served page's
bytes, hostile unicode in a note, and the detached child's life on Windows).

Adversarial themes: a review withdrawn while an answer, an open row or a send
still depends on it, memory kept for reviews that are gone, an unwritten
message answered saved, two starts holding one lock, a stream thread left
behind, a ping proof that is also a review token, a page served with altered
bytes, a 5xx or a torn notes file from text a note can carry, and a service
that dies with the shell that started it.
"""

import gc
import json
import os
import socket
import struct
import subprocess
import sys
import threading
import time
import tracemalloc
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import proctree  # noqa: E402
import reviewfiles  # noqa: E402
import reviewlib  # noqa: E402
import runtmp  # noqa: E402
from tests.test_review_notes import COMPASS, NotesProject, make_message, make_note  # noqa: E402
from tests.test_review_per_document_verdict import PLAN, SPEC2, part  # noqa: E402
from tests.test_review_serve import (  # noqa: E402
    PAGE_INDEX,
    PAGE_REL,
    EventStream,
    ServeProject,
    free_start_port,
    http_request,
    port_open,
    token_for,
)


class WithdrawRule(NotesProject):
    """The older review of a document is withdrawn only when the new review
    takes the last row it waits on, with nothing answered and no send pending."""

    def reset(self):
        directory = reviewlib.review_dir(self.vault)
        for path in list(directory.iterdir()):
            path.unlink()

    def moved(self, rid, index):
        return reviewlib.moved_path(self.request_path(rid), index).exists()

    def test_the_older_review_is_withdrawn_only_when_its_last_row_is_taken_with_nothing_answered_or_sent(self):
        """Adversarial where: the last-row rule withdraws a review that still has
        an open row, an answered row (its answer is lost), or a send the human
        made and no waiter has handed on."""
        with self.subTest("open rows stay, the last row withdraws"):
            a = self.start_trio()
            self.send(str(self.spec2))
            self.assertTrue(self.request_path(a).exists())
            self.assertTrue(self.moved(a, 2))
            self.send(str(self.doc))
            self.assertTrue(self.request_path(a).exists())
            self.assertTrue(self.moved(a, 1))
            self.send(str(self.plan))
            self.assertFalse(self.request_path(a).exists())
            self.assertFalse(self.moved(a, 0))
        with self.subTest("an answered row keeps the review"):
            self.reset()
            a = self.start_trio()
            answer = self.write_partial(a, [part(PLAN, 0)])
            self.send(str(self.doc))
            self.send(str(self.spec2))
            self.assertTrue(self.request_path(a).exists(), "the review holding an answer was withdrawn")
            self.assertTrue(answer.exists())
            self.assertTrue(self.moved(a, 2))
        with self.subTest("a send not handed on keeps the review"):
            self.reset()
            a = self.start_trio()
            self.send(str(self.plan))
            self.send(str(self.doc))
            self.write_notes(a, [make_note("n1")], index=2, file=SPEC2)
            self.write_send(a, 1, index=2, file=SPEC2)
            self.send(str(self.spec2))
            self.assertTrue(self.request_path(a).exists(), "the review with a send nobody handed on was withdrawn")
        with self.subTest("a review taking the last two rows at once withdraws the older one"):
            self.reset()
            a = self.start_trio()
            self.send(str(self.plan))
            both = self.send(str(self.doc), str(self.spec2))
            self.assertFalse(self.request_path(a).exists())
            self.assertTrue(self.request_path(both["id"]).exists())
            self.assertEqual(len(both["files"]), 2)

    def test_a_waiter_on_the_withdrawn_review_prints_withdrawn_and_exits_1(self):
        """Adversarial where: the waiter on a review that lost its last row to a
        newer review keeps waiting until its timeout, or ends with another line."""
        a = self.start_trio()
        self.send(str(self.plan))
        self.send(str(self.doc))
        waiter = self.run_compass("--wait", a, "--timeout", "40")
        self.addCleanup(runtmp.end_trees, waiter)
        time.sleep(1.5)
        self.send(str(self.spec2))
        out, err = waiter.communicate(timeout=60)
        self.assertEqual(out.strip().splitlines()[-1:], [f"withdrawn {a}"], (out, err))
        self.assertEqual(waiter.returncode, 1)


class Sessions(ServeProject):
    def big_notes(self, rid, size):
        text = "x" * size
        self.write_notes(rid, [make_note("n1", messages=[make_message("human", text, 1)])],
                         index=PAGE_INDEX, file=PAGE_REL)

    def test_memory_is_not_kept_for_reviews_that_are_gone_and_repeated_gets_do_not_grow_it(self):
        """Adversarial where: the service keeps the page session (the saved notes
        text and its copies) of every review it ever served, so a day of reviews
        grows its memory without bound; or each GET of one page adds to it."""
        service = self.serve()
        tracemalloc.start()
        self.addCleanup(tracemalloc.stop)
        rid = self.rid
        baseline = None
        for count in range(12):
            if count:
                rid = self.send(str(self.doc), str(self.page))["id"]
            self.big_notes(rid, 300_000)
            self.assertEqual(self.get_page(service, rid=rid)[0], 200)
            if count == 1:
                gc.collect()
                baseline = tracemalloc.get_traced_memory()[0]
        reviewlib.closed_path(self.request_path(rid)).write_bytes(b"")
        gc.collect()
        grown = tracemalloc.get_traced_memory()[0] - baseline
        self.assertLess(grown, 4_000_000, f"{grown} bytes kept for 10 withdrawn or closed reviews")
        with self.subTest("repeated gets of one page"):
            rid = self.send(str(self.doc), str(self.page))["id"]
            self.get_page(service, rid=rid)
            threads = threading.active_count()
            windows = []
            for _ in range(3):
                gc.collect()
                before = tracemalloc.get_traced_memory()[0]
                for _ in range(600):
                    self.get_page(service, rid=rid)
                gc.collect()
                windows.append(tracemalloc.get_traced_memory()[0] - before)
            # The interpreter's interned-string table can double once inside any window,
            # counted whole because its old table predates tracemalloc; a page kept per
            # GET grows every window, so the smallest window is the one that shows it.
            self.assertLess(min(windows), 1_000_000, f"bytes kept per window of 600 GETs: {windows}")
            self.assertLessEqual(threading.active_count(), threads + 2)

    def test_a_message_that_is_not_written_is_never_answered_saved(self):
        """Adversarial where: a notes or draft message with an older rev (a second
        tab, a reload) is dropped yet answered `saved` with its rev, so the page
        shows Saved for text that is in no file."""
        service = self.serve()
        self.get_page(service)
        self.post(service, {"type": "notes", "rev": 10, "notes": [make_note("n1")]})
        self.post(service, {"type": "draft", "note": "n1", "text": "newer draft", "rev": 9})
        for name, message in [("notes", {"type": "notes", "rev": 3, "notes": [make_note("n2")]}),
                              ("draft", {"type": "draft", "note": "n1", "text": "older draft", "rev": 2})]:
            with self.subTest(name):
                status, _, answer = self.post(service, message)
                self.assertFalse(status == 200 and isinstance(answer, dict) and answer.get("type") == "saved",
                                 f"{name} rev below the newest was answered saved: {answer}")
        body = self.notes_body()
        self.assertEqual([n["id"] for n in body["notes"]], ["n1"])
        self.assertEqual(body["draft"], "newer draft")


class StartLock(ServeProject):
    def test_starts_that_find_a_stale_lock_together_hold_it_one_at_a_time(self):
        """Adversarial where: two starts both see the stale lock, one removes it
        and takes its own, the other then removes that fresh lock too, and both
        decide and bind at once."""
        module = self.module()
        lock = reviewlib.review_dir(self.vault) / "serve.lock"
        lock.parent.mkdir(parents=True, exist_ok=True)
        peak = 0
        for _ in range(60):
            lock.write_bytes(b"")
            old = time.time() - 300
            os.utime(lock, (old, old))
            barrier = threading.Barrier(8)
            guard = threading.Lock()
            state = {"inside": 0, "peak": 0}

            def start():
                barrier.wait()
                with module.hold_start_lock(self.vault):
                    with guard:
                        state["inside"] += 1
                        state["peak"] = max(state["peak"], state["inside"])
                    time.sleep(0.02)
                    with guard:
                        state["inside"] -= 1

            threads = [threading.Thread(target=start) for _ in range(8)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(60)
            peak = max(peak, state["peak"])
            lock.unlink(missing_ok=True)
        self.assertEqual(peak, 1, f"{peak} starts held the lock together")


class Streams(ServeProject):
    def raw_stream(self, port):
        sock = socket.create_connection(("127.0.0.1", port), timeout=10)
        sock.sendall(f"GET {self.path(tail='/events')} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
        head = b""
        while b"\r\n\r\n" not in head:
            head += sock.recv(4096)
        return sock

    def test_twenty_streams_get_a_reply_and_leave_no_thread_behind_when_clients_go_or_the_review_closes(self):
        """Adversarial where: a client that vanished leaves its handler thread
        polling for good, 20 streams starve a normal request or miss a reply,
        a closed review's streams stay open, or stop() waits on them."""
        service = self.serve()
        self.write_notes(self.rid, [make_note("n1")], index=PAGE_INDEX, file=PAGE_REL)
        self.get_page(service)
        base = threading.active_count()
        streams = []
        for _ in range(10):
            stream = EventStream(service.port, self.path(tail="/events"))
            self.addCleanup(stream.close)
            streams.append(stream)
        raws = [self.raw_stream(service.port) for _ in range(10)]
        self.addCleanup(lambda: [r.close() for r in raws])
        time.sleep(0.6)
        self.assertEqual(self.get_page(service)[0], 200, "20 open streams starved a request")
        reviewlib.reply(self.request_path(self.rid), "n1", "an answer")
        for number, stream in enumerate(streams):
            got = stream.wait_for(lambda m: m.get("type") == "replies", 3)
            self.assertIsNotNone(got, f"stream {number} missed the reply")
        started = time.monotonic()
        for raw in raws:
            raw.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
            raw.close()
        gone = base + 20
        while threading.active_count() > gone and time.monotonic() - started < 15:
            time.sleep(0.2)
        self.assertLessEqual(threading.active_count(), gone, "threads of vanished clients are still there after 15 s")
        reviewlib.closed_path(self.request_path(self.rid)).write_bytes(b"")
        deadline = time.monotonic() + 15
        while threading.active_count() > base and time.monotonic() < deadline:
            time.sleep(0.05)
        self.assertLessEqual(threading.active_count(), base, "threads are left after every stream ended")

    def test_stop_returns_while_streams_are_open(self):
        """Adversarial where: stop() waits for the handler threads of open
        streams, so ending the service hangs for as long as a page is open."""
        service = self.serve(own=True)
        stream = EventStream(service.port, self.path(tail="/events"))
        self.addCleanup(stream.close)
        started = time.monotonic()
        service.stop()
        self.assertLess(time.monotonic() - started, 5)


class Secrets(ServeProject):
    def test_a_token_opens_only_its_review_and_ping_gives_neither_the_secret_nor_a_review_token(self):
        """Adversarial where: one review's token opens another review's routes,
        a public route echoes the secret or a token, the served page carries the
        secret, or the ping proof is itself a token for a review id."""
        service = self.serve()
        port = service.port
        second_page = self.vault / "specs" / "SPEC-002-y.html"
        second_page.write_bytes(self.page.read_bytes())
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "second page")
        other = self.send(str(self.spec2), str(second_page))["id"]
        self.assertTrue(self.request_path(self.rid).exists())
        secret = self.secret()
        mine = token_for(secret, self.rid)
        note = {"type": "notes", "rev": 1, "notes": [make_note("n1")]}
        for method, tail in [("GET", ""), ("POST", "/message"), ("GET", "/events")]:
            with self.subTest(route=tail or "page"):
                path = f"/r/{other}/{PAGE_INDEX}/{mine}{tail}"
                self.assertEqual(http_request(port, method, path, body=note if method == "POST" else None)[0], 403)
        with self.subTest("ping"):
            status, _, body = http_request(port, "GET", "/ping?nonce=" + "a" * 32)
            self.assertEqual(status, 200)
            text = body.decode("utf-8")
            for secret_text in (secret, mine, token_for(secret, other)):
                self.assertNotIn(secret_text, text)
        with self.subTest("the served page and a refusal"):
            _, _, page = http_request(port, "GET", self.path())
            _, _, refusal = http_request(port, "GET", self.path(token="0" * 64))
            for answer in (page, refusal):
                self.assertNotIn(secret.encode(), answer)
        with self.subTest("the ping proof is no review token"):
            proof = json.loads(http_request(port, "GET", "/ping?nonce=" + "a" * 32)[2])["proof"]
            request = json.loads(self.request_path(self.rid).read_text(encoding="utf-8"))
            request["id"] = "compass-review-ping"
            (reviewlib.review_dir(self.vault) / "compass-review-ping.request.json").write_text(
                json.dumps(request), encoding="utf-8")
            status, _, _ = http_request(port, "GET", f"/r/compass-review-ping/{PAGE_INDEX}/{proof}")
            self.assertEqual(status, 403, "the public ping proof opens a review")

    def test_a_foreign_host_is_refused_on_every_route_including_ping_events_and_stop(self):
        """Adversarial where: only the page and message routes check Host, so a
        DNS-rebound name reaches the ping, the stream or the stop route."""
        service = self.serve()
        port = service.port
        for host in (f"evil.test:{port}", f"127.0.0.1.:{port}", f"127.0.0.1:{port}@evil.test",
                     f"127.0.0.1:{port}, evil.test", f"localhost.:{port}", f"[::1]:{port}"):
            for method, path, body in [("GET", "/ping", None), ("GET", self.path(tail="/events"), None),
                                       ("POST", "/stop", {"secret": self.secret()})]:
                with self.subTest(host=host, path=path.split("/")[1]):
                    self.assertEqual(http_request(port, method, path, body=body, host=host)[0], 403)
        self.assertEqual(self.get_page(service)[0], 200)


class Bytes(ServeProject):
    def test_the_page_is_served_byte_for_byte_around_what_is_added(self):
        """Adversarial where: a page with a byte order mark, CRLF line ends or
        astral text is decoded and re-encoded with a change, so the served page is
        not the committed one."""
        service = self.serve()
        original = b"\xef\xbb\xbf<!doctype html>\r\n<html><body>\r\n<p>caf\xc3\xa9 \xf0\x9f\x98\x80</p>\r\n</body></html>\r\n"
        self.page.write_bytes(original)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "odd page")
        _, _, body = http_request(service.port, "GET", self.path())
        cut = body.index(b'<script type="application/json" id="compass-notes-state">')
        end = body.rindex(b"</body>")
        added = f"<script>{reviewfiles.BASE_SCRIPT}</script>".encode("utf-8")
        self.assertEqual(body.count(added), 1)
        self.assertEqual((body[:cut] + body[end:]).replace(added, b""), original)

    def test_hostile_unicode_in_a_note_gives_no_5xx_and_leaves_the_notes_file_whole(self):
        """Adversarial where: a lone surrogate, a NUL or a line separator in a note
        or a draft raises past the handler (500), tears the notes file, or breaks
        the state block of the next page."""
        service = self.serve()
        self.get_page(service)
        for name, text in [("lone surrogate", "a\ud800b"), ("nul", "a\x00b"), ("line separator", "a\u2028b\u2029c"),
                           ("emoji", "\U0001f600")]:
            with self.subTest(name):
                note = make_note("n1", messages=[make_message("human", text, 1)])
                status, _, _ = self.post(service, {"type": "notes", "rev": 1, "notes": [note]})
                self.assertLess(status, 500)
                status, _, _ = self.post(service, {"type": "draft", "note": "n1", "text": text, "rev": 1})
                self.assertLess(status, 500)
                if self.notes_path(self.rid, PAGE_INDEX).exists():
                    json.loads(self.notes_path(self.rid, PAGE_INDEX).read_text(encoding="utf-8"))
                status, _, page = self.get_page(service)
                self.assertEqual(status, 200)
                self.page_state(page)

    def test_half_an_emoji_in_a_title_breaks_no_bar(self):
        """Adversarial where: a title cut inside an emoji ends the bar with a 500,
        for its own review and for each one that lists it."""
        service = self.serve()
        request = json.loads(self.request_path(self.rid).read_text(encoding="utf-8"))
        self.request_path(self.rid).write_text(json.dumps({**request, "title": "half \ud83d title"}), encoding="utf-8")
        status, _, bar = http_request(service.port, "GET", f"/r/{self.rid}/{self.token()}")
        self.assertEqual(status, 200)
        self.assertIn("half ? title", bar.decode("utf-8"))


@unittest.skipUnless(sys.platform == "win32", "Windows process handling")
class Detach(ServeProject):
    def run_detach(self, port, job):
        kwargs = proctree.popen_kwargs() if job else {}
        proc = subprocess.Popen([sys.executable, str(COMPASS), "review", "--serve", "--detach", "--port", str(port)],
                                cwd=self.tmp, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, **kwargs)
        held = proctree.assign(proc) if job else None
        self.addCleanup(runtmp.end_trees, proc)
        out, err = proc.communicate(timeout=60)
        self.assertEqual(proc.returncode, 0, (out, err))
        return held

    def test_the_detached_child_survives_its_starter_and_a_kill_on_close_job_that_allows_breakaway(self):
        """Adversarial where: the child stays in the starter's job (a shell run by
        a tool that ends its process tree when the command ends) and dies with it,
        taking the service and every open page."""
        port = free_start_port(1)
        self.run_detach(port, job=False)
        time.sleep(1.5)
        self.assertTrue(port_open(port), "the service ended with the shell that started it")
        self.stop_command_line_service()
        self.assertTrue(self.wait_closed(port))
        flags = proctree._JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE | 0x0800
        with mock.patch.object(proctree, "_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE", flags):
            job = self.run_detach(port, job=True)
        proctree.release(job)
        time.sleep(2)
        self.assertTrue(port_open(port), "the service died when the job of the shell that started it closed")

    def wait_closed(self, port):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if not port_open(port):
                return True
            time.sleep(0.1)
        return False

    def test_the_detached_child_shares_its_console_with_no_other_process(self):
        """Adversarial where: the child keeps the starter's console, so closing
        the terminal that ran the command ends the service."""
        port = free_start_port(1)
        self.run_detach(port, job=False)
        pid = json.loads(self.serve_json.read_text(encoding="utf-8"))["pid"]
        helper = ("import ctypes,sys\nk=ctypes.WinDLL('kernel32',use_last_error=True)\nk.FreeConsole()\n"
                  "ok=k.AttachConsole(int(sys.argv[1]))\nb=(ctypes.c_ulong*64)()\n"
                  "n=k.GetConsoleProcessList(b,64) if ok else 0\nprint(sorted(b[:n]))\n")
        proc = subprocess.Popen([sys.executable, "-c", helper, str(pid)], stdout=subprocess.PIPE, text=True)
        self.addCleanup(runtmp.end_trees, proc)
        out, _ = proc.communicate(timeout=30)
        listed = json.loads(out.strip() or "[]")
        others = [p for p in listed if p not in (pid, proc.pid)]
        self.assertEqual(others, [], f"the child's console is shared with {others}")


if __name__ == "__main__":
    unittest.main()
