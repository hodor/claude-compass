"""Tests for the run lock of `looplib` as an exclusive OS lock.

`acquire_lock(lock_path, timeout_s, now=None)` takes a non-blocking exclusive
OS lock on one byte of the lock file, writes the holder's pid and start time
at offset 0 and keeps the open handle in a registry. `release_lock` unlocks
and closes that handle and leaves the file on disk. `is_stale` reports whether
any process holds the OS lock, so only a dead process frees the lock and a
live process that hangs keeps it past its timeout. `recover` treats a free
lock file as no live run and never removes the file.

Adversarial themes: a live child that holds the lock while its recorded start
is ancient, a killed holder that leaves the file behind, a second acquire in
the same process, readers of the pid and start time while the lock is held,
four processes contending for one lock, and recovery around a free or a held
lock file.
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

CLI_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, CLI_DIR)

import looplib  # noqa: E402
import runtmp  # noqa: E402

TIMEOUT_S = 91
ANCIENT = 1000.0
FREE_LOCK = '{"pid": 1, "started": 1000.0}'

HOLDER = r"""
import sys
import time

sys.path.insert(0, sys.argv[1])
import looplib

looplib.acquire_lock(sys.argv[2], 91, now=float(sys.argv[4]))
with open(sys.argv[3], "w", encoding="utf-8") as ready:
    ready.write("ready")
while True:
    time.sleep(0.1)
"""


def stop_holder(proc):
    if proc.poll() is None:
        proc.kill()
    proc.communicate()


class LockCase(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.base, True)
        self.loop_dir = self.base / "loop"
        self.loop_dir.mkdir()
        self.lock = self.base / "tmp" / "loops" / "LOOP-001.lock"
        self.addCleanup(looplib.release_lock, self.lock)
        self.definition = {"timeout_s": TIMEOUT_S, "max_budget_usd": 2.5}

    def crash_left_state(self):
        looplib.write_state(
            self.loop_dir, {"state": "actuating", "run_id": "RUN-OLD"}
        )

    def start_holder(self, lock=None, started=ANCIENT):
        """A live child that takes `lock` and never releases it."""
        lock = self.lock if lock is None else lock
        ready = self.base / "holder.ready"
        script = self.base / "holder.py"
        script.write_text(HOLDER, encoding="utf-8")
        proc = subprocess.Popen(
            [sys.executable, str(script), CLI_DIR, str(lock), str(ready), str(started)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.addCleanup(stop_holder, proc)
        deadline = time.time() + 30
        while time.time() < deadline:
            if ready.exists():
                return proc
            if proc.poll() is not None:
                _out, err = proc.communicate()
                self.fail(f"holder exited before taking the lock: {err}")
            time.sleep(0.02)
        self.fail("holder did not take the lock")

class AcquireReleaseTests(LockCase):
    def test_acquire_creates_the_file_and_records_pid_and_start(self):
        """Adversarial where: acquire leaves no readable pid or start time, or
        fails when the lock file's parent folder does not exist yet, so
        diagnosis of who holds the lock is impossible."""
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT)
        data = json.loads(self.lock.read_text(encoding="utf-8"))
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual(data["started"], ANCIENT)

    def test_second_acquire_in_the_same_process_raises(self):
        """Adversarial where: two handles in one process both take the lock,
        so a runner and a command in the same process run at once."""
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT)
        with self.assertRaises(looplib.LockHeld):
            looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT + 1)
        self.assertEqual(
            json.loads(self.lock.read_text(encoding="utf-8"))["started"], ANCIENT
        )

    def test_release_keeps_the_file_and_allows_the_next_acquire(self):
        """Adversarial where: release removes the lock file, or leaves the OS
        lock in place so the next run is refused forever."""
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT)
        looplib.release_lock(self.lock)
        self.assertTrue(self.lock.exists(), "the lock file must stay on disk")
        self.assertTrue(looplib.is_stale(self.lock, TIMEOUT_S))
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT + 5)
        self.assertEqual(
            json.loads(self.lock.read_text(encoding="utf-8"))["started"], ANCIENT + 5
        )

    def test_release_of_a_path_this_process_does_not_hold_is_a_no_op(self):
        """Adversarial where: releasing a path this process never took raises,
        breaking a command's cleanup after a refusal."""
        looplib.release_lock(self.lock)
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT)
        looplib.release_lock(self.lock)
        looplib.release_lock(self.lock)


