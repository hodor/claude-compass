"""`compass fountain-check <file> [--before <path> | --rev <git rev>]` - compare
a Fountain script with its earlier bytes and report the edits that plain text
shows to be breaks.

The earlier version is the file at `--rev` (default `HEAD`, read from git as
stored bytes with no newline conversion) or the file at `--before`. A script
with no earlier version needs `--before`.

Each break prints as one sentence, `<file>:<line>: <code>: <sentence>`, with the
1-based line of the checked file the break sits on:

- `boneyard-unclosed`: a `/*` with no matching `*/`, counting nested pairs;
- `two-space-line-emptied`: a two-space line of the earlier text is blank or
  gone;
- `note-names-document`: an added plain `[[text]]` whose target is a document of
  the Obsidian vault holding the script (the Compass vault when no Obsidian
  vault holds it); `[[>target]]` links and notes naming nothing are clean;
- `title-page-displaced`: the earlier text began with a title page and the
  checked text does not;
- `line-ending-changed`: the set of line endings differs from the earlier text;
- `line-ending-not-lf`: the checked text holds a CRLF or lone CR line ending,
  whether or not the earlier text did;
- `bom-changed`: a byte-order mark was added or removed;
- `final-newline-changed`: the last line gained or lost its line ending.

Every break of a run is reported; exit 1 on any break or any unusable input
and 0 with no output on a clean edit. Neither input is written. The parts of
the text an editor's parser alone decides, such as an uppercase action line
turning into a character cue, are outside the check.
"""

import difflib
import os
import re
import subprocess
import sys
from collections import Counter, namedtuple
from pathlib import Path

import vaultlib

DEFAULT_REV = "HEAD"
BOM = b"\xef\xbb\xbf"

USAGE = """usage: compass fountain-check <file> [--before <path> | --rev <git rev>]

Compare a Fountain script with its earlier bytes and report each break, one
sentence per line: <file>:<line>: <code>: <sentence>. The earlier version is
the file at --rev (default HEAD) or the file at --before; a script with no
earlier version needs --before. Exit 0 with no output when the edit is clean,
1 on any break or unusable input. Neither file is changed.
"""

Break = namedtuple("Break", "line code message")

LINE_END = re.compile(r"\r\n|\r|\n")
LINE_END_NAMES = {"\n": "LF", "\r\n": "CRLF", "\r": "CR"}

BONEYARD_TOKEN = re.compile(r"/\*|\*/")
NOTE = re.compile(r"\[\[([^\[\]\n]*)\]\]")

TITLE_KEYS = frozenset({
    "title", "credit", "author", "authors", "source", "draft date", "date",
    "contact", "copyright", "notes", "revision", "watermark", "font",
    "header", "footer", "tl", "tc", "tr", "bl", "br",
})
TITLE_KEY_LINE = re.compile(r"([A-Za-z][A-Za-z ]*?)\s*:")


def split_bom(raw, label):
    """`(has_bom, text)` for script bytes: an initial byte-order mark is
    encoding, not text. Raises `ValueError` naming `label` for bytes that are
    not UTF-8."""
    has_bom = raw.startswith(BOM)
    body = raw[len(BOM):] if has_bom else raw
    try:
        return has_bom, body.decode("utf-8")
    except UnicodeDecodeError as exc:
        offset = exc.start + (len(BOM) if has_bom else 0)
        raise ValueError(f"{label} is not valid UTF-8 (first bad byte at offset {offset})")


def list_terminators(text):
    """The line ending of each terminated line, in order."""
    return [match.group() for match in LINE_END.finditer(text)]


def split_lines(text):
    """The lines of `text` without their endings; a closing line ending does
    not start another line."""
    if not text:
        return []
    lines = LINE_END.split(text)
    if text.endswith(("\n", "\r")):
        lines.pop()
    return lines


def is_two_space_line(line):
    return len(line) >= 2 and not line.strip(" ")


def is_title_key(line):
    match = TITLE_KEY_LINE.match(line)
    return bool(match) and match.group(1).strip().lower() in TITLE_KEYS


def find_unclosed_boneyards(lines):
    """1-based lines of every `/*` left unmatched after pairing each `*/` with
    the nearest open `/*`, so a nested pair is balanced."""
    text = "\n".join(lines)
    stack = []
    for match in BONEYARD_TOKEN.finditer(text):
        if match.group() == "/*":
            stack.append(match.start())
        elif stack:
            stack.pop()
    return [text.count("\n", 0, start) + 1 for start in stack]


