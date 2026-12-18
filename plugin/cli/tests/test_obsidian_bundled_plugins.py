"""Bundled installs preserve bytes, user choices and recoverable failures."""

import json
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import reviewlib
import review_surfaces
from commands import doctor, review, self_update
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


def make_owner(root, plugin="other", source="this.registerExtensions(['txt'], 'text');"):
    folder = find_installed(root, plugin)
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "main.js").write_text(source, encoding="utf-8")
    return folder


def read_snapshot(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}


def read_fountain_row(root):
    rows = doctor._review_surface_checks(root)
    return next(row for row in rows if row.name == "obsidian fountain")


def test_install_preserves_all_four_bytes_and_existing_ids_once(vault):
    make_owner(vault)
    write_json(find_listing(vault), ["other"])
    (vault / "ideas.base").write_bytes(b"my base\r\n")
    message = obsidian.install(vault)
    assert "fountain" in message.lower(), "installation names its Fountain result"
    for name in FOUNTAIN_FILES:
        assert (find_installed(vault) / name).read_bytes() == (ASSETS / "fountain" / name).read_bytes()
    assert json.loads(find_listing(vault).read_text()) == ["other", "compass-review", "fountain"]
    request = json.loads(find_reload_path(vault).read_text())
    assert request == {"version": 1, "plugins": ["compass-review", "fountain"]}
    assert 'Reload app without saving' in message
    before = read_snapshot(vault)
    obsidian.install(vault)
    assert read_snapshot(vault) == before, "a repeated install preserves all bytes"
    assert (vault / "ideas.base").read_bytes() == b"my base\r\n"
    assert all((vault / name).is_file() for name in obsidian.BASE_FILES)


def test_later_install_preserves_disabled_fountain_and_reenables_review(vault):
    obsidian.install(vault)
    write_json(find_listing(vault), [])
    find_reload_path(vault).unlink()
    obsidian.install(vault)
    assert json.loads(find_listing(vault).read_text()) == ["compass-review"]
    assert "fountain" not in json.loads(find_reload_path(vault).read_text())["plugins"]


@pytest.mark.parametrize("version", ["0.35.0", "0.100.0", "1.0.0", "0.34.10"])
def test_newer_versions_preserve_every_installed_file(vault, version):
    folder = make_owner(vault, "fountain", "newer implementation")
    write_json(folder / "manifest.json", {"id": "fountain", "version": version})
    (folder / "styles.css").write_bytes(b"new styles")
    (folder / "LICENSE").write_bytes(b"new license")
    (folder / "data.json").write_bytes(b"settings")
    before = read_snapshot(folder)
    obsidian.install(vault)
    assert read_snapshot(folder) == before
    assert "fountain" not in json.loads(find_listing(vault).read_text())


@pytest.mark.parametrize("version", ["0.9.0", "0.34.2", "0.34"])
def test_version_comparison_is_numeric(vault, version):
    folder = make_owner(vault, "fountain", "old implementation")
    write_json(folder / "manifest.json", {"id": "fountain", "version": version})
    obsidian.install(vault)
    assert (folder / "main.js").read_bytes() == (ASSETS / "fountain" / "main.js").read_bytes()


@pytest.mark.parametrize("manifest", [b"{", b"[]", b"{}", b'{"version":true}',
                                       b'{"id":"fountain","version":"unreadable"}',
                                       b'{"id":"wrong","version":"0.35.0"}'])
def test_unreadable_installed_version_is_reported_without_overwriting(vault, manifest):
    folder = make_owner(vault, "fountain", "keep this")
    (folder / "manifest.json").write_bytes(manifest)
    before = read_snapshot(folder)
    message = obsidian.install(vault)
    assert read_snapshot(folder) == before
    assert "version" in message.lower()
    assert "fountain" in message.lower()
    assert not find_reload_path(vault).exists()


@pytest.mark.parametrize("data", [b"{broken\r\n", b' {"fountain":true}\n', b"null", b'["other",null]'])
def test_bad_listing_bytes_survive_and_no_reload_is_published(vault, data):
    find_listing(vault).write_bytes(data)
    message = obsidian.install(vault)
    assert find_listing(vault).read_bytes() == data
    assert all((find_installed(vault) / name).is_file() for name in FOUNTAIN_FILES)
    assert "not changed" in message
    assert not find_reload_path(vault).exists()


