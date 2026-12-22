"""`compass doctor [--json]` - install-drift and vault-health diagnosis.

Checks the install drift classes an installed vault can
show: a missing `plugin.yaml`, automatic steps (Claude Code
hooks) that are not actually registered where Claude Code reads them, a
`.claude/cli/` missing a module for a command the installed `maincli.py`
declares, and missing or empty agents/skills directories. Alongside install
drift, it also surfaces workstreams that could get their own folder -
root-level artifact groups that have outgrown the flat vault layout - as an
advisory row, since `compass unit-check` exists but nothing else prompts a
human to run it, and reconciles the background helper's log (ADR-013 D-10):
start/finish/failure counts, a started helper with no end row past its grace
period, fallback-channel firings, the last failure reason, and the date the
no-headless latch was set, when set.
It also reports the effective session retention (`cleanupPeriodDays`), warning
when Claude Code would delete sessions after 30 days or fewer, and the state
of the Compass Review Obsidian plugin in the vault's Obsidian vault, with the
steps to turn it on when it is off. A research keys row reports whether the
free research API keys the source catalog declares (`key_env`) are set in the
environment; only the state of each variable prints, never its value.

Claude Code loads hooks only from a settings file's `hooks` key
(`.claude/settings.json`, `.claude/settings.local.json`, `~/.claude/settings.json`)
or a registered plugin, never from a bare `.claude/hooks/hooks.json`. The
automatic-step check therefore parses settings files for the registered
command entries rather than checking file existence, so an
installed-but-unregistered hooks.json is reported as the defect it is.

Each check reports OK, WARN, or FAIL with a one-line fix command. WARN never
fails the run - it flags something worth knowing but not broken (TeammateIdle
registration, whose lifecycle may not exist in every harness; workstream
candidates, which are the human's call to act on; background helper log
conditions, which reflect the helper's own health rather than an install
defect).
Read-only: doctor mutates no file on disk. Exit 1 on any FAIL, 0 otherwise,
never 2.
"""

import importlib.util
import json
import re
import sys
from collections import Counter

import capturelib
import convlib
import hostlib
import iconlib
import routinglib
import sourceslib
import vaultlib
from compassapi import privacy
from commands import drift, retention, unit_check
from commands.sources import KEY_PAGE

OK, WARN, FAIL = "OK", "WARN", "FAIL"
STATUS_MEANING = {OK: "passed", WARN: "warning", FAIL: "failed"}

# Event -> substring that must appear in a registered command for that event
# to count as wired. Matched against the command text with quote characters
# stripped, so both `"...compass" sync --hook` (the shipped hooks.json shape)
# and a bare `compass sync --hook` fixture match the same way.
REQUIRED_HOOK_EVENTS = {
    "PreToolUse": "compass guard",
    "PostToolUse": "compass sync",
    "Stop": "compass capture-check",
    "SubagentStop": "compass capture-signal",
}
# Not required: teammate lifecycles may never emit SubagentStop, so its
# absence is informational, never a FAIL.
OPTIONAL_HOOK_EVENT = ("TeammateIdle", "compass capture-signal")

SETTINGS_FILENAMES = ["settings.json", "settings.local.json"]


class Check:
    def __init__(self, name, status, detail, fix=None):
        self.name = name
        self.status = status
        self.detail = detail
        self.fix = fix

    def to_dict(self):
        row = {"check": self.name, "status": self.status, "detail": self.detail}
        if self.fix:
            row["fix"] = self.fix
        return row