class StalenessTests(LockCase):
    def test_a_held_lock_is_not_stale_however_ancient_its_start(self):
        """Adversarial where: a recorded start far in the past makes a live
        lock look abandoned and a second runner takes it."""
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT)
        self.assertFalse(looplib.is_stale(self.lock, TIMEOUT_S))
        self.assertFalse(looplib.is_stale(self.lock, TIMEOUT_S, now=ANCIENT + 10**9))
        self.assertFalse(looplib.is_stale(self.lock, 0.001))

    def test_a_free_file_and_an_absent_file_are_stale(self):
        """Adversarial where: a lock file left by a dead process is never
        freed, or a missing lock file is never recognised as free."""
        self.assertFalse(self.lock.exists())
        self.assertTrue(looplib.is_stale(self.lock, TIMEOUT_S))
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(FREE_LOCK, encoding="utf-8")
        self.assertTrue(looplib.is_stale(self.lock, TIMEOUT_S))

    def test_nonsense_content_does_not_crash_the_probe(self):
        """Adversarial where: a lock file cut short or holding non-JSON makes
        the staleness probe raise, so recovery cannot run."""
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        for raw in (b"", b"\x00\xffnot json", b"[1, 2]"):
            with self.subTest(raw=raw):
                self.lock.write_bytes(raw)
                self.assertTrue(looplib.is_stale(self.lock, TIMEOUT_S))


class LiveChildTests(LockCase):
    def test_live_child_refuses_acquire_and_reads_its_pid_and_start(self):
        """Adversarial where: a child process that holds the lock is not
        detected, another process cannot read the pid and start time it wrote,
        or an ancient start frees the lock under a live holder."""
        proc = self.start_holder()
        data = json.loads(self.lock.read_text(encoding="utf-8"))
        self.assertEqual(data["pid"], proc.pid)
        self.assertEqual(data["started"], ANCIENT)
        self.assertFalse(looplib.is_stale(self.lock, TIMEOUT_S))
        self.assertFalse(looplib.is_stale(self.lock, TIMEOUT_S, now=ANCIENT + 10**9))
        with self.assertRaises(looplib.LockHeld):
            looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT + 10**9)

    def test_killing_the_holder_frees_the_lock(self):
        """Adversarial where: a killed process leaves the OS lock behind, so
        the loop is locked out for good, or leaves the lock file in a state
        the next acquirer cannot reuse."""
        proc = self.start_holder()
        with self.assertRaises(looplib.LockHeld):
            looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT)
        proc.kill()
        proc.wait()
        deadline = time.time() + 30
        while time.time() < deadline and not looplib.is_stale(self.lock, TIMEOUT_S):
            time.sleep(0.02)
        self.assertTrue(looplib.is_stale(self.lock, TIMEOUT_S))
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT + 5)
        data = json.loads(self.lock.read_text(encoding="utf-8"))
        self.assertEqual(data["pid"], os.getpid())
        self.assertEqual(data["started"], ANCIENT + 5)