@pytest.mark.parametrize("source", [
    "this.registerExtensions(['txt', 'fountain'], 'custom');",
    'p.registerExtensions( [ "fountain", "txt" ], "custom")',
    "this.registerExtensions(\n[/* type */ 'fountain',], 'custom')",
    r"this.registerExtensions(['\x66ountain'], 'custom')",
    r'this.registerExtensions(["\u0066ountain"], "custom")',
    r"this.registerExtensions([`\u{66}ountain`], 'custom')",
])
def test_literal_conflicts_name_owner_and_copy_without_enabling(vault, source):
    make_owner(vault, "screenwriter", source)
    write_json(find_listing(vault), ["screenwriter"])
    message = obsidian.install(vault)
    assert all((find_installed(vault) / name).is_file() for name in FOUNTAIN_FILES)
    assert json.loads(find_listing(vault).read_text()) == ["screenwriter", "compass-review"]
    assert "screenwriter" in message
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "screenwriter" in row.detail


@pytest.mark.parametrize("data", [
    {"types": {"markdown": ["fountain"]}},
    {"types": {}, "mobileSettings": {"enabled": True, "types": {"text": ["fountain"]}}},
])
def test_custom_extension_desktop_and_mobile_conflicts(vault, data):
    folder = make_owner(vault, "obsidian-custom-file-extensions-plugin")
    write_json(folder / "data.json", data)
    write_json(find_listing(vault), [folder.name])
    message = obsidian.install(vault)
    assert "fountain" not in json.loads(find_listing(vault).read_text())
    assert folder.name in message


@pytest.mark.parametrize("data", [b"{", b"[]", b'{"types":null}', b'{"types":{"markdown":"fountain"}}',
                                       b'{"types":{},"mobileSettings":{"enabled":true}}'])
def test_unreadable_conflict_settings_do_not_enable(vault, data):
    folder = make_owner(vault, "obsidian-custom-file-extensions-plugin")
    (folder / "data.json").write_bytes(data)
    write_json(find_listing(vault), [folder.name])
    message = obsidian.install(vault)
    assert "fountain" not in json.loads(find_listing(vault).read_text())
    assert "unreadable" in message.lower()
    assert folder.name in message


def test_disabled_conflicts_and_disabled_mobile_settings_are_ignored(vault):
    make_owner(vault, "off", "this.registerExtensions(['fountain'], 'text')")
    folder = make_owner(vault, "obsidian-custom-file-extensions-plugin")
    write_json(folder / "data.json", {"types": {}, "mobileSettings": {"enabled": False, "types": {"text": ["fountain"]}}})
    write_json(find_listing(vault), [folder.name])
    obsidian.install(vault)
    assert "fountain" in json.loads(find_listing(vault).read_text())


def test_fountains_own_registration_is_not_a_conflict(vault):
    obsidian.install(vault)
    find_reload_path(vault).unlink()
    row = read_fountain_row(vault)
    assert row.status == "OK"
    assert "0.34.3" in row.detail and "reload" in row.detail.lower()


def test_missing_bundle_does_not_block_other_plugins(vault, tmp_path):
    shipped = tmp_path / "shipped"
    shutil.copytree(ASSETS / "compass-review", shipped / "obsidian" / "compass-review")
    message = obsidian.install(vault, shipped)
    assert obsidian.plugin_state(vault) == "on"
    assert not find_installed(vault).exists()
    assert "fountain" in message and "missing" in message
    assert not find_reload_path(vault).exists()


def test_no_vault_is_skipped_and_prepare_creates_one(tmp_path):
    root = tmp_path / ".compass"
    root.mkdir()
    assert "skipped" in obsidian.install(root)
    assert list(root.iterdir()) == []
    obsidian.prepare(root)
    assert "fountain" in json.loads(find_listing(root).read_text())


def test_nested_vault_discovery_uses_nearest_ancestor(vault):
    inner = vault / "projects" / "one" / ".compass"
    inner.mkdir(parents=True)
    obsidian.install(inner)
    assert (find_installed(vault) / "LICENSE").is_file()
    assert not (inner / ".obsidian").exists()
    assert (inner / "ideas.base").is_file()


def test_review_configuration_installs_only_review_with_no_argument_source_stub(vault, monkeypatch):
    document = vault / "doc.md"
    document.write_text("# Review", encoding="utf-8")
    write_json(Path(os.environ["COMPASS_OBSIDIAN_CONFIG"]), {"vaults": {"test": {"path": str(vault)}}})
    monkeypatch.setattr(obsidian, "shipped_plugin_dir", lambda: ASSETS / "compass-review")
    context, reason = obsidian.configuration(document)
    assert context is not None, reason
    assert not find_installed(vault).exists()
    assert not (vault / "ideas.base").exists()
    assert obsidian.plugin_current(vault)


