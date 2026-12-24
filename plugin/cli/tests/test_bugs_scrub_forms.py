"""Tests for the forms in which private text hides beside other text.

A path can be glued to an option, start with `file:`, have a space in its
first folder or end in brackets. A credential or an address can follow a line
break that is spelled out as a backslash and a letter, as in a `repr` or JSON
text. Adversarial themes: a form that `bugs.scrub` does not read as a path, a
scrub that takes ordinary words with it, a secret that `compassapi.privacy`
does not find because the letter of the break looks like part of it, and a
scan that finds more than before in other text.

Forms these tests hold the code to:

- The option before a path stays, and so does what follows it.
- An unquoted path whose first folder has a space is replaced when that folder
  has up to four words and none of them is a common small word. A quoted one
  is always replaced.
- Brackets that touch the last folder name go with it. A line number in
  brackets, brackets after a file extension and brackets after a space stay.
"""

import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import bugs  # noqa: E402
from compassapi import privacy  # noqa: E402

BS = chr(92)
# An invented account, assembled so no literal home path sits in this file.
HOME = "/home/" + "mortimer"
ADDRESS = "mortimer" + "@" + "mailhost-example.io"
BREAKS = [BS + letter for letter in "nrt"]


def scrub(text):
    return bugs.scrub(text, plugin_root=Path("Q:/tree/plugin"), home=Path("Q:/people/mortimer"))


def scan(text, own=()):
    return [(found.kind, found.text) for found in privacy.scan_text(text, denylist=privacy.Denylist(), own=own)]


class PathFormTests(unittest.TestCase):
    def check(self, rows):
        for text, expected in rows:
            with self.subTest(text):
                self.assertEqual(scrub(text), expected)
                self.assertEqual(scrub(expected), expected)

    def test_a_path_glued_to_an_option_is_replaced_and_the_option_stays(self):
        """Adversarial where: the option's letter makes the path look like the
        middle of a word, or the space in a quoted one ends it."""
        self.check([
            (f"cc -I{HOME}/plum/inc -c a.c", "cc -I<path> -c a.c"),
            (r"cc -ID:\Garden Plans\inc -c a.c", "cc -I<path> -c a.c"),
            (r"cl /ID:\Garden Plans\inc a.c", "cl /I<path> a.c"),
            ("ld -L~/plum/lib a.o", "ld -L<path> a.o"),
            (r"ld -L\\shedserver\plum\lib a.o", "ld -L<path> a.o"),
            (f"cc -isystem{HOME}/plum a.c", "cc -isystem<path> a.c"),
            ("cc -isystemD:/Garden/plum a.c", "cc -isystem<path> a.c"),
            (f"['cc', '-I{HOME}/Garden Plans/Plum Tree', 'a.c']", "['cc', '-I<path>', 'a.c']"),
            (r"'--prefix=D:\Garden\Plum Tree' ended", "'--prefix=<path>' ended"),
        ])

    def test_an_option_beside_a_relative_path_or_a_url_stays_whole(self):
        """Adversarial where: any word with a hyphen before a slash is read as
        an option with a path."""
        for text in ("cc -Iplugin/cli/inc -c a.c", "a well-known/plum/tree and a-b/c/d", "get -xhttps://a.io/b/c now",
                     "get -xHTTPS://a.io/b/c now", "diff --git a/plugin/x b/plugin/x",
                     "log -- plugin/cli/x"):
            with self.subTest(text):
                self.assertEqual(scrub(text), text)

    def test_a_file_address_is_replaced_with_its_server(self):
        """Adversarial where: the two slashes make it look like a web address."""
        self.check([
            ("open file://shedserver/plans/bed.md now", "open file:<path> now"),
            (f"open file://{HOME}/plum/bed.md now", "open file:<path> now"),
        ])
        out = scrub("open 'file://shedserver/Garden Plans/first bed.md' now")
        self.assertRegex(out, r"^open 'file:/*<path>' now$")

    def test_a_first_folder_with_a_space_is_replaced(self):
        """Adversarial where: a path below the root is recognised only when its
        first folder is one word."""
        self.check([
            ("read /Garden Plans/plum/bed.md twice", "read <path> twice"),
            ("read /garden plans (2)/plum/bed.md twice", "read <path> twice"),
            ("read '/Garden Plans/plum/first bed.md' twice", "read '<path>' twice"),
            ('read "/Plans of the Garden/plum/first bed.md" twice', 'read "<path>" twice'),
        ])

    def test_a_sentence_with_a_slash_word_and_a_relative_path_stays(self):
        """Adversarial where: the words between a slash command and a relative
        path are read as the name of a folder."""
        for text in ("after /compact the module plugin/cli/bugs.py is gone", "/tmp is full at a/b",
                     "the '/build' step in 'plugin/cli' ended", "run /compass:build in plugin/cli"):
            with self.subTest(text):
                self.assertEqual(scrub(text), text)

    def test_brackets_that_touch_the_last_folder_go_with_it(self):
        """Adversarial where: the path ends at the bracket and the name in it
        is kept, or a line number and a remark go too."""
        self.check([
            (r"in D:\work\acme(plumproject) now", "in <path> now"),
            (r"in D:\work\acme[plumproject] now", "in <path> now"),
            (r"D:\work\bed.py(12): error", "<path>(12): error"),
            (r"D:\work\bed(12): error", "<path>(12): error"),
            (r"D:\work\bed.py(main) failed", "<path>(main) failed"),
            (r"open(D:\work\acme) failed", "open(<path>) failed"),
            (r"in D:\work\acme (see below)", "in <path> (see below)"),
        ])


