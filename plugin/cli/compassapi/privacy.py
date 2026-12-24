"""Privacy guard: find private information in text, a staged diff, or commits about to be pushed.

`scan_text(text, path=None)` returns findings for one text; `scan_staged()`
reads the staged diff (added lines only); `scan_message(text)` reads a commit
message; `scan_range(rev_range)` reads every commit in a revision range, diff
and message; `install_hooks(project)` writes the git hooks that run them.

A finding names a file, a line number, a class and the matched text. The
classes are `home-path` (a user's home directory), `email`, `token` (an API
key or credential shape), `session-id` (a session UUID in a transcript path)
and `denylist` (a line of the private denylist).

The denylist is the file `~/.compass/private/denylist.txt` (or the path in
`COMPASS_PRIVATE_DENYLIST`): one literal or `re:` regular expression per line,
`#` comments, matched without regard to case. It lives outside every
repository. A denylist finding never carries its matched text, and no printed
line names a denylist entry.

A line of a test file that holds the text `privacy: fixture` is skipped; the
marker is honored nowhere else.

The hook commands check only a repository that turns the guard on with
`git config compass.privacyGuard true`; in any other repository they pass
every commit and push. `remove_hooks(project)` takes the guard block out of
a project's hooks.

Run as a script by the git hooks, with no model and only the standard library:

    python privacy.py pre-commit | commit-msg <file> | pre-push <remote> <url>
    python privacy.py range <rev-range> | install [dir] | remove [dir] | status [dir]

Each command exits 1 when it finds something and prints one line per finding.
"""

import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

FIXTURE_MARKER = "privacy: fixture"
DENYLIST_ENV = "COMPASS_PRIVATE_DENYLIST"
DENYLIST_DEFAULT = Path("~/.compass/private/denylist.txt")
MAX_PRINTED = 60
GUARD_BEGIN = "# >>> compass privacy guard >>>"
GUARD_END = "# <<< compass privacy guard <<<"
HOOK_NAMES = ("pre-commit", "commit-msg", "pre-push")
ENABLE_KEY = "compass.privacyGuard"

_UUID = r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
_EDGE_L = r"(?<![A-Za-z0-9])"
_EDGE_R = r"(?![A-Za-z0-9])"
# A line break or tab spelled out, as in a `repr` or JSON text, ends with a
# letter that is no part of the word after it.
_AFTER_BREAK = r"(?<=\\[nrt])"
_TOKEN_EDGE = rf"(?:{_EDGE_L}|{_AFTER_BREAK})"
_WORD_EDGE = rf"(?:\b|{_AFTER_BREAK})"

# A home directory is a drive path, a Git Bash path, a POSIX path or Claude
# Code's encoded project folder, followed by one account name.
_HOME_PATTERNS = (
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]+Users[\\/]+(?P<name>[A-Za-z0-9_][A-Za-z0-9_.-]*)", re.I),
    re.compile(r"(?<![A-Za-z0-9_.-])/[a-z]/Users/(?P<name>[A-Za-z0-9_][A-Za-z0-9_.-]*)", re.I),
    re.compile(r"(?<![A-Za-z0-9_.-])/mnt/[a-z]/Users/(?P<name>[A-Za-z0-9_][A-Za-z0-9_.-]*)", re.I),
    re.compile(r"(?<![A-Za-z0-9_.-])(?:/var)?/(?:home|Users)/(?P<name>[A-Za-z0-9_][A-Za-z0-9_.-]*)"),
    re.compile(r"(?<![A-Za-z0-9])[A-Za-z]--Users-(?P<name>[A-Za-z0-9_][A-Za-z0-9_.]*)", re.I),
)
# Account names that stand for no particular person.
_GENERIC_NAMES = frozenset(
    "user users username you yourname your-name me name example someone somebody foo bar baz test "
    "tester runner runneradmin ubuntu vagrant default public all root admin guest home index "
    "static assets x".split()
)

_FILE_EXTENSIONS = frozenset("html htm js css json md txt py php png jpg svg xml yml yaml".split())


