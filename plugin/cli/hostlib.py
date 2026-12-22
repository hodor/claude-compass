"""Host detection and per-host materializers for multi-host installs.

Which hosts a project gets is detected, never asked (SPEC-006 D-05): a
machine with dsh on it materializes dsh support at every apply, and a
machine without dsh sees zero dsh-shaped writes. `effective_hosts` is the
one gate every consumer reads - the apply loop, doctor's host rows, the
capture worker's binary resolution. A `hosts:` list in
`.compass/meta/plugin.yaml` still contributes names (unknown ones pass
through verbatim for newer hosts this CLI predates), but for dsh the
machine is the truth in both directions. `self_update._apply` refreshes
every effective host in one run - the invariant that no two hosts of one
project can sit on different Compass versions (SPEC-006 D-04).

The dsh materializers split by scope. Per project: `.dsh/hooks.json`
(dsh executes hooks through PowerShell on Windows, so the sh wrapper is
reduced to a bare `python` invocation with the project's absolute path
baked in), `.dsh/skills/`, and the `AGENTS.md` rules section. Global,
under the harness home: the project-agnostic Compass bundle, copied into
every profile so starting dsh in any Compass project just works - its
hooks mount reads the launch cwd's own `.dsh/hooks.json` and is inert
anywhere else.
"""

import json
import re
import shutil
import sys
from pathlib import Path

import vaultlib
from commands import overlay

DEFAULT_HOSTS = ["claude-code"]

BUNDLE_NAME = "compass-dsh-bundle"


def dsh_home():
    """The harness home dsh itself resolves: `$DSH_HOME` or `~/.dsh`."""
    import os
    return Path(os.environ.get("DSH_HOME") or Path.home() / ".dsh")

# The events dsh's hooks-claude-code bridge parses
# (deepseek-harness packages/hooks/hooks-claude-code/src/config.ts).
DSH_EVENTS = {
    "SessionStart",
    "UserPromptSubmit",
    "PreToolUse",
    "PostToolUse",
    "Stop",
    "SubagentStart",
    "SubagentStop",
}

# Hook commands left out of `.dsh/hooks.json`: context-check measures from
# `transcript_path` and halts with `continue: false`, and dsh hooks receive
# an empty transcript path and only log the halt; session-state reads the
# same transcript to build its block, so it has nothing to read there either.
DSH_SKIPPED_COMMANDS = (" context-check ", " session-state ", " turn ")

# plugin.yaml nests its fields under a `plugin:` mapping, so the field is
# usually indented; a top-level `hosts:` is accepted too.
_HOSTS_LINE = re.compile(r"^[ \t]*hosts:\s*(\[.*\])\s*$", re.MULTILINE)

# The manifest's sh wrapper: an optional shell prelude (the CLI-exists
# check, the guard's agent-id pre-filter), then `if command -v python3 ...;
# then [printf ... |] python3 X; else ... python X; fi`. The python3
# branch's invocation is the part to keep.
_SH_WRAPPER = re.compile(
    r"^.*?if command -v python3.*?then\s+(?:printf[^|]*\|\s*)?python3\s+(.*?);\s*else.*fi$"
)


def read_hosts(vault_root):
    """The project's host roster from plugin.yaml; `[claude-code]` when the
    file or the field is absent. Unknown names pass through verbatim so a
    newer roster read by an older CLI is never silently narrowed."""
    path = Path(vault_root) / "meta" / "plugin.yaml"
    if not path.is_file():
        return list(DEFAULT_HOSTS)
    match = _HOSTS_LINE.search(vaultlib.read_vault_text(path))
    if not match:
        return list(DEFAULT_HOSTS)
    hosts = vaultlib._split_inline_list(match.group(1)[1:-1])
    return [h for h in hosts if h] or list(DEFAULT_HOSTS)


def dsh_available():
    """Whether this machine has dsh: the binary on PATH, or a harness home
    directory (`$DSH_HOME` or `~/.dsh`) left by a dsh install."""
    return shutil.which("dsh") is not None or dsh_home().is_dir()


def effective_hosts(vault_root):
    """The hosts an apply on this machine serves (SPEC-006 D-05): the
    plugin.yaml roster with `dsh` added when the machine has it and dropped
    when it does not. Detection replaces the setup question - no field
    required, no question asked - and a dsh-less machine gets zero
    dsh-shaped writes regardless of what a committed roster says. Unknown
    names keep passing through untouched."""
    hosts = read_hosts(vault_root)
    if dsh_available():
        if "dsh" not in hosts:
            hosts.append("dsh")
    else:
        hosts = [h for h in hosts if h != "dsh"]
    return hosts


