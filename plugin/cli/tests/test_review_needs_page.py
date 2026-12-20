"""Tests for the refusal to send a Compass document to the browser without its
page: a Markdown file inside `.compass`, given to a review that the browser
shows, needs an `.html` page of the same folder and name given beside it.

The interface these tests pin.

    compass review <record.md> ...  on the web surface, exits 1 with one plain
                                    sentence naming the page it is missing
                                    (the record's path with `.html`) and the
                                    command that builds it (`compass deck
                                    build`), before any request, review id or
                                    delivery.
    The same record with its page given beside it, the same record on the
    Markdown-editor surface, a file outside `.compass`, and a page alone are
    unchanged.

Adversarial themes: an `.html` of another name or in another folder taken for
the page; one page covering two records; the first record covered and a later
one not; the refusal reached only after a request file was written or the
review delivered; the Markdown-editor surface or a file outside `.compass`
refused as well; a page given alone refused as a record.

No browser is opened and no service starts: `find_browser` answers from a
flag, and `deliver`, `open_browser` and `prepare` of the browser surface are
recorders.
"""

import json
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import commands.review as review_command  # noqa: E402
import reviewlib  # noqa: E402
from review_surfaces import obsidian as obsidian_surface  # noqa: E402
from review_surfaces import web  # noqa: E402
from tests import test_review  # noqa: E402

BROWSER = object()


def allow_records_alone(case):
    """Lift the page requirement of `compass review` for the length of `case`,
    so a test of the review service or the browser surface can send a record by
    itself."""
    patcher = mock.patch.object(review_command, "_require_pages", lambda documents, given: None)
    patcher.start()
    case.addCleanup(patcher.stop)


class NeedsPageProject(test_review.ReviewProject):
    """A committed project holding a spec, its page, another page, a second
    spec and a file outside `.compass`, with the browser surface's delivery
    replaced by recorders."""

    def setUp(self):
        super().setUp()
        self.has_browser = True
        self.delivered = []
        self.browser_opened = []
        stand_ins = (
            ("find_browser", lambda: BROWSER if self.has_browser else None, True),
            ("deliver", lambda *args, **kwargs: self.delivered.append(args), False),
            ("open_browser", self.browser_opened.append, False),
            ("prepare", lambda *args, **kwargs: "web: stand-in", False),
        )
        for attr, value, create in stand_ins:
            patcher = mock.patch.object(web, attr, value, create=create)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.page = self.vault / "specs" / "SPEC-001-x.html"
        self.page.write_text("<html><title>x</title></html>\n", encoding="utf-8")
        self.other_page = self.vault / "specs" / "SPEC-009-other.html"
        self.other_page.write_text("<html><title>o</title></html>\n", encoding="utf-8")
        (self.vault / "plans").mkdir()
        self.same_name_elsewhere = self.vault / "plans" / "SPEC-001-x.html"
        self.same_name_elsewhere.write_text("<html><title>p</title></html>\n", encoding="utf-8")
        self.spec2 = self.vault / "specs" / "SPEC-002-y.md"
        self.spec2.write_text("---\ntitle: y\n---\n\n# Y\n", encoding="utf-8")
        self.spec2_page = self.vault / "specs" / "SPEC-002-y.html"
        self.spec2_page.write_text("<html><title>y</title></html>\n", encoding="utf-8")
        self.outside = self.tmp / "README.md"
        self.outside.write_text("# readme\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "documents and pages")

    def read_requests(self):
        directory = reviewlib.review_dir(self.vault)
        return sorted(directory.glob("*.request.json")) if directory.is_dir() else []

    def check_refused(self, *names):
        """The review ended with code 1, wrote no request, delivered nothing,
        and its words name every page of `names` and the build command."""
        code, out, err = self.review(*map(str, self.args), "--no-wait")
        text = out + err
        self.assertEqual(code, 1, text)
        for name in names:
            self.assertIn(name, text)
        self.assertIn("compass deck build", text)
        self.assertEqual(self.read_requests(), [], "no request may be written")
        self.assertFalse(reviewlib.review_dir(self.vault).exists(), "no review folder may be created")
        self.assertEqual(self.delivered, [])
        self.assertEqual(self.browser_opened, [])
        return text

    def check_sent(self):
        code, out, err = self.review(*map(str, self.args), "--no-wait")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(len(self.read_requests()), 1)
        return out


class Refused(NeedsPageProject):
    def test_a_compass_record_alone_on_the_web_surface_is_refused_naming_its_page(self):
        """Adversarial where: the record goes to the browser alone and shows
        only its title and the "You decide" box, or the refusal does not say
        which page is missing and how to build it."""
        self.args = [self.doc]
        text = self.check_refused("SPEC-001-x.html")
        self.assertNotIn("not configured", text)

    def test_the_refusal_is_one_line_without_a_traceback(self):
        """Adversarial where: the refusal is a stack trace, several lines, or
        carries the exception name."""
        code, out, err = self.review(str(self.doc), "--no-wait")
        lines = [line for line in (out + err).splitlines() if line.strip()]
        self.assertEqual(len(lines), 1, lines)
        self.assertNotIn("Traceback", out + err)
        self.assertNotIn("GitUnavailable", out + err)

    def test_a_page_of_another_name_does_not_count(self):
        """Adversarial where: any `.html` given beside the record is taken for
        its page."""
        self.args = [self.doc, self.other_page]
        self.check_refused("SPEC-001-x.html")

    def test_a_page_of_the_same_name_in_another_folder_does_not_count(self):
        """Adversarial where: the page is matched by file name alone, so a
        page of the same name in another folder passes for it."""
        self.args = [self.doc, self.same_name_elsewhere]
        self.check_refused("SPEC-001-x.html")

    def test_a_page_that_exists_but_is_not_given_does_not_count(self):
        """Adversarial where: the page is found on disk beside the record, so
        a review that never lists it passes."""
        self.assertTrue(self.page.is_file())
        self.args = [self.doc]
        self.check_refused("SPEC-001-x.html")

    def test_one_page_does_not_cover_two_records(self):
        """Adversarial where: the first record's page is taken as proof for
        every record of the review; the refusal names the record left bare."""
        self.args = [self.doc, self.page, self.spec2]
        text = self.check_refused("SPEC-002-y.html")
        self.assertNotIn("SPEC-001-x.html", text)

    def test_the_first_record_bare_and_a_later_one_paired_is_refused(self):
        """Adversarial where: only the first file is checked, or only the last."""
        self.args = [self.doc, self.spec2, self.spec2_page]
        text = self.check_refused("SPEC-001-x.html")
        self.assertNotIn("SPEC-002-y.html", text)

    def test_an_upper_case_md_record_alone_is_refused_naming_its_page(self):
        """Adversarial where: a record named `.MD` is not seen as a record."""
        upper = self.vault / "specs" / "SPEC-003-z.MD"
        upper.write_text("---\ntitle: z\n---\n\n# Z\n", encoding="utf-8")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "upper case record")
        self.args = [upper]
        self.check_refused("SPEC-003-z.html")