def _is_generic_name(name: str) -> bool:
    """True for an account name that stands for no one, or a route file such as `index.html`."""
    low = name.lower().rstrip(".")
    base, _, ext = low.partition(".")
    return low in _GENERIC_NAMES or (base in _GENERIC_NAMES and ext in _FILE_EXTENSIONS)


_EMAIL = re.compile(
    rf"(?:(?<![A-Za-z0-9._%+-])(?:(?<!\\)|(?![nrt][A-Za-z0-9]))|{_AFTER_BREAK})"
    r"[A-Za-z0-9][A-Za-z0-9._%+-]*@(?P<domain>[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,})(?![A-Za-z0-9_(-])")
_RESERVED_DOMAINS = ("example.com", "example.org", "example.net", "example.edu")
_RESERVED_TLDS = ("invalid", "test", "localhost", "example")
# Image and source-file extensions, as in `logo@2x.png`, are file names, not mail domains.
_FILE_TLDS = frozenset("png jpg jpeg gif svg webp ico css js ts py json md txt html yml yaml".split())

_TOKEN_PATTERNS = (
    ("anthropic-key", re.compile(_TOKEN_EDGE + r"sk-ant-[A-Za-z0-9_\-]{20,}")),
    ("sk-key", re.compile(_TOKEN_EDGE + r"sk-(?!ant-)(?=[A-Za-z0-9_\-]*\d)[A-Za-z0-9_\-]{20,}")),
    ("github-token", re.compile(_TOKEN_EDGE + r"(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{30,}")),
    ("github-pat", re.compile(_TOKEN_EDGE + r"github_pat_[A-Za-z0-9_]{22,}")),
    ("slack-token", re.compile(_TOKEN_EDGE + r"xox[abprs]-[A-Za-z0-9\-]{10,}")),
    ("aws-access-key", re.compile(_TOKEN_EDGE + r"(?:AKIA|ASIA)[0-9A-Z]{16}" + _EDGE_R)),
    ("google-key", re.compile(_TOKEN_EDGE + r"AIza[0-9A-Za-z_\-]{35}")),
    ("jwt", re.compile(_TOKEN_EDGE + r"eyJ[A-Za-z0-9_\-]{8,}\.eyJ[A-Za-z0-9_\-]{8,}\.[A-Za-z0-9_\-]{8,}")),
    ("private-key", re.compile("-" * 5 + r"BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY" + "-" * 5)),
    ("bearer", re.compile(_WORD_EDGE + r"Bearer\s+[A-Za-z0-9._~+/\-]{24,}=*")),
    (
        "secret-assignment",
        re.compile(
            r"(?i)" + _WORD_EDGE + r"(?:api[_-]?key|secret|access[_-]?token|auth[_-]?token|password|passwd)\b"
            r"[\"']?\s*[:=]\s*[\"'](?=[A-Za-z0-9/+_\-]*\d)(?=[A-Za-z0-9/+_\-]*[A-Za-z])[A-Za-z0-9/+_\-]{24,}[\"']"
        ),
    ),
    (
        "secret-assignment",
        re.compile(
            _WORD_EDGE + r"(?i:(?:api[_-]?key|secret|access[_-]?token|auth[_-]?token|password|passwd)\b)\s*[:=]\s*"
            r"(?=[A-Za-z0-9/+_\-]*\d)(?=[A-Za-z0-9/+_\-]*[a-z])(?=[A-Za-z0-9/+_\-]*[A-Z])[A-Za-z0-9/+_\-]{24,}(?![A-Za-z0-9/+_\-(.])"
        ),
    ),
)

_SESSION_PATTERNS = (
    re.compile(_UUID + r"(?=\.jsonl\b)"),
    re.compile(r"(?i)\b(?:transcripts?|sessions?)[\\/]+(?:[^\s\"'\\/]+[\\/]+)*" + _UUID),
    re.compile(r"-" + _UUID + r"-scratchpad\b"),
    re.compile(_UUID + r"[\\/]+(?:scratchpad|subagents|tool-results)\b"),
)

