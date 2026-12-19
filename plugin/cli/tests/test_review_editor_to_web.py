"""Tests for moving a project set up before the browser surface to the browser:
`reviewlib.to_web(vault)`, its place at the head of `reviewlib.install`, the
automatic update that reaches it, and the preference line deciding the surface.

The interface these tests hold the builder to.

    reviewlib.to_web(vault)         with `review_editor` naming `obsidian`,
                                    `vscode` or `cursor` and no
                                    `review_prefers: markdown` line, rewrites the
                                    line to `review_editor: web`, writes
                                    `markdown_editor: <old name>` when the file has
                                    no `markdown_editor` line, keeps every other
                                    line byte for byte and returns one line:
                                    "reviews now open in your browser; the Markdown
                                    opens in <name> from the page; to review in
                                    <name> instead, run compass review --editor
                                    <name>". Any other file is left as it is and
                                    nothing is returned. The result may be a
                                    string or a list holding it; "nothing" is any
                                    falsy value.
    reviewlib.install(vault, ...)   runs `to_web` before any surface installs and
                                    returns its line.
    reviewlib.selected_surface      `review_prefers: markdown` makes a `.compass`
                                    document go to a Markdown editor, its absence
                                    to `web` (when a browser exists), whatever
                                    `review_editor` says.

Adversarial themes: a change that runs twice or never settles; an old editor
name lost when the project already named another `markdown_editor`; lookalike,
nested, commented or unknown `review_editor` lines treated as the setting; a
lookalike preference line counted as the preference; line endings, a byte-order
mark or a missing final newline damaged by the rewrite; a temporary file left
behind; the move running after the surfaces install; the preference line
beaten by `review_editor`.

No browser opens: every test installs its own browser lookup and records the
real `webbrowser.open`.
"""

import json
import os
import re
import shutil
import sys
import tempfile
import unittest
import webbrowser
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import review_surfaces  # noqa: E402
import reviewlib  # noqa: E402
import test_review_editor_selection as sel  # noqa: E402
import test_self_update as su  # noqa: E402
from commands import self_update  # noqa: E402

BROWSER = object()
PREFERENCE = "review_prefers: markdown"
SETTING_LINES = re.compile(rb"^(?:\xef\xbb\xbf)?(?:review_editor|markdown_editor)[ \t]*:")


def change_line(name):
    return (
        "reviews now open in your browser; the Markdown opens in "
        f"{name} from the page; to review in {name} instead, "
        f"run compass review --editor {name}"
    )


def lines_of(result):
    """The lines `to_web` or `install` returned, whatever container holds them."""
    if not result:
        return []
    if isinstance(result, str):
        return [result]
    return list(result)


def browser_stand_ins(case, present):
    """Install a browser lookup answering from `present()` and recorders in
    place of the browser surface's delivery, opener and service for the length
    of `case`; fail the test if the real `webbrowser.open` is reached."""
    from review_surfaces import web

    opened = []
    stand_ins = (
        ("find_browser", lambda: BROWSER if present() else None, True),
        ("deliver", lambda *args, **kwargs: None, False),
        ("open_browser", lambda *args, **kwargs: None, False),
        ("prepare", lambda *args, **kwargs: "web: stand-in", False),
    )
    for attr, value, create in stand_ins:
        patcher = mock.patch.object(web, attr, value, create=create)
        patcher.start()
        case.addCleanup(patcher.stop)
    patcher = mock.patch.object(webbrowser, "open", lambda url, *a, **k: opened.append(url) or False)
    patcher.start()
    case.addCleanup(patcher.stop)
    case.addCleanup(lambda: case.assertEqual(opened, [], "reached the real webbrowser.open"))


