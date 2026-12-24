"""The port record, `<compass home>/review-ports.json`, shared by the review
service of every project on the machine.

Adversarial themes: services writing at once that overwrite each other's
entries, a reader that meets a half-written file, a lock left by a dead process
that blocks every later write, an entry dropped because its project cannot be
seen, a network path tested on disk, and a port search that runs out of ports
because every one is recorded.
"""

import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

CLI_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI_DIR))

import reviewserve  # noqa: E402

SERVICES = 12

WRITER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import reviewserve
vault, port, rounds, ready, go = sys.argv[2], int(sys.argv[3]), int(sys.argv[4]), Path(sys.argv[5]), Path(sys.argv[6])
ready.write_text("", encoding="utf-8")
while not go.exists():
    time.sleep(0.005)
for _ in range(rounds):
    reviewserve.reserve_port(vault, port)
"""

HOLDER = """
import sys, time
from pathlib import Path
sys.path.insert(0, sys.argv[1])
import reviewserve
with reviewserve.hold_file_lock(Path(sys.argv[2]), 5):
    print("held", flush=True)
    time.sleep(120)
"""


class Record(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        patch = mock.patch.dict(os.environ, {"COMPASS_HOME": str(self.home)})
        patch.start()
        self.addCleanup(patch.stop)
        self.record = reviewserve.ports_path()
        self.assertEqual(self.record.parent, self.home)

    def make_project(self, name):
        vault = self.base / name / ".compass"
        vault.mkdir(parents=True, exist_ok=True)
        return str(vault)

    def seed(self, entries):
        self.record.write_text(json.dumps(entries), encoding="utf-8")

    def read_record(self):
        return json.loads(self.record.read_text(encoding="utf-8"))

    def start_writers(self, rounds):
        """One process per project, each held until all are ready to write."""
        go = self.base / "go"
        processes, ready, expected = [], [], {}
        for number in range(SERVICES):
            vault = self.make_project(f"project{number}")
            expected[vault] = 20000 + number
            ready.append(self.base / f"ready{number}")
            processes.append(subprocess.Popen(
                [sys.executable, "-c", WRITER, str(CLI_DIR), vault, str(20000 + number), str(rounds),
                 str(ready[-1]), str(go)], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, text=True))
            self.addCleanup(self.end, processes[-1])
        deadline = time.monotonic() + 60
        while not all(path.exists() for path in ready):
            self.assertLess(time.monotonic(), deadline, "the writers did not start")
            time.sleep(0.01)
        go.write_text("", encoding="utf-8")
        return processes, expected

    def end(self, process):
        if process.poll() is None:
            process.kill()
        process.communicate()

    def finish(self, processes):
        for process in processes:
            _, errors = process.communicate(timeout=60)
            self.assertEqual(process.returncode, 0, errors)


class Concurrency(Record):
    def test_twelve_services_writing_at_once_all_keep_their_entries(self):
        processes, expected = self.start_writers(rounds=1)
        self.finish(processes)
        self.assertEqual(self.read_record(), expected)

    def test_a_reader_never_meets_a_half_written_record_and_never_loses_an_entry(self):
        kept = {self.make_project(f"kept{number}"): 30000 + number for number in range(200)}
        self.seed(kept)
        processes, expected = self.start_writers(rounds=15)
        reads = 0
        while any(process.poll() is None for process in processes):
            seen = reviewserve.read_reserved_ports()
            self.assertEqual({vault: seen.get(vault) for vault in kept}, kept)
            try:
                text = self.record.read_text(encoding="utf-8")
            except PermissionError:
                continue
            json.loads(text)
            reads += 1
        self.finish(processes)
        self.assertGreater(reads, 0)
        self.assertEqual(self.read_record(), {**kept, **expected})
        self.assertEqual(list(self.home.glob("*.tmp")), [])


class Lock(Record):
    def start_holder(self):
        process = subprocess.Popen(
            [sys.executable, "-c", HOLDER, str(CLI_DIR), str(self.home / reviewserve.PORTS_LOCK_NAME)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        self.addCleanup(self.end, process)
        line = process.stdout.readline().strip()
        if line != "held":
            self.fail("the holder took no lock: " + process.communicate()[1])
        return process

    def test_a_lock_left_by_a_killed_process_is_taken_again(self):
        process = self.start_holder()
        process.kill()
        process.wait(30)
        self.assertTrue((self.home / reviewserve.PORTS_LOCK_NAME).is_file())
        vault = self.make_project("garden")
        reviewserve.reserve_port(vault, 20000)
        self.assertEqual(self.read_record(), {vault: 20000})

    def test_a_lock_held_past_the_timeout_leaves_the_record_as_it_was(self):
        before = {self.make_project("orchard"): 20001}
        self.seed(before)
        self.start_holder()
        with mock.patch.object(reviewserve, "PORTS_LOCK_SECONDS", 0.3):
            started = time.monotonic()
            reviewserve.reserve_port(self.make_project("garden"), 20000)
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(self.read_record(), before)


class Address(Record):
    def test_an_address_is_written_when_the_reader_that_holds_the_file_lets_go(self):
        vault = self.make_project("garden")
        info = {"port": 20000, "pid": 1, "secret": "s" * reviewserve.SECRET_MIN}
        reviewserve.write_info(vault, {**info, "port": 20001})
        replace, refused = os.replace, []

        def refuse_twice(source, target):
            if len(refused) < 2:
                refused.append(target)
                raise PermissionError(13, "open in another program", str(target))
            return replace(source, target)

        with mock.patch.object(reviewserve.os, "replace", refuse_twice):
            reviewserve.write_info(vault, info)
        self.assertEqual(reviewserve.read_info(vault), info)
        self.assertEqual(list(reviewserve.info_path(vault).parent.glob("*.tmp")), [])


class Entries(Record):
    def test_a_project_with_no_service_record_keeps_its_entry_and_its_port(self):
        orchard = self.make_project("orchard")
        self.seed({orchard: 20001})
        self.assertEqual(reviewserve.read_reserved_ports(), {orchard: 20001})
        garden = self.make_project("garden")
        reviewserve.reserve_port(garden, 20000)
        self.assertEqual(self.read_record(), {orchard: 20001, garden: 20000})

    def test_a_deleted_or_moved_project_is_forgotten(self):
        gone = str(self.base / "moved-away" / ".compass")
        self.seed({gone: 20001})
        self.assertEqual(reviewserve.read_reserved_ports(), {})
        garden = self.make_project("garden")
        reviewserve.reserve_port(garden, 20000)
        self.assertEqual(self.read_record(), {garden: 20000})

    def test_a_project_whose_containing_folder_is_missing_too_keeps_its_entry(self):
        away = str(self.base / "unplugged" / "disk" / "project" / ".compass")
        self.seed({away: 20001})
        garden = self.make_project("garden")
        reviewserve.reserve_port(garden, 20000)
        self.assertEqual(self.read_record(), {away: 20001, garden: 20000})

    def test_a_network_project_keeps_its_entry_and_is_never_tested_on_disk(self):
        away = "//nowhere.invalid/share/project/.compass"
        self.seed({away: 20001})
        tested = []
        real_stat = Path.stat

        def stat(path, *args, **kwargs):
            if "nowhere.invalid" in str(path):
                tested.append(str(path))
                raise FileNotFoundError(str(path))
            return real_stat(path, *args, **kwargs)

        garden = self.make_project("garden")
        with mock.patch.object(Path, "stat", stat):
            self.assertEqual(reviewserve.read_reserved_ports(), {away: 20001})
            reviewserve.reserve_port(garden, 20000)
        self.assertEqual(tested, [])
        self.assertEqual(self.read_record(), {away: 20001, garden: 20000})

    def test_a_value_that_is_no_port_is_carried_along_and_reserves_nothing(self):
        orchard = self.make_project("orchard")
        self.seed({orchard: "later"})
        self.assertEqual(reviewserve.read_reserved_ports(), {})
        garden = self.make_project("garden")
        reviewserve.reserve_port(garden, 20000)
        self.assertEqual(self.read_record(), {orchard: "later", garden: 20000})

    def test_a_record_that_is_no_json_object_is_set_aside_whole(self):
        self.record.write_text('{"cut off', encoding="utf-8")
        garden = self.make_project("garden")
        reviewserve.reserve_port(garden, 20000)
        self.assertEqual(self.read_record(), {garden: 20000})
        aside = list(self.home.glob(reviewserve.PORTS_NAME + ".*.unreadable"))
        self.assertEqual([path.read_text(encoding="utf-8") for path in aside], ['{"cut off'])

    def test_a_project_recorded_again_between_its_test_and_the_write_keeps_its_entry(self):
        orchard = str(self.base / "orchard" / ".compass")
        self.seed({orchard: 20001})
        real_lock = reviewserve.hold_file_lock

        def come_back_first(path, seconds):
            self.make_project("orchard")
            reviewserve.write_ports(self.record, {orchard: 20001})
            return real_lock(path, seconds)

        garden = self.make_project("garden")
        with mock.patch.object(reviewserve, "hold_file_lock", come_back_first):
            reviewserve.reserve_port(garden, 20000)
        self.assertEqual(self.read_record(), {orchard: 20001, garden: 20000})


class Search(Record):
    def test_a_start_takes_a_recorded_port_when_every_port_it_searches_is_recorded(self):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            probe.bind(("127.0.0.1", 0))
            first = probe.getsockname()[1]
        self.seed({self.make_project(f"other{number}"): first + number for number in range(3)})
        with mock.patch.dict(os.environ, {reviewserve.PORT_VARIABLE: str(first)}), \
                mock.patch.object(reviewserve, "PORT_TRIES", 3):
            service = reviewserve.Service(Path(self.make_project("garden")), idle_seconds=None)
            service.start()
            self.addCleanup(service.stop)
        self.assertIn(service.port, range(first, first + 3))


if __name__ == "__main__":
    unittest.main()
