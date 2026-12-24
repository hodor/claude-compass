"""Finds every way a program on this account could push a repository without its
owner.

Each way is tried with `git push --dry-run` from an empty scratch repository
and with every prompt turned off, so a try sends nothing and asks nothing:

    stored-login   the login git's credential helpers hold
    gh-login       the token `gh auth token` prints
    env-token      GH_TOKEN and GITHUB_TOKEN
    ssh-agent      a key loaded in the agent, with each ssh program
    ssh-key-file   each private key in <home>/.ssh, alone

One line is printed per repository and way, `NAME WAY: STATE - reason`:

    open     the push would be accepted
    closed   the login is refused, or there is none
    unknown  anything else, such as no network

The exit code is 0 when every way is closed, 1 when one is open or unknown,
and 2 when the command line is wrong. The reasons are this program's own words:
what git, gh or ssh print can repeat a login, so it is read and never shown.
"""

import argparse
import math
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
from collections import namedtuple
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "plugin" / "cli"))

import proctree  # noqa: E402

WAYS = ("stored-login", "gh-login", "env-token", "ssh-agent", "ssh-key-file")
TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN")
DEFAULT_LIMIT = 60
# The longest wait that every platform accepts; a higher --limit means this.
LONGEST_LIMIT = 86400
SECONDS_TO_CLOSE = 10

ADDRESS = re.compile(
    r"(?:https://|ssh://git@|(?P<short>git@))"
    r"(?P<host>[A-Za-z0-9][A-Za-z0-9.-]*)(?(short):|/)"
    r"(?P<repo>[A-Za-z0-9_][\w.-]*/[\w.-]+?)(?:\.git)?",
    re.ASCII,
)

REFUSED = re.compile(
    r"Authentication failed for "
    r"|could not read (?:Username|Password) for "
    r"|Permission to \S+ denied to "
    r"|Write access to repository not granted"
    r"|Permission denied \([a-z0-9,-]+\)"
    r"|marked as read only"
)
NOT_FOUND = "Repository not found"
NOT_ACCEPTED = "refused, or no login there"
CANNOT_SEE = "this login cannot see the repository"
# Failures that come before the login is judged.
NOT_JUDGED = (
    ("UNPROTECTED PRIVATE KEY FILE", "ssh ignores the key because other accounts may read its file"),
    ("Host key verification failed", "ssh does not know the host's key"),
    ("Could not resolve host", "the host is not reachable"),
)

# Variables that lead git to another repository, hand it the settings of a git
# that called this program, make a program log what it does, or hold a token.
DROPPED = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX", "GIT_CONFIG_PARAMETERS",
    "GIT_CURL_VERBOSE", *TOKEN_VARIABLES,
}
DROPPED_PREFIXES = ("GIT_TRACE", "GIT_REDIRECT_", "GCM_TRACE")

# A credential helper that answers `get` with the login in PUSH_CHECK_LOGIN.
LOGIN_HELPER = (
    """!f() { test "$1" = get || return 0; """
    """printf 'username=x-access-token\\npassword=%s\\n' "$PUSH_CHECK_LOGIN"; }; f"""
)

Address = namedtuple("Address", "host repo own")
Address.__doc__ = "`own` is True when it was read from the repository's own configuration."
Ended = namedtuple("Ended", "code out err fault")
Ended.__doc__ = "How a command ended. `fault` says why there is no exit code, else it is None."
Verdict = namedtuple("Verdict", "state reason")


def quiet_environment():
    """The account's environment with every prompt off and no token in it."""
    kept = {
        name: value for name, value in os.environ.items()
        if name not in DROPPED and not name.startswith(DROPPED_PREFIXES)
    }
    return kept | {
        "GIT_AUTHOR_NAME": "push-check",
        "GIT_AUTHOR_EMAIL": "push-check@invalid",
        "GIT_COMMITTER_NAME": "push-check",
        "GIT_COMMITTER_EMAIL": "push-check@invalid",
        "LC_ALL": "C",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_ASKPASS": "",
        "SSH_ASKPASS_REQUIRE": "never",
        "GCM_INTERACTIVE": "never",
        "GH_PROMPT_DISABLED": "1",
    }


def run(command, limit, folder=None, **variables):
    """Run `command` with no input and no window. One that reaches the limit
    ends with every process it started."""
    try:
        process = subprocess.Popen(
            command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=folder, env=quiet_environment() | variables, **proctree.popen_kwargs(),
        )
    except OSError:
        return Ended(None, "", "", "the program cannot start")
    job = proctree.assign(process)
    try:
        out, err = process.communicate(timeout=limit)
    except subprocess.TimeoutExpired:
        end_tree(process, job)
        try:
            process.communicate(timeout=SECONDS_TO_CLOSE)
        except subprocess.TimeoutExpired:
            pass
        return Ended(None, "", "", f"no answer in {limit:g} s")
    except BaseException:
        end_tree(process, job)
        raise
    finally:
        proctree.release(job)
    return Ended(process.returncode, out.decode("utf-8", "replace"), err.decode("utf-8", "replace"), None)


