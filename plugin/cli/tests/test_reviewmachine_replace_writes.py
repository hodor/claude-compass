"""A save that is under way while a newer copy takes the machine's review service
over: it is stored once and told as saved, or it is not stored and the page gets no
answer, which has it sent again to the new service.

The older service is the build with fault injection, whose writes hang for the time
the file `fault-hang` of their folder holds. Every vault is invented.
"""

import http.client
import json
import time

import pytest

import reviewlib
import reviewmachine
import reviewpost
import reviewserve
from tests.test_review_machine_faults import fault_build  # noqa: F401  (fixture)
from tests.test_review_notes import make_note
from tests.test_review_serve_projects import wait_until
from tests.test_reviewmachine import world  # noqa: F401  (fixture)
from tests.test_reviewmachine_replace import change_record, copies, current, is_served, serve  # noqa: F401
from tests.test_service_writes_parity import start

# Longer than a takeover takes on a loaded computer.
HANG = 20


def make_send(second):
    return {"type": "send", "n": 1, "at": f"2026-01-02T10:00:{second:02}+00:00", "notes": ["n1"]}


def ask(info, rid, message):
    """What the service `info` names answers the page's `message`; None when it ends
    the connection with no answer."""
    connection = http.client.HTTPConnection("127.0.0.1", info["port"], timeout=40)
    headers = {"Content-Type": "application/json", "Origin": f"http://127.0.0.1:{info['port']}"}
    path = f"/r/{rid}/1/{reviewserve.token_for(info['secret'], rid)}/message"
    try:
        connection.request("POST", path, json.dumps(message).encode(), headers)
        reply = connection.getresponse()
        return reply.status, json.loads(reply.read())
    except (http.client.RemoteDisconnected, ConnectionError):
        return None
    finally:
        connection.close()


class Takeover:
    """A project of the older service with a review that has one stored note."""

    def __init__(self, world, old, new):  # noqa: F811
        self.world, self.new = world, new
        self.vault, self.other = world.reviewed("alpha"), world.project("beta")
        self.rid = world.send(self.vault, script=old.script)
        self.review = reviewlib.review_dir(self.vault)
        self.old = reviewserve.read_info(self.vault)
        assert self.ask({"type": "notes", "rev": 1, "notes": [make_note("n1")]})[0] == 200
        # The newer copy goes by the record.
        change_record(world, lambda record: record.update(protocol=record["protocol"] - 1))

    def ask(self, message):
        return ask(self.old, self.rid, message)

    def replace(self):
        """Has the newer copy take over, which serves the project on its port."""
        after = serve(self.world, self.other, self.new)
        assert after["pid"] != self.old["pid"], "the older service serves on"
        assert wait_until(lambda: reviewserve.read_info(self.vault)["pid"] == after["pid"], 10), "not handed over"
        assert is_served(reviewserve.read_info(self.vault))

    def read_sends(self):
        return sorted(json.loads(path.read_text(encoding="utf-8"))["at"]
                      for path in self.review.glob(f"{self.rid}.send.*.json"))


@pytest.fixture
def takeover(world, copies, current, fault_build):  # noqa: F811
    return Takeover(world, copies("faults", fault_build), current)


def test_a_send_that_is_being_written_is_stored_once_and_told_as_saved(takeover):
    """Adversarial where: the older service is ended, or its connection closed, in the
    middle of the write, or the new one writes the same review at that time and takes
    the number of the send."""
    (takeover.review / "fault-hang").write_text(str(HANG * 1000), encoding="utf-8")
    first = start(lambda: takeover.ask(make_send(1)))
    time.sleep(1.5)

    takeover.replace()

    assert reviewpost.is_alive(takeover.old["pid"]), f"the older service ended before its save: {first.result}"
    assert takeover.read_sends() == []
    second = takeover.ask(make_send(2))
    answer = first.join(2 * HANG)
    assert answer is not None and answer[0] == 200 and answer[1]["type"] == "saved", answer
    assert second is not None and second[0] == 200, second
    assert takeover.read_sends() == [make_send(1)["at"], make_send(2)["at"]]
    assert (takeover.review / f"{takeover.rid}.send.2.json").is_file()
    assert wait_until(lambda: not reviewpost.is_alive(takeover.old["pid"]), 5), "the older service stayed"
    assert is_served(reviewserve.read_info(takeover.vault))


def test_a_send_that_has_not_begun_to_write_is_given_up_and_sent_again(takeover):
    """Adversarial where: the older service still writes a send whose page was told to
    ask again, so that it is stored twice, or stays for it."""
    lock = takeover.review / f"{takeover.rid}.notes.1.json.lock"
    lock.touch(exist_ok=False)
    first = start(lambda: takeover.ask(make_send(1)))
    time.sleep(0.5)

    takeover.replace()

    assert first.join() is None, "a send that is not stored was answered"
    lasts = reviewmachine.HANDOVER_SECONDS
    assert wait_until(lambda: not reviewpost.is_alive(takeover.old["pid"]), lasts), "the older service stayed"
    lock.rename(lock.with_name("given-back"))
    time.sleep(1)
    assert takeover.read_sends() == []
    begun = time.monotonic()
    assert takeover.ask(make_send(1))[0] == 200
    assert time.monotonic() - begun < 5, "the older service left a lock behind"
    assert takeover.read_sends() == [make_send(1)["at"]]


def test_a_start_does_not_wait_for_a_service_that_was_stopped_and_still_writes(takeover):
    """Adversarial where: the stopped service is taken for one that is slow to answer,
    so the next start waits for its write, or fails after 30 s."""
    (takeover.review / "fault-hang").write_text(str(HANG * 1000), encoding="utf-8")
    first = start(lambda: takeover.ask(make_send(1)))
    time.sleep(1.5)
    stopped = takeover.world.run(takeover.vault, "--serve", "--stop", "--all", script=takeover.new.script)
    assert stopped.returncode == 0, (stopped.stdout, stopped.stderr)

    takeover.replace()

    assert reviewpost.is_alive(takeover.old["pid"]), "the start waited for the write"
    answer = first.join(2 * HANG)
    assert answer is not None and answer[0] == 200, answer
    assert takeover.read_sends() == [make_send(1)["at"]]