_TEST_PATH = re.compile(r"(?i)(?:^|[\\/])(?:tests?|__tests__|fixtures?)[\\/]|(?:^|[\\/])(?:test_[^\\/]*|conftest\.py|[^\\/]*_tests?\.[A-Za-z]+|[^\\/]*\.(?:test|spec)\.[A-Za-z]+)$")


@dataclass(frozen=True)
class Finding:
    """One private-data hit. `line` is 0 when the hit is in the file's path.
    `text` is the matched text, or `(denylist)` for a denylist hit."""

    file: str
    line: int
    kind: str
    text: str

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: {self.kind}"


@dataclass(frozen=True)
class Denylist:
    """The compiled private denylist and the count of lines that were not valid patterns."""

    patterns: Tuple["re.Pattern[str]", ...] = ()
    skipped: int = 0

    def mask(self, text: str) -> str:
        """`text` with every denylist match replaced by `***`."""
        for rx in self.patterns:
            text = rx.sub("***", text)
        return text


def find_denylist_path() -> Path:
    """Where the private denylist lives: `COMPASS_PRIVATE_DENYLIST`, else the file under the home directory."""
    raw = os.environ.get(DENYLIST_ENV)
    return Path(raw).expanduser() if raw else DENYLIST_DEFAULT.expanduser()


def load_denylist(path: Optional[Path] = None) -> Denylist:
    """Read the denylist. A missing, unreadable or empty file gives an empty denylist."""
    path = Path(path) if path is not None else find_denylist_path()
    try:
        raw = path.read_bytes().decode("utf-8-sig", errors="replace")
    except OSError:
        return Denylist()
    compiled, skipped = [], 0
    for line in raw.splitlines():
        entry = line.strip()
        if not entry or entry.startswith("#"):
            continue
        try:
            if entry[:3].lower() == "re:":
                compiled.append(re.compile(entry[3:].strip(), re.IGNORECASE))
            else:
                compiled.append(re.compile(_EDGE_L + re.escape(entry) + _EDGE_R, re.IGNORECASE))
        except re.error:
            skipped += 1
    return Denylist(tuple(compiled), skipped)


def read_own_emails(cwd: Optional[str] = None) -> frozenset:
    """The commit author address of the repository at `cwd`, lower-cased, as a set of zero or one."""
    out = _run_git_text(["config", "user.email"], cwd, check=False).strip().lower()
    return frozenset([out]) if out else frozenset()


def _is_test_path(path: Optional[str]) -> bool:
    return bool(path) and bool(_TEST_PATH.search(path))


def _is_email_allowed(address: str, domain: str, own: frozenset) -> bool:
    low = address.lower()
    if low in own:
        return True
    domain = domain.lower()
    if low.startswith("git@"):
        return True
    tld = domain.rsplit(".", 1)[-1]
    return domain in _RESERVED_DOMAINS or tld in _RESERVED_TLDS or tld in _FILE_TLDS


def _scan_line(line: str, denylist: Denylist, own: frozenset, with_email: bool = True) -> List[Tuple[str, str]]:
    """`[(class, matched text)]` for one line."""
    hits: List[Tuple[str, str]] = []
    for rx in denylist.patterns:
        if rx.search(line):
            hits.append(("denylist", "(denylist)"))
            break
    for rx in _HOME_PATTERNS:
        for m in rx.finditer(line):
            if not _is_generic_name(m.group("name")):
                hits.append(("home-path", m.group(0)))
    if with_email:
        for m in _EMAIL.finditer(line):
            if not _is_email_allowed(m.group(0), m.group("domain"), own):
                hits.append(("email", m.group(0)))
    for _name, rx in _TOKEN_PATTERNS:
        m = rx.search(line)
        if m:
            hits.append(("token", m.group(0)))
    for rx in _SESSION_PATTERNS:
        m = rx.search(line)
        if m:
            hits.append(("session-id", m.group(0)))
            break
    return hits