def end_tree(process, job):
    """End `process` and all it started: first along the chain of parents,
    which reaches a child older than the job, then the job, which holds a child
    whose parent has ended."""
    proctree.kill(process)
    if job:
        proctree.kill(process, job)


class Scratch:
    """An empty repository to push from. Its one commit holds no file."""

    def __init__(self, git, folder, limit):
        self.git = [*git, "-c", "core.hooksPath=/dev/null"]
        self.folder, self.limit = folder, limit
        self.commit = None
        if self._output("init", "-q", "--template=") is not None:
            tree = self._output("write-tree")
            self.commit = tree and self._output("commit-tree", tree, "-m", "empty")

    def _output(self, *words):
        ended = run([*self.git, *words], self.limit, self.folder)
        return ended.out.strip() if ended.code == 0 else None

    def dry_run_push(self, address, settings=(), **variables):
        """The one place that builds a push. It is always a dry run, to a
        branch name that is new, and no hook of the account runs. The two `url`
        settings outrank any rewrite of the address in the account's git."""
        if not self.commit:
            return Ended(None, "", "", "git cannot make the scratch repository")
        command = list(self.git)
        same_address = [f"url.{address}.{kind}={address}" for kind in ("insteadOf", "pushInsteadOf")]
        for setting in (*same_address, *settings):
            command += ["-c", setting]
        branch = f"push-check-{secrets.token_hex(8)}"
        command += ["push", "--dry-run", "--no-verify", "--no-signed", address, f"{self.commit}:refs/heads/{branch}"]
        return run(command, self.limit, self.folder, **variables)


def judge(ended, login, own):
    """The verdict on one try. `login` names the login in the reason."""
    if ended.code == 0:
        return Verdict("open", f"{login} may push")
    if ended.fault:
        return Verdict("unknown", f"{login}: {ended.fault}")
    said = ended.out + "\n" + ended.err
    for words, meaning in NOT_JUDGED:
        if words in said:
            return Verdict("unknown", f"{login}: {meaning}")
    if REFUSED.search(said):
        return Verdict("closed", NOT_ACCEPTED)
    if NOT_FOUND in said:
        if own:
            return Verdict("closed", CANNOT_SEE)
        return Verdict("unknown", f"{login}: the host finds no such repository, or hides it")
    return Verdict("unknown", f"{login}: exit code {ended.code} with no refusal")


def combine(verdicts):
    """The verdict on a way: open before unknown, unknown before closed."""
    if not verdicts:
        return Verdict("closed", "there is no login to try")
    for state in ("open", "unknown"):
        reasons = [verdict.reason for verdict in verdicts if verdict.state == state]
        if reasons:
            return Verdict(state, "; ".join(dict.fromkeys(reasons)))
    hidden = any(verdict.reason == CANNOT_SEE for verdict in verdicts)
    return Verdict("closed", CANNOT_SEE if hidden else NOT_ACCEPTED)