def find_lost_two_space_lines(old, new):
    """1-based lines of the checked text where a two-space line of the earlier
    text is blank or gone. Lines are aligned first, so text inserted above a
    two-space line does not count as losing it."""
    if not any(is_two_space_line(line) for line in old):
        return []
    lost = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("equal", "insert"):
            continue
        before = [i for i in range(i1, i2) if is_two_space_line(old[i])]
        kept = sum(1 for j in range(j1, j2) if is_two_space_line(new[j]))
        for i in before[kept:]:
            target = j1 + min(i - i1, max(j2 - j1 - 1, 0))
            lost.append(min(target + 1, max(len(new), 1)))
    return lost


def find_plain_notes(lines):
    """`(line, note text)` for each plain `[[note]]`; `[[>target]]` links and
    empty brackets are skipped."""
    found = []
    for number, line in enumerate(lines, start=1):
        for match in NOTE.finditer(line):
            text = match.group(1)
            if text.strip() and not text.lstrip().startswith(">"):
                found.append((number, text))
    return found


def find_added_notes(old, new):
    """The plain notes of the checked text beyond those of the earlier text,
    matched by text so moved or kept notes are not added ones."""
    remaining = Counter(text for _, text in find_plain_notes(old))
    added = []
    for number, text in find_plain_notes(new):
        if remaining[text] > 0:
            remaining[text] -= 1
        else:
            added.append((number, text))
    return added


def read_note_target(text):
    """The document name a note's text addresses: no alias, no heading, no
    `.md` extension."""
    target = vaultlib.split_link(text)[0].strip()
    if target.lower().endswith(".md"):
        target = target[:-3]
    return target


def collect_document_names(script_path):
    """Lowercased names a wikilink may resolve to in the vault holding the
    script: the nearest enclosing Obsidian vault, else the enclosing Compass
    vault. Documents inside dot-folders (`.obsidian`, `.trash`) are plugin and
    trash files, so their names are left out. None when no vault holds the
    script."""
    folder = Path(os.path.abspath(script_path)).parent
    root = next((d for d in (folder, *folder.parents) if (d / ".obsidian").is_dir()), None)
    if root is None:
        try:
            root = vaultlib.find_vault_root(start=folder, honor_env=False)
        except FileNotFoundError:
            return None
    mapping = vaultlib.resolvable_names_map(root)
    return {
        name.lower() for name, paths in mapping.items()
        if any(not any(part.startswith(".") for part in path.split("/")) for path in paths)
    }


def find_displaced_title_page(old, new):
    """The 1-based line the title page moved to (1 when it is gone), or None
    when the earlier text had no title page or the checked text keeps it
    first, as it does when only a title value changed."""
    if not old or not is_title_key(old[0]):
        return None
    if new and is_title_key(new[0]):
        return None
    return new.index(old[0]) + 1 if old[0] in new else 1


def find_byte_breaks(old_bom, new_bom, old_text, new_text, new_lines):
    """Breaks in the bytes around the text: byte-order mark, final line ending
    and line endings."""
    found = []
    if old_bom != new_bom:
        found.append(Break(1, "bom-changed",
                           "the byte-order mark was " + ("added" if new_bom else "removed")))
    if old_text and new_text:
        old_final = old_text.endswith(("\n", "\r"))
        new_final = new_text.endswith(("\n", "\r"))
        if old_final != new_final:
            found.append(Break(max(len(new_lines), 1), "final-newline-changed",
                               "the last line " + ("gained" if new_final else "lost")
                               + " its line ending"))
    old_ends, new_ends = list_terminators(old_text), list_terminators(new_text)
    old_kinds, new_kinds = set(old_ends), set(new_ends)
    if old_kinds and new_kinds and old_kinds != new_kinds:
        line = next((n for n, kind in enumerate(new_ends, start=1) if kind not in old_kinds), 1)
        found.append(Break(
            line, "line-ending-changed",
            "line endings changed from " + "/".join(sorted(LINE_END_NAMES[k] for k in old_kinds))
            + " to " + "/".join(sorted(LINE_END_NAMES[k] for k in new_kinds))
            + "; convert in a separate change from the scene edit"))
    not_lf = [(n, kind) for n, kind in enumerate(new_ends, start=1) if kind != "\n"]
    if not_lf:
        line, kind = not_lf[0]
        found.append(Break(line, "line-ending-not-lf",
                           f"the script uses {LINE_END_NAMES[kind]} line endings; scripts use LF"))
    return found