def _host_checks(vault_root, project_root):
    """Per-tool install rows (SPEC-006 D-04/D-05). Tools are detected, not
    read from a roster question: a machine without dsh gets one OK line. A
    machine with dsh is checked for every file the install writes for that
    tool, for version skew between the generated bundle and plugin.yaml, and
    the way lesson recording is set up is named so no degradation is silent:
    `claude` helper where present, `dsh` headless helper where the machine
    has dsh, else the rendered-block fallback."""
    import shutil as _shutil
    from pathlib import Path as _Path

    import hostlib

    hosts = hostlib.effective_hosts(vault_root)
    if "dsh" not in hosts:
        return [Check("tools in use", OK, f"tools: {', '.join(hosts)}")]

    checks = []
    project = _Path(project_root)
    fix = "run: python .claude/cli/compass self-update --hook (or /compass:update)"
    problems = []
    if not (project / ".dsh" / "hooks.json").is_file():
        problems.append(".dsh/hooks.json missing")
    skills = project / ".dsh" / "skills"
    if not skills.is_dir() or not any(
        d.name.startswith("compass-") for d in skills.iterdir() if d.is_dir()
    ):
        problems.append(".dsh/skills has no compass-* skills")
    agents_md = project / "AGENTS.md"
    if not agents_md.is_file() or hostlib.RULES_BEGIN not in agents_md.read_text(
        encoding="utf-8"
    ):
        problems.append("AGENTS.md lacks the compass rules section")

    plugin_version = None
    plugin_yaml = _Path(vault_root) / "meta" / "plugin.yaml"
    if plugin_yaml.is_file():
        match = re.search(r"^\s*version:\s*(.+)$",
                          plugin_yaml.read_text(encoding="utf-8"), re.MULTILINE)
        plugin_version = match.group(1).strip() if match else None
    home = hostlib.dsh_home()
    for missing in [
        p for p in (home / "compass-bootstrap-hooks.json",
                    home / "compass-bootstrap.py",
                    home / "compass-plugin-src" / "cli")
        if not p.exists()
    ]:
        problems.append(f"dsh-first bootstrap artifact missing: {missing}")
    bundle_pkg = home / "compass-bundle" / "package.json"
    if not bundle_pkg.is_file():
        problems.append(f"global bundle missing at {home / 'compass-bundle'}")
    else:
        try:
            bundle_version = json.loads(
                bundle_pkg.read_text(encoding="utf-8")).get("version")
        except ValueError:
            bundle_version = None
        if plugin_version and bundle_version and bundle_version != plugin_version:
            problems.append(
                f"version skew: bundle {bundle_version} vs plugin {plugin_version}"
            )
        profiles = home / "profiles"
        stale = [
            p.name for p in sorted(profiles.iterdir())
            if (p / "package.json").is_file()
            and not (p / "node_modules" / hostlib.BUNDLE_NAME
                     / "package.json").is_file()
        ] if profiles.is_dir() else []
        if stale:
            problems.append(
                f"profile(s) without the bundle installed: {', '.join(stale)}")

    if problems:
        checks.append(Check("install for each tool", FAIL, "; ".join(problems), fix))
    else:
        checks.append(Check(
            "install for each tool", OK,
            f"tools: {', '.join(hosts)}; dsh automatic steps, skills, bundle "
            f"({plugin_version}), rules section all present"))

    if _shutil.which("claude"):
        checks.append(Check("how lesson recording is set up", OK,
                            "claude on PATH - background helper runs through claude"))
    elif _shutil.which("dsh"):
        checks.append(Check("how lesson recording is set up", OK,
                            "dsh on PATH - background helper runs through dsh headless"))
    else:
        checks.append(Check(
            "how lesson recording is set up", WARN,
            "no headless tool on PATH - lesson recording falls back to the "
            "rendered block at the stop boundary"))
    return checks


def _plugin_yaml_check(vault_root):
    path = vault_root / "meta" / "plugin.yaml"
    fix = "run /compass:setup to install a versioned plugin.yaml"
    if not path.is_file():
        return Check("plugin.yaml", FAIL, f"{path} is missing", fix)
    text = vaultlib.read_vault_text(path)
    match = re.search(r"^\s*version:\s*(\S.*)$", text, re.MULTILINE)
    if not match or not match.group(1).strip():
        return Check("plugin.yaml", FAIL, f"{path} has no version field", fix)
    return Check("plugin.yaml", OK, f"version {match.group(1).strip()}")


def _load_json_best_effort(path):
    """`(data, error)`. `error` is None on success; a missing file is success
    with an empty dict, since a project running without settings.local.json is
    a normal state. A present file that does not parse, or whose JSON is not
    an object, reports an error string rather than raising."""
    if not path.is_file():
        return {}, None
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        return {}, f"not valid JSON: {exc}"
    if not isinstance(data, dict):
        return {}, "not a JSON object"
    return data, None


def _collect_commands(hooks_by_event, event_name):
    commands = []
    groups = hooks_by_event.get(event_name)
    if not isinstance(groups, list):
        return commands
    for group in groups:
        if not isinstance(group, dict):
            continue
        entries = group.get("hooks")
        if not isinstance(entries, list):
            continue
        for entry in entries:
            if isinstance(entry, dict) and isinstance(entry.get("command"), str):
                commands.append(entry["command"])
    return commands


def _event_registered(commands_by_event, event_name, needle):
    for command in commands_by_event.get(event_name, []):
        if needle in command.replace('"', ""):
            return True
    return False


