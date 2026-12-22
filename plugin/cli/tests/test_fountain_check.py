"""Tests for `compassapi.fountain`, run through `compass code` as the fountain
skill runs it.

Adversarial themes: one defect per break code; breaks that only show against
the right baseline (a shifted two-space line, a CRLF history with an LF
snapshot, a title value that changed while the title page stayed first);
notes whose target resolves only inside the vault that holds the script
(Obsidian vault before Compass vault, no vault at all); line endings compared
as styles so adding or deleting lines is clean; baselines that do not exist
(untracked script, no commit, unknown revision, file absent at an older
revision), each answered with a diagnostic that asks for `before`; bytes
read from git as stored, with no newline conversion; and inputs that stay
byte-identical after every run.

Scripts are invented. The fixtures in `fixtures/fountain/breaks/` are one
baseline and one edited copy per break.
"""

import hashlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import tmplib  # noqa: E402
from commands import code as code_command  # noqa: E402
from compassapi import fountain  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "fountain" / "breaks"
GIT_IDENTITY = [
    "-c", "user.name=probe", "-c", "user.email=probe@example.invalid",
    "-c", "commit.gpgsign=false", "-c", "core.autocrlf=false",
]
FINDING = re.compile(r":(\d+): ([a-z0-9-]+): ")


def load_fixture(name):
    return (FIXTURES / name).read_bytes()


BEFORE = load_fixture("before.fountain")


def edit(old, new, data=BEFORE):
    """`data` with the first `old` text replaced by `new`; asserts `old` is
    present."""
    assert old.encode() in data, old
    return data.replace(old.encode(), new.encode(), 1)


def hash_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


class CheckCase(unittest.TestCase):
    def setUp(self):
        self._cwd = os.getcwd()
        self.addCleanup(os.chdir, self._cwd)
        patcher = mock.patch.dict(os.environ)
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_PROJECT_DIR", None)
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(tmplib.remove_tree, self.root)

    def write(self, rel, data):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode("utf-8"))
        return path

    def run_check(self, path, cwd=None, **options):
        """Run `fountain.report` through `compass code`, the way the fountain
        skill does; `options` are the `before` and `rev` arguments. Return
        `(exit code, stdout, stderr)`."""
        os.chdir(cwd or self.root)
        arguments = {name: str(value) for name, value in options.items()}
        script = ("from compassapi import fountain\n"
                  f"fountain.report({str(path)!r}, **{arguments!r})\n")
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = code_command.run(["-c", script])
        return code, out.getvalue(), err.getvalue()

    def compare(self, before, after, name="script.fountain", folder=""):
        """Check `after` against `before` through `before`; return
        `(exit code, [(line, code)], stdout, stderr)`."""
        script = self.write(Path(folder) / name, after)
        baseline = self.write("baseline.fountain", before)
        code, out, err = self.run_check(script, before=baseline)
        return code, FINDING.findall(out), out, err

    def assert_findings(self, before, after, expected, **kwargs):
        code, found, out, err = self.compare(before, after, **kwargs)
        self.assertEqual([(int(n), c) for n, c in found], expected, out + err)
        self.assertEqual(code, 1 if expected else 0, out + err)
        self.assertNotIn("ModuleNotFoundError", out + err)
        self.assertNotIn("Traceback", out + err)
        if not expected:
            self.assertEqual(out + err, "")

    def assert_fails_naming(self, result, *needles):
        code, out, err = result
        self.assertEqual(code, 1, out + err)
        self.assertEqual(out, "", "a diagnostic is not a break report")
        self.assertNotIn("ModuleNotFoundError", err)
        self.assertNotIn("Traceback", err)
        for needle in needles:
            self.assertIn(needle, err)

    def make_obsidian_vault(self, name="vault", docs=("lamp-schedule.md",)):
        vault = self.root / name
        (vault / ".obsidian").mkdir(parents=True)
        for doc in docs:
            self.write(Path(name) / doc, "# document\n")
        return vault

    def make_compass_vault(self, name="project", docs=("notes/lamp-schedule.md",)):
        vault = self.root / name / ".compass"
        vault.mkdir(parents=True)
        (vault / "index.md").write_text("# Index\n", encoding="utf-8")
        for doc in docs:
            self.write(Path(name) / ".compass" / doc, "# document\n")
        return vault