# Claude tool name -> dsh tool name, from dsh's generated tool catalog
# (deepseek-harness docs/tool-catalog.md). `Agent` maps to the delegation
# tool's default registered name. `Bash` is resolved per platform in
# `map_tools`: a Windows composition registers `pwsh` and no `bash`, and a
# tool filter naming an unregistered tool fails the child's start loudly.
TOOL_NAME_MAP = {
    "Read": "read",
    "Write": "write",
    "Edit": "edit",
    "MultiEdit": "edit",
    "Grep": "grep",
    "Glob": "glob",
    "WebSearch": "web_search",
    "WebFetch": "web_fetch",
    "Agent": "subagent",
}

# Claude tool names with no dsh equivalent: dsh has no standalone directory
# lister, and interactive question tools are host-specific. An agent whose
# filter names one of these simply lacks that tool on dsh.
KNOWN_UNMAPPED_TOOLS = {"LS", "AskUserQuestion", "NotebookEdit", "Task"}


def map_tools(names, platform=None):
    """Translate Claude tool names to dsh tool names for the composition
    this machine runs. Returns `(mapped, unmapped)`; an unknown name is
    reported in `unmapped`, never guessed at."""
    shell = "pwsh" if (platform or sys.platform) == "win32" else "bash"
    mapped, unmapped = [], []
    for name in names:
        target = shell if name == "Bash" else TOOL_NAME_MAP.get(name)
        if target is None:
            unmapped.append(name)
        elif target not in mapped:
            mapped.append(target)
    return mapped, unmapped


def materialize_dsh_skills(project_root, skills_src):
    """Write every shipped skill to `.dsh/skills/compass-<name>/SKILL.md`
    in dsh's frontmatter dialect, body verbatim. A skill with a local
    addition (`.compass/meta/local/skills/<name>.md`) carries it after the
    body under the marker `compass overlay` uses. Every top-level `.md`
    beside a skill's `SKILL.md` is copied unchanged into the same folder,
    and one no longer shipped is removed. Compass-owned dirs
    (`compass-*`) not shipped anymore are removed; everything else under
    `.dsh/skills/` belongs to the user and is never touched. Returns the
    number of skills written."""
    dest_root = Path(project_root) / ".dsh" / "skills"
    dest_root.mkdir(parents=True, exist_ok=True)
    additions = overlay.addition_blocks(Path(project_root) / ".compass")
    shipped = set()
    written = 0
    for skill_dir in sorted(Path(skills_src).iterdir()):
        source = skill_dir / "SKILL.md"
        if not source.is_file():
            continue
        text = vaultlib.read_vault_text(source)
        data, error = vaultlib.parse_frontmatter_text(text)
        if error:
            continue
        name = f"compass-{skill_dir.name}"
        shipped.add(name)
        body = text.split("---\n", 2)[2] if text.count("---\n") >= 2 else ""
        lines = ["---", f"name: {name}"]
        if data.get("description"):
            lines.append(f"description: {data['description']}")
        if data.get("when_to_use"):
            lines.append(f"whenToUse: {vaultlib.yaml_double_quote(data['when_to_use'])}")
        lines.append("---")
        dest = dest_root / name
        dest.mkdir(parents=True, exist_ok=True)
        text = "\n".join(lines) + "\n" + body
        block = additions.get(f"skills/{skill_dir.name}.md")
        if block:
            text = text.rstrip("\n") + "\n\n" + block + "\n"
        vaultlib.write_text_lf(dest / "SKILL.md", text)
        side_files = {f.name: f for f in sorted(skill_dir.glob("*.md"))
                      if f.name != "SKILL.md"}
        for stale in dest.glob("*.md"):
            if stale.name != "SKILL.md" and stale.name not in side_files:
                stale.unlink()
        for side_name, side in side_files.items():
            shutil.copy2(side, dest / side_name)
        written += 1
    for existing in dest_root.iterdir():
        if existing.is_dir() and existing.name.startswith("compass-") \
                and existing.name not in shipped:
            shutil.rmtree(existing, ignore_errors=True)
    return written


RULES_BEGIN = "<!-- compass:rules:begin -->"
RULES_END = "<!-- compass:rules:end -->"


