"""Adversarial probes of bundled-plugin installs, reload requests and notices."""

import json
import os
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import review_surfaces
from commands import doctor, self_update
from review_surfaces import obsidian
from test_self_update import make_plugin_tree


ASSETS = Path(__file__).resolve().parents[2] / "obsidian"
FOUNTAIN_FILES = ("main.js", "manifest.json", "styles.css", "LICENSE")
RELOAD_FILE = "reload-request.json"


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data), encoding="utf-8")


@pytest.fixture(name="vault")
def make_vault(tmp_path, monkeypatch):
    root = tmp_path / "project" / ".compass"
    (root / ".obsidian").mkdir(parents=True)
    monkeypatch.setenv("COMPASS_OBSIDIAN_CONFIG", str(tmp_path / "obsidian.json"))
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(root.parent))
    return root


def find_listing(root):
    return root / ".obsidian" / "community-plugins.json"


def find_installed(root, plugin="fountain"):
    return root / ".obsidian" / "plugins" / plugin


def find_reload_path(root):
    return find_installed(root, "compass-review") / RELOAD_FILE


def read_fountain_row(root):
    rows = doctor._review_surface_checks(root)
    return next(row for row in rows if row.name == "obsidian fountain")


def build_refresh_project(vault, monkeypatch):
    """A project whose local plugin source carries both bundled plugins."""
    source = make_plugin_tree(vault.parent / "plugin", version="9.9.9")
    shutil.copytree(ASSETS, source / "obsidian")
    (vault / "meta").mkdir(exist_ok=True)
    (vault / "meta" / "plugin.yaml").write_text(
        f"plugin:\n  version: 9.9.9\n  source: {source}\n  repository: https://example.invalid/repo\n",
        encoding="utf-8")
    monkeypatch.setattr(review_surfaces, "SURFACES", [obsidian])
    monkeypatch.setattr("hostlib.effective_hosts", lambda root: ["claude-code"])


def test_manifest_version_moves_past_the_release_that_lacked_the_reload_handler():
    """Adversarial where: the review plugin's main.js gains a reload-request
    handler but its manifest keeps the version that older copies already
    report, so a running Obsidian's version watcher never loads the handler."""
    handler = (ASSETS / "compass-review" / "main.js").read_text(encoding="utf-8")
    assert "reload-request.json" in handler
    manifest = json.loads((ASSETS / "compass-review" / "manifest.json").read_text(encoding="utf-8"))
    version = tuple(int(part) for part in manifest["version"].split("."))
    assert version > (0, 8, 5), manifest["version"]


def test_same_version_refresh_with_nothing_to_report_prints_no_notice(vault, monkeypatch):
    """Adversarial where: surface install lines are carried into the update
    notice even when no vault exists and nothing failed, so every same-version
    refresh prints a notice naming skipped surfaces."""
    shutil.rmtree(vault / ".obsidian")
    build_refresh_project(vault, monkeypatch)
    result = self_update.perform(vault, force=True, apply_models=False)
    assert result["status"] == "applied-local"
    assert result["notice"] is None, result["notice"]


def test_same_version_refresh_after_the_reload_was_consumed_prints_no_notice(vault, monkeypatch):
    """Adversarial where: a refresh that changes nothing in an Obsidian vault
    (every file current, the one-use reload already consumed) still prints the
    install path lines as if they were problems."""
    build_refresh_project(vault, monkeypatch)
    self_update.perform(vault, force=True, apply_models=False)
    find_reload_path(vault).unlink()
    result = self_update.perform(vault, force=True, apply_models=False)
    assert result["notice"] is None, result["notice"]


@pytest.mark.parametrize("garbage", [b"{", b"", b"[]", b"null"])
def test_unusable_old_reload_request_does_not_block_a_new_one(vault, garbage):
    """Adversarial where: a truncated or foreign request file left in the
    review plugin folder makes every later install fail to publish its reload
    request, though the files and the enabled listing were already written."""
    find_reload_path(vault).parent.mkdir(parents=True)
    find_reload_path(vault).write_bytes(garbage)
    obsidian.install(vault)
    request = json.loads(find_reload_path(vault).read_text(encoding="utf-8"))
    assert request == {"version": 1, "plugins": ["compass-review", "fountain"]}