class RecoverTests(LockCase):
    def test_recover_frees_a_crashed_state_with_a_free_lock_file(self):
        """Adversarial where: a working state with a lock file nobody holds is
        refused as if a run were live, the ledger reason names no lock, or
        recovery deletes the lock file."""
        self.crash_left_state()
        self.lock.parent.mkdir(parents=True, exist_ok=True)
        self.lock.write_text(FREE_LOCK, encoding="utf-8")
        self.assertTrue(looplib.recover(self.loop_dir, self.lock, self.definition))
        self.assertEqual(looplib.read_state(self.loop_dir)["state"], "idle")
        self.assertTrue(self.lock.exists(), "recovery must not remove the lock file")
        rows, _skipped = looplib.read_ledger(self.loop_dir)
        moves = [
            r for r in rows
            if r.get("type") == "transition" and r.get("event") == "crash-recovered"
        ]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["reason"], "stale run lock")
        looplib.acquire_lock(self.lock, TIMEOUT_S, now=ANCIENT + 5)

    def test_recover_with_an_absent_lock_file_names_no_run_lock(self):
        """Adversarial where: recovery cannot tell an absent lock from a free
        one in the ledger, or refuses a loop with no lock file at all."""
        self.crash_left_state()
        self.assertTrue(looplib.recover(self.loop_dir, self.lock, self.definition))
        rows, _skipped = looplib.read_ledger(self.loop_dir)
        moves = [
            r for r in rows
            if r.get("type") == "transition" and r.get("event") == "crash-recovered"
        ]
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0]["reason"], "no run lock")

    def test_recover_refuses_a_lock_held_by_a_live_child(self):
        """Adversarial where: recovery steals the state from a run in another
        process that is still going, or half applies before refusing."""
        self.crash_left_state()
        self.start_holder()
        before = (self.loop_dir / "state.json").read_bytes()
        with self.assertRaises(looplib.LockHeld):
            looplib.recover(self.loop_dir, self.lock, self.definition)
        self.assertEqual((self.loop_dir / "state.json").read_bytes(), before)
        self.assertFalse((self.loop_dir / "ledger.jsonl").exists())


CONTENDER = r"""
import json
import os
import sys
import time

sys.path.insert(0, sys.argv[1])
import looplib

lock, marker, rounds = sys.argv[2], sys.argv[3], int(sys.argv[4])
acquired = violations = 0
errors = []
for _ in range(rounds):
    try:
        looplib.acquire_lock(lock, 91)
    except looplib.LockHeld:
        time.sleep(0.002)
        continue
    except Exception as exc:
        errors.append(repr(exc))
        continue
    acquired += 1
    try:
        fd = os.open(marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        violations += 1
    else:
        time.sleep(0.003)
        os.remove(marker)
    try:
        looplib.release_lock(lock)
    except Exception as exc:
        errors.append(repr(exc))
print(json.dumps({"acquired": acquired, "violations": violations, "errors": errors}))
"""


class ContentionTests(unittest.TestCase):
    def test_four_processes_never_share_the_lock_in_three_consecutive_runs(self):
        """Adversarial where: two processes hold the lock at once, a refusal
        raises an unexpected error, or a release leaves the OS lock in place.
        Four processes contend for one lock through three consecutive runs of
        sixty rounds each."""
        base = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, base, True)
        lock = base / "LOOP-001.lock"
        marker = base / "inside.marker"
        script = base / "contender.py"
        script.write_text(CONTENDER, encoding="utf-8")
        for run in range(3):
            with self.subTest(run=run):
                procs = [
                    subprocess.Popen(
                        [
                            sys.executable,
                            str(script),
                            CLI_DIR,
                            str(lock),
                            str(marker),
                            "60",
                        ],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                    )
                    for _ in range(4)
                ]
                self.addCleanup(runtmp.end_trees, *procs)
                results = []
                for proc in procs:
                    out, err = proc.communicate(timeout=120)
                    self.assertEqual(proc.returncode, 0, err)
                    results.append(json.loads(out))
                self.assertEqual([r["errors"] for r in results], [[]] * 4)
                self.assertEqual(sum(r["violations"] for r in results), 0)
                self.assertGreater(sum(r["acquired"] for r in results), 0)
                self.assertFalse(marker.exists())
        self.assertEqual(
            sorted(p.name for p in base.iterdir() if p.name.startswith("LOOP-001")),
            ["LOOP-001.lock"],
        )
        self.assertTrue(looplib.is_stale(lock, TIMEOUT_S))


if __name__ == "__main__":
    unittest.main()