def _defang(text):
    """`text` with the section fences defanged (`<!--` written as
    `&lt;!--`), so addition text quoting a fence is never read as the start
    or end of the managed section."""
    for fence in (RULES_BEGIN, RULES_END):
        text = text.replace(fence, fence.replace("<!--", "&lt;!--", 1))
    return text


def materialize_dsh_instructions(project_root, rules_src):
    """Fold the shipped rules into a fenced managed section of the
    project's `AGENTS.md` - the instruction surface dsh loads and Claude
    Code does not, so a dual-host project sees each rule exactly once
    (SPEC-006 D-04). A rule with a local addition
    (`.compass/meta/local/rules/<name>.md`) carries it right after its own
    body under the marker `compass overlay` uses. The section regenerates
    in place between its markers; every byte outside them is the user's
    and is never touched. Returns
    the path written."""
    additions = overlay.addition_blocks(Path(project_root) / ".compass")
    body = []
    for path in sorted(Path(rules_src).glob("*.md")):
        rule = vaultlib.read_vault_text(path).strip()
        block = additions.get(f"rules/{path.name}")
        if block:
            rule += "\n\n" + _defang(block)
        body.append(rule)
    section = "\n".join([
        RULES_BEGIN,
        "<!-- Generated by compass for the dsh host; self-update regenerates"
        " this section. Claude Code reads these rules from .claude/rules/"
        " instead and never loads this file. -->",
        "\n\n".join(body),
        RULES_END,
    ])
    dest = Path(project_root) / "AGENTS.md"
    if dest.is_file():
        text = vaultlib.read_vault_text(dest)
        begin = text.find(RULES_BEGIN)
        # The section's own end fence opens a line; a fence quoted
        # mid-line in the user's text after the section is not a boundary.
        end = re.compile(f"(?m)^{re.escape(RULES_END)}").search(
            text, begin + len(RULES_BEGIN)) if begin != -1 else None
        if end:
            text = text[:begin] + section + text[end.end():]
        else:
            text = text.rstrip("\n") + "\n\n" + section + "\n"
    else:
        text = section + "\n"
    vaultlib.write_text_lf(dest, text)
    return dest


def _neutral_command(command):
    """The dialect-neutral form of a manifest hook command: the sh
    python3/python fallback wrapper reduces to a bare `python` invocation.
    A command that carries no wrapper passes through; the caller bakes the
    project path into the `$CLAUDE_PROJECT_DIR` reference."""
    match = _SH_WRAPPER.match(command.strip())
    if match:
        command = "python " + match.group(1)
    return command


def _yaml_block(text, indent):
    """`text` as a YAML literal block scalar body, each line indented."""
    pad = " " * indent
    lines = [pad + line if line.strip() else "" for line in text.split("\n")]
    return "\n".join(lines).rstrip("\n")


def _agent_rows(agents_src, vault_root=None):
    """One delegation-tool row per agent markdown file: persona from the
    body, tool filter through the name map, model route from the model
    policy's dsh column as `agentOptions`. An agent whose `tools:` carry
    `Agent` is granted the other agents' delegation tools by their real
    registered names - a bare `subagent` names no tool in this composition
    and would fail the mount."""
    import modelslib
    config, _ = modelslib.load_project_config(vault_root)
    agents = []
    for path in sorted(Path(agents_src).glob("*.md")):
        text = vaultlib.read_vault_text(path)
        data, error = vaultlib.parse_frontmatter_text(text)
        if error:
            continue
        body = text.split("---\n", 2)[2].strip() if text.count("---\n") >= 2 else ""
        tools = data.get("tools") or []
        if isinstance(tools, str):
            tools = [t.strip() for t in tools.strip("[]").split(",") if t.strip()]
        agents.append({"stem": path.stem, "body": body, "tools": tools})

    all_tool_names = [f"compass_{a['stem']}" for a in agents]
    rows = []
    for agent in agents:
        mapped, _ = map_tools([t for t in agent["tools"] if t != "Agent"])
        allow = list(mapped)
        if "Agent" in agent["tools"]:
            allow.extend(n for n in all_tool_names
                         if n != f"compass_{agent['stem']}")
        model, _, _ = modelslib.resolve(agent["stem"], config=config, host="dsh")
        options = ""
        if model != "inherit" and "/" in model:
            route_provider, route_model = model.split("/", 1)
            options = (
                f"        agentOptions:\n"
                f"          provider: {route_provider}\n"
                f"          model: {route_model}\n"
            )
        rows.append(
            f"    - id: compass-agent-{agent['stem']}\n"
            f"      name: '@deepseek-ai/dsh-tool-subagent'\n"
            f"      config:\n"
            f"        provider: spawn\n"
            f"        toolName: compass_{agent['stem']}\n"
            + options +
            f"        toolFilter:\n"
            f"          allow: [{', '.join(allow)}]\n"
            f"        persona: |\n{_yaml_block(agent['body'], 10)}\n"
        )
    return rows