class GitCase(CheckCase):
    def git(self, repo, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        done = subprocess.run(
            ["git", *GIT_IDENTITY, *args], cwd=repo, env=env,
            capture_output=True, text=True, encoding="utf-8",
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout.strip()

    def make_repo(self):
        repo = self.root / "repo"
        repo.mkdir()
        self.git(repo, "init", "-q")
        return repo

    def commit(self, repo, rel, data, message="base"):
        path = repo / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        self.git(repo, "add", "--", rel)
        self.git(repo, "commit", "-q", "-m", message)


class OneBreakPerCodeTests(CheckCase):
    def test_each_fixture_reports_its_own_code_on_its_own_line(self):
        """Adversarial where: a code reported on the wrong line, or one
        break leaking a second code (the CRLF copy reports its two)."""
        rows = [
            ("unclosed-boneyard.fountain", [(22, "boneyard-unclosed")]),
            ("two-space-emptied.fountain", [(14, "two-space-line-emptied")]),
            ("title-displaced.fountain", [(19, "title-page-displaced")]),
            ("bom.fountain", [(1, "bom-changed")]),
            ("no-final-newline.fountain", [(22, "final-newline-changed")]),
            ("crlf.fountain", [(1, "line-ending-changed"), (1, "line-ending-not-lf")]),
        ]
        for name, expected in rows:
            with self.subTest(fixture=name):
                self.assert_findings(BEFORE, load_fixture(name), expected)

    def test_a_note_naming_a_vault_document_is_reported(self):
        self.make_obsidian_vault()
        self.assert_findings(
            BEFORE, load_fixture("note-names-document.fountain"),
            [(10, "note-names-document")], folder="vault")

    def test_an_unchanged_script_is_clean_and_prints_nothing(self):
        """Adversarial where: the baseline holds a balanced nested boneyard,
        a two-space line, a note and a link, none of which may be flagged
        when nothing changed."""
        self.assert_findings(BEFORE, BEFORE, [])

    def test_each_sentence_names_the_file_line_and_code(self):
        script = self.write("pilot.fountain", load_fixture("two-space-emptied.fountain"))
        baseline = self.write("baseline.fountain", BEFORE)
        code, out, err = self.run_check(script, before=baseline)
        self.assertEqual(code, 1)
        lines = out.splitlines()
        self.assertEqual(len(lines), 1, out)
        self.assertTrue(lines[0].startswith(f"{script}:14: two-space-line-emptied: "), out)
        self.assertGreater(len(lines[0].split(": ", 2)[2]), 10)


class CombinedBreakTests(CheckCase):
    def test_every_break_of_a_run_is_reported_sorted_by_line(self):
        after = edit("  \n", "\n")
        after = edit("CUT TO:\n", "CUT TO:\n/* open\n", after)
        after = after.rstrip(b"\n")
        self.assert_findings(BEFORE, after, [
            (14, "two-space-line-emptied"),
            (23, "boneyard-unclosed"),
            (23, "final-newline-changed"),
        ])

    def test_a_bom_a_crlf_conversion_and_a_lost_title_page_report_together(self):
        after = b"\xef\xbb\xbf" + b"\r\n".join(BEFORE.split(b"\n")[5:])
        self.assert_findings(BEFORE, after, [
            (1, "bom-changed"),
            (1, "line-ending-changed"),
            (1, "line-ending-not-lf"),
            (1, "title-page-displaced"),
        ])


class BoneyardTests(CheckCase):
    def test_nested_pairs_balance_and_an_unmatched_inner_opener_is_named(self):
        """Adversarial where: a counter that closes the outer boneyard on the
        first `*/` would call the baseline's nested pair unclosed, and one
        that ignores nesting would miss a leftover inner opener."""
        balanced = b"Title: T\n\n/* a /* b */ c */\n\nINT. A - DAY\n"
        self.assert_findings(balanced, balanced, [])
        leftover = b"Title: T\n\n/* a /* b */ c\n\nINT. A - DAY\n"
        self.assert_findings(balanced, leftover, [(3, "boneyard-unclosed")])

    def test_two_unmatched_openers_are_both_reported_on_their_lines(self):
        after = b"Title: T\n\n/* one\n\nINT. A - DAY\n\n/* two\n"
        self.assert_findings(b"Title: T\n\nINT. A - DAY\n", after, [
            (3, "boneyard-unclosed"), (7, "boneyard-unclosed")])

    def test_a_closed_boneyard_added_over_several_lines_is_clean(self):
        after = b"Title: T\n\n/* a long\nidea\nacross lines */\n\nINT. A - DAY\n"
        self.assert_findings(b"Title: T\n\nINT. A - DAY\n", after, [])


class TwoSpaceLineTests(CheckCase):
    def test_text_inserted_above_the_line_shifts_it_without_losing_it(self):
        """Adversarial where: a check that compares by line number reports
        the shifted two-space line as lost."""
        above_scene = edit("INES\n", "Wind rises over the rocks.\n\nINES\n")
        self.assert_findings(BEFORE, above_scene, [])
        directly_above = edit("  \n", "Ines leans closer.\n  \n")
        self.assert_findings(BEFORE, directly_above, [])

    def test_a_shifted_line_that_is_then_emptied_is_reported_where_it_now_sits(self):
        after = edit("INES\n", "Wind rises over the rocks.\n\nINES\n")
        after = edit("  \n", "\n", after)
        self.assert_findings(BEFORE, after, [(16, "two-space-line-emptied")])

    def test_removing_the_line_outright_is_reported(self):
        self.assert_findings(BEFORE, edit("  \n", ""), [(14, "two-space-line-emptied")])

    def test_a_longer_run_of_spaces_still_holds_the_line(self):
        self.assert_findings(BEFORE, edit("  \n", "   \n"), [])

    def test_a_script_with_no_two_space_line_has_none_to_lose(self):
        plain = b"Title: T\n\nINT. A - DAY\n\nWind rises.\n"
        self.assert_findings(plain, plain + b"\nMore wind.\n", [])


class TitlePageTests(CheckCase):
    def test_editing_a_title_value_or_continuation_keeps_the_title_page_first(self):
        """Adversarial where: a check that tests the exact first line calls a
        new title value a displaced title page."""
        self.assert_findings(BEFORE, edit("Lighthouse Keepers", "Harbor Keepers"), [])
        self.assert_findings(BEFORE, edit("A short invented scene", "A longer scene"), [])

    def test_a_new_key_line_in_the_title_page_is_clean(self):
        self.assert_findings(BEFORE, edit("Author:", "Credit: Written by\nAuthor:"), [])

    def test_a_blank_line_above_the_title_page_displaces_it(self):
        self.assert_findings(BEFORE, b"\n" + BEFORE, [(2, "title-page-displaced")])

    def test_text_above_the_title_page_displaces_it(self):
        self.assert_findings(BEFORE, b"INT. A - DAY\n\n" + BEFORE, [(3, "title-page-displaced")])

    def test_deleting_the_title_page_is_reported_on_the_first_line(self):
        self.assert_findings(BEFORE, b"".join(BEFORE.splitlines(True)[5:]), [(1, "title-page-displaced")])

    def test_dialogue_that_contains_a_colon_is_not_a_title_page(self):
        """Adversarial where: a colon-and-key match anywhere in the text is
        read as a title page."""
        after = edit("Late, or lost.\n", "Late, or lost.\n\nINES\nNote: bring rope.\n")
        self.assert_findings(BEFORE, after, [])

    def test_scripts_without_a_title_page_stay_valid(self):
        plain = b"INT. A - DAY\n\nWind rises.\n"
        self.assert_findings(plain, plain, [])
        self.assert_findings(plain, plain + b"\nCUT TO:\n", [])
        self.assert_findings(plain, b"Title: T\n\n" + plain, [])


class NoteTests(CheckCase):
    def put_note(self, note):
        return edit("[[a note]]", note)

    def test_ordinary_aliased_and_unknown_notes_and_links_are_clean(self):
        """Adversarial where: any added `[[...]]` is treated as a break, or
        a `[[>target]]` link, whose target is a document, is."""
        self.make_obsidian_vault()
        for note in ("[[remember the tide]]", "[[remember the tide|tide]]",
                     "[[nobody-wrote-this]]", "[[>lamp-schedule]]",
                     "[[>lamp-schedule|the schedule]]", "[[ ]]"):
            with self.subTest(note=note):
                self.assert_findings(BEFORE, self.put_note(note), [], folder="vault")

    def test_every_written_form_of_a_document_name_is_reported(self):
        """Adversarial where: the check resolves the exact text only, so an
        alias, a heading suffix, a case difference, an extension or a folder
        path slips through."""
        self.make_obsidian_vault(docs=("lamp-schedule.md", "log/tide-table.md"))
        for note in ("[[lamp-schedule]]", "[[lamp-schedule|the schedule]]",
                     "[[lamp-schedule#Night]]", "[[Lamp-Schedule]]",
                     "[[lamp-schedule.md]]", "[[log/tide-table]]", "[[tide-table]]"):
            with self.subTest(note=note):
                self.assert_findings(
                    BEFORE, self.put_note(note), [(10, "note-names-document")], folder="vault")

    def test_documents_inside_dot_folders_are_not_vault_documents(self):
        """Adversarial where: a plugin's README under `.obsidian` makes an
        ordinary note named like it a break."""
        vault = self.make_obsidian_vault()
        self.write("vault/.obsidian/plugins/example/README.md", "# plugin\n")
        self.assertTrue((vault / ".obsidian" / "plugins" / "example" / "README.md").is_file())
        self.assert_findings(BEFORE, self.put_note("[[README]]"), [], folder="vault")

    def test_a_note_already_in_the_earlier_text_is_not_an_added_one(self):
        self.make_obsidian_vault()
        earlier = self.put_note("[[lamp-schedule]]")
        self.assert_findings(earlier, earlier, [], folder="vault")
        moved = edit("Is the supply boat late?\n", "Is the supply boat late? [[lamp-schedule]]\n",
                     edit(" [[lamp-schedule]]", "", earlier))
        self.assert_findings(earlier, moved, [], folder="vault")

    def test_a_second_copy_of_a_kept_note_is_an_added_one(self):
        self.make_obsidian_vault()
        earlier = self.put_note("[[lamp-schedule]]")
        after = edit("Late, or lost.\n", "Late, or lost. [[lamp-schedule]]\n", earlier)
        self.assert_findings(earlier, after, [(18, "note-names-document")], folder="vault")

    def test_a_compass_vault_resolves_notes_when_no_obsidian_vault_holds_the_script(self):
        self.make_compass_vault()
        self.assert_findings(
            BEFORE, self.put_note("[[lamp-schedule]]"),
            [(10, "note-names-document")], folder="project/.compass/screenplays")

    def test_the_obsidian_vault_inside_a_compass_vault_resolves_notes(self):
        vault = self.make_compass_vault()
        (vault / ".obsidian").mkdir()
        self.assert_findings(
            BEFORE, self.put_note("[[lamp-schedule]]"),
            [(10, "note-names-document")], folder="project/.compass/screenplays")

    def test_the_nearest_obsidian_vault_wins_over_an_enclosing_compass_vault(self):
        """Adversarial where: documents of the enclosing Compass vault count
        although the script sits in a nested Obsidian vault of its own."""
        self.make_compass_vault(docs=("compass-only.md",))
        self.make_obsidian_vault(name="project/book", docs=("book-only.md",))
        folder = "project/book"
        self.assert_findings(
            BEFORE, self.put_note("[[compass-only]]"), [], folder=folder)
        self.assert_findings(
            BEFORE, self.put_note("[[book-only]]"), [(10, "note-names-document")], folder=folder)

    def test_a_script_outside_every_vault_gets_the_structural_checks_only(self):
        self.write("folder/lamp-schedule.md", "# document\n")
        self.assert_findings(
            BEFORE, self.put_note("[[lamp-schedule]]"), [], folder="folder")
        self.assert_findings(
            BEFORE, edit("CUT TO:\n", "CUT TO:\n/* open\n", self.put_note("[[lamp-schedule]]")),
            [(23, "boneyard-unclosed")], folder="folder")

    def test_an_obsidian_only_vault_with_no_compass_folder_is_covered(self):
        vault = self.make_obsidian_vault(name="kit")
        self.assertFalse((vault / ".compass").exists())
        self.assert_findings(
            BEFORE, self.put_note("[[lamp-schedule]]"),
            [(10, "note-names-document")], folder="kit")


class LineEndingTests(CheckCase):
    def test_lf_line_insertions_and_deletions_are_clean(self):
        """Adversarial where: line endings compared by count flag any edit
        that adds or removes a line."""
        self.assert_findings(BEFORE, edit("TOMAS\n", "Wind rises.\n\nTOMAS\n"), [])
        self.assert_findings(BEFORE, edit("TOMAS\nLate, or lost.\n\n", ""), [])

    def test_a_crlf_script_unchanged_is_still_not_lf(self):
        crlf = load_fixture("crlf.fountain")
        self.assert_findings(crlf, crlf, [(1, "line-ending-not-lf")])

    def test_converting_crlf_to_lf_is_a_line_ending_change_to_review_alone(self):
        self.assert_findings(load_fixture("crlf.fountain"), BEFORE, [(1, "line-ending-changed")])

    def test_one_crlf_line_among_lf_lines_is_reported_on_that_line(self):
        after = edit("INES\n", "INES\r\n")
        self.assert_findings(BEFORE, after, [
            (12, "line-ending-changed"), (12, "line-ending-not-lf")])

    def test_a_lone_cr_is_not_lf(self):
        after = edit("INES\n", "INES\r")
        code, _, out, _ = self.compare(BEFORE, after)
        self.assertEqual(code, 1)
        self.assertIn("line-ending-not-lf", out)
        self.assertIn("CR", out)

    def test_mixed_endings_in_both_texts_report_only_the_non_lf_lines(self):
        mixed = edit("INES\n", "INES\r\n")
        self.assert_findings(mixed, mixed, [(12, "line-ending-not-lf")])


class BomAndFinalNewlineTests(CheckCase):
    def test_a_kept_bom_and_a_kept_missing_final_newline_are_clean(self):
        """Adversarial where: the preserved state is flagged as if it were a
        change, which would make every edit of such a script fail."""
        with_bom = load_fixture("bom.fountain")
        self.assert_findings(with_bom, edit("Late, or lost.", "Late, or adrift.", with_bom), [])
        bare = load_fixture("no-final-newline.fountain")
        self.assert_findings(bare, edit("Late, or lost.", "Late, or adrift.", bare), [])

    def test_removing_a_bom_is_reported(self):
        self.assert_findings(load_fixture("bom.fountain"), BEFORE, [(1, "bom-changed")])

    def test_adding_the_final_newline_is_reported_on_the_last_line(self):
        self.assert_findings(
            load_fixture("no-final-newline.fountain"), BEFORE, [(22, "final-newline-changed")])

    def test_a_bom_is_encoding_and_never_part_of_the_first_line(self):
        """Adversarial where: the BOM stays in the first line, so a title page
        that begins a BOM script reads as displaced."""
        with_bom = load_fixture("bom.fountain")
        self.assert_findings(with_bom, with_bom, [])

    def test_non_ascii_text_decodes_and_compares_cleanly(self):
        earlier = "Title: Caf\u00e9 Noir\n\nINT. CAF\u00c9 - NIGHT\n".encode("utf-8")
        self.assert_findings(earlier, earlier.replace(b"NIGHT", b"DAWN"), [])


class BaselineSourceTests(GitCase):
    def test_the_default_baseline_is_the_file_at_head(self):
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", BEFORE)
        script = repo / "pilot.fountain"
        script.write_bytes(load_fixture("two-space-emptied.fountain"))
        code, out, err = self.run_check(script, cwd=self.root)
        self.assertEqual(code, 1, err)
        self.assertEqual(FINDING.findall(out), [("14", "two-space-line-emptied")])

    def test_a_clean_edit_against_head_exits_zero_silently(self):
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", BEFORE)
        script = repo / "pilot.fountain"
        script.write_bytes(edit("Late, or lost.", "Late, or drifting."))
        self.assertEqual(self.run_check(script, cwd=self.root), (0, "", ""))

    def test_an_older_revision_is_the_baseline_when_named(self):
        """Adversarial where: `rev` is ignored and HEAD is used, which would
        report nothing for a loss the older revision shows."""
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", BEFORE, "first")
        self.commit(repo, "pilot.fountain", load_fixture("two-space-emptied.fountain"), "second")
        script = repo / "pilot.fountain"
        self.assertEqual(self.run_check(script, cwd=repo), (0, "", ""))
        code, out, err = self.run_check(script, rev="HEAD~1", cwd=repo)
        self.assertEqual(code, 1, err)
        self.assertEqual(FINDING.findall(out), [("14", "two-space-line-emptied")])
        _, out, _ = self.run_check(script, rev="HEAD~1", cwd=repo)
        self.assertEqual(FINDING.findall(out), [("14", "two-space-line-emptied")])

    def test_revision_bytes_are_read_as_stored_with_no_newline_conversion(self):
        """Adversarial where: the stored CRLF bytes pass through a checkout
        conversion and read as LF, hiding the change."""
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", load_fixture("crlf.fountain"))
        self.git(repo, "config", "core.autocrlf", "true")
        script = repo / "pilot.fountain"
        script.write_bytes(BEFORE)
        _, out, err = self.run_check(script, cwd=repo)
        self.assertEqual(FINDING.findall(out), [("1", "line-ending-changed")], out + err)

    def test_a_crlf_commit_is_checked_against_an_lf_snapshot_with_before(self):
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", load_fixture("crlf.fountain"))
        script = repo / "pilot.fountain"
        script.write_bytes(edit("Late, or lost.", "Late, or drifting."))
        snapshot = self.write("snapshot.fountain", BEFORE)
        self.assertEqual(self.run_check(script, before=snapshot, cwd=repo), (0, "", ""))

    def test_the_script_may_sit_in_a_subfolder_and_be_named_from_anywhere(self):
        repo = self.make_repo()
        self.commit(repo, "scripts/act one/pilot.fountain", BEFORE)
        script = repo / "scripts" / "act one" / "pilot.fountain"
        script.write_bytes(load_fixture("unclosed-boneyard.fountain"))
        code, out, err = self.run_check(script, cwd=self.root)
        self.assertEqual(FINDING.findall(out), [("22", "boneyard-unclosed")], out + err)

    def test_an_untracked_script_needs_before_and_is_never_compared_with_empty_text(self):
        repo = self.make_repo()
        self.commit(repo, "other.txt", b"x\n")
        script = repo / "new.fountain"
        script.write_bytes(BEFORE)
        self.assert_fails_naming(self.run_check(script, cwd=repo), "new.fountain", "before=")

    def test_a_repository_with_no_commit_needs_before(self):
        repo = self.make_repo()
        script = repo / "new.fountain"
        script.write_bytes(BEFORE)
        self.assert_fails_naming(self.run_check(script, cwd=repo), "before=")

    def test_a_script_outside_any_repository_needs_before(self):
        script = self.write("loose/new.fountain", BEFORE)
        self.assert_fails_naming(self.run_check(script), "before=")

    def test_a_file_absent_at_the_named_revision_needs_before(self):
        repo = self.make_repo()
        self.commit(repo, "other.txt", b"x\n", "first")
        self.commit(repo, "pilot.fountain", BEFORE, "second")
        self.assert_fails_naming(
            self.run_check(repo / "pilot.fountain", rev="HEAD~1", cwd=repo),
            "HEAD~1", "before=")

    def test_an_unknown_revision_is_named(self):
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", BEFORE)
        self.assert_fails_naming(
            self.run_check(repo / "pilot.fountain", rev="no-such-rev", cwd=repo),
            "no-such-rev")

    def test_a_revision_that_looks_like_an_option_is_refused(self):
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", BEFORE)
        self.assert_fails_naming(
            self.run_check(repo / "pilot.fountain", rev="--all", cwd=repo), "--all")


class ArgumentTests(CheckCase):
    def test_unusable_arguments_exit_one_and_name_the_problem(self):
        script = self.write("a.fountain", BEFORE)
        baseline = self.write("b.fountain", BEFORE)
        rows = [
            ("both baselines", {"before": baseline, "rev": "HEAD"}, "cannot be combined"),
            ("empty before", {"before": ""}, "before needs"),
            ("empty rev", {"rev": ""}, "rev needs"),
        ]
        for name, options, needle in rows:
            with self.subTest(row=name):
                self.assert_fails_naming(self.run_check(script, **options), needle)

    def test_missing_files_and_directories_are_named(self):
        script = self.write("a.fountain", BEFORE)
        baseline = self.write("b.fountain", BEFORE)
        self.assert_fails_naming(
            self.run_check(self.root / "absent.fountain", before=baseline), "absent.fountain")
        self.assert_fails_naming(
            self.run_check(script, before=self.root / "absent-before.fountain"),
            "absent-before.fountain")
        self.assert_fails_naming(
            self.run_check(self.root, before=baseline), str(self.root))

    def test_invalid_utf8_in_either_input_is_named(self):
        """Adversarial where: undecodable bytes crash with a traceback or are
        silently replaced and compared."""
        good = self.write("good.fountain", BEFORE)
        bad = self.write("bad.fountain", BEFORE + b"caf\xe9\n")
        self.assert_fails_naming(self.run_check(bad, before=good), "bad.fountain", "UTF-8")
        self.assert_fails_naming(
            self.run_check(good, before=bad), "earlier version", "UTF-8")

    def test_a_baseline_given_as_before_is_compared_with_the_script(self):
        script = self.write("a.fountain", load_fixture("bom.fountain"))
        baseline = self.write("b.fountain", BEFORE)
        code, out, err = self.run_check(script, before=baseline)
        self.assertEqual(FINDING.findall(out), [("1", "bom-changed")], out + err)

    def test_the_module_is_listed_by_compass_code_and_no_command_is_added(self):
        """The check is reached through `compass code`; no top-level command
        carries its name."""
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(code_command.run(["--list"]), 0)
        listed = {line.split()[0]: line for line in out.getvalue().splitlines()}
        self.assertIn("fountain", listed)
        self.assertIn("earlier bytes", listed["fountain"])
        names = [name for name, _ in maincli.COMMAND_SPECS]
        self.assertNotIn("fountain-check", names)
        self.assertNotIn("fountain", names)

    def test_a_break_leaves_its_sentences_and_exit_code_one_through_compass_code(self):
        """Adversarial where: a break raises through `compass code` as an
        error line instead of leaving its sentences and exit code 1."""
        script = self.write("a.fountain", load_fixture("two-space-emptied.fountain"))
        baseline = self.write("b.fountain", BEFORE)
        code, out, err = self.run_check(script, before=baseline)
        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn("two-space-line-emptied", out)


class ReadOnlyTests(GitCase):
    def test_neither_input_changes_when_breaks_are_found_or_not(self):
        """Adversarial where: the checker rewrites a script it reports on, or
        its baseline, to a normalized form."""
        for after, expected_code in ((load_fixture("crlf.fountain"), 1), (BEFORE, 0)):
            with self.subTest(code=expected_code):
                script = self.write("a.fountain", after)
                baseline = self.write("b.fountain", BEFORE)
                sums = (hash_file(script), hash_file(baseline))
                code, _, _ = self.run_check(script, before=baseline)
                self.assertEqual(code, expected_code)
                self.assertEqual((hash_file(script), hash_file(baseline)), sums)

    def test_the_head_baseline_run_leaves_the_working_file_and_repository_alone(self):
        repo = self.make_repo()
        self.commit(repo, "pilot.fountain", BEFORE)
        script = repo / "pilot.fountain"
        script.write_bytes(load_fixture("crlf.fountain"))
        before_sum = hash_file(script)
        status = self.git(repo, "status", "--porcelain")
        self.run_check(script, cwd=repo)
        self.assertEqual(hash_file(script), before_sum)
        self.assertEqual(self.git(repo, "status", "--porcelain"), status)


class FindBreaksTests(unittest.TestCase):
    def test_the_name_lookup_runs_only_when_a_note_was_added(self):
        """Adversarial where: the vault is scanned for every check, which
        makes a clean edit of a long script slow for no reason."""
        calls = []

        def names():
            calls.append(1)
            return {"lamp-schedule"}

        fountain.find_breaks(BEFORE, BEFORE, names=names)
        self.assertEqual(calls, [])
        added = edit("[[a note]]", "[[lamp-schedule]]")
        found = fountain.find_breaks(BEFORE, added, names=names)
        self.assertEqual(calls, [1])
        self.assertEqual([(b.line, b.code) for b in found], [(10, "note-names-document")])

    def test_a_script_with_no_vault_skips_the_note_check(self):
        added = edit("[[a note]]", "[[lamp-schedule]]")
        self.assertEqual(fountain.find_breaks(BEFORE, added, names=lambda: None), [])
        self.assertEqual(fountain.find_breaks(BEFORE, added), [])


if __name__ == "__main__":
    unittest.main()
