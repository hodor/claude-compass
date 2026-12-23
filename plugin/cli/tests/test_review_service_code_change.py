"""Tests for a review service that notices its own code changed and restarts.

What they pin.

    list_code_files()          the files whose change makes a running service
                               stale: `reviewserve.py`, `reviewlib.py`,
                               `reviewloop.py`, `reviewindex.py`,
                               `dirwatch.py`, `launchguard.py`, `proctree.py`, the review
                               surfaces `web.py`, `obsidian.py` and `vscode.py`,
                               and the three layer files the pages are built from.
    read_code_signature(paths) a digest of the contents of `paths`; it differs
                               after a content change, a file that appears and a
                               file that goes, and is the same for the same bytes.
    Service.watch_code(paths, interval, restart, baseline)
                               starts a thread that calls `restart()` once when
                               `paths` differ from `baseline`, and only while no
                               ordinary request is in flight (streams and the
                               bar's `live` poll do not count). A change that
                               leaves a Python file with a syntax error restarts
                               nothing; the next change that fixes it does.
    Service.respawn()          when the service still runs and the new code
                               imports, stops it so its port is free, then
                               starts `compass review --serve --port <port>`
                               in the project; the secret in `serve.json` stays,
                               so open pages keep working.
    run_foreground             watches `list_code_files()` from the signature
                               taken when the module loaded; `Service.start()`
                               watches nothing.

Adversarial themes: a restart for a file that did not change, a restart in the
middle of a request, a broken edit that takes the service down for good, a
service that restarts again and again for one change, a restart that changes
the secret or leaves the port held, and a watcher in every test's service.
"""

import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewserve  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests.test_review_serve import free_start_port, http_request, stop_service  # noqa: E402


def wait_for(condition, seconds=10.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.02)
    return condition()


