"""`compass file-bugs [--apply]` - file captured bugs as GitHub issues.

Turns the local bug queue into one GitHub issue per fingerprint, against the
Compass repository (from `.compass/meta/plugin.yaml`). Before filing, it
searches existing issues for the fingerprint and skips any already open - that
is the no-duplicates guarantee across sessions and repos. A bug whose only
match is a closed issue is reported as closed, gets no new issue and stays in
the queue. A bug whose search gives no readable answer stays there too. Filing
is outward-facing, so it is dry-run by default; `--apply` actually creates
issues. With the developer switch on (`bugswitch`), `--apply` shows each issue
and posts it only when a person at a terminal types yes. Requires `gh`
authenticated.

An issue is public, so its text is built from scrubbed fields (no absolute
path, see `bugs.scrub`) and then scanned with the privacy guard
(`compassapi.privacy.scan_text`). A bug whose text still holds a home path, an
address, a credential or a denylist term is refused: it is not posted, stays
in the queue, and the output names each finding's line and class, never the
matched text. The dry run prints the title and body `--apply` posts, with a
character that a terminal does not show written as its escape.
"""

import json
import re
import subprocess
import sys

import bugs
import bugswitch
import vaultlib
from compassapi import privacy

NO_TERMINAL = "compass file-bugs: an issue is posted only when a person types yes in a terminal\n"


def _repo_slug(vault_root):
    path = vault_root / "meta" / "plugin.yaml"
    if not path.is_file():
        return None
    match = re.search(r"repository:\s*(\S+)", path.read_text(encoding="utf-8"))
    if not match:
        return None
    owner_repo = re.search(r"github\.com[/:]([^/]+)/([^/.\s]+)", match.group(1).strip().strip('"'))
    return f"{owner_repo.group(1)}/{owner_repo.group(2)}" if owner_repo else None


def _gh(args):
    """Run a gh command -> (returncode, stdout, stderr). Mockable in tests."""
    try:
        result = subprocess.run(["gh", *args], capture_output=True, encoding="utf-8", errors="replace")
        return result.returncode, result.stdout, result.stderr
    except FileNotFoundError:
        return 127, "", "gh not found on PATH"


class SearchFailed(Exception):
    """The search for a bug's issue gave no readable answer."""


def _find_issue(slug, fp):
    """`(state, url)` of the issue whose title holds the fingerprint, an open
    one before a closed one; None when the repository has none. SearchFailed
    when gh fails or its answer is no list of issues."""
    code, out, err = _gh([
        "issue", "list", "-R", slug, "--search", fp,
        "--state", "all", "--json", "url,title,state", "--limit", "10",
    ])
    if code != 0:
        raise SearchFailed(" ".join(err.split()) or f"gh exited {code}")
    try:
        issues = json.loads(out)
        found = {issue["state"]: issue["url"] for issue in issues if fp in issue["title"]}
    except (ValueError, TypeError, KeyError):
        issues = None
    if not isinstance(issues, list):
        raise SearchFailed("the answer of gh is not a list of issues")
    for state in ("OPEN", "CLOSED"):
        if state in found:
            return state, found[state]
    if found:
        raise SearchFailed("the issue is neither open nor closed")
    return None


def _issue_title(bug):
    signature = bugs.scrub(bug.get("signature"))[:80]
    title = f"[compass-bug {bug['fingerprint']}] {bugs.scrub(bug.get('command'))}: {signature}"
    return " ".join(title.split())


def _issue_body(bug):
    detail = bugs.scrub(bug.get("detail")).strip()[:4000]
    # A code block ends only at a run of backticks as long as its fence.
    longest = max(map(len, re.findall("`+", detail)), default=0)
    fence = "`" * max(3, longest + 1)
    command = " ".join(bugs.scrub(bug.get("command")).split()).replace("`", "'")
    return (
        "Auto-reported by `compass file-bugs`.\n\n"
        f"- fingerprint: `{bug['fingerprint']}`\n"
        f"- command: `{command}`\n"
        f"- occurrences: {bug.get('count', 1)} (first {bug.get('first_seen')}, last {bug.get('last_seen')})\n"
        f"- compass version: {bugs.scrub(str(bug.get('version')))}\n\n"
        f"{fence}\n{detail}\n{fence}\n"
    )