class SpelledBreakTests(unittest.TestCase):
    def make_secrets(self):
        noise = "a7Qk" * 10
        return {
            "anthropic": "sk-ant-" + noise, "sk": "sk-" + noise, "github": "ghp_" + noise[:36],
            "github-pat": "github_pat_" + noise[:30], "slack": "xoxb-" + noise[:24], "aws": "AKIA" + "A7QK" * 4,
            "google": "AIza" + noise[:35], "jwt": f"eyJ{noise[:12]}.eyJ{noise[:12]}.{noise[:24]}",
            "bearer": "Bearer " + noise, "quoted": f'password = "{noise}"', "bare": "api_key=" + noise,
        }

    def test_a_credential_after_a_spelled_out_break_is_found(self):
        """Adversarial where: the letter of the break is read as the first one
        of the word, so no credential starts there. The text of a finding is
        never printed."""
        for kind, secret in self.make_secrets().items():
            for mark in BREAKS:
                with self.subTest(kind, mark=mark):
                    text = f"refused:{mark}{secret} at login"
                    self.assertTrue(scan(text) == [("token", secret)], "the credential is not found alone")
                    self.assertTrue(bugs._clean(text) == f"refused:{mark}<secret> at login", "the text is not cleaned")

    def test_an_address_after_a_spelled_out_break_is_found_without_the_breaks_letter(self):
        """Adversarial where: the letter becomes part of the address, so the
        author's own address and a git remote are taken for a stranger's."""
        remote = "git" + "@" + "github.com:plumtree/orchard.git"
        for mark in BREAKS:
            with self.subTest(mark):
                self.assertEqual(scan(f"to:{mark}{ADDRESS} failed"), [("email", ADDRESS)])
                self.assertEqual(scan(f"to:{mark}{ADDRESS} failed", own=[ADDRESS]), [])
                self.assertEqual(scan(f"from:{mark}{remote}"), [])
                self.assertEqual(bugs._clean(f"to:{mark}{ADDRESS} failed"), f"to:{mark}<email> failed")

    def test_a_letter_that_is_no_break_changes_nothing(self):
        """Adversarial where: the scan takes any word that ends in n, r or t for
        a break, or an address whose name is that one letter is missed."""
        for kind, secret in self.make_secrets().items():
            with self.subTest(kind):
                self.assertTrue(scan("n" + secret) == [], "a credential is found inside a word")
        self.assertEqual(scan("n" + ADDRESS), [("email", "n" + ADDRESS)])
        single = "n" + "@" + "mailhost-example.io"
        self.assertEqual(scan(BS + single), [("email", single)])


if __name__ == "__main__":
    unittest.main()
