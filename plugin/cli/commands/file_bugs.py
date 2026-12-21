"""`compass file-bugs [--apply]` - file captured bugs as GitHub issues.

Turns the local bug queue into one GitHub issue per fingerprint, against the
Compass repository (from `.compass/meta/plugin.yaml`). Before filing, it
searches existing issues for the fingerprint and skips any already open - that
is the no-duplicates guarantee across sessions and repos. Filing is
outward-facing, so it is dry-run by default; `--apply` actually creates issues.
Requires `gh` authenticated.

An issue is public, so its text is built from scrubbed fields (no absolute
path, see `bugs.scrub`) and then scanned with the privacy guard
(`compassapi.privacy.scan_text`). A bug whose text still holds a home path, an
address, a credential or a denylist term is refused: it is not posted, stays
in the queue, and the output names each finding's line and class, never the
matched text. The dry run prints the exact title and body `--apply` posts.
"""

import json
import re
import subprocess
import sys

import bugs
import vaultlib
from compassapi import privacy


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
        result = subprocess.run(["gh", *args], capture_output=True, text=True)
        return result.returncode, result.stdout, result.stderr
    except FileNotFoundError:
        return 127, "", "gh not found on PATH"


def _existing_issue(slug, fp):
    code, out, _ = _gh([
        "issue", "list", "-R", slug, "--search", fp,
        "--state", "all", "--json", "url,title", "--limit", "10",
    ])
    if code != 0:
        return None
    try:
        items = json.loads(out or "[]")
    except ValueError:
        return None
    for item in items:
        if fp in (item.get("title") or ""):
            return item.get("url")
    return None


def _issue_title(bug):
    signature = bugs.scrub(bug.get("signature"))[:80]
    return f"[compass-bug {bug['fingerprint']}] {bugs.scrub(bug.get('command'))}: {signature}"


def _issue_body(bug):
    detail = bugs.scrub(bug.get("detail")).strip()[:4000]
    return (
        "Auto-reported by `compass file-bugs`.\n\n"
        f"- fingerprint: `{bug['fingerprint']}`\n"
        f"- command: `{bugs.scrub(bug.get('command'))}`\n"
        f"- occurrences: {bug.get('count', 1)} (first {bug.get('first_seen')}, last {bug.get('last_seen')})\n"
        f"- compass version: {bugs.scrub(str(bug.get('version')))}\n\n"
        f"```\n{detail}\n```\n"
    )


def _findings(title, body):
    """Privacy findings for the text that would be posted. No address of the
    author is allowed through: the issue is public."""
    return privacy.scan_text(f"{title}\n{body}", own=())


def _describe(findings):
    return ", ".join(sorted({f"line {f.line} {f.kind}" for f in findings}))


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

    new, dup, filed, refused = 0, 0, 0, 0
    for bug in pending:
        existing = _existing_issue(slug, bug["fingerprint"])
        if existing:
            bugs.mark_filed(vault_root, bug["fingerprint"], existing)
            sys.stdout.write(f"  already open {bug['fingerprint']}: {existing}\n")
            dup += 1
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
        if apply:
            url, err = _create_issue(slug, title, body)
            if url:
                bugs.mark_filed(vault_root, bug["fingerprint"], url)
                sys.stdout.write(f"  filed {bug['fingerprint']}: {url}\n")
                filed += 1
            else:
                sys.stderr.write(f"  FAILED {bug['fingerprint']}: {err}\n")
        else:
            sys.stdout.write(f"  would file {bug['fingerprint']}: {title}\n")
            sys.stdout.write(f"----- issue body -----\n{body}----- end of issue body -----\n")
            new += 1

    if apply:
        sys.stdout.write(f"compass file-bugs: filed {filed}, already-open {dup}, refused {refused}\n")
        return 1 if refused else 0
    sys.stdout.write(
        f"compass file-bugs: {new} new to file (dry-run; pass --apply), {dup} already open, "
        f"{refused} would be refused\n"
    )
    return 0
