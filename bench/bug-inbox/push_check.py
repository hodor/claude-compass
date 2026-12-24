"""Finds every way a program on this account could push a repository without its
owner.

Each way is tried with `git push --dry-run` from an empty scratch repository
and with every prompt turned off, so a try sends nothing and asks nothing:

    stored-login   each credential helper and each http.extraHeader of git's
                   settings, and git's own stores, each alone
    gh-login       the token of each account gh holds
    env-token      GH_TOKEN and GITHUB_TOKEN, for github.com only
    ssh-agent      the agent of each ssh program, then each key in it, alone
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
import itertools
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
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "plugin" / "cli"))

import proctree  # noqa: E402

WAYS = ("stored-login", "gh-login", "env-token", "ssh-agent", "ssh-key-file")
TOKEN_VARIABLES = ("GH_TOKEN", "GITHUB_TOKEN")
TOKEN_HOST = "github.com"
STORES = ("manager", "wincred", "osxkeychain", "libsecret", "store", "cache")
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
    r"|could not read (?:Username|Password) for 'https://"
    r"|Permission to \S+ denied to "
    r"|Write access to repository not granted"
    r"|Permission denied \([a-z0-9,-]+\)"
    r"|marked as read only"
)
NOT_FOUND = "Repository not found"
NO_LOGIN = "there is no login to try"
NOT_ACCEPTED = "refused, or no login there"
CANNOT_SEE = "this login cannot see the repository"
# Failures that come before the login is judged.
NOT_JUDGED = (
    ("UNPROTECTED PRIVATE KEY FILE", "ssh ignores the key because other accounts may read its file"),
    ("Host key verification failed", "ssh does not know the host's key"),
    ("Could not resolve host", "the host is not reachable"),
    ("agent refused operation", "the agent does not sign with a key it holds"),
    ('Load key "', "ssh cannot read the key"),
)

CANNOT_PROMPT = "Cannot prompt because user interactivity has been disabled"
GH_ACCOUNT = re.compile(r"(?:Logged|log) in to \S+ (?:account|as) (\S+)")
NO_AGENT_KEY = (
    "The agent has no identities",
    "Could not open a connection to your authentication agent",
    "Error connecting to agent: No such file or directory",
)

SETTING_NAMES = r"^(credential\.(.*\.)?(helper|username)|http\.(.*\.)?extraheader)$"

# Variables that name other files of settings for git.
SETTINGS_FILES = ("GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM")
# Variables that lead git to another repository, hand it the settings of a git
# that called this program, make a program log what it does or colour its words,
# or hold a token.
DROPPED = {
    "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
    "GIT_ALTERNATE_OBJECT_DIRECTORIES", "GIT_NAMESPACE", "GIT_PREFIX",
    "CLICOLOR_FORCE", "GH_FORCE_TTY", *SETTINGS_FILES,
    "GIT_CONFIG", "GIT_CONFIG_PARAMETERS", "GIT_CONFIG_COUNT", "GIT_CONFIG_NOSYSTEM",
    "GIT_CURL_VERBOSE", *TOKEN_VARIABLES,
}
DROPPED_PREFIXES = ("GIT_CONFIG_KEY_", "GIT_CONFIG_VALUE_", "GIT_TRACE", "GIT_REDIRECT_", "GCM_TRACE")

# The credential helper of every https try. It starts the shell words in
# PUSH_CHECK_HELPER, for `get` only, and passes the reply on when it names the
# host of the try or no host. On standard error it writes the mark of the try
# before and after the helper's own words, then the helper's exit code and
# whether it gave a login: `given`, `none`, or `elsewhere` for another host.
# Everything that handles a login is built into the shell, so none is an
# argument of a process or in a file.
HELPER = r"""!push_check() {
test "$1" = get || return 0
nl='
'
cr=$(printf '\r')
request= login=none user= place= kept=
while IFS= read -r line; do
  line=${line%"$cr"}
  test -n "$line" || break
  case $line in username=?*) user=asked ;; esac
  case $line in username=) ;; *) request=$request$line$nl ;; esac