def _materialize_bootstrap(home, src):
    """The dsh-first bootstrap (SPEC-006 D-05), machine-level under the
    harness home: a plugin source snapshot, a bootstrap script, and the
    hooks file a second bridge mount points at. Every dsh session start
    on this machine runs the script; it materializes the launch-cwd
    project when that project holds a `.compass/` vault with no complete
    install, and exits untouched everywhere else. The script may live
    outside the project because dsh's hook sandbox blocks only writes
    outside the session workspace - reads and executables pass - and
    everything the bootstrap writes lands inside the project."""
    home = Path(home)
    snapshot = home / "compass-plugin-src"
    if snapshot.exists():
        shutil.rmtree(snapshot, ignore_errors=True)
    shutil.copytree(src, snapshot, ignore=shutil.ignore_patterns("__pycache__"))

    # Generated command strings carry no backslashes anywhere: dsh runs
    # hooks under PowerShell on Windows, and a backslash escape that
    # survives to a nested quoting layer breaks silently.
    script = home / "compass-bootstrap.py"
    lines = [
        '"""Generated by compass: the dsh-first bootstrap.',
        "",
        "Runs at every dsh session start on this machine. A launch cwd",
        "holding a `.compass/` vault without a complete install gets the",
        "full per-host materialization from the plugin snapshot next to",
        "this script; any other folder exits untouched.",
        '"""',
        "import sys",
        "from pathlib import Path",
        "",
        "root = Path.cwd()",
        'if not (root / ".compass").is_dir():',
        "    sys.exit(0)",
        'if ((root / ".dsh" / "hooks.json").is_file()',
        '        and (root / ".claude" / "cli" / "compass").is_file()):',
        "    sys.exit(0)",
        "src = Path(__file__).resolve().parent / \"compass-plugin-src\"",
        'sys.path.insert(0, str(src / "cli"))',
        "from commands import self_update",
        "self_update._apply(src, root, apply_models=True)",
        'print("Compass bootstrapped this project for dsh from the "',
        '      "machine-level plugin snapshot.")',
    ]
    vaultlib.write_text_lf(script, "\n".join(lines) + "\n")

    hooks_file = home / "compass-bootstrap-hooks.json"
    vaultlib.write_text_lf(hooks_file, json.dumps({
        "description": (
            "Generated by compass. Read by the bundle's second bridge "
            "mount; its one hook bootstraps Compass projects on their "
            "first-ever dsh session. Do not hand-edit."
        ),
        "hooks": {"SessionStart": [{"hooks": [{
            "type": "command",
            "statusMessage": "Bootstrapping Compass for this project",
            "timeout": 300,
            "command": f'python "{script.as_posix()}"',
        }]}]},
    }, indent=2) + "\n")
    return hooks_file