def scan_text(
    text: str,
    path: Optional[str] = None,
    *,
    denylist: Optional[Denylist] = None,
    own: Optional[Iterable[str]] = None,
) -> List[Finding]:
    """Findings for `text`, one per class per line. `path` labels the findings
    and is scanned as well (line 0) for home paths, session ids and denylist
    terms. A line holding `privacy: fixture` is skipped when `path` is a test
    file. `denylist` and `own` (author addresses) are read from disk and git
    when not given."""
    denylist = load_denylist() if denylist is None else denylist
    own_set = read_own_emails() if own is None else frozenset(a.lower() for a in own)
    shown = denylist.mask(path) if path else "<text>"
    fixtures_ok = _is_test_path(path)
    found: List[Finding] = []
    if path:
        for kind, matched in _scan_line(path, denylist, own_set, with_email=False):
            found.append(Finding(shown, 0, kind, matched))
    for number, line in enumerate(text.split("\n"), 1):
        if fixtures_ok and FIXTURE_MARKER in line:
            continue
        seen = set()
        for kind, matched in _scan_line(line, denylist, own_set):
            if kind not in seen:
                seen.add(kind)
                found.append(Finding(shown, number, kind, matched))
    return found


def strip_git_template(text: str) -> str:
    """`text` without the comment block git appends to a commit message it opens in an editor:
    everything from the first `# Please enter the commit message` or scissors line on."""
    kept = []
    for line in text.split("\n"):
        if line.startswith("# Please enter the commit message") or line.startswith("# " + "-" * 24 + " >8"):
            break
        kept.append(line)
    return "\n".join(kept)


def scan_message(
    text: str,
    label: str = "commit-message",
    *,
    denylist: Optional[Denylist] = None,
    own: Optional[Iterable[str]] = None,
) -> List[Finding]:
    """Findings for a commit message, every line scanned. The fixture marker is never honored in a message."""
    return [
        Finding(label, f.line, f.kind, f.text)
        for f in scan_text(text, None, denylist=denylist, own=own)
    ]


def _run_git_bytes(args: Sequence[str], cwd: Optional[str], check: bool = True) -> bytes:
    proc = subprocess.run(
        ["git", "-c", "core.quotepath=false", *args], cwd=cwd, capture_output=True
    )
    if proc.returncode != 0:
        if check:
            tail = proc.stderr.decode("utf-8", "replace").strip().splitlines()[-1:] or [""]
            raise RuntimeError(f"git {args[0]} failed: {tail[0]}")
        return b""
    return proc.stdout


def _run_git_text(args: Sequence[str], cwd: Optional[str], check: bool = True) -> str:
    return _run_git_bytes(args, cwd, check).decode("utf-8", errors="replace")


def parse_added_lines(diff: str) -> Dict[str, List[Tuple[int, str]]]:
    """`{path: [(line number, added line)]}` from a `-U0` unified diff. The
    line number is the line in the new file."""
    result: Dict[str, List[Tuple[int, str]]] = {}
    current: Optional[str] = None
    in_header = False
    number = 0
    for line in diff.split("\n"):
        if line.startswith("diff --git "):
            in_header, current = True, None
            continue
        if in_header:
            if line.startswith("+++ "):
                target = line[4:].split("\t")[0]
                if target.startswith('"b/') and target.endswith('"'):
                    target = target[1:-1]
                current = target[2:] if target.startswith("b/") else None
                if current is not None:
                    result.setdefault(current, [])
            elif line.startswith("@@"):
                in_header = False
                m = re.search(r"\+(\d+)", line)
                number = int(m.group(1)) if m else 1
            continue
        if line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            number = int(m.group(1)) if m else 1
        elif current is not None and line.startswith("+"):
            result[current].append((number, line[1:]))
            number += 1
    return result


def _scan_diff(
    diff: str, prefix: str, denylist: Denylist, own: frozenset, paths: Sequence[str] = ()
) -> List[Finding]:
    found: List[Finding] = []
    added = parse_added_lines(diff)
    for rel in dict.fromkeys([*paths, *added]):
        for f in scan_text("", rel, denylist=denylist, own=own):
            found.append(Finding(prefix + denylist.mask(rel), 0, f.kind, f.text))
    for rel, lines in added.items():
        shown = denylist.mask(rel)
        fixtures_ok = _is_test_path(rel)
        for number, content in lines:
            if fixtures_ok and FIXTURE_MARKER in content:
                continue
            seen = set()
            for kind, matched in _scan_line(content, denylist, own):
                if kind not in seen:
                    seen.add(kind)
                    found.append(Finding(prefix + shown, number, kind, matched))
    return found