def _findings(title, body):
    """Privacy findings for the text that would be posted. No address of the
    author is allowed through: the issue is public."""
    return privacy.scan_text(f"{title}\n{body}", own=())


def _describe(findings):
    return ", ".join(sorted({f"line {f.line} {f.kind}" for f in findings}))


def _visible(text):
    """`text` with each character a terminal does not show as its escape."""
    return "".join(
        c if c.isprintable() or c in "\n\t" else c.encode("unicode_escape").decode("ascii") for c in text)


def _show_issue(heading, title, body):
    sys.stdout.write(_visible(
        f"  {heading}: {title}\n----- issue body -----\n{body}----- end of issue body -----\n"))


def _create_issue(slug, title, body):
    code, out, err = _gh([
        "issue", "create", "-R", slug,
        "--title", title, "--body", body,
    ])
    if code != 0:
        return None, (err.strip() or "gh issue create failed")
    return out.strip(), None


def run(args):
    apply = "--apply" in args
    vault_root = vaultlib.find_vault_root()
    slug = _repo_slug(vault_root)
    if not slug:
        sys.stderr.write("compass file-bugs: no repository in .compass/meta/plugin.yaml\n")
        return 1

    pending = [b for b in bugs.load_all(vault_root) if not b.get("filed")]
    if not pending:
        sys.stdout.write("compass file-bugs: no unfiled bugs\n")
        return 0

    asks = apply and bugswitch.developer_vault() is not None
    if asks and not bugswitch.has_terminal():
        sys.stderr.write(NO_TERMINAL)
        return 1

    new, dup, closed, unchecked, filed, refused, declined, failed = 0, 0, 0, 0, 0, 0, 0, 0
    unanswered = False
    for bug in pending:
        try:
            state, existing = _find_issue(slug, bug["fingerprint"]) or (None, None)
        except SearchFailed as exc:
            sys.stderr.write(f"  could not check {bug['fingerprint']}, so it is not filed: {exc}\n")
            unchecked += 1
            continue
        if state == "OPEN":
            bugs.mark_filed(vault_root, bug["fingerprint"], existing)
            sys.stdout.write(f"  already open {bug['fingerprint']}: {existing}\n")
            dup += 1
            continue
        if state == "CLOSED":
            sys.stdout.write(f"  closed {bug['fingerprint']}: {existing} (no new issue)\n")
            closed += 1
            continue
        title, body = _issue_title(bug), _issue_body(bug)
        findings = _findings(title, body)
        if findings:
            refused += 1
            if apply:
                sys.stderr.write(
                    f"  REFUSED {bug['fingerprint']}: private text found ({_describe(findings)})\n")
            else:
                sys.stdout.write(
                    f"  would refuse {bug['fingerprint']}: private text found ({_describe(findings)})\n")
            continue
        if asks:
            _show_issue(f"to post {bug['fingerprint']}", title, body)
            # The question names the issue again, since a report can hold a
            # line that looks like the end of the body and another title.
            answer = bugswitch.ask(_visible(
                f"{title}\ntype yes to post this as a public GitHub issue in {slug}: "))
            if answer is None:
                sys.stderr.write(NO_TERMINAL)
                unanswered = True
                break
            if not answer:
                sys.stdout.write(f"  not posted {bug['fingerprint']}\n")
                declined += 1
                continue
        if apply:
            url, err = _create_issue(slug, title, body)
            if url:
                bugs.mark_filed(vault_root, bug["fingerprint"], url)
                sys.stdout.write(f"  filed {bug['fingerprint']}: {url}\n")
                filed += 1
            else:
                sys.stderr.write(f"  FAILED {bug['fingerprint']}: {err}\n")
                failed += 1
        else:
            _show_issue(f"would file {bug['fingerprint']}", title, body)
            new += 1

    rest = f"{closed} closed, {unchecked} not checked"
    if apply:
        sys.stdout.write(
            f"compass file-bugs: filed {filed}, already-open {dup}, refused {refused}, {rest}, "
            f"{declined} declined, {failed} failed\n")
        return 1 if refused or unchecked or failed or unanswered else 0
    sys.stdout.write(
        f"compass file-bugs: {new} new to file (dry-run; pass --apply), {dup} already open, "
        f"{refused} would be refused, {rest}\n"
    )
    return 1 if unchecked else 0