def _hooks_checks(project_root):
    """Returns a list of one or two `Check`s: the required-events check
    (OK/FAIL, drives the exit code) and, only when TeammateIdle is absent, a
    second WARN-level informational check that never fails the run."""
    settings_dir = project_root / ".claude"
    commands_by_event = {}
    malformed = []
    any_hooks_key = False

    for filename in SETTINGS_FILENAMES:
        path = settings_dir / filename
        if not path.is_file():
            continue
        data, error = _load_json_best_effort(path)
        if error:
            malformed.append(f"{filename} is {error.split(':')[0]}")
            continue
        hooks = data.get("hooks")
        if not isinstance(hooks, dict):
            continue
        any_hooks_key = True
        for event_name, _needle in list(REQUIRED_HOOK_EVENTS.items()) + [OPTIONAL_HOOK_EVENT]:
            commands_by_event.setdefault(event_name, [])
            commands_by_event[event_name].extend(_collect_commands(hooks, event_name))

    hooks_json_path = settings_dir / "hooks" / "hooks.json"
    hooks_json_exists = hooks_json_path.is_file()

    missing = [
        event_name for event_name, needle in REQUIRED_HOOK_EVENTS.items()
        if not _event_registered(commands_by_event, event_name, needle)
    ]

    fix = (
        "register the automatic steps in .claude/settings.json under a "
        'top-level `"hooks"` key (Claude Code never reads a bare '
        "`.claude/hooks/hooks.json`)"
    )

    if missing:
        parts = []
        if malformed:
            parts.append("; ".join(malformed))
        if hooks_json_exists and not any_hooks_key:
            parts.append(
                "a hooks.json file exists but no settings file registers its "
                "automatic steps; Claude Code never reads a bare hooks.json"
            )
        parts.append(f"missing registration for: {', '.join(missing)}")
        return [Check("automatic step registration", FAIL, "; ".join(parts), fix)]

    detail = "PreToolUse, PostToolUse, Stop, SubagentStop all registered"
    if malformed:
        detail += f" (unreadable settings skipped: {'; '.join(malformed)})"
    checks = [Check("automatic step registration", OK, detail)]
    teammate_event, teammate_needle = OPTIONAL_HOOK_EVENT
    if not _event_registered(commands_by_event, teammate_event, teammate_needle):
        checks.append(Check(
            "automatic step registration (TeammateIdle)", WARN,
            "TeammateIdle not registered; teammate lifecycles may not emit SubagentStop, "
            "so this is informational, not a defect",
        ))
    return checks


PRIVACY_HOOK_FIX = (
    "run `compass code -c \"from compassapi import privacy; "
    "print(privacy.install_hooks('.'))\"` to install the git hooks"
)


def _check_git_hooks(project_root):
    """Row for the privacy guard's git hooks (pre-commit, commit-msg,
    pre-push). OK when the folder is not a git repository, when the
    repository leaves `compass.privacyGuard` off, or when each hook holds the
    guard block; WARN naming the hooks that lack it. Read-only."""
    name = "privacy check on commit"
    try:
        if not privacy.is_in_git_repo(str(project_root)):
            return Check(name, OK, "not a git repository, nothing to check")
        if not privacy.is_enabled(str(project_root)):
            return Check(name, OK, "off in this repository")
        status = privacy.read_hooks_status(str(project_root))
        missing = [hook for hook, installed in status.items() if not installed]
        if missing:
            return Check(
                name, WARN, f"the privacy check does not run in: {', '.join(missing)}",
                PRIVACY_HOOK_FIX,
            )
        return Check(name, OK, "commits, messages and pushes are checked for private details")
    except Exception as exc:
        return Check(name, WARN, f"privacy check scan failed: {_flatten(exc)}")


CONVENTION_TOOLS = ("Read", "Edit", "Write", "MultiEdit")
CONVENTION_HOOK_FILES = {
    "claude-code": ".claude/settings.json",
    "dsh": ".dsh/hooks.json",
}


def _collect_convention_tools(data):
    """Collect tools covered by PostToolUse convention command matchers."""
    hooks = data.get("hooks")
    groups = hooks.get("PostToolUse") if isinstance(hooks, dict) else None
    covered = set()
    if not isinstance(groups, list):
        return covered
    for group in groups:
        if not isinstance(group, dict):
            continue
        entries = group.get("hooks")
        if not isinstance(entries, list) or not any(
            isinstance(entry, dict) and entry.get("type") == "command"
            and isinstance(entry.get("command"), str)
            and "conventions --hook" in entry["command"].replace('"', "").replace("'", "")
            for entry in entries
        ):
            continue
        matcher = group.get("matcher", "")
        if not isinstance(matcher, str):
            continue
        if matcher in ("", "*"):
            covered.update(CONVENTION_TOOLS)
            continue
        try:
            pattern = re.compile(matcher)
        except re.error:
            continue
        covered.update(tool for tool in CONVENTION_TOOLS if pattern.fullmatch(tool))
    return covered