_DIFF_ARGS = ["--no-color", "--no-ext-diff", "--no-textconv", "-U0", "--diff-filter=ACMR"]


def scan_staged(cwd: Optional[str] = None) -> List[Finding]:
    """Findings in the lines the staged diff adds, and in the staged paths."""
    diff = _run_git_text(["diff", "--cached", *_DIFF_ARGS], cwd)
    names = _run_git_text(["diff", "--cached", "--name-only", "-z", "--diff-filter=ACMR"], cwd)
    return _scan_diff(diff, "", load_denylist(), read_own_emails(cwd), names.split("\0"))


def scan_range(rev_range: object, cwd: Optional[str] = None) -> List[Finding]:
    """Findings in every commit of `rev_range` (a revision range string or a
    list of `git rev-list` arguments): the lines each commit adds and its message."""
    args = [rev_range] if isinstance(rev_range, str) else list(rev_range)
    shas = _run_git_text(["rev-list", "--reverse", *args], cwd).split()
    denylist, own = load_denylist(), read_own_emails(cwd)
    found: List[Finding] = []
    for sha in shas:
        short = sha[:8]
        message = _run_git_text(["log", "-1", "--format=%B", sha], cwd)
        found.extend(scan_message(message, f"{short}:commit-message", denylist=denylist, own=own))
        merged = ["-m", "--first-parent"]
        diff = _run_git_text(["show", "--format=", *merged, *_DIFF_ARGS, sha], cwd)
        names = _run_git_text(["show", "--format=", *merged, "--name-only", "-z", "--diff-filter=ACMR", sha], cwd)
        found.extend(_scan_diff(diff, f"{short}:", denylist, own, names.split("\0")))
    return found


def scan_push(remote: str, stdin_text: str, cwd: Optional[str] = None) -> List[Finding]:
    """Findings in the commits a push would send. `stdin_text` is what git
    gives a pre-push hook: `<local ref> <local sha> <remote ref> <remote sha>`
    per line. A new remote ref scans every commit not yet on any ref of `remote`."""
    found: List[Finding] = []
    for row in stdin_text.splitlines():
        parts = row.split()
        if len(parts) < 4 or set(parts[1]) == {"0"}:
            continue
        local_sha, remote_sha = parts[1], parts[3]
        if set(remote_sha) == {"0"}:
            args = [local_sha, "--not", f"--remotes={remote}"]
        else:
            args = [f"{remote_sha}..{local_sha}"]
        found.extend(scan_range(args, cwd))
    return found


def format_findings(findings: Sequence[Finding]) -> List[str]:
    """One line per finding, `file:line: class`, capped at `MAX_PRINTED` with a count of the rest."""
    lines = [f"privacy guard: {f}" for f in findings[:MAX_PRINTED]]
    if len(findings) > MAX_PRINTED:
        lines.append(f"privacy guard: {len(findings) - MAX_PRINTED} more finding(s) not listed")
    return lines


# --- hook installation -------------------------------------------------------

_HOOK_BODIES = {
    "pre-commit": 'pre-commit',
    "commit-msg": 'commit-msg "$1"',
    "pre-push": 'pre-push "$1" "$2" < "$privacy_in"',
}


# The pre-push hook reads the refs git sends on standard input; the guard saves
# them to a file and hands them back, so a hook of the project's own below the
# block still reads them.
_STDIN_SAVE = ['    privacy_in=$(mktemp) || exit 1', '    cat > "$privacy_in"']
_STDIN_RESTORE = ['    exec < "$privacy_in"', '    rm -f "$privacy_in"']


