"""A thousand open reviews with a thousand bars and a thousand pages connected.

One service in its own process holds `REVIEWS` reviews that wait on the human.
One thread of raw sockets keeps the request a bar holds open and the event
stream a page holds open for each of them. The test reports the memory of the
service, what it spends while nothing changes, and the time from a change of a
file to the bytes that tell of it.

Run it alone with `pytest -m load -s`.
"""

import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import reviewlib  # noqa: E402
import reviewserve  # noqa: E402
from tests.test_review_serve import free_start_port, http_request  # noqa: E402

psutil = pytest.importorskip("psutil")

pytestmark = pytest.mark.load

CLI = Path(__file__).resolve().parents[1]
REVIEWS = int(os.environ.get("COMPASS_LOAD_REVIEWS", "1000"))
IDLE_WINDOW = float(os.environ.get("COMPASS_LOAD_WINDOW", "60"))


def rid_of(number):
    return f"20260101T000000-{number:06d}"


class ThousandReviews(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.vault = Path(folder.name) / ".compass"
        self.reviews = reviewlib.review_dir(self.vault)
        self.reviews.mkdir(parents=True)
        (self.vault / "specs").mkdir()
        for number in range(REVIEWS):
            self.add_review(number)
        self.port = free_start_port(1)
        code = (f"import sys; sys.path.insert(0, {str(CLI)!r}); import reviewserve; "
                f"sys.exit(reviewserve.run_foreground({str(self.vault)!r}, {self.port}))")
        began = time.monotonic()
        process = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.DEVNULL,
                                   env={**os.environ, "COMPASS_NO_LAUNCH": "1"})
        self.addCleanup(process.wait, 30)
        self.addCleanup(process.kill)
        self.service = psutil.Process(process.pid)
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            info = reviewserve.read_info(self.vault)
            if info is not None and reviewserve.probe_service(info):
                break
            time.sleep(0.02)
        self.first_answer = (time.monotonic() - began) * 1000
        self.secret = info["secret"]
        self.port = info["port"]
        newest = rid_of(REVIEWS - 1)
        address = f"/r/{newest}/{reviewserve.token_for(self.secret, newest)}"
        while f'data-count="{REVIEWS - 1}"'.encode() not in http_request(self.port, "GET", address)[2]:
            time.sleep(0.1)
        print(f"first answer {self.first_answer:.0f} ms after the start, "
              f"whole waiting list {(time.monotonic() - began) * 1000:.0f} ms")
        self.sockets = []
        self.addCleanup(lambda: [held.close() for held in self.sockets])

    def add_review(self, number):
        (self.vault / "specs" / f"p{number:06d}.html").write_text("<html><body><p>x</p></body></html>",
                                                                  encoding="utf-8")
        body = {"id": rid_of(number), "surface": "web", "file": f"specs/p{number:06d}.html",
                "title": f"Review {number}", "revisable": True}
        (self.reviews / f"{rid_of(number)}.request.json").write_text(json.dumps(body), encoding="utf-8")

    def open_socket(self, path):
        held = socket.create_connection(("127.0.0.1", self.port), timeout=60)
        held.sendall(f"GET {path} HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n\r\n".encode("ascii"))
        self.sockets.append(held)
        return held

    def read_until(self, held, wanted):
        data = b""
        while wanted not in data:
            more = held.recv(65536)
            if not more:
                self.fail(f"the service closed the stream after {data[:300]!r}")
            data += more
        return data

    def measure(self, label):
        time.sleep(3)
        before, switches = self.service.cpu_times(), self.service.num_ctx_switches()
        time.sleep(IDLE_WINDOW)
        after, later = self.service.cpu_times(), self.service.num_ctx_switches()
        memory = self.service.memory_info()
        found = {"cpu_seconds_per_minute": round((after.user + after.system - before.user - before.system)
                                                 * 60 / IDLE_WINDOW, 3),
                 "switches_per_second": round((sum(later) - sum(switches)) / IDLE_WINDOW, 2),
                 "working_set_mb": round(memory.rss / 1e6, 1),
                 "private_mb": round(getattr(memory, "private", memory.rss) / 1e6, 1),
                 "threads": self.service.num_threads()}
        print(label, json.dumps(found))
        return found

    def test_a_thousand_reviews_cost_nothing_while_idle_and_tell_of_a_change_at_once(self):
        alone = self.measure("no client")
        began = time.monotonic()
        streams, bars = [], []
        for number in range(REVIEWS):
            rid = rid_of(number)
            address = f"/r/{rid}/{reviewserve.token_for(self.secret, rid)}"
            status, _, page = http_request(self.port, "GET", address)
            self.assertEqual(status, 200)
            drawn = re.search(rb'data-seen="(\d+)" data-at="([0-9a-f]+)"', page)
            bars.append(self.open_socket(f"{address}/live?page=load{number:08d}&seen={int(drawn[1])}"
                                         f"&at={drawn[2].decode()}"))
            document = self.vault / "specs" / f"p{number:06d}.html"
            served = reviewserve.hashlib.sha256(document.read_bytes()).hexdigest()
            stream = self.open_socket(f"/r/{rid}/0/{reviewserve.token_for(self.secret, rid)}/events?page={served}")
            self.read_until(stream, b"\r\n\r\n")
            streams.append(stream)
        print(f"connected {REVIEWS} bars and {REVIEWS} pages in {time.monotonic() - began:.1f} s, "
              f"one bar page {len(page)} bytes")
        loaded = self.measure("loaded")
        print(f"memory per review {(loaded['private_mb'] - alone['private_mb']) * 1000 / REVIEWS:.1f} KB")
        latencies = []
        for turn in range(5):
            number = 100 * turn + 7
            wanted = f"round-{turn}"
            began = time.monotonic()
            reviewlib.notes_path(self.reviews / f"{rid_of(number)}.request.json", 0).write_text(
                json.dumps({"notes": [], "status": {"state": wanted}}), encoding="utf-8")
            self.read_until(streams[number], wanted.encode())
            latencies.append((time.monotonic() - began) * 1000)
        print("file change to its page, ms:", [round(value, 1) for value in latencies])
        began = time.monotonic()
        self.add_review(REVIEWS)
        self.read_until(bars[0], b'"waiting"')
        first = (time.monotonic() - began) * 1000
        for bar in bars[1:]:
            self.read_until(bar, b'"waiting"')
        print(f"new review to the first bar {first:.1f} ms, to all {REVIEWS} bars "
              f"{(time.monotonic() - began) * 1000:.1f} ms")
        self.assertLess(loaded["cpu_seconds_per_minute"], 0.5)
        self.assertLess(sorted(latencies)[2], 100)


if __name__ == "__main__":
    unittest.main()