class ToWeb(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.vault = self.tmp / ".compass"
        (self.vault / "meta").mkdir(parents=True)
        self.plugin_yaml = self.vault / "meta" / "plugin.yaml"

    def put(self, data):
        self.plugin_yaml.write_bytes(data)

    def moved_row(self, label, data, name, markdown_editor=None):
        """`data` holds an unmarked old editor line: the file ends on `web`
        with the old name for Open, one line of each setting, every other line
        byte for byte, one result line, and no temporary file."""
        markdown_editor = markdown_editor or name
        self.put(data)
        returned = lines_of(reviewlib.to_web(self.vault))
        after = self.plugin_yaml.read_bytes()
        self.assertEqual(returned, [change_line(name)], label)
        self.assertEqual(reviewlib.review_editor(self.vault), "web", label)
        self.assertEqual(reviewlib.markdown_editor(self.vault), markdown_editor, label)
        counts = [len(re.findall(rb"(?m)^(?:\xef\xbb\xbf)?" + key + rb"[ \t]*:", after)) for key in (b"review_editor", b"markdown_editor")]
        self.assertEqual(counts, [1, 1], f"{label}: one line of each setting, got {after!r}")
        keep = lambda raw: [line for line in raw.splitlines(keepends=True) if not SETTING_LINES.match(line)]
        self.assertEqual(keep(after), keep(data), f"{label}: another line changed")
        if b"\r\n" in data:
            self.assertNotRegex(after.replace(b"\r\n", b""), rb"[\r\n]", f"{label}: line endings mixed")
        if data.startswith(b"\xef\xbb\xbf"):
            self.assertTrue(after.startswith(b"\xef\xbb\xbf"), f"{label}: byte-order mark lost")
        self.assertEqual(sorted(p.name for p in (self.vault / "meta").iterdir()), ["plugin.yaml"], label)

    def test_an_unmarked_markdown_editor_moves_to_web_and_nothing_else_does(self):
        """Adversarial where: the move loses the old editor (so Open on the
        page cannot open it), drops or reorders another line, damages CRLF,
        the byte-order mark or an unterminated last line, duplicates a
        setting, leaves a temporary file, or fires for a line that is not the
        top-level setting or a name the task does not list."""
        head = b"plugin:\n  name: compass\n  version: 0.30.0\n"
        moved = {
            "obsidian": head + b"review_editor: obsidian\nnotes: keep\n",
            "vscode": head + b"review_editor: vscode\nnotes: keep\n",
            "cursor": head + b"review_editor: cursor\nnotes: keep\n",
        }
        for name, data in moved.items():
            with self.subTest(f"{name} line"):
                self.moved_row(name, data, name)
        with self.subTest("the setting is the first line"):
            self.moved_row("first", b"review_editor: cursor\n" + head, "cursor")
        with self.subTest("an existing markdown_editor is kept"):
            self.moved_row("existing", head + b"review_editor: obsidian\nmarkdown_editor: vscode\nz: 1\n", "obsidian", "vscode")
        with self.subTest("an existing markdown_editor before the setting is kept"):
            self.moved_row("existing-before", head + b"markdown_editor: cursor\nreview_editor: obsidian\n", "obsidian", "cursor")
        with self.subTest("CRLF endings and a byte-order mark"):
            self.moved_row("crlf", b"\xef\xbb\xbf" + head.replace(b"\n", b"\r\n") + b"review_editor: vscode\r\nz: 1\r\n", "vscode")
        with self.subTest("the setting is an unterminated last line"):
            self.moved_row("no-newline", head + b"review_editor: obsidian", "obsidian")
        with self.subTest("another preference value does not count as the preference"):
            self.moved_row("other-preference", head + b"review_editor: obsidian\nreview_prefers: other\n", "obsidian")
        with self.subTest("a lookalike preference key does not count as the preference"):
            self.moved_row("lookalike", head + b"review_editor: obsidian\nreview_prefers_old: markdown\n", "obsidian")

        untouched = {
            "web already": head + b"review_editor: web\n",
            "no review_editor line": head,
            "empty file": b"",
            "the preference with obsidian": head + b"review_editor: obsidian\nreview_prefers: markdown\n",
            "the preference with vscode": head + b"review_editor: vscode\nreview_prefers: markdown\nz: 1\n",
            "the preference before the setting": b"review_prefers: markdown\nreview_editor: cursor\n",
            "a nested setting": b"plugin:\n  review_editor: obsidian\n",
            "a commented setting": b"# review_editor: obsidian\n",
            "a lookalike key": b"review_editor_old: obsidian\n",
            "a null value": b"review_editor: null\n",
            "a name no surface has": b"review_editor: emacs\n",
        }
        for label, data in untouched.items():
            with self.subTest(label):
                self.put(data)
                self.assertEqual(lines_of(reviewlib.to_web(self.vault)), [], label)
                self.assertEqual(self.plugin_yaml.read_bytes(), data, label)

    def test_a_vault_with_no_plugin_yaml_is_left_without_one(self):
        """Adversarial where: the move writes a plugin.yaml (a bare `web` line)
        into a vault that never had one."""
        self.assertEqual(lines_of(reviewlib.to_web(self.vault)), [])
        self.assertFalse(self.plugin_yaml.exists())

    def test_a_second_run_changes_nothing_and_returns_nothing(self):
        """Adversarial where: the move runs on every update and keeps
        returning its line, or writes a second `markdown_editor` line, or
        rewrites the file, so the notice repeats forever."""
        for name in ("obsidian", "vscode", "cursor"):
            with self.subTest(name):
                self.put(f"plugin:\n  name: compass\nreview_editor: {name}\n".encode())
                self.assertEqual(lines_of(reviewlib.to_web(self.vault)), [change_line(name)])
                once = self.plugin_yaml.read_bytes()
                self.assertEqual(lines_of(reviewlib.to_web(self.vault)), [])
                self.assertEqual(self.plugin_yaml.read_bytes(), once)

    def test_install_moves_the_project_before_any_surface_installs(self):
        """Adversarial where: `install` runs the surfaces first, so a surface
        (or the per-user extension rule) judges the project by its old editor,
        or `install` returns nothing and the update reports nothing."""
        seen = []

        def surface(name):
            class Recorder:
                NAME = name

                @staticmethod
                def install(vault, shipped_root=None):
                    seen.append((name, reviewlib.review_editor(vault)))
                    return None

            return Recorder

        with mock.patch.object(review_surfaces, "SURFACES", [surface("web"), surface("obsidian")]):
            self.put(b"review_editor: obsidian\n")
            returned = lines_of(reviewlib.install(self.vault))
            self.assertIn(change_line("obsidian"), returned)
            self.assertEqual(seen, [("web", "web"), ("obsidian", "web")])
            seen.clear()
            self.put(b"review_editor: obsidian\n" + PREFERENCE.encode() + b"\n")
            returned = lines_of(reviewlib.install(self.vault))
            self.assertEqual([line for line in returned if "browser" in line], [])
            self.assertEqual(seen, [("web", "obsidian"), ("obsidian", "obsidian")])


class AutomaticUpdate(su.SelfUpdateFixture):
    """A project set up before the browser surface reaches `web` through the
    session-start update, and is told once."""

    def setUp(self):
        super().setUp()
        browser_stand_ins(self, lambda: True)
        self.local_src = su.make_plugin_tree(self.project / "plugin", version="0.9.0")
        plugin_dir = self.local_src / "obsidian" / "compass-review"
        plugin_dir.mkdir(parents=True)
        for name in ("main.js", "manifest.json", "styles.css", "notes.js", "widgets/index.js", "character.js"):
            (plugin_dir / name).parent.mkdir(parents=True, exist_ok=True)
            (plugin_dir / name).write_text(f"// {name}", encoding="utf-8")
        fountain = Path(__file__).resolve().parents[2] / "obsidian" / "fountain"
        shutil.copytree(fountain, self.local_src / "obsidian" / "fountain")
        self.write_plugin_yaml(source=str(self.local_src))
        self.forbid_network()

    def test_an_apply_on_a_cursor_project_ends_on_web_and_says_so_once(self):
        """Adversarial where: the update installs surfaces but never calls the
        move, so the project keeps `cursor`; the line is missing from the
        session notice; the move repeats on the next update; or it damages the
        multi-line `notes` block the update file already holds."""
        with open(self.vault / "meta" / "plugin.yaml", "a", encoding="utf-8", newline="") as handle:
            handle.write("review_editor: cursor\n")
        result = self.perform(force=True)
        text = self.plugin_yaml()
        lines = text.splitlines()
        self.assertEqual([line for line in lines if line.startswith("review_editor")], ["review_editor: web"])
        self.assertEqual([line for line in lines if line.startswith("markdown_editor")], ["markdown_editor: cursor"])
        self.assertIn("keep me verbatim", text)
        self.assertIn(change_line("cursor"), result["notice"])
        again = self.perform(force=True)
        self.assertNotIn("reviews now open in your browser", again.get("notice") or "")
        self.assertEqual(self.plugin_yaml().count("markdown_editor"), 1)


class PreferenceDecides(sel.Selection):
    def setUp(self):
        super().setUp()
        self.has_browser = True
        browser_stand_ins(self, lambda: self.has_browser)

    def put_lines(self, *extra):
        with open(self.plugin_yaml, "a", encoding="utf-8", newline="") as handle:
            handle.write("".join(f"{line}\n" for line in extra))

    def test_the_preference_line_and_not_review_editor_decides_the_surface(self):
        """Adversarial where: `review_editor` is read before the preference, so
        an older `obsidian` line with no preference keeps Obsidian, a
        preference alone is sent to the browser, or `review_editor: web`
        beats the Markdown preference; `choose` and the doctor row each keep
        their own copy of the rule and disagree with `selected_surface`."""
        rows = (
            ("old obsidian line, no preference", dict(setting="obsidian", obsidian="listed"), (), "web"),
            ("old vscode line, no preference", dict(setting="vscode", commands=("code",), extension=True), (), "web"),
            ("the preference alone, Obsidian listed", dict(obsidian="listed"), (PREFERENCE,), "obsidian"),
            ("the preference alone, only VS Code ready", dict(commands=("code",), extension=True), (PREFERENCE,), "vscode"),
            ("the preference beside web", dict(setting="web", obsidian="listed"), (PREFERENCE,), "obsidian"),
            ("the preference beside a named editor", dict(setting="vscode", commands=("code",), extension=True, obsidian="listed"), (PREFERENCE,), "vscode"),
        )
        with self.fakes():
            for label, state, extra, expected in rows:
                with self.subTest(label):
                    self.arrange(**state)
                    self.put_lines(*extra)
                    self.assertEqual(reviewlib.selected_surface(self.vault).NAME, expected)
                    self.assertEqual(reviewlib.choose(self.spec)[0].NAME, expected)
                    self.assertRegex(reviewlib.editor_report(self.vault)[1], rf"^reviews open in {expected}")


if __name__ == "__main__":
    unittest.main()


def test_a_preference_line_written_by_hand_in_any_letter_case_is_read(tmp_path):
    """A `review_prefers: Markdown` line typed by hand keeps the project on
    its Markdown editor, as the lowercase line `--editor` writes does."""
    import reviewlib

    meta = tmp_path / ".compass" / "meta"
    meta.mkdir(parents=True)
    for value in ("Markdown", "MARKDOWN", "markdown"):
        (meta / "plugin.yaml").write_text(f"review_editor: obsidian\nreview_prefers: {value}\n", encoding="utf-8")
        assert reviewlib.prefers_markdown(tmp_path / ".compass"), value