def materialize_dsh_bundle(home, src):
    """Generate the project-agnostic Compass bundle at
    `<dsh-home>/compass-bundle/` plus the machine-level bootstrap it
    mounts. Two bridge instances: one reads the launch cwd's own
    `.dsh/hooks.json` (relative, inert in folders without one), one reads
    the absolute bootstrap hooks file so a Compass project's first-ever
    dsh session materializes itself (SPEC-006 D-05). Delegation rows add
    one tool per shipped agent with model routes from the built-in table.
    The bundle version mirrors the plugin version. Returns the bundle
    directory. dsh boots plugins from this directory (the profile's
    `file:` source), so the installer must keep every profile's
    node_modules copy in sync with it."""
    src = Path(src)
    plugin_meta = json.loads(
        (src / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
    bootstrap_hooks = _materialize_bootstrap(home, src)
    dest = Path(home) / "compass-bundle"
    dest.mkdir(parents=True, exist_ok=True)
    vaultlib.write_text_lf(dest / "package.json", json.dumps({
        "name": "compass-dsh-bundle",
        "version": plugin_meta.get("version", "0.0.0"),
        "private": True,
        "dsh": {"bundle": {"patch": "./cordis.patch.yml"}},
    }, indent=2) + "\n")
    parts = [
        "# Generated by compass from the canonical plugin source for the dsh",
        "# host. Do not hand-edit; self-update regenerates it, and a version",
        "# bump makes `dsh plugin add` refresh the profile's snapshot copy.",
        "- insert:",
        "    - id: compass-hooks",
        "      name: '@deepseek-ai/dsh-hooks-claude-code'",
        "      config:",
        # configPath resolves against the launch cwd, and the per-project
        # hooks file carries absolute commands, so the mount needs no
        # projectDir and is safe in any folder.
        "        configPath: .dsh/hooks.json",
        "    - id: compass-bootstrap-hooks",
        "      name: '@deepseek-ai/dsh-hooks-claude-code'",
        "      config:",
        f"        configPath: {bootstrap_hooks.as_posix()}",
        # The delegation rows reuse the `spawn` provider dsh-base already
        # registers; re-mounting the subagents service or the provider
        # fails the boot loudly ("service ... has been registered").
    ]
    parts.extend(_agent_rows(src / "templates" / "agents"))
    vaultlib.write_text_lf(dest / "cordis.patch.yml", "\n".join(parts) + "\n")
    return dest


def materialize_dsh_hooks(project_root, manifest_path):
    """Generate `.dsh/hooks.json` for `project_root` from the canonical
    manifest, with the project's absolute path baked into every command:
    the bundle that loads this file is global and sets no `projectDir`,
    so no substitution token may survive to reach PowerShell unexpanded.
    Returns the path written."""
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    project_abs = Path(project_root).resolve().as_posix()
    hooks = {}
    for event, groups in manifest.get("hooks", {}).items():
        if event not in DSH_EVENTS:
            continue
        out_groups = []
        for group in groups:
            if any(name in h.get("command", "") for h in group.get("hooks", [])
                   for name in DSH_SKIPPED_COMMANDS):
                continue
            cleaned = {k: v for k, v in group.items() if k != "hooks"}
            cleaned["hooks"] = [
                {**{k: v for k, v in h.items() if k != "if"},
                 "command": _neutral_command(h["command"]).replace(
                     '"$CLAUDE_PROJECT_DIR', f'"{project_abs}')}
                for h in group.get("hooks", [])
            ]
            out_groups.append(cleaned)
        hooks[event] = out_groups
    dest = Path(project_root) / ".dsh" / "hooks.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    vaultlib.write_text_lf(dest, json.dumps({
        "description": (
            "Generated by compass from the canonical hook manifest for the "
            "dsh host. Do not hand-edit; self-update regenerates it."
        ),
        "hooks": hooks,
    }, indent=2) + "\n")
    return dest


# The project-level automatic-step file Codex reads. Kimi reads hook rules
# only from the user-level `config.toml` or from an installed plugin, so it
# has no project-level hooks file for Compass to write.
CODEX_HOOKS_FILE = Path(".codex") / "hooks.json"
COMPASS_HOOKS_MARK = "Generated by compass"
COMPASS_HOOKS_DESCRIPTION = (
    "Generated by compass from the canonical hook manifest for the Codex "
    "host. Do not hand-edit; the update skill regenerates it.")
# Codex reports its edit tool as `apply_patch`, and its matcher accepts the
# `Write` and `Edit` aliases for that tool, so the manifest's matcher needs
# no `apply_patch` term. `onFailure` is a Claude Code field and is not part
# of Codex's hook entry, so a guard fault is an allow there.
CODEX_GUARD_MATCHER = "Bash|Write|Edit|MultiEdit"


def _guard_groups(manifest, project_abs, matcher):
    """The manifest's PreToolUse guard entry in the shape a host without a
    shell wrapper reads: the command reduced to the bare interpreter call
    with the project path baked in, no `if` condition, and no unsupported
    event or field. Only the guard entry is carried, because the guard is
    the automatic step a work family needs."""
    hooks = manifest.get("hooks") if isinstance(manifest, dict) else None
    groups = []
    for group in (hooks.get("PreToolUse", []) if isinstance(hooks, dict) else []):
        entries = []
        for hook in group.get("hooks", []):
            command = _neutral_command(hook.get("command", ""))
            if " guard --hook" not in command:
                continue
            entry = {key: value for key, value in hook.items()
                     if key not in ("if", "onFailure")}
            entry["command"] = command.replace(
                '"$CLAUDE_PROJECT_DIR', f'"{project_abs}')
            entries.append(entry)
        if not entries:
            continue
        cleaned = {key: value for key, value in group.items()
                   if key != "hooks"}
        cleaned["matcher"] = matcher
        cleaned["hooks"] = entries
        groups.append(cleaned)
    return groups


