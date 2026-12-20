"""`compass promote <spec>` - flat spec to folder spec (mechanical half).

Moves `specs/SPEC-NNN-name.md` to `specs/SPEC-NNN-name/index.md` via `git mv`
(history preserved) and marks it a folder spec with `children_count: 0`. A bare
stem resolves a flat artifact at any depth, and a stem borne by more than one
file is refused as ambiguous. The folder is created beside the original file,
so a spec inside a domain stays in that domain.
Inbound `[[SPEC-NNN-name]]` wikilinks keep resolving because the folder name
equals the old stem, so no link rewrite is needed. Deciding to promote and
authoring child specs stay with the agent.

Dry-run by default; `--apply` executes, mirroring `make_unit.py`'s and
`demote.py`'s contract. A promotion is a sizing decision and `--apply`
requires `--reason <text>`; `--volatile <text>` (repeatable) and `--by
human|agent` are optional. `--apply` mints a `sizing_id` and stamps it into
the new folder's `index.md`, so `compass demote` can later write a
correction row carrying the same id (see `commands/sizing.py`).
"""

import datetime
import subprocess
import sys
from pathlib import Path

import vaultlib
from commands import sizing


def _resolve(vault_root, target):
    """Return the flat artifacts `target` names. A path resolves to the one
    flat artifact at that path: vault-relative or prefixed by the vault's own
    folder name (`.compass/specs/...`), with or without the `.md` suffix. A
    bare stem resolves to every flat artifact bearing it, under any type dir
    (root or unit) at any depth; a bare id (`SPEC-027`) that is no stem
    resolves to every flat artifact whose stem is that id followed by `-`.
    Several matches are returned so the caller can refuse an ambiguous
    argument. A path that is not a flat artifact of the vault resolves to
    nothing."""
    flats = [r["path"] for r in vaultlib.scan_artifacts(vault_root) if r["kind"] in ("flat", "child")]
    norm = target.replace("\\", "/").strip("/")
    if "/" in norm or norm.endswith(".md"):
        prefix = vault_root.name + "/"
        if norm.startswith(prefix):
            norm = norm[len(prefix):]
        if not norm.endswith(".md"):
            norm += ".md"
        candidate = (vault_root / norm).resolve()
        return [p for p in flats if p.resolve() == candidate]
    exact = [p for p in flats if p.stem == norm]
    if exact:
        return exact
    return [p for p in flats if p.stem.startswith(norm + "-")]


def git_mv(repo, src, dest):
    """Move `src` to `dest` with `git mv` in the repository that holds `src`,
    preserving history. Relative paths are taken from `repo`; git runs in
    `src`'s own folder, so a vault repository nested in the project moves its
    own files.

    Returns True on success, False when git is unavailable or refuses the
    move (e.g. the path is untracked or `src` is in no repository); callers
    fall back to a plain filesystem rename. Shared by `promote` and
    `make-unit`.
    """
    source = Path(repo) / src
    try:
        result = subprocess.run(
            ["git", "mv", str(source), str(Path(repo) / dest)],
            cwd=str(source.parent), capture_output=True, text=True,
        )
        return result.returncode == 0
    except OSError:
        return False


def _add_children_count(path):
    lines = path.read_text(encoding="utf-8").split("\n")
    closing = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if closing is not None and not any(l.startswith("children_count:") for l in lines[:closing]):
        lines.insert(closing, "children_count: 0")
    vaultlib.write_text_lf(path, "\n".join(lines))


def run(args):
    remaining, reason, volatile, by, flag_error = sizing.parse_flags(args)
    if flag_error:
        sys.stderr.write(f"compass promote: {flag_error}\n")
        return 1
    apply = "--apply" in remaining
    positional = [a for a in remaining if not a.startswith("--")]
    if not positional:
        sys.stderr.write("usage: compass promote <spec-id|path> [--reason <text>] [--apply]\n")
        return 1
    if apply and reason is None:
        sys.stderr.write(
            "compass promote: --reason is required on --apply, no changes made\n"
        )
        return 1

    vault_root = vaultlib.find_vault_root()
    matches = _resolve(vault_root, positional[0])
    if not matches:
        sys.stderr.write(f"compass promote: spec not found: {positional[0]}\n")
        return 1
    if len(matches) > 1:
        listing = ", ".join(m.relative_to(vault_root).as_posix() for m in matches)
        sys.stderr.write(
            f"compass promote: ambiguous spec {positional[0]}: matches {listing}; "
            "pass the vault-relative path, no changes made\n"
        )
        return 1
    path = matches[0]
    if path.name == "index.md":
        sys.stderr.write("compass promote: already a folder spec\n")
        return 1

    folder = path.with_suffix("")
    dest = folder / "index.md"
    if dest.exists():
        sys.stderr.write(
            f"compass promote: {dest.relative_to(vault_root).as_posix()} already exists, no changes made\n"
        )
        return 1

    if not apply:
        sys.stdout.write(
            f"compass promote: would move {path.stem} (flat -> folder) "
            "(dry-run; pass --apply to write)\n"
            f"  {path.relative_to(vault_root).as_posix()} -> {dest.relative_to(vault_root).as_posix()}\n"
        )
        return 0

    folder.mkdir(parents=True, exist_ok=True)
    if not git_mv(vault_root.parent, path, dest):
        path.rename(dest)
    _add_children_count(dest)

    sizing_id = sizing.mint_id(vault_root)
    sizing.stamp_id(dest, sizing_id)
    sizing.append_row(vault_root, {
        "id": sizing_id,
        "action": "decision",
        "shape": "folder",
        "subject": dest.relative_to(vault_root).as_posix(),
        "reason": reason,
        "volatile": volatile,
        "by": by,
        "at": datetime.date.today().isoformat(),
    })

    sys.stdout.write(
        f"promoted: {path.stem} (flat -> folder)\n"
        f"  {path.relative_to(vault_root).as_posix()} -> {dest.relative_to(vault_root).as_posix()}\n"
        f"  children_count: 0\n"
    )
    return 0