class Passes(NeedsPageProject):
    def test_the_record_with_its_page_passes_in_either_order(self):
        """Adversarial where: the page must come after the record, or before
        it, and the other order is refused."""
        for order in ([self.doc, self.page], [self.page, self.doc]):
            with self.subTest(order=[p.name for p in order]):
                for stale in self.read_requests():
                    stale.unlink()
                self.args = order
                self.check_sent()

    def test_two_records_each_with_its_page_pass(self):
        """Adversarial where: a second pair is read as a stray page."""
        self.args = [self.doc, self.page, self.spec2, self.spec2_page]
        self.check_sent()

    def test_a_page_given_alone_is_sent(self):
        """Adversarial where: a page given by itself is refused as a record
        that lacks a page of its own."""
        self.args = [self.page]
        self.check_sent()

    def test_the_same_record_alone_on_the_markdown_editor_surface_passes(self):
        """Adversarial where: the refusal follows the file instead of the
        surface, so the Markdown editor loses a review it showed."""
        meta = self.vault / "meta"
        meta.mkdir(exist_ok=True)
        (meta / "plugin.yaml").write_text("review_prefers: markdown\n", encoding="utf-8")
        self.configure()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "markdown editor")
        self.args = [self.doc]
        self.check_sent()
        self.assertEqual(self.delivered, [])

    def test_a_machine_with_no_browser_sends_the_record_to_the_editor(self):
        """Adversarial where: the refusal fires on a machine whose reviews go
        to a Markdown editor because it has no browser."""
        self.has_browser = False
        self.configure()
        self.args = [self.doc]
        self.check_sent()

    def test_a_file_outside_compass_given_alone_is_sent(self):
        """Adversarial where: a Markdown file outside `.compass` is refused for
        having no page."""
        folder = self.tmp / ".obsidian"
        plugin = folder / "plugins" / obsidian_surface.PLUGIN_ID
        plugin.mkdir(parents=True)
        (plugin / "main.js").write_text("//", encoding="utf-8")
        (folder / "community-plugins.json").write_text(json.dumps([obsidian_surface.PLUGIN_ID]), encoding="utf-8")
        self.config.write_text(json.dumps({"vaults": {"abc123": {"path": str(self.tmp)}}}), encoding="utf-8")
        self.assertTrue(self.has_browser)
        self.args = [self.outside]
        self.check_sent()
        self.assertEqual(json.loads(self.read_requests()[0].read_text(encoding="utf-8"))["surface"], "obsidian")


if __name__ == "__main__":
    unittest.main()
