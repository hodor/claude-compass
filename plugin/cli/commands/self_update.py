"""`compass self-update` - refresh this project's Compass install (ADR-015).

Run by the SessionStart(startup) hook, so every session begins on the current
Compass with no human action (SPEC-020; updating is mandatory, D-01 - no
opt-out, no pin). Also runnable by hand; `--force` bypasses the throttle and
the sha gate.

The check is cheap by design: a sentinel gives rapid restarts a 1-hour floor,
and `plugin.yaml`'s recorded `commit:` lets `git ls-remote` decide "current"
without cloning. Only a moved sha clones (shallow, to a temp dir, verified
before a single installed file is touched) and applies the same file set
`/compass:update` copies: agents, rules, skills, the CLI, the hooks manifest,
hook registration merged into `.claude/settings.json`, model policy applied,
`plugin.yaml` rewritten in place with unknown lines preserved.

A `source:` that resolves inside the project root is the dev repo
bootstrapping itself: the local `plugin/` dir is the canonical source there,
so it is applied directly and the network is never consulted.

Each update records the sha256 of every agent, rule, and skill file it
installs in `.compass/meta/installed.json`. The next update compares each
installed file with that record before replacing or retiring it, and saves a
file that differs byte-for-byte under `.compass/meta/local/kept/`, naming it
in the notice. Its own local-addition block, its line endings and trailing
newlines, and the `model:` and `effort:` lines `apply-models` writes into an
agent are not differences. A project with no record counts every file as
unedited.
`--keep-edits <src>` does the same save and record without copying
anything; `/compass:update` runs it before its own copy step, and it exits
1 when `src` holds no plugin.

The CLI and editor bundles install file by file: each folder's
`.compass-shipped` lists what the install copied, the next install removes
only listed files it no longer ships, and every other file there, such as a
project's own tools under `.claude/cli/`, is left in place.
`--install-tree <src> <dest>` runs that copy for the setup and update skills.

The review service installs as `service/bin/manifest.json`, the binary of this
system, out of the builds the plugin carries, and `service/assets/`, the
scripts, styles and words it shows.
`--install-service <plugin root> <dest>` runs that copy for the setup and
update skills.

An update run exits 0 and stays silent unless an update landed - SessionStart
stdout enters model context, so the single "updated X -> Y" line reaches the
session exactly when its tooling changed. Updates and failures append to
`.compass/tmp/self-update.log`; no-op checks are not logged.

The hook run (`--hook`) also adds the session's project to the machine's
project list (`reviewprojects`), whether or not a check is due.
"""

import datetime
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import proctree
import tmplib
import vaultlib
from commands import overlay as overlay_mod

SENTINEL = "tmp/.self-update-check"
INSTALLED_FILE = "meta/installed.json"
LOG_FILE = "tmp/self-update.log"
RECHECK_FLOOR_SECONDS = 3600
NETWORK_TIMEOUT = 15

# Compass skills that no longer exist; their installed dirs are removed on
# update so a stale command does not linger. User-authored skills are never
# touched - only these exact names.
RETIRED_SKILLS = ["bootstrap", "taxonomize", "tree"]


def _read_plugin_yaml(vault_root):
    """Parse the flat `key: value` lines of meta/plugin.yaml into a dict.
    Returns (fields, raw_text); ({}, None) when the file is missing."""
    path = Path(vault_root) / "meta" / "plugin.yaml"
    if not path.is_file():
        return {}, None
    text = vaultlib.read_vault_text(path)
    fields = {}
    for line in text.split("\n"):
        stripped = line.strip()
        if ":" in stripped and not stripped.startswith(("#", "-", "|")):
            key, _, value = stripped.partition(":")
            if key not in fields and value.strip():
                fields[key.strip()] = value.strip()
    return fields, text


def _write_plugin_yaml(vault_root, raw, updates):
    """Rewrite known `key: value` lines in place, preserving every other line
    (notes blocks included) verbatim. A key absent from the file is inserted
    after `version:`."""
    lines = raw.split("\n")
    seen = set()
    for i, line in enumerate(lines):
        stripped = line.strip()
        key = stripped.partition(":")[0].strip()
        if key in updates and not stripped.startswith(("#", "-", "|")):
            indent = line[: len(line) - len(line.lstrip())]
            lines[i] = f"{indent}{key}: {updates[key]}"
            seen.add(key)
    missing = [k for k in updates if k not in seen]
    if missing:
        for i, line in enumerate(lines):
            if line.strip().startswith("version:"):
                indent = line[: len(line) - len(line.lstrip())]
                for offset, key in enumerate(missing, start=1):
                    lines.insert(i + offset, f"{indent}{key}: {updates[key]}")
                break
    vaultlib.write_text_lf(
        Path(vault_root) / "meta" / "plugin.yaml", "\n".join(lines)
    )