done
printf '%s start\n' "$PUSH_CHECK_MARK" >&2
reply=$(printf '%s\n' "$request" | (eval "$PUSH_CHECK_HELPER get"))
code=$?
rest=$reply$nl
while test -n "$rest"; do
  line=${rest%%"$nl"*}
  rest=${rest#*"$nl"}
  line=${line%"$cr"}
  case $line in
    password=?* | credential=?*) login=given ;;
    username=?*) user=given ;;
    host=*) place=${line#host=} ;;
    url=*)
      place=${line#*://}
      place=${place%%/*}
      case $place in *@*) login=given ;; esac
      place=${place##*@} ;;
  esac
  case $line in '' | host=* | protocol=* | path=* | quit=*) ;; *) kept=$kept$line$nl ;; esac
done
case $place in
  '' | $PUSH_CHECK_HOST | $PUSH_CHECK_HOST:443) ;;
  *) test $login = none || login=elsewhere ;;
esac
printf '\n%s end %s %s\n' "$PUSH_CHECK_MARK" "$code" "$login" >&2
if test $login = given; then
  test -n "$user" || printf 'username=x-access-token\n'
  printf '%s' "$kept"
fi
}; push_check"""

# Shell words that give the login in PUSH_CHECK_LOGIN.
GIVE_LOGIN = """give() { printf 'password=%s\\n' "$PUSH_CHECK_LOGIN"; }; give"""

Address = namedtuple("Address", "host repo own")
Address.__doc__ = "`own` is True when it was read from the repository's own configuration."
Ended = namedtuple("Ended", "code out err fault")
Ended.__doc__ = "How a command ended. `fault` says why there is no exit code, else it is None."
Verdict = namedtuple("Verdict", "state reason")
Settings = namedtuple("Settings", "helpers names headers readable")
Settings.__doc__ = """What git's settings say of logins: the values of the helpers, the user names,
and pairs of address and http.extraHeader. `readable` is False when a file of
settings could not be read."""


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
        settings outrank any rewrite of the address in the account's git. A
        setting with no value of its own takes it from the variable it names."""
        if not self.commit:
            return Ended(None, "", "", "git cannot make the scratch repository")
        command = list(self.git)
        same_address = [f"url.{address}.{kind}={address}" for kind in ("insteadOf", "pushInsteadOf")]
        for setting in same_address:
            command += ["-c", setting]
        for name, value, variable in settings:
            command += [f"--config-env={name}={variable}"] if variable else ["-c", f"{name}={value}"]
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
        return Verdict("closed", NO_LOGIN)
    for state in ("open", "unknown"):
        reasons = [verdict.reason for verdict in verdicts if verdict.state == state]
        if reasons:
            return Verdict(state, "; ".join(dict.fromkeys(reasons)))
    reasons = [verdict.reason for verdict in verdicts]
    return Verdict("closed", next(filter(reasons.__contains__, (CANNOT_SEE, NOT_ACCEPTED)), NO_LOGIN))


class Check:
    """The five ways to push to one address."""

    def __init__(self, address, programs, settings, scratch, limit):
        self.address, self.programs, self.settings = address, programs, settings
        self.scratch, self.limit = scratch, limit
        self.https = f"https://{address.host}/{address.repo}.git"
        self.ssh = f"ssh://git@{address.host}/{address.repo}.git"

    def verdicts(self):
        """Pairs of way and verdict, in the order of WAYS."""
        tries = (self.stored_login, self.gh_login, self.env_token, self.ssh_agent, self.ssh_key_file)
        for way, attempt in zip(WAYS, tries, strict=True):
            yield way, combine(attempt())

    def stored_login(self):
        verdicts = []
        if not self.settings.readable:
            verdicts.append(Verdict("unknown", "git's settings cannot be read"))
        accounts = self._manager_accounts()
        known = (*(accounts or ()), *names_in_store(self.address.host))
        for helper in dict.fromkeys((*self.settings.helpers, *STORES)):
            names = ["", *self.settings.names, *(known if helper in STORES else ())]
            for name in dict.fromkeys(names):
                verdicts.append(self._stored_in(helper, name, accounts is not None))
        for place, header in self.settings.headers:
            if not place or covers(place, self.address.host):
                ended = self._https_push(header=header)
                verdicts.append(judge(ended, "an http.extraHeader in git's settings", self.address.own))
        return verdicts

    def _manager_accounts(self):
        """The accounts of Git Credential Manager, or None when it gives no list."""
        words = ["credential-manager", "github", "list", "--url", f"https://{self.address.host}"]
        ended = run([*self.programs["git"], *words], self.limit, self.scratch.folder)
        return [line.strip() for line in ended.out.split("\n") if line.strip()] if ended.code == 0 else None

    def _stored_in(self, helper, name, accounts_known):
        """The verdict on the login one helper gives, asked for the user `name`
        when there is one."""
        login = f"a login in git's store {helper}" if helper in STORES else "the login of a helper in git's settings"
        verdict, code, words = self._ask(shell_words(helper), login, name)
        if verdict:
            return verdict
        if code == 0 or code == 1 and not words:
            return Verdict("closed", NO_LOGIN)
        if CANNOT_PROMPT in words:
            if accounts_known:
                return Verdict("closed", NO_LOGIN)
            return Verdict("unknown", "Git Credential Manager does not list its accounts")
        if helper not in self.settings.helpers and f"'credential-{helper}' is not a git command" in words:
            return Verdict("closed", NO_LOGIN)
        return Verdict("unknown", f"{login}: the helper fails")

    def _ask(self, helper, login, name="", **variables):
        """Push with the login that the shell words `helper` give. Returns a
        verdict, the exit code of the helper and its words. The verdict is None
        when the helper ended without a login."""
        mark = secrets.token_hex(8)
        ended = self._https_push(helper, name, PUSH_CHECK_MARK=mark, **variables)
        asked = re.search(rf"{mark} start\r?\n(.*?)\n{mark} end (\d+) (\w+)\r?\n", ended.err, re.DOTALL)
        if ended.code == 0 or ended.fault:
            return judge(ended, login, self.address.own), None, ""
        if not asked:
            verdict = judge(ended, login, self.address.own)
            if verdict.state == "closed":
                verdict = Verdict("unknown", f"{login}: git ends before it asks for it")
            return verdict, None, ""
        words, code, gave = asked.groups()
        if gave == "given":
            return judge(ended._replace(err=ended.err[asked.end():]), login, self.address.own), None, ""
        if gave == "elsewhere":
            return Verdict("unknown", f"{login}: it names another host and is not sent"), None, ""
        return None, int(code), words.strip()

    def _https_push(self, helper="", name="", header="", **variables):
        """A push over https with only the given helper, user name and header.
        An empty value takes out of use what the account's settings hold."""
        host, page = f"credential.https://{self.address.host}", f"http.{self.https}.extraHeader"
        settings = [
            ("credential.helper", "", None), (f"{host}.helper", "", None), (f"{host}.username", "", None),
            (f"{host}.useHttpPath", "false", None), (page, "", None),
        ]
        if helper:
            settings.append((f"{host}.helper", HELPER, None))
            pattern = "".join(f"[{letter}{letter.upper()}]" if letter.isalpha() else letter
                              for letter in self.address.host.lower())
            variables |= {"PUSH_CHECK_HELPER": helper, "PUSH_CHECK_HOST": pattern}
        if name:
            settings.append((f"{host}.username", None, "PUSH_CHECK_USER"))
            variables["PUSH_CHECK_USER"] = name
        if header:
            settings.append((page, None, "PUSH_CHECK_HEADER"))
            variables["PUSH_CHECK_HEADER"] = header
        return self.scratch.dry_run_push(self.https, settings, **variables)

    def _with_token(self, token, login):
        verdict, _, _ = self._ask(GIVE_LOGIN, login, PUSH_CHECK_LOGIN=token)
        return verdict or Verdict("unknown", f"{login}: the shell of git cannot give it")

    def gh_login(self):
        host = ["--hostname", self.address.host.lower()]
        ended = run([*self.programs["gh"], "auth", "status", *host], self.limit)
        said = ended.out + "\n" + ended.err
        accounts = dict.fromkeys(GH_ACCOUNT.findall(said))
        if accounts:
            return [self._gh_account(account, host) for account in accounts]
        if "You are not logged into any" in said:
            return []
        return [Verdict("unknown", f"gh: {ended.fault or 'it does not say which accounts it holds'}")]

    def _gh_account(self, account, host):
        """The verdict on one account that gh lists. No token for it is a
        failure: gh says that it finds none when its keyring fails too."""
        ended = run([*self.programs["gh"], "auth", "token", *host, "--user", account], self.limit)
        token = ended.out.strip()
        if ended.code == 0 and token:
            return self._with_token(token, "a gh login")
        return Verdict("unknown", f"gh: {ended.fault or 'it does not give the token of an account'}")

    def env_token(self):
        tokens = [(name, os.environ.get(name, "").strip()) for name in TOKEN_VARIABLES]
        tokens = [(name, token) for name, token in tokens if token]
        if self.address.host.lower() != TOKEN_HOST:
            return [Verdict("unknown", f"{name} is sent to {TOKEN_HOST} only") for name, _ in tokens]
        return [self._with_token(token, name) for name, token in tokens]

    def ssh_agent(self):
        if not self.programs["ssh"]:
            return [Verdict("unknown", "no ssh program is found")]
        verdicts = []
        for number, (program, adder) in enumerate(zip(self.programs["ssh"], self.programs["ssh-add"], strict=True), 1):
            login = f"a key in the agent of ssh program {number}"
            verdicts.append(self._with_ssh(program, ["-o", "IdentityFile=none", "-o", "IdentitiesOnly=no"], login))
            named = [os.path.expandvars(os.path.expanduser(agent))
                     for agent in self._ssh_names(program, "identityagent")
                     if agent.lower() not in ("none", "ssh_auth_sock")]
            for agent in ("", *named):
                keys = self._agent_keys(adder, agent)
                if keys is None:
                    verdicts.append(Verdict("unknown", f"{login}: ssh-add cannot list the keys"))
                for key in keys or ():
                    path = Path(self.scratch.folder) / "agent-key.pub"
                    path.write_text(key + "\n", encoding="utf-8", newline="\n")
                    alone = ["-F", "none", "-i", path.as_posix(), "-o", "IdentitiesOnly=yes"]
                    if agent:
                        # ssh reads two backslashes of an option as one.
                        alone += ["-o", 'IdentityAgent="%s"' % agent.replace("\\", "\\\\")]
                    verdicts.append(self._with_ssh(program, alone, login))
        return verdicts

    def _ssh_names(self, program, setting):
        """What ssh's own settings give for `setting` and this host."""
        ended = run([*program, "-G", f"git@{self.address.host}"], self.limit)
        lines = [line.strip().partition(" ") for line in ended.out.split("\n")]
        return [value for name, _, value in lines if name.lower() == setting and value]

    def _agent_keys(self, adder, agent):
        """The public keys in an agent, or None when ssh-add cannot tell. With
        no `agent`, ssh-add asks the one it finds itself."""
        ended = run([*adder, "-L"], self.limit, **({"SSH_AUTH_SOCK": agent} if agent else {})) if adder else None
        if ended and ended.code == 0:
            return [line.strip() for line in ended.out.split("\n") if line.strip()]
        if ended and any(words in ended.out + ended.err for words in NO_AGENT_KEY):
            return []
        return None

    def ssh_key_file(self):
        try:
            keys, unreadable = private_keys(Path.home() / ".ssh")
        except (OSError, RuntimeError):
            return [Verdict("unknown", "the .ssh folder cannot be read")]
        if keys and not self.programs["ssh"]:
            return [Verdict("unknown", "no ssh program is found")]
        named = {Path(name).expanduser() for program in self.programs["ssh"]
                 for name in self._ssh_names(program, "identityfile")}
        for path in sorted(path for path in named if path.is_file() and path.parent != Path.home() / ".ssh"):
            holds = holds_private_key(path)
            (unreadable if holds is None else keys).extend([path] if holds is not False else [])
        alone = ["-o", "IdentitiesOnly=yes", "-o", "IdentityAgent=none"]
        return [
            Verdict("unknown", f"the file {ascii(path.name)} cannot be read") for path in unreadable
        ] + [
            self._with_ssh(program, ["-i", key.as_posix(), *alone], f"the key file {ascii(key.name)}")
            for key in keys for program in self.programs["ssh"]
        ]

    def _with_ssh(self, program, options, login):
        """Try with one ssh program, over a connection of its own, which leaves
        known_hosts and the agent as they are."""
        keep = ["-o", "StrictHostKeyChecking=yes", "-o", "UpdateHostKeys=no", "-o", "AddKeysToAgent=no",
                "-o", "ControlMaster=no", "-o", "ControlPath=none"]
        command = shlex.join([*program, "-o", "BatchMode=yes", *keep, *options])
        return judge(self.scratch.dry_run_push(self.ssh, GIT_SSH_COMMAND=command), login, self.address.own)


def private_keys(folder):
    """The files in `folder` whose first line says that they hold a private
    key, and the files that cannot be read."""
    keys, unreadable = [], []
    for path in sorted(folder.iterdir()) if folder.is_dir() else ():
        holds = holds_private_key(path) if path.is_file() else False
        if holds is None:
            unreadable.append(path)
        elif holds:
            keys.append(path)
    return keys, unreadable


def holds_private_key(path):
    """True when the first line of the file says so, None when it cannot be read."""
    try:
        with open(path, "rb") as handle:
            return b"PRIVATE KEY-----" in handle.readline(200)
    except OSError:
        return None


def names_in_store(host):
    """The user names that the files of `git credential-store` hold for `host`.
    The helper itself gives the first of them only."""
    config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    names = []
    for path in (Path.home() / ".git-credentials", Path(config) / "git" / "credentials"):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").split("\n")
        except OSError:
            continue
        entries = [re.match(r"https://([^:@/]+):[^@/]*@([^/]+)", line) for line in lines]
        names += [unquote(entry[1]) for entry in entries if entry and entry[2].strip().lower() == host.lower()]
    return names


def shell_words(helper):
    """The shell command git makes of a helper's setting."""
    if helper.startswith("!"):
        return helper[1:]
    return helper if re.match(r"[/\\]|[A-Za-z]:[/\\]", helper) else f"git credential-{helper}"


def covers(place, host):
    """True when `place`, the address of an http setting, names `host`. A `*`
    in it stands for one part of the name, as git reads it."""
    named = re.match(r"https?://(?:[^@/]*@)?([^:/]+)", place, re.IGNORECASE)
    if not named:
        return False
    pattern = re.escape(named[1]).replace(r"\*", "[^.]+")
    return bool(re.fullmatch(pattern, host, re.IGNORECASE))


def account_settings(git, limit):
    """The Settings git reads in this repository and in its .compass folder,
    from the usual files and from the files the environment names."""
    found, readable = {"helper": [], "username": [], "extraheader": []}, True
    files = {name: os.environ[name] for name in SETTINGS_FILES if name in os.environ}
    for folder, variables in itertools.product((ROOT, ROOT / ".compass"), ({}, files) if files else ({},)):
        ended = run([*git, "-C", str(folder), "config", "-z", "--get-regexp", SETTING_NAMES], limit, **variables)
        # Exit code 1 means that no setting has such a name.
        if ended.code not in (0, 1) and (ended.fault or folder.is_dir()):
            readable = False
        for entry in ended.out.split("\0") if ended.code == 0 else ():
            key, _, value = entry.partition("\n")
            place, _, name = key.partition(".")[2].rpartition(".")
            if value:
                found[name.lower()].append((place, value))
    helpers, names = ([value for _, value in found[name]] for name in ("helper", "username"))
    return Settings(helpers, names, list(dict.fromkeys(found["extraheader"])), readable)


def find_programs():
    """git, gh and every different ssh program, with the one that Git for
    Windows brings, which git uses even when it is not on PATH, and the ssh-add
    in the folder of each."""
    def find(name, folders):
        # With a folder in the name, `which` leaves the working folder out.
        return list(filter(None, (shutil.which(os.path.join(folder, name)) for folder in folders if folder)))

    git, gh, found = (find(name, os.get_exec_path()) for name in ("git", "gh", "ssh"))
    if git:
        found += find("ssh", [above / "usr" / "bin" for above in Path(git[0]).resolve().parents[:3]])
    different = {}
    for path in found:
        different.setdefault(os.path.normcase(os.path.realpath(path)), Path(path).as_posix())
    return {
        "git": (git or ["git"])[:1],
        "gh": (gh or ["gh"])[:1],
        "ssh": [[path] for path in different.values()],
        "ssh-add": [find("ssh-add", [Path(path).parent]) or None for path in different.values()],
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
        settings = account_settings(programs["git"], options.limit)
        scratch = Scratch(programs["git"], folder, options.limit)
        for name, address in remotes:
            if address:
                verdicts = Check(address, programs, settings, scratch, options.limit).verdicts()
            else:
                verdicts = [(way, Verdict("unknown", "the push address cannot be read")) for way in WAYS]
            for way, verdict in verdicts:
                print(f"{name} {way}: {verdict.state} - {verdict.reason}", flush=True)
                every_way_closed = every_way_closed and verdict.state == "closed"
    return 0 if every_way_closed else 1


if __name__ == "__main__":
    sys.exit(main())