def _check_convention_store(vault_root, hook_registered):
    """Compare stored index bullets with the active entries without writing."""
    name = "conventions store"
    store = convlib.store_dir(vault_root)
    if not store.is_dir():
        return Check(name, FAIL if hook_registered else WARN,
                     f"{store} is missing", "run /compass:setup to seed the store")

    entries, errors = convlib.load_store(vault_root)
    by_id = {}
    for entry in entries:
        by_id.setdefault(entry["id"], []).append(entry["path"])
    for conv_id, paths in by_id.items():
        if len(paths) > 1:
            errors.append(f"duplicate {conv_id}: {', '.join(paths)}")
    if errors:
        return Check(name, FAIL, _one_line("; ".join(errors)),
                     "repair the named convention entries, then run `compass sync`")

    active = [entry for entry in entries if entry["status"] == "active"]
    path = store / "index.md"
    fix = "run `compass sync` to regenerate the conventions index"
    if not path.is_file():
        return Check(name, FAIL, f"{path} is missing; {len(active)} active", fix)
    try:
        text = vaultlib.read_vault_text(path)
    except (OSError, UnicodeDecodeError) as exc:
        return Check(name, FAIL, f"{path} is unreadable: {_one_line(exc)}", fix)
    expected = Counter(convlib.render_identity_line(entry) for entry in active)
    actual = Counter(line for line in text.splitlines() if line.lstrip().startswith("- "))
    missing = list((expected - actual).elements())
    extra = list((actual - expected).elements())
    if missing or extra:
        parts = []
        if missing:
            parts.append("missing: " + "; ".join(missing))
        if extra:
            parts.append("extra: " + "; ".join(extra))
        return Check(name, FAIL, _one_line(f"{path} is stale; " + "; ".join(parts)), fix)
    return Check(name, OK, f"{len(active)} active; index matches")


def _check_conventions(vault_root, project_root):
    """Check the store and hook coverage for each effective supported host."""
    hosts = hostlib.effective_hosts(vault_root)
    problems, registered = [], []
    hook_registered = False
    for host, relative_path in CONVENTION_HOOK_FILES.items():
        if host not in hosts:
            continue
        path = project_root / relative_path
        try:
            data, error = _load_json_best_effort(path)
        except OSError as exc:
            data, error = {}, str(exc)
        covered = _collect_convention_tools(data)
        hook_registered = hook_registered or bool(covered)
        missing = [tool for tool in CONVENTION_TOOLS if tool not in covered]
        if error:
            problems.append(f"{host}: {path} is unreadable: {_one_line(error)}")
        elif missing:
            problems.append(
                f"{host}: {path} lacks PostToolUse conventions --hook for {', '.join(missing)}")
        else:
            registered.append(host)
    if problems:
        status = FAIL if convlib.store_dir(vault_root).is_dir() else WARN
        hook_check = Check("conventions automatic step", status, "; ".join(problems),
                           "run /compass:update to register the conventions automatic step")
    else:
        detail = (f"{', '.join(registered)}: {', '.join(CONVENTION_TOOLS)} registered"
                  if registered else "no effective host supports the conventions hook")
        hook_check = Check("conventions automatic step", OK, detail)
    return [_check_convention_store(vault_root, hook_registered), hook_check]


def _cli_completeness_check(project_root):
    maincli_path = project_root / ".claude" / "cli" / "maincli.py"
    commands_dir = project_root / ".claude" / "cli" / "commands"
    fix = "run /compass:update (or copy plugin/cli/ into .claude/cli/) to refresh the installed CLI"

    if not maincli_path.is_file():
        return Check("CLI completeness", FAIL, f"{maincli_path} is missing", fix)

    spec = importlib.util.spec_from_file_location("compass_doctor_installed_maincli", maincli_path)
    try:
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        specs = list(getattr(module, "COMMAND_SPECS", []))
    except Exception as exc:
        return Check("CLI completeness", FAIL, f"cannot read COMMAND_SPECS from {maincli_path}: {exc}", fix)

    if not specs:
        return Check("CLI completeness", FAIL, f"{maincli_path} declares no COMMAND_SPECS", fix)

    missing = []
    for name, _help in specs:
        module_path = commands_dir / (name.replace("-", "_") + ".py")
        if not module_path.is_file():
            missing.append(name)

    if missing:
        return Check(
            "CLI completeness", FAIL,
            f"{commands_dir} is missing a module for: {', '.join(missing)}",
            fix,
        )
    return Check("CLI completeness", OK, f"{len(specs)} commands, all modules present")


def _dir_check(name, path, fix):
    if not path.is_dir():
        return Check(name, FAIL, f"{path} is missing", fix)
    entries = [p for p in path.iterdir() if not p.name.startswith(".") and p.name != "__pycache__"]
    if not entries:
        return Check(name, FAIL, f"{path} is empty", fix)
    return Check(name, OK, f"{len(entries)} present")


def _lessons_catalog_check(vault_root):
    path = vault_root / "meta" / "lessons-catalog.yaml"
    if not path.is_file():
        return Check("lessons-catalog.yaml", FAIL, f"{path} is missing", "run `compass sync` to regenerate the lessons catalog")
    return Check("lessons-catalog.yaml", OK, f"{path} present")


def _one_line(text):
    """Collapse whitespace runs and control characters to single spaces so a
    value stays inside one row of the plain-text table."""
    return re.sub(r"[\s\x00-\x1f\x7f]+", " ", str(text)).strip()