def test_listed_plugin_with_no_folder_owns_no_extension(vault):
    """Adversarial where: an enabled-list entry whose plugin folder is gone
    (a synced list, an uninstalled plugin) is reported as unreadable conflict
    settings and keeps Fountain permanently unenabled."""
    write_json(find_listing(vault), ["ghost"])
    message = obsidian.install(vault)
    assert "fountain" in json.loads(find_listing(vault).read_text(encoding="utf-8")), message


def test_custom_extensions_plugin_without_saved_settings_owns_no_extension(vault):
    """Adversarial where: the custom-extensions plugin enabled before it ever
    saved settings has no data.json, which means its defaults, yet the missing
    file is treated as unreadable settings and blocks enabling Fountain."""
    folder = find_installed(vault, "obsidian-custom-file-extensions-plugin")
    folder.mkdir(parents=True)
    (folder / "main.js").write_text("module.exports = {};", encoding="utf-8")
    write_json(find_listing(vault), [folder.name])
    message = obsidian.install(vault)
    assert "fountain" in json.loads(find_listing(vault).read_text(encoding="utf-8")), message


def test_newer_fountain_missing_a_file_is_not_left_with_a_repair_that_does_nothing(vault):
    """Adversarial where: doctor tells the human to run the install for a
    newer Fountain missing LICENSE, and the install preserves the newer copy
    without restoring the file, so the warning never clears."""
    obsidian.install(vault)
    find_reload_path(vault).unlink()
    manifest = find_installed(vault) / "manifest.json"
    data = json.loads(manifest.read_text(encoding="utf-8"))
    data["version"] = "9.0.0"
    write_json(manifest, data)
    (find_installed(vault) / "LICENSE").unlink()
    assert read_fountain_row(vault).status == "WARN"
    obsidian.install(vault)
    row = read_fountain_row(vault)
    assert row.status == "OK", (row.detail, row.fix)


def test_surface_rows_precede_the_fountain_row_in_label_order(vault):
    """Adversarial where: the optional Fountain row lands before a review
    surface row or an extra row is added without its complete label."""
    names = [row.name for row in doctor._review_surface_checks(vault)]
    reviews = [name for name in names if name.endswith(" review")]
    assert names == reviews + ["obsidian fountain"]


def test_failed_listing_replace_leaves_no_temporary_files_and_the_old_bytes(vault, monkeypatch):
    """Adversarial where: an interrupted replace leaves a partial listing or a
    stray temporary file in the Obsidian folder."""
    original = b'["other"]'
    find_listing(vault).write_bytes(original)
    real = os.replace

    def fail_listing_replace(src, dst):
        if Path(dst).name == "community-plugins.json":
            raise OSError("disk full")
        return real(src, dst)

    monkeypatch.setattr(os, "replace", fail_listing_replace)
    message = obsidian.install(vault)
    assert find_listing(vault).read_bytes() == original
    assert not find_reload_path(vault).exists()
    assert not list((vault / ".obsidian").rglob("*.tmp")), message


def test_republished_request_drops_ids_the_human_disabled_and_any_recorded_error(vault):
    """Adversarial where: a retained request keeps a plugin the human has
    since switched off, or keeps its recorded error, so the new request
    reloads for a disabled plugin or the running plugin never retries it."""
    obsidian.install(vault)
    write_json(find_reload_path(vault), {"version": 1, "plugins": ["fountain"], "error": "reload failed"})
    write_json(find_listing(vault), ["other"])
    obsidian.install(vault)
    request = json.loads(find_reload_path(vault).read_text(encoding="utf-8"))
    assert request == {"version": 1, "plugins": ["compass-review"]}