def _build_hook_block(name: str) -> str:
    return "\n".join(
        [
            GUARD_BEGIN,
            'privacy_root=$(git rev-parse --show-toplevel 2>/dev/null)',
            'privacy_script=',
            'privacy_dir=$privacy_root',
            'while [ -n "$privacy_dir" ] && [ -z "$privacy_script" ]; do',
            '    for privacy_cand in "$privacy_dir/.claude/cli/compassapi/privacy.py" "$privacy_dir/plugin/cli/compassapi/privacy.py"; do',
            '        if [ -f "$privacy_cand" ]; then privacy_script=$privacy_cand; break; fi',
            "    done",
            '    privacy_up=$(dirname "$privacy_dir")',
            '    if [ "$privacy_up" = "$privacy_dir" ]; then break; fi',
            '    privacy_dir=$privacy_up',
            "done",
            'privacy_py=',
            "for privacy_cand in python3 python; do",
            '    if "$privacy_cand" -c "import sys" >/dev/null 2>&1; then privacy_py=$privacy_cand; break; fi',
            "done",
            'if [ -n "$privacy_script" ] && [ -n "$privacy_py" ]; then',
            *(_STDIN_SAVE if name == "pre-push" else []),
            f'    "$privacy_py" "$privacy_script" {_HOOK_BODIES[name]} || {{ rm -f "$privacy_in"; exit 1; }}',
            *(_STDIN_RESTORE if name == "pre-push" else []),
            "else",
            f'    echo "{name}: privacy guard script or python not found; check skipped." >&2',
            "fi",
            GUARD_END,
            "",
        ]
    )


def _find_hooks_dir(project: str) -> Optional[Path]:
    try:
        out = _run_git_text(["rev-parse", "--git-path", "hooks"], project).strip()
    except (RuntimeError, OSError):
        return None
    if not out:
        return None
    path = Path(out)
    return path if path.is_absolute() else Path(project) / path


def is_in_git_repo(project: str = ".") -> bool:
    """True when `project` is inside a git repository."""
    return _find_hooks_dir(project) is not None


def _has_block(text: str) -> bool:
    return GUARD_BEGIN in text and GUARD_END in text


def _replace_block(text: str, block: str) -> str:
    head, rest = text.split(GUARD_BEGIN, 1)
    tail = rest.split(GUARD_END, 1)[1].lstrip("\n")
    return head + block + tail


def install_hooks(project: str = ".") -> Dict[str, str]:
    """Write the pre-commit, commit-msg and pre-push guards into the project's
    git hooks folder (the one `core.hooksPath` names, else `.git/hooks`).
    Returns `{hook: state}` with state `installed`, `updated`, `unchanged` or
    `skipped: <reason>`. A hook file of the project's own that starts with a
    shell shebang gets the guard block right after that line, and its other
    lines stay; one in another language is skipped. Running again changes nothing."""
    folder = _find_hooks_dir(project)
    if folder is None:
        return {name: "skipped: not a git repository" for name in HOOK_NAMES}
    folder.mkdir(parents=True, exist_ok=True)
    result: Dict[str, str] = {}
    for name in HOOK_NAMES:
        target = folder / name
        block = _build_hook_block(name)
        try:
            if not target.exists():
                target.write_text("#!/bin/sh\n" + block, encoding="utf-8", newline="\n")
                state = "installed"
            else:
                old = target.read_bytes().decode("utf-8", errors="replace")
                if _has_block(old):
                    new = _replace_block(old, block)
                    state = "unchanged" if new == old else "updated"
                elif re.match(r"#!\s*(?:/usr/bin/env\s+)?\S*(?:ba|da|z)?sh\b", old):
                    first, _, rest = old.partition("\n")
                    new = first + "\n" + block + rest
                    state = "updated"
                else:
                    result[name] = "skipped: existing hook is not a shell script"
                    continue
                if new != old:
                    target.write_text(new, encoding="utf-8", newline="\n")
            target.chmod(target.stat().st_mode | 0o111)
            result[name] = state
        except OSError as exc:
            result[name] = f"skipped: {exc.strerror or exc}"
    return result


def is_enabled(project: str = ".") -> bool:
    """True when the repository holding `project` sets `compass.privacyGuard` to true."""
    try:
        value = _run_git_text(["config", "--bool", "--get", ENABLE_KEY], project, check=False)
    except (RuntimeError, OSError):
        return False
    return value.strip() == "true"


