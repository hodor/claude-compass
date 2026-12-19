"""Runs the Compass Review Obsidian plugin's Node test harnesses
(`plugin/obsidian/tests/test_main.js` and `test_notes.js`) inside the Python
suite, so a broken plugin fails the same run as a broken CLI. Skipped when
Node is absent."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_DIR = Path(__file__).resolve().parents[2] / "obsidian"
HARNESS = PLUGIN_DIR / "tests" / "test_main.js"
NOTES_HARNESS = PLUGIN_DIR / "tests" / "test_notes.js"
MAIN = PLUGIN_DIR / "compass-review" / "main.js"
NOTES = PLUGIN_DIR / "compass-review" / "notes.js"


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ObsidianPluginHarness(unittest.TestCase):
    def test_main_js_parses(self):
        result = subprocess.run(["node", "--check", str(MAIN)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_harness_passes(self):
        result = subprocess.run(["node", "--test", str(HARNESS)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])
        self.assertIn("# fail 0", result.stdout)

    def test_notes_js_parses(self):
        result = subprocess.run(["node", "--check", str(NOTES)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_notes_harness_passes(self):
        result = subprocess.run(["node", "--test", str(NOTES_HARNESS)], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])
        self.assertIn("# fail 0", result.stdout)


class ShippedPluginFiles(unittest.TestCase):
    def test_manifest_names_the_id_the_obsidian_surface_checks(self):
        import json
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from review_surfaces import obsidian
        manifest = json.loads((PLUGIN_DIR / "compass-review" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["id"], obsidian.PLUGIN_ID)
        self.assertTrue(manifest["isDesktopOnly"])
        for name in ("main.js", "manifest.json", "styles.css"):
            self.assertTrue((PLUGIN_DIR / "compass-review" / name).is_file(), name)


class NoteLayerShipping(unittest.TestCase):
    """The note layer `notes.js` is one of the review plugin's own files: listed
    for the install, copied by it and kept current by it, and never required of
    the Fountain plugin, whose file list is built from the same tuple."""

    @staticmethod
    def surface():
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from review_surfaces import obsidian
        return obsidian

    def test_the_review_plugin_lists_the_note_layer_and_every_listed_file_ships(self):
        """Adversarial where: notes.js is missing from PLUGIN_FILES, so an
        install or an update leaves Obsidian without the layer and the page
        shows no notes; or a listed file is not in the shipped folder."""
        obsidian = self.surface()
        self.assertIn("notes.js", obsidian.PLUGIN_FILES)
        review = next(p for p in obsidian.BUNDLED_PLUGINS if p["id"] == obsidian.PLUGIN_ID)
        self.assertIn("notes.js", review["files"])
        for name in obsidian.PLUGIN_FILES:
            self.assertTrue((PLUGIN_DIR / "compass-review" / name).is_file(), name)

    def test_install_copies_the_layer_for_review_only_and_an_install_without_it_is_out_of_date(self):
        """Adversarial where: notes.js joins the Fountain plugin's file list
        (it is built from PLUGIN_FILES) so Fountain, which has no such file, is
        skipped as incomplete; the layer is not copied into the vault; or a
        vault whose installed copy lacks the layer counts as current, so an
        update never brings it."""
        obsidian = self.surface()
        shipped = PLUGIN_DIR / "compass-review" / "notes.js"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            vault = tmp / "project" / ".compass"
            (vault / ".obsidian").mkdir(parents=True)
            env = {"COMPASS_OBSIDIAN_CONFIG": str(tmp / "obsidian.json"), "CLAUDE_PROJECT_DIR": str(vault.parent)}
            with mock.patch.dict(os.environ, env):
                fountain = next(p for p in obsidian.BUNDLED_PLUGINS if p["id"] == "fountain")
                self.assertNotIn("notes.js", fountain["files"])
                obsidian.install(vault)
                folder = vault / ".obsidian" / "plugins" / "compass-review"
                self.assertEqual((folder / "notes.js").read_bytes(), shipped.read_bytes())
                installed_fountain = vault / ".obsidian" / "plugins" / "fountain"
                for name in ("main.js", "manifest.json", "styles.css", "LICENSE"):
                    self.assertTrue((installed_fountain / name).is_file(), f"fountain {name}")
                self.assertFalse((installed_fountain / "notes.js").exists())
                self.assertTrue(obsidian.plugin_current(vault))
                for name, damage in (
                    ("a vault installed before the layer existed", lambda: (folder / "notes.js").rename(folder / "notes.js.moved")),
                    ("a vault holding another copy of the layer", lambda: (folder / "notes.js").write_bytes(b"// an older copy\n")),
                ):
                    with self.subTest(name=name):
                        damage()
                        self.assertFalse(obsidian.plugin_current(vault), "an install without the shipped layer is not current")
                        obsidian.install(vault)
                        self.assertEqual((folder / "notes.js").read_bytes(), shipped.read_bytes())
                        self.assertTrue(obsidian.plugin_current(vault))

    def test_the_widgets_file_in_its_folder_is_listed_installed_and_kept_current(self):
        """Adversarial where: widgets/index.js is left out of PLUGIN_FILES so Obsidian
        boots the layer with no widget types; the install writes it flat or not at all
        because its folder is missing in the vault; or an installed copy that differs
        or is absent counts as current."""
        obsidian = self.surface()
        self.assertIn("widgets/index.js", obsidian.PLUGIN_FILES)
        shipped = PLUGIN_DIR / "compass-review" / "widgets" / "index.js"
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            vault = tmp / "project" / ".compass"
            (vault / ".obsidian").mkdir(parents=True)
            env = {"COMPASS_OBSIDIAN_CONFIG": str(tmp / "obsidian.json"), "CLAUDE_PROJECT_DIR": str(vault.parent)}
            with mock.patch.dict(os.environ, env):
                obsidian.install(vault)
                installed = vault / ".obsidian" / "plugins" / "compass-review" / "widgets" / "index.js"
                self.assertEqual(installed.read_bytes(), shipped.read_bytes())
                self.assertFalse((installed.parent.parent / "index.js").exists(), "the file is not installed flat")
                self.assertTrue(obsidian.plugin_current(vault))
                installed.write_bytes(b"// an older copy\n")
                self.assertFalse(obsidian.plugin_current(vault))
                obsidian.install(vault)
                self.assertEqual(installed.read_bytes(), shipped.read_bytes())
                installed.parent.rename(installed.parent.with_name("widgets.moved"))
                self.assertFalse(obsidian.plugin_current(vault))
                obsidian.install(vault)
                self.assertEqual(installed.read_bytes(), shipped.read_bytes())


if __name__ == "__main__":
    unittest.main()