def test_parameterized_state_and_current_detect_incomplete_fountain(vault):
    obsidian.install(vault)
    assert obsidian.plugin_state(vault, "fountain") == "on"
    assert obsidian.plugin_current(vault, "fountain")
    assert obsidian.shipped_plugin_dir("fountain") == ASSETS / "fountain"
    (find_installed(vault) / "LICENSE").unlink()
    assert obsidian.plugin_state(vault, "fountain") == "absent"
    assert not obsidian.plugin_current(vault, "fountain")


def test_doctor_states_are_read_only_and_rows_are_appended(vault, tmp_path):
    rows = doctor._review_surface_checks(vault)
    assert [row.name for row in rows] == ["obsidian review", "vscode review", "cursor review", "web review", "obsidian fountain"]
    assert read_fountain_row(tmp_path / "absent").status == "OK", "an absent vault needs no repair"
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "compass review --install" in row.fix
    obsidian.install(vault)
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "reload" in row.detail.lower()
    assert "Reload app without saving" in row.fix, "a pending reload names its recovery command"
    find_reload_path(vault).unlink()
    before = read_snapshot(vault)
    assert read_fountain_row(vault).status == "OK"
    assert read_snapshot(vault) == before, "doctor must leave every vault file unchanged"
    write_json(find_listing(vault), ["compass-review"])
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "Settings" in row.fix
    write_json(find_listing(vault), ["compass-review", "fountain"])
    (find_installed(vault) / "LICENSE").unlink()
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "compass review --install" in row.fix


def test_optional_doctor_rows_keep_complete_labels_and_surface_order(vault, monkeypatch):
    fake = SimpleNamespace(NAME="custom", doctor=lambda root: ("OK", "review", None),
                           extra_doctor_rows=lambda root: [("custom extra", "WARN", "extra", "repair")])
    monkeypatch.setattr(review_surfaces, "SURFACES", [fake, obsidian])
    assert [row.name for row in doctor._review_surface_checks(vault)] == [
        "custom review", "obsidian review", "custom extra", "obsidian fountain"]


@pytest.mark.parametrize("selected", ["vscode", "cursor"])
def test_selected_install_includes_existing_obsidian_vault(vault, monkeypatch, selected, capsys):
    calls = []
    fake = SimpleNamespace(NAME=selected, install=lambda root, shipped: calls.append(root) or "installed")
    monkeypatch.setattr(review_surfaces, "SURFACES", [obsidian, fake])
    monkeypatch.setattr(reviewlib, "selected_surface", lambda root: fake)
    assert review.run(["--install", "--selected"]) == 0
    assert "fountain" in json.loads(find_listing(vault).read_text())
    assert calls == [vault]
    assert "fountain" in capsys.readouterr().out


def test_failed_file_or_listing_write_never_publishes_reload(vault, monkeypatch):
    original = os.replace
    def fail(source, target):
        if Path(target).name == "community-plugins.json":
            raise PermissionError("read only listing")
        original(source, target)
    monkeypatch.setattr(os, "replace", fail)
    message = obsidian.install(vault)
    assert "read only listing" in message
    assert not find_reload_path(vault).exists()


@pytest.mark.parametrize("source", [
    "// this.registerExtensions(['fountain'], 'text')\nmodule.exports = {};",
    "/* this.registerExtensions(['fountain'], 'text') */",
    'const help = "this.registerExtensions([\'fountain\'], \'text\')";',
    "this.registerExtensions(['fountain-note'], 'text');",
])
def test_only_actual_literal_fountain_registrations_conflict(vault, source):
    make_owner(vault, "help", source)
    write_json(find_listing(vault), ["help"])
    obsidian.install(vault)
    assert "fountain" in json.loads(find_listing(vault).read_text())


def test_existing_enabled_choice_survives_a_conflict_and_newer_version(vault):
    obsidian.install(vault)
    make_owner(vault, "screenwriter", "this.registerExtensions(['fountain'], 'text')")
    write_json(find_listing(vault), ["fountain", "screenwriter", "compass-review"])
    write_json(find_installed(vault) / "manifest.json", {"id": "fountain", "version": "0.35.0"})
    before = find_listing(vault).read_bytes()
    message = obsidian.install(vault)
    assert find_listing(vault).read_bytes() == before
    assert "preserved newer version 0.35.0" in message
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "screenwriter" in row.detail