def _overlay_check(vault_root):
    """Advisory row for project-local additions (ADR-020). OK means every
    addition is current in its installed target, or there are none. WARN
    names each addition that is not applied, out of date, unreadable, or
    aimed at a target that no longer ships, so an addition that does nothing
    never passes as live."""
    try:
        from commands import overlay as overlay_mod

        states = overlay_mod.addition_states(vault_root)
        failed = overlay_mod.apply_overlays(vault_root, apply=False).get("failed", {})
    except Exception as exc:
        return Check("local additions", WARN, f"local additions scan failed: {exc}")
    if not states:
        return Check("local additions", OK, "none")

    def named(state):
        return [_one_line(rel) for rel, got in states if got == state]

    orphans = named(overlay_mod.NO_SHIPPED_FILE)
    parts = []
    for state in (overlay_mod.NOT_APPLIED, overlay_mod.OUT_OF_DATE):
        rels = named(state)
        if rels:
            parts.append(f"{state}: {', '.join(rels)}")
    unreadable = [
        f"{_one_line(rel)} ({_one_line(failed[rel])})" if rel in failed else _one_line(rel)
        for rel, got in states
        if got == overlay_mod.UNREADABLE
    ]
    if unreadable:
        parts.append(f"cannot be read: {', '.join(unreadable)}")
    orphan_text = (
        f"{len(orphans)} local addition(s) name an uninstalled target: "
        f"{', '.join(orphans)}"
    )
    if not parts:
        if orphans:
            return Check(
                "local additions", WARN, orphan_text,
                "run `compass overlay` to list them; rename or remove the stale file",
            )
        return Check("local additions", OK, f"{len(states)} applied")
    if orphans:
        parts.append(orphan_text)
    fix = "run `compass overlay --apply` to write them"
    if orphans:
        fix += "; rename or remove any file naming an uninstalled target"
    return Check("local additions", WARN, "; ".join(parts), fix)


MEASUREMENT_WINDOW_DAYS = 14


def _usage_check(vault_root):
    """Advisory row for the invocation record (ADR-017). Zero minutes into
    measurement is not a finding, so commands that were never run WARN only
    once the record is at least MEASUREMENT_WINDOW_DAYS old; younger records
    and a missing file report OK with the state named. Scan failure degrades
    to WARN, never FAIL."""
    try:
        import datetime

        import maincli
        from commands import usage as usage_mod

        path = vault_root / usage_mod.RECORD_FILE
        if not path.is_file():
            return Check(
                "commands you have not run", OK,
                "no invocation record yet; it starts with the next compass command",
            )
        since, rows = usage_mod._parse(vaultlib.read_vault_text(path))
        dead = [
            name for name, _ in maincli.COMMAND_SPECS
            if rows.get(name, {"count": 0})["count"] == 0
        ]
        if not dead:
            return Check("commands you have not run", OK, "every command has recorded usage")
        try:
            age = (datetime.date.today() - datetime.date.fromisoformat(since)).days
        except (TypeError, ValueError):
            age = 0
        if age < MEASUREMENT_WINDOW_DAYS:
            return Check(
                "commands you have not run", OK,
                f"measuring since {since}; {len(dead)} command(s) not run so far",
            )
    except Exception as exc:
        return Check("commands you have not run", WARN, f"usage scan failed: {exc}")
    return Check(
        "commands you have not run", WARN,
        f"{len(dead)} command(s) not run in {age} days of measurement",
        "run `compass usage` for the list of commands you have not run",
    )


def _unit_candidates_check(vault_root):
    """Advisory row for `unit_check.find_candidates`: WARN naming the
    candidates when any exist, OK when the vault has none. `find_candidates`
    decodes every root-level artifact, far more file-system exposure than any
    other check here, so this function keeps its own try/except - an
    unreadable artifact degrades to a WARN naming the scan failure instead of
    reaching the outer handler and turning every other row into one FAIL."""
    try:
        candidates = unit_check.find_candidates(vault_root)
    except Exception as exc:
        return Check(
            "workstreams that could get their own folder", WARN,
            f"workstream scan failed: {exc}",
        )
    if not candidates:
        return Check("workstreams that could get their own folder", OK, "none")
    labels = sorted(
        unit_check._suggested_name(vault_root / spec_rel)
        for spec_rel, _members, _types in candidates
    )
    detail = f"{len(candidates)} candidate(s): {', '.join(labels)}"
    fix = "run `compass unit-check` for the member list"
    return Check("workstreams that could get their own folder", WARN, detail, fix)


def _flatten(value):
    """`str(value)` with embedded newlines collapsed to spaces. Run-log rows
    are hand-editable JSON (`LedgerReadFailureTests`/`CorruptLogLineTests`
    exercise this file's tolerance of exactly that), so any field spliced
    into a one-line `detail` string - an id, a failure reason, a fallback
    channel - must not be trusted to already be single-line."""
    return " ".join(str(value).split())


