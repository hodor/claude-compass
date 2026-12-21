"""Tests for how the note service tells an open page that its page file was
rebuilt (`reviewserve`, the `/events` stream).

A page's event stream names the hash of the page file it was served. Once
that file differs and Compass is not answering a send, the stream sends
`{"type": "page-changed"}` and ends, in place of the frames the notes file calls for, so
the page loads the revised page and boots from the saved state instead of
playing the round's status and tour on the page it holds.

Adversarial themes: a rebuild that reaches the page while Compass still works,
a done status or tour handed to the stale page before the reload, a page whose
file did not change told to reload, and a rebuild with no send at all that
never reaches the page.
"""

import hashlib
import subprocess
import time

from tests.test_review_notes import make_message, make_note
from tests.test_review_serve import PAGE_INDEX, PAGE_REL, EventStream, ServeProject

QUIET_SECONDS = 1.2
ARRIVE_SECONDS = 2.0


class PageChanged(ServeProject):
    def open_page(self, served=True):
        """Serve the page and open its event stream; with `served`, the
        stream names the page hash the served state block holds."""
        service = self.serve()
        status, _, text = self.get_page(service)
        self.assertEqual(status, 200)
        digest = self.page_state(text)["page"]
        self.assertEqual(digest, hashlib.sha256(self.page.read_bytes()).hexdigest())
        return service, self.open_stream(service, digest if served else None)

    def open_stream(self, service, digest):
        stream = EventStream(service.port, self.path(tail="/events" + (f"?page={digest}" if digest else "")))
        self.addCleanup(stream.close)
        self.assertEqual(stream.status, 200)
        time.sleep(0.6)
        return stream

    def rebuild_page(self):
        self.page.write_bytes(self.page.read_bytes() + b"\n<!-- rebuilt -->\n")

    def compass(self, *args):
        done = self.run_compass(*args)
        try:
            out, err = done.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            done.kill()
            done.communicate()
            raise
        self.assertEqual(done.returncode, 0, (out, err))

    def start_send(self):
        note = make_note("n1", messages=[make_message("human", "asked", 1)])
        self.write_notes(self.rid, [note], index=PAGE_INDEX, file=PAGE_REL)
        self.write_send(self.rid, 1, index=PAGE_INDEX, file=PAGE_REL)
        self.send_taken_path(self.rid, 1).touch()

    def test_a_rebuild_while_compass_works_reaches_the_page_only_at_done_and_in_place_of_it(self):
        """Adversarial where: the page reloads in the middle of Compass's work,
        or the done status reaches the stale page before the reload, so that
        page plays the tour and claims its round."""
        self.start_send()
        _, stream = self.open_page()
        self.compass("--progress", self.rid, "working", "Answering")
        self.assertIsNotNone(stream.wait_for(lambda m: m.get("type") == "status", ARRIVE_SECONDS))
        self.rebuild_page()
        self.compass("--reply", self.rid, "n1", "the answer")
        self.assertIsNotNone(stream.wait_for(lambda m: m.get("type") == "replies", ARRIVE_SECONDS),
                             "a reply written while Compass works did not reach the page")
        self.assertIsNone(stream.wait_for(lambda m: m.get("type") == "page-changed", QUIET_SECONDS),
                          "the page was told to reload while Compass still works")
        self.compass("--progress", self.rid, "done", "Ready")
        seen = []
        got = stream.wait_for(lambda m: seen.append(m) or m.get("type") == "page-changed", ARRIVE_SECONDS)
        self.assertIsNotNone(got, "the rebuilt page never reached the open page")
        self.assertFalse([m for m in seen if m.get("type") == "status" and m["status"].get("state") == "done"],
                         "the done status reached the stale page before the reload")
        self.assertIsNone(stream.wait_for(lambda m: True, 0.8), "the stream went on after page-changed")

    def test_an_unchanged_page_gets_its_done_status_and_no_reload(self):
        """Adversarial where: every done tells the page to reload, so a round
        that changed no page reloads the page and loses where the human was."""
        self.start_send()
        _, stream = self.open_page()
        self.compass("--progress", self.rid, "done", "Ready")
        seen = []
        done = stream.wait_for(lambda m: seen.append(m) or (m.get("type") == "status"
                                                            and m["status"].get("state") == "done"), ARRIVE_SECONDS)
        self.assertIsNotNone(done, "the done status did not reach the page")
        self.assertFalse([m for m in seen if m.get("type") == "page-changed"])

    def test_a_rebuild_with_no_send_reaches_the_page_at_once(self):
        """Adversarial where: only a send round lets the page learn of a
        rebuild, so a page rebuilt between rounds stays stale."""
        _, stream = self.open_page()
        self.rebuild_page()
        self.assertIsNotNone(stream.wait_for(lambda m: m.get("type") == "page-changed", ARRIVE_SECONDS))

    def test_a_stream_of_an_older_page_learns_of_a_page_rebuilt_since_another_tab_opened(self):
        """Adversarial where: the page each stream compares with is the one
        the newest load was served, so a tab opened before a rebuild compares
        the rebuilt file with itself and is never told."""
        service, _ = self.open_page()
        old_digest = hashlib.sha256(self.page.read_bytes()).hexdigest()
        self.rebuild_page()
        status, _, text = self.get_page(service)
        self.assertEqual(status, 200)
        self.assertNotEqual(self.page_state(text)["page"], old_digest)
        older = self.open_stream(service, old_digest)
        self.assertIsNotNone(older.wait_for(lambda m: m.get("type") == "page-changed", ARRIVE_SECONDS))

    def test_a_stream_that_names_no_page_is_never_told_to_reload(self):
        """Adversarial where: a stream with no page hash compares the file
        with nothing and tells the page to reload on every poll."""
        _, stream = self.open_page(served=False)
        self.rebuild_page()
        self.assertIsNone(stream.wait_for(lambda m: m.get("type") == "page-changed", QUIET_SECONDS))