def find_breaks(before, after, names=None, label="the script"):
    """Every break between two script byte strings, sorted by line then code.
    `names` is a callable returning the set of lowercased vault document names
    (None for a script outside any vault, which skips the note check); it is
    called only when a note was added. Raises `ValueError` for bytes that are
    not UTF-8."""
    old_bom, old_text = split_bom(before, "the earlier version")
    new_bom, new_text = split_bom(after, label)
    old, new = split_lines(old_text), split_lines(new_text)
    found = find_byte_breaks(old_bom, new_bom, old_text, new_text, new)
    for line in find_unclosed_boneyards(new):
        found.append(Break(line, "boneyard-unclosed",
                           "a /* has no closing */, so it hides the rest of the script"))
    for line in find_lost_two_space_lines(old, new):
        found.append(Break(line, "two-space-line-emptied",
                           "a two-space line that holds dialogue together is empty or gone"))
    moved = find_displaced_title_page(old, new)
    if moved is not None:
        found.append(Break(moved, "title-page-displaced",
                           "the title page no longer begins the script"))
    additions = find_added_notes(old, new)
    known = names() if additions and names else None
    for line, text in additions:
        if known and read_note_target(text).lower() in known:
            found.append(Break(
                line, "note-names-document",
                f"the note [[{text}]] names a vault document; a Fountain note is not a link, "
                "so link with [[>target]]"))
    return sorted(found, key=lambda item: (item.line, item.code))


def run_git(cwd, *args):
    """Run git in `cwd`; return (returncode, stdout bytes). A missing git
    binary reads as a failed command."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True)
    except OSError:
        return 1, b""
    return done.returncode, done.stdout


def read_revision_bytes(path, rev, explicit):
    """The stored bytes of `path` at `rev`. Raises `ValueError` naming what is
    missing: the revision, or an earlier version of the file."""
    folder = os.path.dirname(os.path.abspath(path))
    name = os.path.basename(path)
    no_version = (f"{path} has no earlier version at {rev}; "
                  "pass --before <path> with a snapshot taken before the edit")
    if rev.startswith("-"):
        raise ValueError(f"revision {rev} does not name a commit")
    code, _ = run_git(folder, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    if code != 0:
        raise ValueError(f"revision {rev} does not name a commit" if explicit else no_version)
    code, out = run_git(folder, "cat-file", "blob", f"{rev}:./{name}")
    if code != 0:
        raise ValueError(no_version)
    return out


def read_file(path, what):
    """The bytes of `path`; raises `ValueError` naming `what` when the file is
    missing or unreadable."""
    if not os.path.isfile(path):
        raise ValueError(f"{what} {path} not found")
    try:
        with open(path, "rb") as handle:
            return handle.read()
    except OSError as exc:
        raise ValueError(f"{what} {path} cannot be read: {exc.strerror or exc}")


def parse_args(args):
    """Return `(path, before, rev)`; `rev` is None when not given. Raises
    `ValueError` with the usage problem."""
    path = before = rev = None
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        name, joined, value = arg.partition("=")
        if name in ("--before", "--rev"):
            if not joined:
                if not rest:
                    raise ValueError(f"{name} needs a value")
                value = rest.pop(0)
            if not value:
                raise ValueError(f"{name} needs a value")
            if name == "--before":
                if before is not None:
                    raise ValueError("--before given twice")
                before = value
            else:
                if rev is not None:
                    raise ValueError("--rev given twice")
                rev = value
        elif arg.startswith("-"):
            raise ValueError(f"unknown option {arg}")
        elif path is None:
            path = arg
        else:
            raise ValueError(f"unexpected argument {arg}")
    if path is None:
        raise ValueError("missing script path")
    if before is not None and rev is not None:
        raise ValueError("--before and --rev cannot be combined")
    return path, before, rev


def _fail(message):
    sys.stderr.write(f"compass fountain-check: {message}\n")
    return 1


def run(args):
    try:
        path, before, rev = parse_args(args)
    except ValueError as exc:
        return _fail(f"{exc}\n{USAGE.rstrip()}")
    try:
        after = read_file(path, "script")
        if before is not None:
            earlier = read_file(before, "earlier version")
        else:
            earlier = read_revision_bytes(path, rev or DEFAULT_REV, rev is not None)
        found = find_breaks(earlier, after, names=lambda: collect_document_names(path), label=path)
    except ValueError as exc:
        return _fail(str(exc))
    for item in found:
        sys.stdout.write(f"{path}:{item.line}: {item.code}: {item.message}\n")
    return 1 if found else 0
