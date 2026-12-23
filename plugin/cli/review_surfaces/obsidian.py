"""Obsidian as a review surface, through the Compass Review plugin.

A request is delivered by opening
`obsidian://compass-review?vault=<vault id>&request=<request path>`, the
request path relative to the Obsidian vault root. The plugin raises the
window, shows the document with Approve and Needs changes buttons, and writes
the verdict beside the request. With `&at=first-question` the plugin shows
the first page that holds an open question, at that question; a review with a
page that starts its change tour when it loads opens at its top.

Obsidian is configured for a document when the document sits in an Obsidian
vault (the nearest ancestor holding `.obsidian/`) that Obsidian's own vault
list knows and whose `community-plugins.json` enables the plugin with its
files present and equal to the shipped ones. A plugin that is absent, off or
out of date is installed first (see `install_plugin`); a vault that still does
not read as `on` afterwards is not configured. The request's `file` is
relative to that vault root.
"""

import json
import os
import re
import subprocess
import sys
import tempfile
import urllib.parse
from pathlib import Path

import launchguard
import review_surfaces
from review_surfaces import foreground

NAME = "obsidian"
label = "Obsidian"
PLUGIN_ID = "compass-review"
PLUGIN_FILES = ("main.js", "manifest.json", "styles.css", "machine.js", "notes.js", "widgets/index.js", "character.js")
FOUNTAIN_FILES = ("main.js", "manifest.json", "styles.css", "LICENSE")
BUNDLED_PLUGINS = (
    {"id": PLUGIN_ID, "files": PLUGIN_FILES, "review": True},
    {"id": "fountain", "files": FOUNTAIN_FILES, "review": False},
)
UNVERSIONED_FILES = ("LICENSE",)
REINSTALL_STEPS = "reinstall Fountain from Obsidian's community plugins (Settings, Community plugins, Browse)"
RELOAD_FILE = "reload-request.json"
RELOAD_STEPS = (
    'trust the vault or enable community plugins, then run "Reload app without saving" '
    'before touching plugin switches; if the entry was dropped, switch Fountain on '
    'in Settings > Community plugins'
)
BASE_FILES = ("review-inbox.base", "lessons.base", "ideas.base")
ENABLE_STEPS = (
    "in Obsidian, open Settings, then Community plugins; if it shows "
    "\"Turn on community plugins\" (restricted mode), click it; then switch "
    "on Compass Review"
)


def obsidian_config_path():
    """Obsidian's global `obsidian.json` (the vault list) for this OS.
    `COMPASS_OBSIDIAN_CONFIG` overrides it."""
    override = os.environ.get("COMPASS_OBSIDIAN_CONFIG")
    if override:
        return Path(override)
    if sys.platform == "win32":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "obsidian" / "obsidian.json"


def find_obsidian_vault(path):
    """The nearest ancestor directory of `path` holding `.obsidian/`, or None."""
    current = Path(path).resolve()
    if current.is_file() or not current.exists():
        current = current.parent
    for candidate in (current, *current.parents):
        if (candidate / ".obsidian").is_dir():
            return candidate
    return None


def _same_path(a, b):
    return os.path.normcase(os.path.normpath(str(a))) == os.path.normcase(os.path.normpath(str(b)))


def vault_id(vault_root, config_path=None):
    """Obsidian's id for `vault_root`, or None when Obsidian does not list it
    or its vault list is missing or unreadable."""
    path = Path(config_path) if config_path else obsidian_config_path()
    try:
        vaults = json.loads(path.read_text(encoding="utf-8")).get("vaults", {})
    except (OSError, ValueError, AttributeError):
        return None
    if not isinstance(vaults, dict):
        return None
    for vid, entry in vaults.items():
        if isinstance(entry, dict) and entry.get("path") and _same_path(entry["path"], vault_root):
            return vid
    return None


def _bundle(plugin_id):
    return next(plugin for plugin in BUNDLED_PLUGINS if plugin["id"] == plugin_id)


