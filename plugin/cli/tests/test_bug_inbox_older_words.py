"""Tests that the listing of the inbox prints no words of a person when the
record comes from a Compass that did not mark its crashes.

A record with a `crash` field was made by a crash. One without it is a crash
only when its detail and its signature differ, since `capture-bug` gives a
sentence as both. Adversarial themes: each way in which the two came to differ
in the record of a sentence, and a rule so wide that no crash is listed.

The three ways an older Compass wrote a sentence, from the first to the last:

- plain: both texts as they were typed; a repeat changes neither.
- scrubbed: both with their paths replaced; a repeat changes neither.
- cleaned: both with paths, addresses and credentials replaced; a repeat
  writes the new signature, and cleans the first detail again.

None of them cut a text short.
"""

import itertools
import json
import sys
import unittest
from pathlib import Path

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))
sys.path.insert(0, str(CLI / "tests"))

import buginbox  # noqa: E402
import bugs  # noqa: E402
import test_bug_inbox  # noqa: E402

KEY = "AKIA" + "QWERTYUIOPASDFGH"


def write_plain(vault, command, text):
    write_first(vault, command, text)


def write_scrubbed(vault, command, text):
    write_first(vault, bugs.scrub(command), bugs.scrub(text))


def write_first(vault, command, text):
    """A record whose repeats raise the count alone."""
    fingerprint = bugs.fingerprint(command, text)
    path = vault / "tmp" / "compass-bugs" / f"{fingerprint}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        record = json.loads(path.read_bytes())
        record["count"] += 1
    else:
        record = {"fingerprint": fingerprint, "command": command, "signature": text, "detail": text, "version": None,
                  "count": 1, "first_seen": "2026-12-01", "last_seen": "2026-12-01", "filed": False, "issue_url": None}
    path.write_text(json.dumps(record, indent=2), encoding="utf-8")


def write_cleaned(vault, command, text):
    bugs.capture(vault, command, text, text)


WRITERS = {"plain": write_plain, "scrubbed": write_scrubbed, "cleaned": write_cleaned}


class OlderSentenceTests(test_bug_inbox.InboxFixture):
    # Two reports of one bug, each a command and a sentence.
    ROWS = {
        "the form of a crash": (("tree", "Timeout at acme.shop in checkout"),) * 2,
        "other capitals": (("tree", "Timeout at acme.shop in checkout"),
                           ("tree", "TIMEOUT at Acme.Shop in Checkout")),
        "other spaces": (("tree", "Timeout  at\tacme.shop in\n checkout"),
                         ("tree", "Timeout at acme.shop in checkout")),
        "a long one": (("tree", f"Timeout at {'acme' * 24} in {'checkout' * 12}"),
                       ("tree", f"timeout at {'acme' * 24} in {'checkout' * 12}")),
        "longer than any name": (("tree", "Timeout at acme.shop in checkout" + " again" * 900),) * 2,
        "a credential": (("tree", f"Timeout at {KEY} in checkout"),
                         ("tree", f"Timeout at {KEY.lower()} in checkout")),
        "a credential and more": (("tree", f"Timeout at acme.{KEY}-shop in checkout"),
                                  ("tree", f"Timeout at acme.{KEY.lower()}-shop in checkout")),
        "a path": (("tree", "Timeout at C:\\acme\\till in checkout"),
                   ("tree", "timeout at c:\\acme\\till in checkout")),
        "an address": (("tree", "Timeout at till" + "@" + "acme-mail.io in checkout"),) * 2,
        "the command in front": (("tree", "sync: KeyError at acme.py in checkout"),) * 2,
        "a bar that moves into the command": (("tree", "sync|Timeout at acme.shop in checkout"),
                                              ("tree|sync", "Timeout at acme.shop in checkout")),
        "a bar that moves out of the command": (("tree|sync", "Timeout at acme.shop in checkout"),
                                                ("tree", "sync|Timeout at acme.shop in checkout")),
    }

    def test_no_older_way_to_write_a_sentence_shows_its_words(self):
        """Adversarial where: the first report was written by one Compass and
        the second by a later one, which renews one of the two texts alone."""
        words = ("acme", "akia", "checkout", "shop", "till")
        for number, (row, first, second) in enumerate(itertools.product(self.ROWS, WRITERS, WRITERS)):
            with self.subTest(row, first=first, second=second):
                vault = self.add_project(f"plot-{number}")
                before = set(self.copies())
                for writer, report in zip((first, second), self.ROWS[row]):
                    WRITERS[writer](vault, *report)
                buginbox.sweep()
                names = {fingerprint for fingerprint, _name in set(self.copies()) - before}
                self.assertTrue(names)
                lines, _last = self.list_inbox()
                for line in (line for line in lines if line.split()[0] in names):
                    for word in words:
                        self.assertNotIn(word, line.lower())

    def test_the_second_report_of_these_rows_is_the_same_bug(self):
        """The rows above mean nothing when their two reports are two bugs."""
        for row in ("other capitals", "other spaces", "a long one", "a credential", "a credential and more",
                    "a bar that moves into the command", "a bar that moves out of the command"):
            with self.subTest(row):
                vault = self.make_project(f"bed-{row.replace(' ', '-')}")
                write_plain(vault, *self.ROWS[row][0])
                write_cleaned(vault, *self.ROWS[row][1])
                record, = bugs.load_all(vault)
                self.assertEqual(record["count"], 2)

    def test_a_detail_that_is_no_text_shows_no_words(self):
        """Adversarial where: a record that lost its detail cannot be compared,
        and its signature is taken for a crash."""
        vault = self.add_project("shed")
        for number, detail in enumerate((None, "", ["Timeout"], 7)):
            self.write_older(vault, f"{number}a1b2c3d", command="tree", detail=detail,
                             signature="Timeout at acme.shop in checkout")
        lines, _last = self.list_inbox()
        self.assertEqual(len(lines), 4)
        self.assertNotIn("acme", "\n".join(lines))

    def test_a_crash_without_the_field_is_still_listed(self):
        """Adversarial where: the rule for a sentence takes a traceback, with its
        replaced paths and its bars, for one."""
        vault = self.add_project("shed")
        name = "KeyError at bed.py in water"
        trace = 'Traceback (most recent call last):\n  File "<path>", line 7, in water\nKeyError: '
        for number, end in enumerate(("'row'", "'a | b'", "<secret>", "'<path> | <email> in water'")):
            self.write_older(vault, f"{number}a1b2c3d", command="tree", signature=name, detail=trace + end + "\n")
        lines, _last = self.list_inbox()
        self.assertEqual([line.split("  ", 3)[3] for line in lines], [f"tree  {name}"] * 4)


if __name__ == "__main__":
    unittest.main()