class Project(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.vault = self.base / ".compass"
        self.vault.mkdir()
        self.code = self.base / "code.js"
        self.code.write_text("one\n", encoding="utf-8")

    def start_service(self, **kw):
        service = reviewserve.Service(self.vault, port=free_start_port(1), idle_seconds=None, **kw)
        service.start()
        self.addCleanup(stop_service, service)
        return service


class Signature(Project):
    def test_the_signature_follows_the_contents(self):
        """Adversarial where: the signature is of the file names, so an edit is
        not seen, or of the time, so a touch that keeps the bytes restarts."""
        first = reviewserve.read_code_signature([self.code])
        self.assertEqual(first, reviewserve.read_code_signature([self.code]))
        stamp = self.code.stat().st_mtime + 100
        os.utime(self.code, (stamp, stamp))
        self.assertEqual(first, reviewserve.read_code_signature([self.code]))
        self.code.write_text("two\n", encoding="utf-8")
        self.assertNotEqual(first, reviewserve.read_code_signature([self.code]))

    def test_a_file_that_appears_or_goes_changes_the_signature_without_an_error(self):
        """Adversarial where: a missing file raises in the watcher thread, so
        watching ends silently."""
        missing = self.base / "later.js"
        before = reviewserve.read_code_signature([self.code, missing])
        missing.write_text("x", encoding="utf-8")
        appeared = reviewserve.read_code_signature([self.code, missing])
        self.assertNotEqual(before, appeared)
        missing.unlink()
        self.assertEqual(before, reviewserve.read_code_signature([self.code, missing]))

    def test_content_moved_between_two_files_changes_the_signature(self):
        """Adversarial where: the digest is of the joined bytes, so moving text
        from one file to the next is not seen."""
        other = self.base / "other.js"
        self.code.write_text("ab", encoding="utf-8")
        other.write_text("c", encoding="utf-8")
        first = reviewserve.read_code_signature([self.code, other])
        self.code.write_text("a", encoding="utf-8")
        other.write_text("bc", encoding="utf-8")
        self.assertNotEqual(first, reviewserve.read_code_signature([self.code, other]))

    def test_the_watched_files_are_the_service_its_modules_and_its_layer(self):
        """Adversarial where: the list misses a module the service imports or a
        file the pages are built from, so a fix there is not picked up, or names
        a file that is not there."""
        names = {path.name for path in reviewserve.list_code_files()}
        self.assertEqual(names, {"reviewserve.py", "reviewlib.py", "reviewloop.py", "reviewindex.py", "dirwatch.py",
                                 "reviewfiles.py",
                                 "launchguard.py", "proctree.py", "web.py",
                                 "obsidian.py", "vscode.py", "machine.js", "notes.js", "index.js", "character.js"})
        for path in reviewserve.list_code_files():
            self.assertTrue(path.is_file(), path)
        self.assertIn(Path(reviewserve.__file__).resolve(), [p.resolve() for p in reviewserve.list_code_files()])
        self.assertIn(Path(web.__file__).resolve(), [p.resolve() for p in reviewserve.list_code_files()])


class Watching(Project):
    def watch(self, service, paths=None, **kw):
        restarts = []
        service.watch_code(paths or [self.code], interval=0.02, restart=lambda: restarts.append(time.monotonic()), **kw)
        return restarts

    def test_a_changed_file_restarts_once(self):
        """Adversarial where: nothing notices, or the watcher restarts on every
        tick after the first change."""
        service = self.start_service()
        restarts = self.watch(service)
        time.sleep(0.2)
        self.assertEqual(restarts, [], "a restart with no change")
        self.code.write_text("two\n", encoding="utf-8")
        self.assertTrue(wait_for(lambda: restarts))
        time.sleep(0.3)
        self.assertEqual(len(restarts), 1)

    def test_a_file_caught_part_saved_restarts_once_when_it_is_whole(self):
        """Adversarial where: the watcher reads a file between its truncation
        and its write, restarts onto the empty file, then restarts again."""
        service = self.start_service()
        restarts = []
        service.watch_code([self.code], interval=0.02, restart=lambda: restarts.append(self.code.read_bytes()))
        with open(self.code, "wb") as saving:
            time.sleep(0.05)
            saving.write(b"two\n")
        self.assertTrue(wait_for(lambda: restarts))
        time.sleep(0.5)
        self.assertEqual(restarts, [b"two\n"])

    def test_a_change_made_while_a_request_is_in_flight_waits_for_it(self):
        """Adversarial where: the restart cuts a request off in the middle of
        its answer."""
        service = self.start_service()
        restarts = self.watch(service)
        with service.count_request():
            self.code.write_text("two\n", encoding="utf-8")
            time.sleep(0.4)
            self.assertEqual(restarts, [], "restarted with a request in flight")
        self.assertTrue(wait_for(lambda: restarts))

    def test_a_request_the_handler_is_answering_counts_as_in_flight(self):
        """Adversarial where: the handler never marks a request, so the check
        for requests in flight is always clear."""
        service = self.start_service()
        seen = []
        real = reviewserve.ping_proof

        def record_secret(secret, nonce):
            seen.append(service.requests)
            return real(secret, nonce)

        with mock.patch.object(reviewserve, "ping_proof", record_secret):
            status, _, _ = http_request(service.port, "GET", "/ping?nonce=" + "a" * 32)
        self.assertEqual(status, 200)
        self.assertEqual(seen, [1])
        self.assertTrue(wait_for(lambda: service.requests == 0))

    def test_a_request_that_fails_still_ends_its_flight(self):
        """Adversarial where: a refused request leaves the count raised, so a
        restart never comes."""
        service = self.start_service()
        status, _, _ = http_request(service.port, "GET", "/nowhere")
        self.assertEqual(status, 404)
        self.assertTrue(wait_for(lambda: service.requests == 0))

    def test_a_broken_python_file_restarts_nothing_until_it_is_fixed(self):
        """Adversarial where: a half-saved edit restarts the service into a
        process that cannot start, and no page has a service any more."""
        module = self.base / "edited.py"
        module.write_text("x = 1\n", encoding="utf-8")
        service = self.start_service()
        restarts = self.watch(service, [module])
        module.write_text("def broken(:\n", encoding="utf-8")
        time.sleep(0.4)
        self.assertEqual(restarts, [])
        module.write_text("x = 2\n", encoding="utf-8")
        self.assertTrue(wait_for(lambda: restarts))

    def test_a_script_file_is_not_compiled_as_python(self):
        """Adversarial where: the syntax check runs on every watched file, so a
        layer file that is not Python never restarts the service."""
        service = self.start_service()
        restarts = self.watch(service)
        self.code.write_text("function f( {\n", encoding="utf-8")
        self.assertTrue(wait_for(lambda: restarts))

    def test_a_watcher_ends_when_the_service_stops(self):
        """Adversarial where: the thread outlives the service and restarts a
        process nobody asked for."""
        service = self.start_service()
        restarts = self.watch(service)
        service.stop()
        self.code.write_text("two\n", encoding="utf-8")
        time.sleep(0.4)
        self.assertEqual(restarts, [])

    def test_a_service_started_without_a_watch_has_none(self):
        """Adversarial where: every service, including the one each test starts,
        watches the code and respawns a process."""
        service = self.start_service()
        self.assertIsNone(service.code_watch)

    def test_a_restart_that_raises_does_not_end_the_service(self):
        """Adversarial where: an exception in the restart ends the watcher
        thread loudly and the service is half stopped."""
        service = self.start_service()

        def fail():
            raise OSError("cannot start")

        service.watch_code([self.code], interval=0.02, restart=fail)
        self.code.write_text("two\n", encoding="utf-8")
        time.sleep(0.4)
        status, _, _ = http_request(service.port, "GET", "/ping")
        self.assertEqual(status, 200)


class Respawn(Project):
    def test_respawn_frees_the_port_then_starts_the_service_again_on_it(self):
        """Adversarial where: the new process starts while the old one still
        holds the port, so it takes another port and every open page is lost;
        or the argument list drops the port."""
        service = self.start_service()
        port, secret = service.port, service.secret
        seen = {}

        def spawn(argv, cwd=None, env=None):
            seen["argv"] = argv
            seen["cwd"] = cwd
            probe = socket.socket()
            try:
                probe.bind((reviewserve.HOST, port))
                seen["free"] = True
            except OSError:
                seen["free"] = False
            finally:
                probe.close()

        with mock.patch.object(reviewserve, "spawn_service", spawn):
            service.respawn()
        self.assertTrue(seen["free"], "the port was still held when the new service started")
        self.assertEqual(seen["argv"][:2], [sys.executable, str(reviewserve.COMPASS_SCRIPT)])
        self.assertEqual(seen["argv"][2:], ["review", "--serve", "--port", str(port)])
        self.assertEqual(Path(seen["cwd"]), self.base)
        self.assertTrue(service.stopped)
        self.assertEqual(json.loads(reviewserve.info_path(self.vault).read_text(encoding="utf-8"))["secret"], secret)

    def test_the_new_service_binds_the_same_port_with_the_same_secret(self):
        """Adversarial where: the secret changes with the process, so every
        open page's token stops working."""
        service = self.start_service()
        port, secret = service.port, service.secret
        with mock.patch.object(reviewserve, "spawn_service", lambda *a, **k: None):
            service.respawn()
        again = reviewserve.Service(self.vault, port=port, idle_seconds=None)
        again.start()
        self.addCleanup(again.stop)
        self.assertEqual((again.port, again.secret), (port, secret))
        self.assertEqual(reviewserve.token_for(again.secret, "r1"), reviewserve.token_for(secret, "r1"))

    def test_respawn_twice_starts_one_process(self):
        """Adversarial where: two watcher ticks in a row start two services."""
        service = self.start_service()
        spawned = []
        with mock.patch.object(reviewserve, "spawn_service", lambda *a, **k: spawned.append(a)):
            service.respawn()
            service.respawn()
        self.assertEqual(len(spawned), 1)

    def test_a_watch_ends_in_a_respawn_by_default(self):
        """Adversarial where: the default restart is a stub that only stops the
        service."""
        service = self.start_service()
        spawned = []
        with mock.patch.object(reviewserve, "spawn_service", lambda *a, **k: spawned.append(a)):
            service.watch_code([self.code], interval=0.02)
            self.code.write_text("two\n", encoding="utf-8")
            self.assertTrue(wait_for(lambda: spawned))
        self.assertTrue(wait_for(lambda: service.stopped))


class Refusals(Project):
    def test_a_stopped_service_does_not_respawn(self):
        """Adversarial where: a stop that lands while the watcher decides to
        restart is undone by a new service."""
        service = self.start_service()
        service.stop()
        spawned = []
        with mock.patch.object(reviewserve, "spawn_service", lambda *a, **k: spawned.append(a)):
            service.respawn()
        self.assertEqual(spawned, [])

    def test_code_that_does_not_import_keeps_the_running_service(self):
        """Adversarial where: an error at import time, which compiles, takes the
        port down and no new service starts."""
        service = self.start_service()
        spawned = []
        with mock.patch.object(reviewserve, "imports_cleanly", lambda: False), \
                mock.patch.object(reviewserve, "spawn_service", lambda *a, **k: spawned.append(a)):
            service.respawn()
        self.assertEqual(spawned, [])
        self.assertFalse(service.stopped)
        self.assertEqual(http_request(service.port, "GET", "/ping")[0], 200)

    def test_the_module_on_disk_imports_cleanly(self):
        """Adversarial where: the import check always fails, so no service ever
        restarts."""
        self.assertTrue(reviewserve.imports_cleanly())

    def test_the_baseline_given_to_the_watch_is_the_one_compared(self):
        """Adversarial where: the watch takes its own baseline when one is
        given, so a file edited before the watch started is never seen."""
        service = self.start_service()
        old = reviewserve.read_code_signature([self.code])
        self.code.write_text("two\n", encoding="utf-8")
        restarts = []
        service.watch_code([self.code], interval=0.02, restart=lambda: restarts.append(1), baseline=old)
        self.assertTrue(wait_for(lambda: restarts))


class Wiring(Project):
    def test_the_foreground_service_watches_the_code_files(self):
        """Adversarial where: the command-line service, the one pages talk to,
        never watches anything."""
        calls = []
        baselines = []

        def record_watch(service, paths, **kw):
            calls.append(list(paths))
            baselines.append(kw.get("baseline"))

        with mock.patch.object(reviewserve.Service, "watch_code", record_watch), \
                mock.patch.object(reviewserve.Service, "serve_forever", lambda self: self.stop()), \
                mock.patch.object(reviewserve, "announce", lambda *a: None):
            reviewserve.run_foreground(self.vault, free_start_port(1))
        self.assertEqual(calls, [reviewserve.list_code_files()])
        self.assertEqual(baselines, [reviewserve.LOADED_SIGNATURE])


if __name__ == "__main__":
    unittest.main()