def _worker_ledger_check(vault_root):
    """Advisory row reconciling `capturelib.read_log`'s background helper vocabulary
    (`worker-started`, `worker-finished`, `worker-failed`, `fallback-fired`)
    against `load_config`'s `worker_grace_seconds` and the state's
    `no_headless_at` latch (ADR-013 D-10). Reports started/finished/failed
    counts, any started row whose id has no later finished or failed row and
    is aged past grace (naming the id and age), fallback firings by channel,
    the most recently logged failure reason, and the no-headless latch's date
    when set - a helper path silently latched off is exactly what this row
    exists to surface. WARNs on an unfinished spawn past grace, the latch
    being set, or the last three completed spawns all failing; OK otherwise;
    never FAIL, since the invisible machinery's own health never moves
    doctor's exit code. Kept in its own try/except like
    `_unit_candidates_check` - `read_log`, `load_config`, and `load_state` are
    each best-effort inside `capturelib` but a caller-side failure (a stubbed
    `read_log` raising, a hand-edited state file) must still degrade to WARN
    rather than reaching `_run_checks`'s outer bare `except` and collapsing
    every other row into one generic FAIL."""
    try:
        rows = capturelib.read_log(vault_root)
        config = capturelib.load_config(vault_root)
        grace = config.get("worker_grace_seconds", capturelib.DEFAULT_CONFIG["worker_grace_seconds"])
        state = capturelib.load_state(vault_root)

        started = finished = failed = 0
        open_spawns = {}
        last_failure_reason = None
        channel_counts = {}
        terminal_sequence = []

        for row in rows:
            event = row.get("event")
            row_id = row.get("id")
            if event == "worker-started":
                started += 1
                if row_id is not None:
                    open_spawns[row_id] = row
            elif event == "worker-finished":
                finished += 1
                if row_id is not None:
                    open_spawns.pop(row_id, None)
                terminal_sequence.append(("finished", None))
            elif event == "worker-failed":
                failed += 1
                if row_id is not None:
                    open_spawns.pop(row_id, None)
                last_failure_reason = row.get("reason")
                terminal_sequence.append(("failed", last_failure_reason))
            elif event == "fallback-fired":
                channel = row.get("channel")
                if channel:
                    channel = _flatten(channel)
                    channel_counts[channel] = channel_counts.get(channel, 0) + 1

        now = capturelib._now()
        unfinished = None
        for row_id, started_row in open_spawns.items():
            at = capturelib.parse_iso(started_row.get("at"))
            if at is None:
                continue
            age = (now - at).total_seconds()
            if age >= grace and (unfinished is None or age > unfinished[1]):
                unfinished = (row_id, age)

        last_three = terminal_sequence[-3:]
        last_three_failed = len(last_three) == 3 and all(kind == "failed" for kind, _reason in last_three)

        parts = [f"{started} started, {finished} finished, {failed} failed"]
        status = OK

        if unfinished:
            row_id, age = unfinished
            parts.append(f"unfinished past grace: {_flatten(row_id)} (age {int(age)}s)")
            status = WARN

        if channel_counts:
            channel_text = ", ".join(
                f"{count} {channel}" for channel, count in sorted(channel_counts.items())
            )
            parts.append(f"fallback firings: {channel_text}")

        if last_failure_reason:
            parts.append(f"last failure: {_flatten(last_failure_reason)}")

        if last_three_failed:
            parts.append(f"last three spawns all failed ({_flatten(last_failure_reason)})")
            status = WARN

        latch_at = state.get("no_headless_at")
        if latch_at:
            parsed_latch = capturelib.parse_iso(latch_at)
            date_text = parsed_latch.date().isoformat() if parsed_latch else _flatten(latch_at)
            parts.append(f"no-headless latch set since {date_text}")
            status = WARN

        detail = "; ".join(parts)
        fix = "check .compass/tmp/worker-logs/<opp-id>.log; re-run by hand with `compass capture-worker <opp-id>`"
        return Check("background helper log", status, detail, fix if status != OK else None)
    except Exception as exc:
        return Check("background helper log", WARN, f"log reconciliation failed: {_flatten(exc)}")


RETENTION_FIX = (
    'add "cleanupPeriodDays": 3650 to ~/.claude/settings.json '
    "(or run `compass retention --set 3650`)"
)