def _log(vault_root, message):
    try:
        path = Path(vault_root) / LOG_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        with open(path, "a", encoding="utf-8", newline="\n") as handle:
            handle.write(f"{stamp} {message}\n")
    except OSError:
        pass


def _ls_remote(repository, timeout=NETWORK_TIMEOUT):
    """Return the remote HEAD sha, or None when unreachable (offline, no
    git, bad URL - all the same silent skip)."""
    try:
        result = subprocess.run(
            ["git", "ls-remote", repository, "HEAD"],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout.split()[0]


def _clone(repository, dest):
    """Shallow-clone into dest/clone; the plugin dir is dest/clone/plugin.
    Returns False when the clone fails."""
    try:
        result = subprocess.run(
            ["git", "clone", "--depth=1", repository, str(Path(dest) / "clone")],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return result.returncode == 0


def _plugin_version(src):
    try:
        data = json.loads(
            (Path(src) / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8")
        )
        return data.get("version")
    except (OSError, ValueError):
        return None


# Lists, one relative path per line, the files an install copied into a
# folder; the next install retires only the listed files it no longer ships.
SHIPPED_LIST = ".compass-shipped"


def _shipped_paths(src):
    """Relative POSIX paths of every file under src, `__pycache__` skipped."""
    src = Path(src)
    return sorted(
        p.relative_to(src).as_posix()
        for p in src.rglob("*")
        if p.is_file() and "__pycache__" not in p.relative_to(src).parts
    )


def _read_shipped_list(dest):
    try:
        text = (Path(dest) / SHIPPED_LIST).read_text(encoding="utf-8")
    except OSError:
        return set()
    return {line.strip() for line in text.splitlines() if line.strip()}


def _copy_tree_best_effort(src, dest):
    """Install src's files into dest, tolerating per-file failures (a
    transiently locked file on Windows must not abort the whole apply).

    Every shipped file is written over its installed copy. A file the
    previous install listed in `.compass-shipped` and src no longer ships is
    removed, with any folder that removal empties. Every other file in dest,
    such as a project's own tools, stays as it is. Returns the relative
    paths removed."""
    src = Path(src)
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shipped = _shipped_paths(src)
    for rel in shipped:
        target = dest / rel
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src / rel, target)
        except OSError:
            pass
    removed = []
    for rel in sorted(_read_shipped_list(dest) - set(shipped)):
        target = dest / rel
        if ".." in Path(rel).parts or Path(rel).is_absolute():
            continue
        try:
            if target.is_file():
                target.unlink()
                removed.append(rel)
        except OSError:
            continue
        parent = target.parent
        while parent != dest:
            try:
                parent.rmdir()
            except OSError:
                break
            parent = parent.parent
    try:
        (dest / SHIPPED_LIST).write_text(
            "".join(rel + "\n" for rel in shipped), encoding="utf-8", newline="\n"
        )
    except OSError:
        pass
    return removed


def install_tree(args):
    """`compass self-update --install-tree <src> <dest>`: the copy step the
    setup and update skills run for the CLI and the editor bundles."""
    i = args.index("--install-tree")
    if len(args) < i + 3:
        sys.stderr.write("compass self-update --install-tree: needs <src> <dest>\n")
        return 1
    src, dest = Path(args[i + 1]), Path(args[i + 2])
    if not src.is_dir():
        sys.stderr.write(f"compass self-update --install-tree: no folder at {src}\n")
        return 1
    removed = _copy_tree_best_effort(src, dest)
    for rel in removed:
        sys.stdout.write(f"removed retired Compass file: {rel}\n")
    return 0


def _install_service(plugin, dest):
    """Copy `service/bin/manifest.json`, this system's binary and the folder
    `service/assets/` from the plugin at `plugin` into `dest`; every file there
    that is none of an earlier install stays. An asset whose write is refused is
    left as it was, and a client places no folder that is not whole. Returns why
    no binary is shipped for this system, or None when one was copied. A plugin
    with no manifest, or with no build for the binary `dest` holds, leaves
    `dest` as it is. When a write or rename is refused, OSError is raised and
    the manifest and binary `dest` had are left or put back."""
    import reviewmachine

    src = Path(plugin) / "service"
    manifest = f"bin/{reviewmachine.MANIFEST}"
    if not (src / manifest).is_file():
        return "the plugin ships no review service build"
    target, reason = reviewmachine.find_target()
    binary = None
    if target is not None:
        binary = f"bin/{reviewmachine.find_build_file(target)}"
        if not (src / binary).is_file():
            reason = f"the plugin ships no review service build for {target}"
            if (Path(dest) / binary).is_file():
                return reason
            binary = None
    _replace_pair(src, Path(dest), binary, manifest)
    if (src / "assets").is_dir():
        _copy_tree_best_effort(src / "assets", Path(dest) / "assets")
    return reason


_DRAFT = re.compile(r"\.([1-9][0-9]{0,8})\.new$")


def _remove_dead_drafts(folder):
    """Removes from `folder`, and from the folders in it, each
    `<name>.<pid>.new` draft whose process has ended, as a killed install
    leaves it."""
    for draft in [*folder.glob("*.new"), *folder.glob("*/*.new")]:
        match = _DRAFT.search(draft.name)
        if match is None or proctree.is_running(int(match.group(1))):
            continue
        try:
            draft.unlink()
        except OSError:  # a later install tries again
            pass


def _replace_pair(src, dest, binary, manifest):
    """Put the files `binary` (or None) and `manifest` of `src` into `dest`.
    Both are copied beside their places first, then renamed over them, the
    manifest last; when its rename is refused, the binary it replaced is put
    back. Drafts of ended installs are removed first."""
    import reviewmachine

    def draft_of(name):
        return (dest / name).with_name(f"{Path(name).name}.{os.getpid()}.new")

    def put(name):
        reviewmachine.retry_while_refused(lambda: os.replace(draft_of(name), dest / name))

    _remove_dead_drafts(dest / "bin")
    names = [name for name in (binary, manifest) if name is not None]
    try:
        for name in names:
            (dest / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src / name, draft_of(name))
        previous = None
        if binary is not None:
            draft_of(binary).chmod(0o755)
            if (dest / binary).is_file():
                previous = (dest / binary).read_bytes()
            put(binary)
        try:
            put(manifest)
        except BaseException:
            if previous is not None:
                draft_of(binary).write_bytes(previous)
                draft_of(binary).chmod(0o755)
                put(binary)
            raise
    finally:
        for name in names:
            try:
                draft_of(name).unlink(missing_ok=True)
            except OSError:  # the error that stopped the install is the one to raise
                pass


def install_service(args):
    """`compass self-update --install-service <plugin root> <dest>`: the step
    the setup and update skills run for the review service. A system or a
    plugin with no build is reported and is not an error."""
    i = args.index("--install-service")
    if len(args) < i + 3:
        sys.stderr.write("compass self-update --install-service: needs <plugin root> <dest>\n")
        return 1
    plugin, dest = Path(args[i + 1]), Path(args[i + 2])
    if not plugin.is_dir():
        sys.stderr.write(f"compass self-update --install-service: no folder at {plugin}\n")
        return 1
    try:
        reason = _install_service(plugin, dest)
    except OSError as error:
        sys.stderr.write(f"compass self-update --install-service: {error}\n")
        return 1
    if reason:
        sys.stdout.write(f"no review service binary installed: {reason}\n")
    return 0


# A hook command that Compass registers: it runs Compass's CLI, installed in
# the project (`.claude/cli/compass`) or run from the plugin
# (`$CLAUDE_PLUGIN_ROOT/cli/compass`), with one subcommand and then `--hook`
# or nothing more. Commands an earlier Compass version registered have this
# shape, so an update replaces them. A project's own hook that calls the CLI
# any other way, or runs another script with `--hook`, does not match.
COMPASS_HOOK_COMMAND = re.compile(
    r"(?:\.claude|CLAUDE_PLUGIN_ROOT\}?)[/\\]+cli[/\\]+compass(?![\w.-])"
    r"[\"']?\s+[\w-]+(?:\s+--hook(?![\w-])|\s*(?:;|&&|\|\||$))"
)


# Host settings key that, when false, drops the branch, `git status` and
# recent-commits snapshot and the built-in commit instructions from the
# session's first request; that snapshot changes between sessions and so
# breaks the prompt cache.
GIT_SNAPSHOT_KEY = "includeGitInstructions"


def merge_settings(project_root, manifest_path):
    """Register the hooks manifest in `.claude/settings.json`.

    Ownership is per hook: a hook is Compass's when its command is one the
    manifest ships or has the shape of a Compass hook command
    (`COMPASS_HOOK_COMMAND`). Every other hook, matcher group and top-level
    key stays as written and in place, including a project hook inside a
    group that also holds Compass hooks.

    Per event, each manifest group goes into the existing group with the same
    matcher that holds Compass hooks: the Compass hooks there are replaced by
    the manifest's, at the position of the first one, and the group's own
    hooks and keys stay. A group whose Compass hooks are already exactly the
    manifest's is left untouched. Compass hooks in a group no manifest group
    claims are taken out; the group goes only when nothing else is left in
    it. A manifest group with no existing home is appended to the event.

    The manifest's three per-tool PostToolUse entries (the groups carrying
    `if`) collapse into one `Write|Edit|MultiEdit|write|edit` matcher (the
    lowercase names are dsh's; inert under Claude Code), and the `if` field
    the settings schema does not carry is stripped. `includeGitInstructions`
    is set to false when the settings lack the key, so the host leaves its
    git snapshot out of every session's first request; a value the project
    wrote stays as written. The file is written only when its content
    changes, so a settings file already current keeps its exact bytes.
    Idempotent."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))["hooks"]
    settings_path = Path(project_root) / ".claude" / "settings.json"
    exists = settings_path.is_file()
    settings = json.loads(settings_path.read_text(encoding="utf-8")) if exists else {}
    original = json.loads(json.dumps(settings))
    settings.setdefault(GIT_SNAPSHOT_KEY, False)
    hooks = settings.setdefault("hooks", {})

    shipped = {
        h.get("command")
        for groups in manifest.values()
        for g in groups
        for h in g.get("hooks", [])
        if h.get("command")
    }

    def is_compass_hook(hook):
        command = hook.get("command") if isinstance(hook, dict) else None
        if not isinstance(command, str) or not command:
            return False
        return command in shipped or bool(COMPASS_HOOK_COMMAND.search(command))

    def has_compass_hook(group):
        return isinstance(group, dict) and any(
            is_compass_hook(h) for h in group.get("hooks", []) or []
        )

    def clean_group(group, matcher_override=None):
        cleaned = dict(group)
        if matcher_override is not None:
            cleaned["matcher"] = matcher_override
        cleaned["hooks"] = [
            {k: v for k, v in h.items() if k != "if"} for h in group.get("hooks", [])
        ]
        return cleaned

    translated = {}
    posttool = manifest.get("PostToolUse") or []
    if posttool:
        # The per-tool split groups are the ones carrying `if`; every other
        # PostToolUse group registers as it stands.
        split = [g for g in posttool if any("if" in h for h in g.get("hooks", []))]
        whole = [clean_group(g) for g in posttool if g not in split]
        if split:
            whole.append(clean_group(split[0], "Write|Edit|MultiEdit|write|edit"))
        translated["PostToolUse"] = whole
    for event in manifest:
        if event != "PostToolUse":
            translated[event] = [clean_group(g) for g in manifest[event]]

    for event, new_groups in translated.items():
        existing = hooks.get(event)
        if not isinstance(existing, list):
            existing = []
        # Pair each manifest group with the first unclaimed existing group of
        # the same matcher that holds Compass hooks.
        claims = {}
        claimed = set()
        unplaced = []
        for new in new_groups:
            home = next(
                (
                    i
                    for i, g in enumerate(existing)
                    if i not in claimed
                    and has_compass_hook(g)
                    and g.get("matcher") == new.get("matcher")
                ),
                None,
            )
            if home is None:
                unplaced.append(new)
            else:
                claimed.add(home)
                claims[home] = new

        merged = []
        for i, group in enumerate(existing):
            if not has_compass_hook(group):
                merged.append(group)
                continue
            current = group.get("hooks", []) or []
            ours = [h for h in current if is_compass_hook(h)]
            new = claims.get(i)
            if new is not None:
                if ours == new["hooks"] and all(
                    group.get(k) == v for k, v in new.items() if k != "hooks"
                ):
                    merged.append(group)
                    continue
                built = []
                placed = False
                for h in current:
                    if not is_compass_hook(h):
                        built.append(h)
                    elif not placed:
                        built.extend(new["hooks"])
                        placed = True
                updated = dict(group)
                for k, v in new.items():
                    if k != "hooks":
                        updated[k] = v
                updated["hooks"] = built
                merged.append(updated)
            else:
                rest = [h for h in current if not is_compass_hook(h)]
                if rest:
                    updated = dict(group)
                    updated["hooks"] = rest
                    merged.append(updated)
        merged.extend(unplaced)
        hooks[event] = merged

    if exists and settings == original:
        return
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    settings_path.write_text(
        json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _sha256(data):
    return hashlib.sha256(data).hexdigest()


def _comparable(rel, data):
    """The bytes of an installed or shipped file as a hand-edit check
    compares them: LF line endings, trailing newlines trimmed, and for an
    agent the frontmatter `model:` and `effort:` lines dropped, since
    `compass apply-models` writes those from the project's model policy.
    Bytes that are not UTF-8 compare as they are."""
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return data
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if rel.startswith("agents/"):
        lines = text.split("\n")
        if lines and lines[0].strip() == "---":
            for end in range(1, len(lines)):
                if lines[end].strip() == "---":
                    head = [
                        line for line in lines[1:end]
                        if not re.match(r"(model|effort):", line)
                    ]
                    lines = [lines[0]] + head + lines[end:]
                    break
        text = "\n".join(lines)
    return text.rstrip("\n").encode("utf-8")


def _fingerprint(rel, data):
    return _sha256(_comparable(rel, data))


def _shipped_files(src, claude):
    """Return [(rel, shipped path, installed path)] for every agent, rule,
    and skill file `src` ships. `rel` is the file's path under `.claude/`
    (`agents/builder.md`, `skills/sweeping/SKILL.md`)."""
    found = []
    for kind in ("agents", "rules"):
        for f in sorted((src / "templates" / kind).glob("*.md")):
            found.append((f"{kind}/{f.name}", f, claude / kind / f.name))
    for skill_dir in sorted((src / "skills").iterdir()):
        if skill_dir.is_dir():
            for f in sorted(skill_dir.glob("*.md")):
                found.append(
                    (
                        f"skills/{skill_dir.name}/{f.name}",
                        f,
                        claude / "skills" / skill_dir.name / f.name,
                    )
                )
    return found


def _read_installed(vault_root):
    """The record of what an update installed: {path under `.claude/`:
    fingerprint of the shipped bytes}. None when the vault has no readable
    record."""
    try:
        data = json.loads((vault_root / INSTALLED_FILE).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _write_installed(vault_root, files):
    """Record the fingerprint of each shipped file just installed. A vault
    that refuses the write leaves the older record, which can only make a
    later update save a copy it did not need."""
    record = {rel: _fingerprint(rel, shipped.read_bytes()) for rel, shipped, _ in files}
    try:
        path = vault_root / INSTALLED_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        vaultlib.write_text_lf(path, json.dumps(record, indent=2, sort_keys=True) + "\n")
    except OSError:
        pass


def _save_kept(vault_root, name, data):
    """Write `data` byte-for-byte under `meta/local/kept/` as `name`, or as
    `<stem>.2.md`, `<stem>.3.md` when an earlier copy holds the name. An
    existing copy is never replaced. Returns the name written, or None when
    an earlier copy already holds these exact bytes."""
    n = 1
    while True:
        saved = name if n == 1 else f"{name[: -len('.md')]}.{n}.md"
        path = vault_root / overlay_mod.KEPT_DIR / saved
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_file() and path.read_bytes() == data:
            return None
        try:
            with open(path, "xb") as handle:
                handle.write(data)
            return saved
        except FileExistsError:
            n += 1


def _retired_files(claude):
    """Return [(rel, None, installed path)] for every file in an installed
    skill folder that an update removes (`RETIRED_SKILLS`)."""
    found = []
    for retired in RETIRED_SKILLS:
        for f in sorted((claude / "skills" / retired).glob("*.md")):
            found.append((f"skills/{retired}/{f.name}", None, f))
    return found


def _keep_hand_edits(vault_root, files):
    """Save every installed file whose bytes differ from the shipped text
    the last update recorded for it, before the update replaces or removes
    it. `files` lists the shipped files and the retired skill files the
    update removes. The file's own local addition block, its line endings,
    its trailing newlines and an agent's model policy are not edits. A file
    that is missing or already equals what is about to ship is not saved, a
    retired file with no recorded fingerprint cannot be judged, and a vault
    with no record has nothing to compare against, so every file counts as
    unedited. Returns the names saved; a save that fails raises, so no edit
    is replaced unsaved."""
    recorded = _read_installed(vault_root)
    if recorded is None:
        return []
    kept = []
    for rel, shipped, installed in files:
        if not installed.is_file() or (shipped is None and rel not in recorded):
            continue
        current = installed.read_bytes()
        known = {recorded.get(rel)}
        if shipped is not None:
            known.add(_fingerprint(rel, shipped.read_bytes()))
        name = overlay_mod.addition_name(rel)
        forms = overlay_mod.shipped_forms(name, current)
        if any(_fingerprint(rel, form) in known for form in forms):
            continue
        saved = _save_kept(vault_root, name, current)
        if saved is not None:
            kept.append(saved)
    return kept


def _apply(src, project_root, apply_models):
    """Refresh every effective host's materialization from `src` in one run
    (SPEC-006 D-03/D-04/D-05): the Claude Code file set into `.claude/`
    (mirroring /compass:update step 4-5), on a machine with dsh, the
    generated dsh materializations, and each other family's automatic-step
    file - detected, never asked. One run, every host - two hosts of one
    project can never sit on different Compass versions. Installed agents,
    rules, and skills that were edited by hand are saved under
    `meta/local/kept/` first, and the hash of each shipped file is recorded
    in `meta/installed.json`. Returns the overlay report of
    the project's local additions (see overlay.apply_overlays) with a `kept`
    list of the saved names, `review_install` lines for surface install
    results and `service_failure` for a review service binary not written; a
    raise while applying additions is reported as a `failed` entry."""
    src = Path(src)
    claude = Path(project_root) / ".claude"
    vault_root = Path(project_root) / ".compass"
    files = _shipped_files(src, claude)
    if vault_root.is_dir():
        kept = _keep_hand_edits(vault_root, files + _retired_files(claude))
    else:
        kept = []
    agents = claude / "agents"
    agents.mkdir(parents=True, exist_ok=True)
    for f in (src / "templates" / "agents").glob("*.md"):
        shutil.copy2(f, agents / f.name)
    rules = claude / "rules"
    rules.mkdir(parents=True, exist_ok=True)
    for f in (src / "templates" / "rules").glob("*.md"):
        shutil.copy2(f, rules / f.name)
    commands_src = src / "templates" / "commands"
    if commands_src.is_dir():
        commands = claude / "commands"
        commands.mkdir(parents=True, exist_ok=True)
        for f in commands_src.glob("*.md"):
            shutil.copy2(f, commands / f.name)
    for skill_dir in (src / "skills").iterdir():
        if not skill_dir.is_dir():
            continue
        dest = claude / "skills" / skill_dir.name
        dest.mkdir(parents=True, exist_ok=True)
        for f in skill_dir.glob("*.md"):
            shutil.copy2(f, dest / f.name)
    if vault_root.is_dir():
        _write_installed(vault_root, files)
    for retired in RETIRED_SKILLS:
        retired_dir = claude / "skills" / retired
        if retired_dir.is_dir():
            shutil.rmtree(retired_dir, ignore_errors=True)
    _copy_tree_best_effort(src / "cli", claude / "cli")
    service_failure = None
    try:
        _install_service(src, claude / "service")
    except Exception as exc:  # without the binary the rest of the update still applies
        service_failure = _describe_failure(exc, project_root)
        if vault_root.is_dir():
            _log(vault_root, f"service-install {exc}")
    review_assets = [name for name in ("obsidian", "vscode") if (src / name).is_dir()]
    for name in review_assets:
        _copy_tree_best_effort(src / name, claude / name)
    review_install = []
    if review_assets:
        # Each review surface installs what it needs, from the files just
        # copied; best-effort, so an odd vault never fails the apply.
        try:
            import reviewlib

            review_install = [
                _without_absolute_paths(line, project_root)
                for line in reviewlib.install(Path(project_root) / ".compass", claude, automatic=True, notable_only=True)
            ]
        except Exception as exc:
            review_install = [f"review install failed: {exc}; run compass review --install"]
    hooks_dir = claude / "hooks"
    hooks_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src / "hooks" / "hooks.json", hooks_dir / "hooks.json")
    merge_settings(project_root, hooks_dir / "hooks.json")
    import hostlib
    if "dsh" in hostlib.effective_hosts(Path(project_root) / ".compass"):
        hostlib.materialize_dsh_hooks(project_root, src / "hooks" / "hooks.json")
        hostlib.materialize_dsh_skills(project_root, src / "skills")
        hostlib.materialize_dsh_instructions(
            project_root, src / "templates" / "rules")
        # The bundle is global and project-agnostic: generated once under
        # the harness home and copied into every profile there, so the user
        # starts dsh in any Compass project and it just works. Best-effort:
        # a missing or odd harness home must never fail the apply.
        try:
            home = hostlib.dsh_home()
            hostlib.materialize_dsh_bundle(home, src)
            hostlib.install_dsh_bundle(home)
        except OSError:
            pass
    # Each present family's automatic step, written beside the dsh files:
    # the call self-gates on which CLIs this machine has, and a fault in it
    # must never fail the apply, matching the dsh bundle above.
    try:
        hostlib.materialize_family_hooks(
            project_root, src / "hooks" / "hooks.json")
    except Exception:
        pass
    # The shipped files above were just replaced wholesale; re-apply the
    # project's own additions on top of them (ADR-020). A raise is recorded
    # as a failure in the returned report.
    try:
        from commands import overlay

        additions = overlay.apply_overlays(Path(project_root) / ".compass")
    except Exception as exc:
        additions = {"failed": {"*": str(exc) or type(exc).__name__}}
    additions = dict(additions, kept=kept)
    if review_install:
        additions["review_install"] = review_install
    if service_failure:
        additions["service_failure"] = service_failure
    if apply_models:
        python = sys.executable or "python"
        try:
            subprocess.run(
                [python, str(claude / "cli" / "compass"), "apply-models"],
                capture_output=True,
                timeout=60,
                cwd=str(project_root),
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
    return additions


_ABSOLUTE_PATH = re.compile(r"(?<![\w.])(?:[A-Za-z]:[\\/]|/)(?:[^\\/;:'\"\s]+[\\/])+[^\\/;:'\"\s]*")


def _without_absolute_paths(line, project_root):
    """`line` with the project's own root dropped from each path and every
    other absolute path cut to its last segment, so a notice names no
    location on the machine."""
    root = str(Path(project_root))
    for spelling in {root, root.replace("\\", "/")}:
        line = line.replace(spelling + "\\", "").replace(spelling + "/", "")
    return _ABSOLUTE_PATH.sub(lambda match: re.split(r"[\\/]", match.group().rstrip("\\/"))[-1], line)


def _describe_failure(error, project_root):
    """`error` as notice text with no location on the machine: an OSError that
    names a file gives its reason and the file's name."""
    if isinstance(error, OSError) and error.strerror:
        named = error.filename2 or error.filename
        return f"{error.strerror}: {Path(named).name}" if named else error.strerror
    return _without_absolute_paths(str(error), project_root) or type(error).__name__


def _one_line(name):
    """`name` with each control character (C0 and DEL) written as a visible
    backslash-x escape, so it cannot split a notice or log row."""
    return "".join(
        f"\\x{ord(c):02x}" if ord(c) < 0x20 or ord(c) == 0x7F else c
        for c in name
    )


def _additions_clause(report):
    """The `; `-prefixed notice text for an overlay report: the additions
    re-applied, those with no shipped file, a pointer to `compass doctor`
    when any failed, the hand-edited files saved before replacement, surface
    install results and a failed review service install. Empty when there is
    nothing to say."""
    report = report or {}
    clause = ""
    if report.get("applied"):
        names = ", ".join(map(_one_line, report["applied"]))
        clause += "; local additions re-applied: " + names
    if report.get("orphans"):
        names = ", ".join(map(_one_line, report["orphans"]))
        clause += "; no shipped file: " + names
    if report.get("failed"):
        clause += "; local additions not applied (run compass doctor)"
    if report.get("kept"):
        names = ", ".join(map(_one_line, report["kept"]))
        clause += "; hand edits saved to meta/local/kept: " + names
    if report.get("review_install"):
        clause += "; " + "; ".join(map(_one_line, report["review_install"]))
    if report.get("service_failure"):
        clause += (
            f"; review service binary not installed: {_one_line(report['service_failure'])}; "
            "run compass self-update --force"
        )
    return clause


def _normalize_flat_specs(vault_root):
    """A spec is a file until its second member: any folder spec holding
    nothing but its own index.md flattens back to `<name>.md`, with a
    sizing correction row under the id the promotion minted. Domains and
    units keep their folders - a domain is a topic, not a spec shape."""
    flattened = 0
    try:
        records = vaultlib.scan_artifacts(vault_root)
    except Exception:
        return 0
    for record in records:
        try:
            if record["kind"] != "folder-index":
                continue
            data, error = vaultlib.parse_frontmatter(record["path"])
            if error or data.get("type") != "spec":
                continue
            folder = record["path"].parent
            members = [p for p in folder.iterdir() if p != record["path"]]
            if members:
                continue
            target = folder.parent / f"{folder.name}.md"
            if target.exists():
                continue
            text = vaultlib.read_vault_text(record["path"])
            lines = [line for line in text.split("\n") if not line.startswith("children_count:")]
            vaultlib.write_text_lf(target, "\n".join(lines))
            shutil.rmtree(folder)
            flattened += 1
            try:
                from commands import sizing as _sizing
                rel = target.relative_to(vault_root).as_posix()[:-3]
                _sizing.append_row(vault_root, {
                    "id": data.get("sizing_id") or _sizing.mint_id(vault_root),
                    "action": "correction", "shape": "folder", "subject": rel,
                    "reason": "folder held only its own index; a spec is a file until its second member",
                    "by": "agent", "at": datetime.date.today().isoformat(),
                    "volatile": [],
                })
            except Exception:
                pass
        except Exception:
            continue
    return flattened


def perform(vault_root, force=False, apply_models=True):
    """The whole check-and-update. Returns a dict with `status` and, when a
    notice belongs in context, `notice`. Never raises."""
    vault_root = Path(vault_root)
    project_root = vault_root.parent
    try:
        return _perform(vault_root, project_root, force, apply_models)
    except Exception as exc:  # session start must never depend on this
        _log(vault_root, f"error {exc}")
        return {"status": "error", "notice": None}


def _perform(vault_root, project_root, force, apply_models):
    sentinel = vault_root / SENTINEL
    if not force and sentinel.is_file():
        if time.time() - sentinel.stat().st_mtime < RECHECK_FLOOR_SECONDS:
            return {"status": "throttled", "notice": None}
    sentinel.parent.mkdir(parents=True, exist_ok=True)
    sentinel.write_text("", encoding="utf-8")

    fields, raw = _read_plugin_yaml(vault_root)
    installed = fields.get("version", "?")
    source = fields.get("source")
    repository = fields.get("repository")

    # Dev repo bootstrapping itself: the local plugin dir is canonical.
    if source:
        src_dir = Path(source)
        try:
            inside = src_dir.resolve().is_relative_to(project_root.resolve())
        except (OSError, ValueError):
            inside = False
        if inside and (src_dir / ".claude-plugin" / "plugin.json").is_file():
            new_version = _plugin_version(src_dir) or "?"
            additions = _apply(src_dir, project_root, apply_models)
            _normalize_flat_specs(vault_root)
            raw = _read_plugin_yaml(vault_root)[1] or raw
            notice = None
            if new_version == installed and any(
                additions.get(key) for key in ("kept", "review_install", "service_failure")
            ):
                clause = _additions_clause(additions)
                notice = f"Compass refreshed from local source{clause}"
                _log(vault_root, f"refreshed-local{clause}")
            if new_version != installed:
                if raw:
                    _write_plugin_yaml(
                        vault_root,
                        raw,
                        {
                            "version": new_version,
                            "installed_at": datetime.date.today().isoformat(),
                            "installed_mode": "auto-update",
                        },
                    )
                clause = _additions_clause(additions)
                notice = (
                    f"Compass updated {installed} -> {new_version} (local source)"
                    + clause
                )
                _log(vault_root, f"applied-local {installed} -> {new_version}{clause}")
            return {"status": "applied-local", "notice": notice}

    if not repository or raw is None:
        return {"status": "no-config", "notice": None}

    sha = _ls_remote(repository)
    if sha is None:
        return {"status": "offline", "notice": None}
    if not force and sha == fields.get("commit"):
        return {"status": "current", "notice": None}

    tmp = tempfile.mkdtemp(prefix="compass-self-update-")
    try:
        if not _clone(repository, tmp):
            _log(vault_root, f"clone-failed {repository}")
            return {"status": "clone-failed", "notice": None}
        src = Path(tmp) / "clone" / "plugin"
        new_version = _plugin_version(src)
        if new_version is None:
            _log(vault_root, f"bad-source {repository}")
            return {"status": "bad-source", "notice": None}
        additions = _apply(src, project_root, apply_models)
        _normalize_flat_specs(vault_root)
        raw = _read_plugin_yaml(vault_root)[1] or raw
        _write_plugin_yaml(
            vault_root,
            raw,
            {
                "version": new_version,
                "commit": sha,
                "installed_at": datetime.date.today().isoformat(),
                "installed_mode": "auto-update",
            },
        )
        clause = _additions_clause(additions)
        _log(vault_root, f"updated {installed} -> {new_version} ({sha[:12]}){clause}")
        return {
            "status": "updated",
            "notice": f"Compass updated {installed} -> {new_version}{clause}",
        }
    finally:
        tmplib.remove_tree(tmp)


def keep_edits(project_root, src):
    """Save every hand-edited agent, rule, and skill file under
    `meta/local/kept/` and record the hashes `src` ships, without copying
    anything. `/compass:update` runs this before its own copy step. Returns
    the names saved."""
    project_root = Path(project_root)
    vault_root = project_root / ".compass"
    claude = project_root / ".claude"
    files = _shipped_files(Path(src), claude)
    kept = _keep_hand_edits(vault_root, files + _retired_files(claude))
    _write_installed(vault_root, files)
    return kept


def _add_project(vault_root):
    """Add the project of `vault_root` to the machine's project list. It runs
    after the update, so the modules it loads are the installed ones."""
    try:
        import reviewprojects

        reviewprojects.add(vault_root)
    except Exception as exc:  # session start must never depend on this
        _log(vault_root, f"project-list {exc}")


def run(args):
    if "--install-tree" in args:
        return install_tree(args)
    if "--install-service" in args:
        return install_service(args)
    if "--keep-edits" in args:
        i = args.index("--keep-edits")
        src = Path(args[i + 1]) if i + 1 < len(args) else None
        if src is None or not (src / ".claude-plugin" / "plugin.json").is_file():
            sys.stderr.write("compass self-update --keep-edits: no plugin at that path\n")
            return 1
        try:
            vault_root = vaultlib.find_vault_root()
        except Exception:
            sys.stderr.write("compass self-update --keep-edits: no vault here\n")
            return 1
        kept = keep_edits(vault_root.parent, src)
        if kept:
            sys.stdout.write(
                "hand edits saved to meta/local/kept: "
                + ", ".join(map(_one_line, kept))
                + "\n"
            )
        return 0
    force = "--force" in args
    try:
        vault_root = vaultlib.find_vault_root()
    except Exception:
        return 0
    result = perform(vault_root, force=force)
    if result.get("notice"):
        sys.stdout.write(result["notice"] + "\n")
    if "--hook" in args:
        _add_project(vault_root)
    return 0
