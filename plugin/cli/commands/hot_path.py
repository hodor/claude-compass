"""`compass hot-path` - estimate the token size of two sets of start-here files.

The estimate is the character count of each file on disk divided by four
(`vaultlib.count_tokens`). It is a static size of the files, not a measurement
of any session: it observes no transcript and does not show that a session or
a spawned agent read the files.

Two sets are sized separately, so a growing one is never hidden in the other:

- The agent set, the files the agent templates name in their `initialPrompt`:
  `index.md`, `active.md`, `lessons/index.md` - the high-level index whose
  domain indexes agents grep and descend into - and `conventions/index.md`,
  the generated identity index with one line per active convention rule.
  The full lessons catalog stays the machine index behind `compass
  lessons`, off the hot path. The 5,000-token cap binds this set;
  `validate` fails on a breach.
- The session-start set, the files the session-start rule tells the main
  session to read: `index.md`, `active.md`, `vision.md`,
  `conventions/index.md`, and the most recent handoff. It is sized and
  reported with no cap.

Read-only; `validate` is what fails on a breach.
"""

import sys

import vaultlib

HOT_PATH_FILES = ["index.md", "active.md", "lessons/index.md", "conventions/index.md"]
SESSION_START_FILES = ["index.md", "active.md", "vision.md", "conventions/index.md"]
HOT_PATH_CAP = 5000


def _newest_handoff(vault_root):
    """The most recently modified handoff document, or None. Handoffs may
    sit flat in `handoffs/` or grouped in per-plan subdirectories."""
    handoffs = sorted(
        (vault_root / "handoffs").rglob("*.md"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    ) if (vault_root / "handoffs").is_dir() else []
    return handoffs[0] if handoffs else None


def measure(vault_root):
    """Token total of the agent surface - the set every spawned agent's
    `initialPrompt` loads, and the set the cap binds."""
    total = 0
    for rel in HOT_PATH_FILES:
        path = vault_root / rel
        if path.is_file():
            total += vaultlib.count_tokens(path.read_text(encoding="utf-8"))
    return total


def measure_session_start(vault_root):
    """`(total, files)` for the session-start surface - what the
    session-start rule has the main session read. `files` names the
    vault-relative paths that existed and were counted."""
    total = 0
    files = []
    for rel in SESSION_START_FILES:
        path = vault_root / rel
        if path.is_file():
            total += vaultlib.count_tokens(path.read_text(encoding="utf-8"))
            files.append(rel)
    handoff = _newest_handoff(vault_root)
    if handoff is not None:
        total += vaultlib.count_tokens(handoff.read_text(encoding="utf-8"))
        files.append(handoff.relative_to(vault_root).as_posix())
    return total, files


def run(args):
    vault_root = vaultlib.find_vault_root()
    total = measure(vault_root)
    sys.stdout.write(f"{total} / {HOT_PATH_CAP}\n")
    session_total, files = measure_session_start(vault_root)
    sys.stdout.write(
        f"session-start: {session_total} tokens ({', '.join(files)})\n"
    )
    return 0