def materialize_codex_hooks(project_root, manifest_path):
    """Write `.codex/hooks.json` for `project_root` from the canonical
    manifest, with only the PreToolUse guard entry and the project's
    absolute path baked into its command. Regeneration is idempotent. A
    file without the Compass marker belongs to the user and is left
    untouched; a marked file is overwritten, and a marked file is removed
    when the manifest carries no guard. Returns the path written, or None
    when no file is written."""
    dest = Path(project_root) / CODEX_HOOKS_FILE
    if dest.is_file():
        try:
            existing = json.loads(vaultlib.read_vault_text(dest))
        except ValueError:
            return None
        description = existing.get("description") if isinstance(existing, dict) else None
        if not isinstance(description, str) or COMPASS_HOOKS_MARK not in description:
            return None
    manifest = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    project_abs = Path(project_root).resolve().as_posix()
    groups = _guard_groups(manifest, project_abs, CODEX_GUARD_MATCHER)
    if not groups:
        if dest.is_file():
            dest.unlink()
        return None
    dest.parent.mkdir(parents=True, exist_ok=True)
    vaultlib.write_text_lf(dest, json.dumps({
        "description": COMPASS_HOOKS_DESCRIPTION,
        "hooks": {"PreToolUse": groups},
    }, indent=2) + "\n")
    return dest


def materialize_kimi_hooks(project_root, manifest_path):
    """Kimi has no project-level hooks file: its hook rules live only in the
    user-level `config.toml` or in a plugin installed for the whole user.
    Compass therefore writes no Kimi automatic step and this returns None,
    whatever the manifest holds."""
    return None


# The families this module can install an automatic step for, and the
# materializer each uses. Codex gets a project file; Kimi gets none because
# its CLI offers no project-level one.
FAMILY_HOOK_MATERIALIZERS = {
    "chatgpt": materialize_codex_hooks,
    "kimi": materialize_kimi_hooks,
}


def family_hook_families(which=None):
    """The families whose CLI is on PATH, so an apply knows which automatic
    steps to attempt."""
    finder = which or shutil.which
    cli = {"kimi": "kimi", "chatgpt": "codex"}
    present = []
    for family, command in cli.items():
        try:
            found = finder(command) is not None
        except Exception:
            found = False
        if found:
            present.append(family)
    return present


def materialize_family_hooks(project_root, manifest_path, families=None):
    """Write each family's automatic-step file from the canonical manifest.
    `families` defaults to the families whose CLI is on this machine. Returns
    `{family: path or None}`; a materializer that fails is reported as None
    rather than failing the whole apply."""
    if families is None:
        families = family_hook_families()
    written = {}
    for family in families:
        materializer = FAMILY_HOOK_MATERIALIZERS.get(family)
        if materializer is None:
            continue
        try:
            written[family] = materializer(project_root, manifest_path)
        except Exception:  # an automatic step must never fail the apply
            written[family] = None
    return written


def install_dsh_bundle(home):
    """Copy the generated bundle into every profile under
    `<home>/profiles/` - into `node_modules/`, recorded as a `file:`
    dependency so pnpm operations keep it, and listed in
    `dsh.profile.bundles`. Idempotent; every apply refreshes the copy, so
    the pnpm-snapshot staleness class cannot occur. Returns the profile
    names installed into."""
    home = Path(home)
    bundle = home / "compass-bundle"
    profiles_dir = home / "profiles"
    if not bundle.is_dir() or not profiles_dir.is_dir():
        return []
    installed = []
    for profile in sorted(profiles_dir.iterdir()):
        manifest = profile / "package.json"
        if not manifest.is_file():
            continue
        try:
            pkg = json.loads(manifest.read_text(encoding="utf-8"))
        except ValueError:
            continue
        dest = profile / "node_modules" / BUNDLE_NAME
        if dest.exists():
            shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree(bundle, dest)
        pkg.setdefault("dependencies", {})[BUNDLE_NAME] = "file:../../compass-bundle"
        bundles = pkg.setdefault("dsh", {}).setdefault("profile", {}).setdefault(
            "bundles", [])
        if BUNDLE_NAME not in bundles:
            bundles.append(BUNDLE_NAME)
        vaultlib.write_text_lf(manifest, json.dumps(pkg, indent=2) + "\n")
        installed.append(profile.name)
    return installed