def plugin_state(vault_root, plugin_id=PLUGIN_ID):
    """`absent`, `off`, or `on` for a bundled plugin's files and disk listing."""
    obsidian = Path(vault_root) / ".obsidian"
    files = ("main.js",) if plugin_id == PLUGIN_ID else _bundle(plugin_id)["files"]
    if any(not (obsidian / "plugins" / plugin_id / name).is_file() for name in files):
        return "absent"
    try:
        enabled = json.loads((obsidian / "community-plugins.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "off"
    return "on" if isinstance(enabled, list) and plugin_id in enabled else "off"


def plugin_current(vault_root, plugin_id=PLUGIN_ID):
    """Whether the bundled plugin is current in this vault.

    Complete newer Fountain versions are current. Other versions require
    matching shipped bytes. Fountain requires readable version manifests;
    Compass Review skips comparison of source files that are unavailable.
    """
    shipped = shipped_plugin_dir() if plugin_id == PLUGIN_ID else shipped_plugin_dir(plugin_id)
    folder = Path(vault_root) / ".obsidian" / "plugins" / plugin_id
    files = _bundle(plugin_id)["files"]
    if plugin_id == "fountain":
        try:
            if _version(folder, plugin_id)[1] > _version(shipped, plugin_id)[1]:
                return all((folder / name).is_file() for name in files)
        except (OSError, ValueError):
            return False
    for name in files:
        try:
            wanted = (shipped / name).read_bytes()
        except OSError:
            continue
        try:
            if (folder / name).read_bytes() != wanted:
                return False
        except OSError:
            return False
    return True


def _compass_vault_of(root):
    """The `.compass` directory the Obsidian vault at `root` is or holds, or
    `root` itself when it holds none."""
    root = Path(root)
    if root.name == ".compass":
        return root
    return root / ".compass" if (root / ".compass").is_dir() else root


def configuration(document):
    """`({"root", "vault_id"}, None)` when `document` can be reviewed in
    Obsidian, else `(None, reason)` naming what is missing. A plugin that is
    absent, off or out of date in a vault Obsidian lists is installed first,
    unless installing is switched off (see `review_surfaces.check_only`)."""
    root = find_obsidian_vault(document)
    if root is None:
        return None, f"no Obsidian vault contains {document}"
    vid = vault_id(root)
    if vid is None:
        return None, f"Obsidian does not list the vault {root}; open it once in Obsidian"
    state = plugin_state(root)
    if (state != "on" or not plugin_current(root)) and review_surfaces.may_install():
        try:
            install_plugin(_compass_vault_of(root), with_bases=False)
        except OSError as exc:
            return None, f"the Compass Review plugin could not be installed in {root} ({exc})"
        state = plugin_state(root)
    if state != "on":
        return None, f"the Compass Review plugin is {state} in {root}; `compass doctor` shows how to turn it on"
    return {"root": root, "vault_id": vid}, None


def installable(compass_vault):
    """True when a `.obsidian/` folder holds the project (see
    `find_obsidian_vault`), so a review can install the plugin there."""
    return find_obsidian_vault(compass_vault) is not None


def pending_step(compass_vault):
    """The one step only the human can take before reviews open here: opening
    the folder as a vault in Obsidian, which lists a vault only once it has
    been opened. None when Obsidian already lists the project's vault."""
    root = find_obsidian_vault(compass_vault)
    if root is not None and vault_id(root) is not None:
        return None
    target = root if root is not None else Path(compass_vault).resolve()
    return f"In Obsidian: Open folder as vault, {target}, then turn on Compass Review"


def prepare(compass_vault):
    """Create a vault when needed, install bundled plugins and add Bases.

    Compass Review is re-enabled; an existing Fountain enable choice is
    preserved. Obsidian's own vault list is left unchanged.
    """
    root = find_obsidian_vault(compass_vault)
    if root is None:
        root = Path(compass_vault).resolve()
        (root / ".obsidian").mkdir(parents=True, exist_ok=True)
    return install(compass_vault)


def unconfirmed_fix():
    """One line saying what to do when Obsidian has not picked up a request."""
    return ("reload Obsidian (command palette: \"Reload app without saving\") so it loads the "
            "Compass Review plugin; " + ENABLE_STEPS)


def deliver(context, request_path, at=None):
    """Open the request in Obsidian through the plugin's link. `at` is where the
    review opens (`first-question`); with none it opens at its top, and so does
    a review with a page that starts its change tour."""
    rel = Path(request_path).resolve().relative_to(Path(context["root"]).resolve()).as_posix()
    query = {"vault": context["vault_id"], "request": rel}
    if at:
        query["at"] = at
    open_uri("obsidian://compass-review?" + urllib.parse.urlencode(query, quote_via=urllib.parse.quote))


def resolve(request, compass_vault):
    """The document `request` names: its `file` under the Obsidian vault
    holding `compass_vault`, or None when no vault holds it."""
    root = find_obsidian_vault(compass_vault)
    if root is None or not isinstance(request.get("file"), str):
        return None
    return root / request["file"]


def has_focus():
    """True when the foreground window belongs to Obsidian. Windows only;
    elsewhere False, so the plugin always steps aside after a verdict."""
    return foreground.executable() == "obsidian.exe"


def open_uri(uri):
    """Hand `uri` to the OS handler for its scheme. False when launches are
    turned off and nothing was handed over, else True."""
    if launchguard.blocked(uri):
        return False
    if sys.platform == "win32":
        os.startfile(uri)
    elif sys.platform == "darwin":
        subprocess.run(["open", uri], check=False)
    else:
        subprocess.run(["xdg-open", uri], check=False)
    return True


def shipped_plugin_dir(plugin_id=PLUGIN_ID):
    """The requested plugin's folder under the obsidian assets beside the CLI."""
    return Path(__file__).resolve().parents[2] / "obsidian" / plugin_id


def shipped_bases_dir():
    """The Bases views shipped beside the plugin: `obsidian/bases/`."""
    return Path(__file__).resolve().parents[2] / "obsidian" / "bases"


def install_bases(compass_vault, src=None):
    """Copy each shipped Bases view into `compass_vault` when it is absent;
    a base the human has edited is never replaced. Returns the names written."""
    src = Path(src) if src else shipped_bases_dir()
    written = []
    for name in BASE_FILES:
        source, target = src / name, Path(compass_vault) / name
        if source.is_file() and not target.exists():
            target.write_bytes(source.read_bytes())
            written.append(name)
    return written


def _atomic_bytes(target, data):
    """Replace one file using a unique temporary file in its own directory."""
    target = Path(target)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        os.replace(temporary, target)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def _enabled(root):
    """The enabled ids and a diagnostic when the listing cannot be used."""
    listing = root / ".obsidian" / "community-plugins.json"
    try:
        enabled = json.loads(listing.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [], None
    except (OSError, ValueError):
        return None, f"{listing} does not parse or is unreadable, so it was not changed"
    if not isinstance(enabled, list) or any(not isinstance(item, str) for item in enabled):
        return None, f"{listing} is not a list of plugin ids, so it was not changed"
    return enabled, None


def _version(folder, plugin_id):
    """The manifest's version text and normalized numeric components."""
    manifest = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    version = manifest.get("version") if isinstance(manifest, dict) else None
    if (not isinstance(version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", version)
            or manifest.get("id") != plugin_id):
        raise ValueError("unreadable plugin version")
    parts = [int(part) for part in version.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    return version, tuple(parts)


_JS_TOKEN = re.compile(r'''//[^\r\n]*|/\*[\s\S]*?\*/|"(?:\\[\s\S]|[^"\\])*"|'(?:\\[\s\S]|[^'\\])*'|`(?:\\[\s\S]|[^`\\])*`|[\w$]+|[^\s]''')


def _literal_extension(token):
    """Decode JavaScript string escapes in a literal extension name."""
    if len(token) < 2 or token[0] not in ("'", '"', "`") or token[-1] != token[0]:
        return None
    if token[0] == "`" and "${" in token:
        return None

    def unescape(match):
        value = match.group()[1:]
        if value.startswith(("u", "x")) and len(value) > 1:
            try:
                return chr(int(value[1:].strip("{}"), 16))
            except ValueError:
                return value
        return {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v",
                "0": "\0", "\n": "", "\r": "", "\r\n": ""}.get(value, value)

    return re.sub(r"\\(?:u\{[0-9a-fA-F]+\}|u[0-9a-fA-F]{4}|x[0-9a-fA-F]{2}|\r\n|[\s\S])",
                  unescape, token[1:-1])


def _registers_fountain(source):
    """Whether a registerExtensions call has a literal list owning Fountain."""
    tokens = [token for token in _JS_TOKEN.findall(source) if not token.startswith(("//", "/*"))]
    for i, token in enumerate(tokens):
        if token != "registerExtensions" or tokens[i + 1:i + 3] != ["(", "["]:
            continue
        extensions = []
        j = i + 3
        while j < len(tokens):
            value = _literal_extension(tokens[j])
            if value is None:
                break
            extensions.append(value)
            j += 1
            if tokens[j:j + 1] == [","]:
                j += 1
            elif tokens[j:j + 1] != ["]"]:
                break
            if tokens[j:j + 1] == ["]"]:
                if "fountain" in extensions:
                    return True
                break
    return False


def _custom_extensions(settings):
    """The desktop and enabled mobile extension lists, validating their shape."""
    if not isinstance(settings, dict) or "types" not in settings:
        raise ValueError("types is missing")
    tables = [settings["types"]]
    mobile = settings.get("mobileSettings", {"enabled": False})
    if not isinstance(mobile, dict) or not isinstance(mobile.get("enabled"), bool):
        raise ValueError("mobileSettings.enabled is unreadable")
    if mobile["enabled"]:
        tables.append(mobile.get("types"))
    extensions = []
    for table in tables:
        if not isinstance(table, dict):
            raise ValueError("types is not a mapping")
        for values in table.values():
            if not isinstance(values, list) or any(not isinstance(value, str) for value in values):
                raise ValueError("types contains an unreadable extension list")
            extensions.extend(values)
    return extensions


def fountain_conflicts(root, enabled):
    """Diagnostics for enabled extension owners or unreadable conflict settings."""
    problems = []
    for plugin_id in dict.fromkeys(enabled):
        if plugin_id == "fountain":
            continue
        if not re.fullmatch(r"[A-Za-z0-9_-]+", plugin_id):
            problems.append(f"unreadable enabled plugin id: {plugin_id!r}")
            continue
        folder = root / ".obsidian" / "plugins" / plugin_id
        if not folder.is_dir():
            continue
        try:
            source = (folder / "main.js").read_text(encoding="utf-8")
            if _registers_fountain(source):
                problems.append(f"{plugin_id} owns the fountain extension")
            if plugin_id == "obsidian-custom-file-extensions-plugin":
                try:
                    settings = json.loads((folder / "data.json").read_text(encoding="utf-8"))
                except FileNotFoundError:
                    continue
                if "fountain" in _custom_extensions(settings):
                    problems.append(f"{plugin_id} settings own the fountain extension")
        except (OSError, ValueError) as exc:
            problems.append(f"unreadable conflict settings for {plugin_id}: {exc}")
    return problems


def _restore_unversioned(dest, src, files):
    """Copy each version-independent bundle file the installed copy lacks;
    returns the names restored."""
    restored = []
    for name in files:
        if name in UNVERSIONED_FILES and not (dest / name).is_file() and (src / name).is_file():
            _atomic_bytes(dest / name, (src / name).read_bytes())
            restored.append(name)
    return restored


def _install_one(root, plugin, src):
    """Install a bundle member; return detail, newly listed ids, success and
    whether the member was already in order (nothing written, nothing to act on)."""
    plugin_id, files = plugin["id"], plugin["files"]
    dest = root / ".obsidian" / "plugins" / plugin_id
    fresh = not dest.exists()
    preserve = False
    routine = True
    if plugin_id == "fountain" and not fresh:
        try:
            version, components = _version(dest, plugin_id)
        except (OSError, ValueError):
            if not (dest / "manifest.json").is_file():
                return f"fountain: manifest.json is missing from {dest}; installation left unchanged; {REINSTALL_STEPS}", [], False, False
            return f"fountain: unreadable installed version at {dest}; installation left unchanged; repair manifest.json", [], False, False
        try:
            preserve = components > _version(src, plugin_id)[1]
        except (OSError, ValueError):
            return f"fountain: unreadable shipped version at {src}; installation left unchanged; run compass self-update --force", [], False, False
    if preserve:
        detail = f"fountain: preserved newer version {version} in {dest}"
        restored = _restore_unversioned(dest, src, files)
        if restored:
            detail += f"; restored {', '.join(restored)}"
            routine = False
        gone = [name for name in files if name not in UNVERSIONED_FILES and not (dest / name).is_file()]
        if gone:
            detail += f"; {', '.join(gone)} missing from the newer copy: {REINSTALL_STEPS}"
            routine = False
    else:
        missing = [name for name in files if not (src / name).is_file()]
        if missing:
            return (f"{plugin_id}: skipped: shipped plugin files missing from {src}: {', '.join(missing)}; "
                    "run compass self-update --force", [], False, False)
        if plugin_id == "fountain":
            try:
                _version(src, plugin_id)
            except (OSError, ValueError):
                return f"fountain: unreadable shipped version at {src}; run compass self-update --force", [], False, False
        payload = {name: (src / name).read_bytes() for name in files}
        dest.mkdir(parents=True, exist_ok=True)
        # Publishing the manifest last lets version watchers see a complete copy.
        for name in sorted(files, key=lambda name: name == "manifest.json"):
            target, data = dest / name, payload[name]
            if not target.is_file() or target.read_bytes() != data:
                _atomic_bytes(target, data)
                routine = False
        detail = f"installed into {dest}"
    enabled, problem = _enabled(root)
    if problem:
        return f"{detail}; {problem}", [], False, False
    if plugin_id == "fountain":
        conflicts = fountain_conflicts(root, enabled)
        if conflicts:
            return (f"{detail}; Fountain enable choice unchanged: {'; '.join(conflicts)}; "
                    "resolve the extension owner or repair its settings, then switch Fountain on in Settings", [], True, False)
    added = []
    if plugin_id not in enabled and (plugin["review"] or fresh):
        enabled.append(plugin_id)
        _atomic_bytes(root / ".obsidian" / "community-plugins.json", (json.dumps(enabled, indent=2) + "\n").encode("utf-8"))
        added.append(plugin_id)
        routine = False
    elif plugin_id not in enabled:
        detail += "; Fountain remains off; " + RELOAD_STEPS
    return detail, added, True, routine


def install_plugin(compass_vault, src=None, bases_src=None, with_bases=True):
    """Install Compass Review, re-enable it and optionally add missing Bases.

    A missing vault is skipped. Unreadable listings are preserved and reported.
    """
    root = find_obsidian_vault(compass_vault)
    if root is None:
        return "skipped: no Obsidian vault holds this project"
    detail, _, success, _ = _install_one(root, _bundle(PLUGIN_ID), Path(src) if src else shipped_plugin_dir())
    bases = install_bases(compass_vault, bases_src) if success and with_bases else []
    return detail + (f"; added {', '.join(bases)}" if bases else "")


def _install(compass_vault, shipped_root):
    """Install bundled plugins and Bases, then publish a one-use app reload;
    returns the report and whether nothing changed and nothing needs attention."""
    root = find_obsidian_vault(compass_vault)
    if root is None:
        return "skipped: no Obsidian vault holds this project", True
    shipped = Path(shipped_root) / "obsidian" if shipped_root is not None else None
    lines, added, complete, quiet = [], [], True, True
    for plugin in BUNDLED_PLUGINS:
        plugin_id = plugin["id"]
        src = shipped / plugin_id if shipped else (
            shipped_plugin_dir() if plugin_id == PLUGIN_ID else shipped_plugin_dir(plugin_id))
        try:
            detail, additions, success, routine = _install_one(root, plugin, src)
            lines.append(detail)
            added.extend(additions)
            complete = complete and success
            quiet = quiet and routine
        except OSError as exc:
            complete = quiet = False
            lines.append(f"{plugin_id}: install failed: {exc}; run compass review --install")
    try:
        bases = install_bases(compass_vault, shipped / "bases" if shipped else None)
        if bases:
            quiet = False
            lines.append(f"added {', '.join(bases)}")
    except OSError as exc:
        complete = quiet = False
        lines.append(f"Bases install failed: {exc}")
    request = root / ".obsidian" / "plugins" / PLUGIN_ID / RELOAD_FILE
    if added and complete:
        try:
            enabled, problem = _enabled(root)
            if problem:
                raise OSError(problem)
            pending = []
            try:
                old = json.loads(request.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                old = None
            if isinstance(old, dict) and old.get("version") == 1 and isinstance(old.get("plugins"), list):
                pending = [p["id"] for p in BUNDLED_PLUGINS if p["id"] in old["plugins"] and p["id"] in enabled]
            data = {"version": 1, "plugins": list(dict.fromkeys(pending + added))}
            _atomic_bytes(request, (json.dumps(data) + "\n").encode("utf-8"))
            lines.append("automatic Obsidian app reload requested after editor and review saves")
        except (OSError, ValueError) as exc:
            lines.append(f"reload request could not be published: {exc}")
    if added or request.exists():
        quiet = False
        lines.append("If Compass Review is off, restricted mode is on, or automatic reload is unavailable: " + RELOAD_STEPS)
    return "; ".join(lines), quiet


def install(compass_vault, shipped_root=None):
    """Install bundled plugins and Bases, then publish a one-use app reload."""
    return _install(compass_vault, shipped_root)[0]


def refresh(compass_vault, shipped_root=None):
    """The same install, reporting an empty string when every file was already
    current and nothing needs the human's attention."""
    message, quiet = _install(compass_vault, shipped_root)
    return "" if quiet else message


def doctor(compass_vault):
    """`(status, detail, fix)` for reviewing in Obsidian. A project with no
    Obsidian vault is OK (it reviews in the terminal); a plugin that is
    absent or off WARNs with the fix; a plugin that is on is OK when Obsidian
    lists the vault and WARNs when it does not. The OK row names restricted
    mode, which Obsidian keeps outside the vault's files."""
    root = find_obsidian_vault(compass_vault)
    if root is None:
        return "OK", "no Obsidian vault; reviews happen in the terminal", None
    state = plugin_state(root)
    listed = vault_id(root) is not None
    where = "" if listed else "; Obsidian does not list this vault yet, open it once in Obsidian"
    if state == "absent":
        return ("WARN", f"Compass Review is not installed in {root}{where}",
                "run `compass review --install`, then " + ENABLE_STEPS)
    if state == "off":
        return "WARN", f"Compass Review is installed but off in {root}{where}", ENABLE_STEPS
    if not listed:
        return "WARN", f"Compass Review is on in {root}{where}", "open this vault once in Obsidian"
    return "OK", "Compass Review is on; if no review bar appears, " + ENABLE_STEPS, None


def extra_doctor_rows(compass_vault):
    """Complete doctor labels for the vault's bundled screenplay support."""
    return [("obsidian fountain", *_fountain_doctor(compass_vault))]


def _missing_files_fix(folder, missing):
    """The step that restores a Fountain copy lacking `missing` files: the
    install creates an absent copy, restores version-independent files and
    replaces an older or equal copy, and leaves a newer or unreadable copy as
    it is."""
    if not folder.exists() or all(name in UNVERSIONED_FILES for name in missing):
        return "run `compass review --install`"
    try:
        components = _version(folder, "fountain")[1]
        shipped = _version(shipped_plugin_dir("fountain"), "fountain")[1]
    except (OSError, ValueError):
        return REINSTALL_STEPS
    return REINSTALL_STEPS if components > shipped else "run `compass review --install`"


def _fountain_doctor(compass_vault):
    root = find_obsidian_vault(compass_vault)
    if root is None:
        return "OK", "no Obsidian vault; Fountain installation is skipped", None
    folder = root / ".obsidian" / "plugins" / "fountain"
    missing = [name for name in _bundle("fountain")["files"] if not (folder / name).is_file()]
    if missing:
        return ("WARN", f"Fountain is missing or incomplete in {folder}: {', '.join(missing)}",
                _missing_files_fix(folder, missing))
    try:
        version, _ = _version(folder, "fountain")
    except (OSError, ValueError):
        return "WARN", f"Fountain has an unreadable version in {folder}", "repair Fountain's manifest.json, then run `compass review --install`"
    enabled, problem = _enabled(root)
    if problem:
        return "WARN", f"Fountain {version}: {problem}", "repair community-plugins.json, then " + RELOAD_STEPS
    conflicts = fountain_conflicts(root, enabled)
    if conflicts:
        return ("WARN", f"Fountain {version}: {'; '.join(conflicts)}",
                "resolve the extension owner or repair its settings, then " + RELOAD_STEPS)
    if "fountain" not in enabled:
        return "WARN", f"Fountain {version} is installed but off", RELOAD_STEPS
    request = root / ".obsidian" / "plugins" / PLUGIN_ID / RELOAD_FILE
    if request.exists():
        return "WARN", f"Fountain {version} is listed; app reload is pending or needs recovery ({request})", RELOAD_STEPS
    return ("OK", f"Fountain {version} is installed and listed; the disk listing does not confirm a loaded view; "
            "trust the vault and reload Obsidian if the Fountain view is unavailable", None)