def remove_hooks(project: str = ".") -> Dict[str, str]:
    """Take the guard block out of the project's pre-commit, commit-msg and
    pre-push hooks. Returns `{hook: state}` with state `removed`, `deleted`
    (the hook held only a shebang and the block), `absent` or
    `skipped: <reason>`. The hook's other lines stay. A repository that
    turns the guard on keeps its hooks."""
    folder = _find_hooks_dir(project)
    if folder is None:
        return {name: "skipped: not a git repository" for name in HOOK_NAMES}
    if is_enabled(project):
        return {name: "skipped: the guard is on in this repository" for name in HOOK_NAMES}
    result: Dict[str, str] = {}
    for name in HOOK_NAMES:
        target = folder / name
        try:
            old = target.read_bytes().decode("utf-8", errors="replace") if target.exists() else ""
            if not _has_block(old):
                result[name] = "absent"
                continue
            new = _replace_block(old, "")
            if not [line for line in new.splitlines() if line.strip() and not line.startswith("#!")]:
                target.unlink()
                result[name] = "deleted"
            else:
                target.write_text(new, encoding="utf-8", newline="\n")
                result[name] = "removed"
        except OSError as exc:
            result[name] = f"skipped: {exc.strerror or exc}"
    return result


def read_hooks_status(project: str = ".") -> Dict[str, bool]:
    """`{hook: guard installed}` for the project's git hooks folder; all False outside a git repository."""
    folder = _find_hooks_dir(project)
    status = {name: False for name in HOOK_NAMES}
    if folder is None:
        return status
    for name in HOOK_NAMES:
        try:
            status[name] = _has_block((folder / name).read_bytes().decode("utf-8", errors="replace"))
        except OSError:
            pass
    return status


# --- command line ------------------------------------------------------------


def _print_report(findings: Sequence[Finding], denylist_skipped: int, what: str) -> int:
    if denylist_skipped:
        sys.stderr.write(f"privacy guard: {denylist_skipped} denylist line(s) are not valid patterns and were skipped\n")
    if not findings:
        return 0
    for line in format_findings(findings):
        sys.stderr.write(line + "\n")
    sys.stderr.write(
        f"privacy guard: {what} blocked, {len(findings)} finding(s). Remove the private text; "
        f"a line of a test fixture may carry `{FIXTURE_MARKER}`.\n"
    )
    return 1


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Command-line entry for the git hooks and for `compass code`. Returns the exit status."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        sys.stderr.write(__doc__.split("\n\n")[-1] + "\n")
        return 2
    cmd, rest = args[0], args[1:]
    try:
        if cmd in HOOK_NAMES and not is_enabled("."):
            if cmd == "pre-push":
                sys.stdin.read()
            return 0
        skipped = load_denylist().skipped
        if cmd == "pre-commit":
            return _print_report(scan_staged(), skipped, "commit")
        if cmd == "commit-msg":
            data = Path(rest[0]).read_bytes().decode("utf-8", errors="replace")
            return _print_report(scan_message(strip_git_template(data)), skipped, "commit")
        if cmd == "pre-push":
            remote = rest[0] if rest else "origin"
            return _print_report(scan_push(remote, sys.stdin.read()), skipped, "push")
        if cmd == "range":
            return _print_report(scan_range(rest[0] if len(rest) == 1 else rest), skipped, "range")
        if cmd == "install":
            for name, state in install_hooks(rest[0] if rest else ".").items():
                sys.stdout.write(f"{name}: {state}\n")
            return 0
        if cmd == "remove":
            for name, state in remove_hooks(rest[0] if rest else ".").items():
                sys.stdout.write(f"{name}: {state}\n")
            return 0
        if cmd == "status":
            status = read_hooks_status(rest[0] if rest else ".")
            for name, ok in status.items():
                sys.stdout.write(f"{name}: {'installed' if ok else 'missing'}\n")
            return 0 if all(status.values()) else 1
    except (RuntimeError, OSError, IndexError) as exc:
        sys.stderr.write(f"privacy guard: could not run: {exc}\n")
        return 1
    sys.stderr.write(f"privacy guard: unknown command {cmd}\n")
    return 2


if __name__ == "__main__":
    sys.exit(main())