def test_reload_is_published_after_every_plugin_and_listing_write(vault, monkeypatch):
    replace = os.replace
    events = []

    def record_replacement(source, target):
        target = Path(target)
        if target == find_reload_path(vault):
            for plugin_id, names in (("compass-review", obsidian.PLUGIN_FILES), ("fountain", FOUNTAIN_FILES)):
                for name in names:
                    assert (find_installed(vault, plugin_id) / name).read_bytes() == (ASSETS / plugin_id / name).read_bytes()
            assert json.loads(find_listing(vault).read_text()) == ["compass-review", "fountain"]
        events.append(target)
        replace(source, target)

    monkeypatch.setattr(os, "replace", record_replacement)
    obsidian.install(vault)
    assert events[-1] == find_reload_path(vault)
    assert not list(vault.rglob("*.tmp"))


def test_failed_bundle_copy_keeps_other_plugin_installable(vault, monkeypatch):
    replace = os.replace

    def fail(source, target):
        if Path(target) == find_installed(vault) / "LICENSE":
            raise PermissionError("license write denied")
        replace(source, target)

    monkeypatch.setattr(os, "replace", fail)
    message = obsidian.install(vault)
    assert "license write denied" in message
    assert obsidian.plugin_state(vault) == "on"
    assert not find_reload_path(vault).exists()
    assert "fountain" not in json.loads(find_listing(vault).read_text())


def test_doctor_reports_unreadable_versions_and_conflict_settings(vault):
    obsidian.install(vault)
    find_reload_path(vault).unlink()
    manifest = find_installed(vault) / "manifest.json"
    manifest.write_bytes(b"{}")
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "version" in row.detail and "manifest" in row.fix
    manifest.write_bytes((ASSETS / "fountain" / "manifest.json").read_bytes())
    find_listing(vault).write_bytes(b"{broken")
    before = read_snapshot(vault)
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "community-plugins.json" in row.fix
    assert read_snapshot(vault) == before
    (make_owner(vault, "unreadable") / "main.js").write_bytes(b"\xff\xfe\xff")
    write_json(find_listing(vault), ["compass-review", "fountain", "unreadable"])
    row = read_fountain_row(vault)
    assert row.status == "WARN" and "unreadable" in row.detail


@pytest.mark.parametrize("mode", ["local", "repository"])
@pytest.mark.parametrize("problem", ["reload", "conflict", "listing", "missing"])
def test_self_update_real_apply_reports_same_version_install_results(vault, tmp_path, monkeypatch, mode, problem):
    source = make_plugin_tree(vault.parent / "plugin" if mode == "local" else tmp_path / "source", version="9.9.9")
    shutil.copytree(ASSETS, source / "obsidian")
    if problem == "conflict":
        make_owner(vault, "screenwriter", "this.registerExtensions(['fountain'], 'text')")
        write_json(find_listing(vault), ["screenwriter"])
    elif problem == "listing":
        find_listing(vault).write_bytes(b"{broken")
    elif problem == "missing":
        (source / "obsidian" / "fountain" / "LICENSE").unlink()
    (vault / "meta").mkdir()
    (vault / "meta" / "plugin.yaml").write_text(
        f"plugin:\n  version: 9.9.9\n  source: {source}\n  repository: https://example.invalid/repo\n", encoding="utf-8")
    monkeypatch.setattr(review_surfaces, "SURFACES", [obsidian])
    monkeypatch.setattr("hostlib.effective_hosts", lambda root: ["claude-code"])
    monkeypatch.setattr(self_update, "_ls_remote", lambda repository: "abc123")
    def clone(repository, dest):
        shutil.copytree(source, Path(dest) / "clone" / "plugin")
        return True
    monkeypatch.setattr(self_update, "_clone", clone)
    result = self_update.perform(vault, force=True, apply_models=False)
    assert result["status"] == ("applied-local" if mode == "local" else "updated")
    notice = result.get("notice") or ""
    assert "fountain" in notice.lower()
    expected = {"reload": "Reload app without saving", "conflict": "screenwriter", "listing": "not changed", "missing": "LICENSE"}
    assert expected[problem] in notice
    if problem == "reload":
        for name in FOUNTAIN_FILES:
            assert (find_installed(vault) / name).read_bytes() == (ASSETS / "fountain" / name).read_bytes()