def _retention_check():
    """Row for the effective `cleanupPeriodDays`. Claude Code deletes
    sessions older than that many days (30 when unset), so unset or 30 or
    less WARNs with the fix and anything longer is OK. A settings file that
    does not parse degrades to a WARN naming it, never a FAIL. Read-only."""
    try:
        days, label, _path, problems = retention.effective()
    except Exception as exc:
        return Check("session retention", WARN, f"retention scan failed: {_flatten(exc)}")
    if problems:
        return Check(
            "session retention", WARN,
            f"cannot read settings: {_flatten(problems[0][1])}",
            "repair the settings file so its cleanupPeriodDays can be read; " + RETENTION_FIX,
        )
    if days is None:
        return Check(
            "session retention", WARN,
            "cleanupPeriodDays is unset; Claude Code deletes sessions after 30 days",
            RETENTION_FIX,
        )
    if days <= retention.SHORT_RETENTION_DAYS:
        return Check(
            "session retention", WARN,
            f"cleanupPeriodDays is {days} ({label} settings); sessions older than that are deleted",
            RETENTION_FIX,
        )
    return Check("session retention", OK, f"cleanupPeriodDays is {days} ({label} settings)")


DRIFT_STALE_DAYS = 7
DRIFT_FIX = "run `compass drift` to scan the vault's references against the code"