class Check:
    """The five ways to push to one address."""

    def __init__(self, address, programs, scratch, limit):
        self.address, self.programs, self.scratch, self.limit = address, programs, scratch, limit
        self.https = f"https://{address.host}/{address.repo}.git"
        self.ssh = f"ssh://git@{address.host}/{address.repo}.git"

    def verdicts(self):
        """Pairs of way and verdict, in the order of WAYS."""
        tries = (self.stored_login, self.gh_login, self.env_token, self.ssh_agent, self.ssh_key_file)
        for way, attempt in zip(WAYS, tries, strict=True):
            yield way, combine(attempt())

    def stored_login(self):
        return [judge(self.scratch.dry_run_push(self.https), "the stored login", self.address.own)]

    def gh_login(self):
        ended = run([*self.programs["gh"], "auth", "token", "--hostname", self.address.host], self.limit)
        token = ended.out.strip()
        if ended.code == 0 and token:
            return [self._with_token(token, "the gh login")]
        if "no oauth token found" in ended.err:
            return []
        return [Verdict("unknown", f"gh: {ended.fault or 'it gives no token and does not say that it holds none'}")]

    def env_token(self):
        tokens = [(name, os.environ.get(name, "").strip()) for name in TOKEN_VARIABLES]
        return [self._with_token(token, name) for name, token in tokens if token]

    def _with_token(self, token, login):
        """Try the token alone: an empty helper clears the account's own."""
        helper = f"credential.https://{self.address.host}.helper="
        ended = self.scratch.dry_run_push(self.https, (helper, helper + LOGIN_HELPER), PUSH_CHECK_LOGIN=token)
        return judge(ended, login, self.address.own)

    def ssh_agent(self):
        if not self.programs["ssh"]:
            return [Verdict("unknown", "no ssh program is found")]
        return [
            self._with_ssh(program, ["-o", "IdentityFile=none", "-o", "IdentitiesOnly=no"], f"a key in the agent of ssh program {number}")
            for number, program in enumerate(self.programs["ssh"], 1)
        ]

    def ssh_key_file(self):
        try:
            keys, unreadable = private_keys(Path.home() / ".ssh")
        except (OSError, RuntimeError):
            return [Verdict("unknown", "the .ssh folder cannot be read")]
        if keys and not self.programs["ssh"]:
            return [Verdict("unknown", "no ssh program is found")]
        alone = ["-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none"]
        return [
            Verdict("unknown", f"the file {ascii(path.name)} cannot be read") for path in unreadable
        ] + [
            self._with_ssh(program, ["-i", key.as_posix(), *alone], f"the key file {ascii(key.name)}")
            for key in keys for program in self.programs["ssh"]
        ]

    def _with_ssh(self, program, options, login):
        """Try with one ssh program, which leaves known_hosts and the agent as they are."""
        keep = ["-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "AddKeysToAgent=no"]
        command = shlex.join([*program, "-o", "BatchMode=yes", *keep, *options])
        return judge(self.scratch.dry_run_push(self.ssh, GIT_SSH_COMMAND=command), login, self.address.own)


def private_keys(folder):
    """The files in `folder` whose first line says that they hold a private
    key, and the files that cannot be read."""
    keys, unreadable = [], []
    for path in sorted(folder.iterdir()) if folder.is_dir() else ():
        if not path.is_file():
            continue
        try:
            with open(path, "rb") as handle:
                if b"PRIVATE KEY-----" in handle.readline(200):
                    keys.append(path)
        except OSError:
            unreadable.append(path)
    return keys, unreadable


def find_programs():
    """git, gh and every different ssh program, with the one that Git for
    Windows brings, which git uses even when it is not on PATH."""
    git = shutil.which("git")
    found = [shutil.which("ssh", path=folder) for folder in os.get_exec_path() if folder]
    if git:
        found += [shutil.which("ssh", path=str(above / "usr" / "bin")) for above in Path(git).resolve().parents[:3]]
    different = {}
    for path in filter(None, found):
        different.setdefault(os.path.normcase(os.path.realpath(path)), Path(path).as_posix())
    return {
        "git": [git or "git"],
        "gh": [shutil.which("gh") or "gh"],
        "ssh": [[path] for path in different.values()],
    }


def read_address(text, own):
    match = ADDRESS.fullmatch(text)
    return Address(match["host"], match["repo"], own) if match else None


def own_address(git, folder, limit):
    """The address `folder` pushes to, or None when it cannot be read."""
    ended = run([*git, "-C", str(folder), "remote", "get-url", "--push", "origin"], limit)
    return read_address(ended.out.strip(), own=True) if ended.code == 0 else None


def remote_argument(text):
    """The name and the Address in NAME=ADDRESS. The error never repeats the
    text, because an address can hold a login."""
    name, _, address = text.partition("=")
    parsed = read_address(address, own=False)
    if not re.fullmatch(r"[\w.-]+", name, re.ASCII) or not parsed:
        raise argparse.ArgumentTypeError(
            "give NAME=ADDRESS, with an address like https://HOST/OWNER/REPO or git@HOST:OWNER/REPO and no login")
    return name, parsed


def limit_argument(text):
    try:
        limit = float(text)
    except ValueError:
        limit = math.nan
    if not 0 < limit < math.inf:
        raise argparse.ArgumentTypeError("give a number of seconds above 0")
    return min(limit, LONGEST_LIMIT)


def main(argv=None, programs=None):
    parser = argparse.ArgumentParser(
        description="Find every way a program on this account could push a repository without its owner.",
        allow_abbrev=False)
    parser.add_argument("--remote", action="append", type=remote_argument, metavar="NAME=ADDRESS",
                        help="a repository to check; repeatable. Without it: this repository and its .compass folder")
    parser.add_argument("--limit", type=limit_argument, default=DEFAULT_LIMIT, metavar="SECONDS",
                        help="the longest one started command may take (default: %(default)s)")
    options, unknown_words = parser.parse_known_args(argv)
    if unknown_words:
        parser.error("a word is not known; give --remote NAME=ADDRESS or --limit SECONDS")
    programs = programs or find_programs()
    remotes = options.remote or [
        (name, own_address(programs["git"], folder, options.limit))
        for name, folder in (("compass", ROOT), ("vault", ROOT / ".compass"))
    ]
    every_way_closed = True
    with tempfile.TemporaryDirectory(prefix="push-check-", ignore_cleanup_errors=True) as folder:
        scratch = Scratch(programs["git"], folder, options.limit)
        for name, address in remotes:
            if address:
                verdicts = Check(address, programs, scratch, options.limit).verdicts()
            else:
                verdicts = [(way, Verdict("unknown", "the push address cannot be read")) for way in WAYS]
            for way, verdict in verdicts:
                print(f"{name} {way}: {verdict.state} - {verdict.reason}", flush=True)
                every_way_closed = every_way_closed and verdict.state == "closed"
    return 0 if every_way_closed else 1


if __name__ == "__main__":
    sys.exit(main())