def _drift_check(vault_root):
    """Row for the drift log. OK names the newest run's date, HEAD and open
    findings; WARN when the log holds no row, or the newest row is more than
    `DRIFT_STALE_DAYS` old while HEAD differs from the row's. Read-only."""
    import datetime

    name = "drift scan"
    try:
        row = drift._newest_row(vault_root)
        if row is None:
            return Check(name, WARN, "no drift scan has run in this vault", DRIFT_FIX)
        counts = row.get("counts")
        open_findings = sum(n for n in counts.values() if isinstance(n, int))             if isinstance(counts, dict) else 0
        run_head = row.get("head") if isinstance(row.get("head"), str) else ""
        try:
            ran = datetime.datetime.strptime(
                row["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=datetime.timezone.utc)
        except (KeyError, TypeError, ValueError):
            return Check(name, WARN, "the newest drift log row has no readable date",
                         DRIFT_FIX)
        detail = (f"last scan {ran.strftime('%Y-%m-%d')} at {run_head[:7] or 'no commit'}, "
                  f"{open_findings} open finding(s)")
        age = datetime.datetime.now(datetime.timezone.utc) - ran
        if age > datetime.timedelta(days=DRIFT_STALE_DAYS):
            try:
                head = drift._head(vault_root.parent)
            except drift.DriftError:
                head = None
            if head and head != run_head:
                return Check(name, WARN,
                             f"{detail}; over {DRIFT_STALE_DAYS} days old and HEAD has moved",
                             DRIFT_FIX)
        return Check(name, OK, detail)
    except Exception as exc:
        return Check(name, WARN, f"drift scan check failed: {_flatten(exc)}", DRIFT_FIX)


def _review_surface_checks(vault_root):
    """Review rows in surface order, followed by optional surface health rows."""
    import reviewlib

    return ([Check(f"{name} review", status, detail, fix)
             for name, status, detail, fix in reviewlib.doctor_rows(vault_root)]
            + [Check(name, status, detail, fix)
               for name, status, detail, fix in reviewlib.extra_doctor_rows(vault_root)])


def _review_editor_check(vault_root):
    """The `review editor` row: which editor reviews open in."""
    import reviewlib

    return Check("review editor", *reviewlib.editor_report(vault_root))


FAMILY_WARN_FIX = (
    "install a Compass automatic step for the {family} CLI and show that the "
    "guard denies a call there before enabling it (see the clearance table in "
    "routinglib)"
)


def _family_checks(vault_root):
    """One row per model family the routing policy orders, cheapest first:
    the family, its CLI path or `absent`, whether the project enables it,
    whether the shipped clearance table clears it for work that writes, and
    the one-line reason. An enabled family whose CLI is absent is named
    absent and is not a WARN. An enabled family the clearance table does not
    clear is a WARN naming the missing guard, because its CLI carries no
    Compass automatic step the guard could deny through. A disabled family is
    OK. Read-only."""
    try:
        policy, warnings = routinglib.load_policy(vault_root)
        rows = routinglib.clearance_rows(policy)
    except Exception as exc:
        return [Check("model families", WARN,
                      f"routing policy scan failed: {_flatten(exc)}")]
    checks = []
    for index, row in enumerate(rows):
        family = row["family"]
        cli = row["cli"]
        enabled = bool(row["enabled"])
        cleared = bool(row["cleared"])
        detail = (
            f"{family}: CLI {cli or 'absent'}; "
            f"{'enabled' if enabled else 'disabled'}; "
            f"{'cleared' if cleared else 'not cleared'}; {row['reason']}")
        if index == 0 and warnings:
            detail += "".join(f"; {_one_line(warning)}" for warning in warnings)
        if enabled and cli is None:
            status, fix = OK, None
            detail += "; not on PATH, so dispatch leaves it out of the choice"
        elif enabled and not cleared:
            status = WARN
            fix = FAMILY_WARN_FIX.format(family=family)
        else:
            status, fix = OK, None
        checks.append(Check(f"family {family}", status, detail, fix))
    return checks


def _research_keys_check():
    """The research keys row. Each catalog entry carrying `key_env` names a
    free API key read from the environment; `sourceslib.read_key_state`
    reports it `set`, `missing` or `malformed`. All set is OK; any other
    state is WARN naming the variable, with a fix naming the free-key page
    from the entry's `key_requirement`. A key is optional, so the row never
    FAILs. The value of a variable is never read into the row."""
    try:
        entries = [e for e in sourceslib.load_sources().get("sources", [])
                   if e.get("key_env")]
    except Exception as exc:
        return Check("research keys", WARN,
                     f"source catalog unreadable: {_one_line(str(exc))}")
    if not entries:
        return Check("research keys", OK, "the source catalog declares no keys")
    states = [(e, sourceslib.read_key_state(e["key_env"])) for e in entries]
    problems = [(e, state) for e, state in states if state != "set"]
    if not problems:
        return Check("research keys", OK,
                     "; ".join(f"{e['key_env']} set" for e, _ in states))
    detail = "; ".join(f"{e['key_env']} {state}" for e, state in problems)
    fixes = []
    for entry, state in problems:
        page = KEY_PAGE.search(entry.get("key_requirement", ""))
        verb = "set" if state == "missing" else "correct"
        text = f"{verb} {entry['key_env']} in the environment"
        fixes.append(f"{text}; free key at {page.group(0)}" if page else text)
    return Check("research keys", WARN, detail, "; ".join(fixes))


def _run_checks():
    try:
        vault_root = vaultlib.find_vault_root()
    except FileNotFoundError as exc:
        return [Check("vault", FAIL, str(exc), "run /compass:setup to create a .compass vault")]

    project_root = vault_root.parent
    checks = [_plugin_yaml_check(vault_root)]
    checks.extend(_hooks_checks(project_root))
    checks.extend(_check_conventions(vault_root, project_root))
    checks.append(_cli_completeness_check(project_root))
    checks.append(_dir_check(
        "agents", project_root / ".claude" / "agents",
        "run /compass:setup or /compass:update to install agent templates",
    ))
    checks.append(_dir_check(
        "skills", project_root / ".claude" / "skills",
        "run /compass:setup or /compass:update to install skills",
    ))
    checks.append(_lessons_catalog_check(vault_root))
    checks.append(_unit_candidates_check(vault_root))
    checks.append(_usage_check(vault_root))
    checks.append(_overlay_check(vault_root))
    checks.append(_worker_ledger_check(vault_root))
    checks.append(_retention_check())
    checks.append(_check_git_hooks(project_root))
    checks.append(_drift_check(vault_root))
    checks.append(_research_keys_check())
    checks.extend(_review_surface_checks(vault_root))
    checks.append(_review_editor_check(vault_root))
    checks.extend(_host_checks(vault_root, project_root))
    checks.extend(_family_checks(vault_root))
    return checks


def _format_table(checks, stream=None):
    """The check table. When `stream` is a UTF-8 terminal each status word
    follows its mark and a space, and the other columns shift right by those
    two characters; for every other stream the text carries no mark. A
    meaning list that cannot be read, or any error while choosing marks,
    leaves the table unmarked."""
    marked = False
    symbols = {}
    try:
        if iconlib.is_utf8_terminal(stream):
            symbols = {status: iconlib.mark(meaning, stream)
                       for status, meaning in STATUS_MEANING.items()}
            marked = True
    except Exception:
        marked = False
    rows = [("status", "check", "detail")]
    for check in checks:
        rows.append((check.status, check.name, check.detail))
    widths = [max(len(row[col]) for row in rows) for col in range(3)]
    lines = []
    for row in rows:
        status = row[0]
        if marked:
            status = f"{symbols.get(status, ' ')} {status}"
        cells = [status, row[1], row[2]]
        cell_widths = [widths[0] + (2 if marked else 0), widths[1], widths[2]]
        lines.append(
            "  ".join(cell.ljust(width) for cell, width in zip(cells, cell_widths)).rstrip())
    fixes = [check for check in checks if check.fix and check.status != OK]
    if fixes:
        lines.append("")
        lines.append("fixes:")
        for check in fixes:
            lines.append(f"  {check.name}: {check.fix}")
    return "\n".join(lines)


def run(args):
    as_json = "--json" in args
    try:
        checks = _run_checks()
    except Exception as exc:  # doctor is a diagnostic; it must never crash the caller
        checks = [Check("doctor", FAIL, f"internal error: {exc}")]

    if as_json:
        sys.stdout.write(json.dumps({"checks": [check.to_dict() for check in checks]}) + "\n")
    else:
        sys.stdout.write(_format_table(checks, sys.stdout) + "\n")

    return 1 if any(check.status == FAIL for check in checks) else 0
