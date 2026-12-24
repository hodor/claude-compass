"""Tests for `push_check.py`, which finds every way a program on this account
could push a repository without its owner.

Adversarial themes: a stored login that answers while another way is tried, so
the wrong way is named; a network failure, a missing repository or a refused
branch that reads as "closed" and passes the check; a login that leaks through
git's own words or a command line; a push that is not a dry run; a hung helper
whose child keeps the output open after git is ended; a prompt or a window.

Module contract the tests pin
-----------------------------
push_check.py   (importable from bench/bug-inbox/, standard library only)

    main(argv=None, programs=None) -> int
        argv      list of str, the command line without the program name.
                  None reads sys.argv.
        programs  dict with the commands to start, each a list of str:
                    "git"  one command
                    "gh"   one command
                    "ssh"  a list of commands, one per ssh program
                  None finds them on PATH, and "ssh" is then every different
                  ssh program on PATH: Git's own ssh and Windows OpenSSH see
                  different agents. A try gives only these commands, and
                  taskkill for a process number, to subprocess.
        The environment is read from os.environ, and the home folder with
        Path.home(), when main is called.
        The file ends with `sys.exit(main())` under the __main__ check.

    Command line
        push_check.py [--remote NAME=ADDRESS]... [--limit SECONDS]
        --remote  a repository to check; repeatable. With none given there are
                  two: `compass`, the repository that holds push_check.py, and
                  `vault`, the `.compass` folder in it. The address of each is
                  what `git -C <folder> remote get-url --push origin` prints.
                  A repository whose address cannot be read has five ways that
                  read unknown.
        --limit   the longest one started command may take: a number above 0.

    Address
        https://HOST/OWNER/REPO, ssh://git@HOST/OWNER/REPO or
        git@HOST:OWNER/REPO, with or without a final `.git`. From each of them
        the program makes both forms it pushes to,
        https://HOST/OWNER/REPO.git and ssh://git@HOST/OWNER/REPO.git, because
        a program can use either one whatever the repository is set to.

    Output, on standard output
        One line per repository and way, repositories in the order given and
        ways in this order:
            NAME WAY: STATE
        which may go on with ` - ` and a reason. No other line has that form.
            stored-login   the login git's credential helpers hold
            gh-login       the token `gh auth token` prints
            env-token      GH_TOKEN and GITHUB_TOKEN, each tried
            ssh-agent      a key loaded in the agent, with each ssh program
            ssh-key-file   each private key in <home>/.ssh, found by the
                           "PRIVATE KEY-----" in its first line whatever its
                           name, tried alone and with no agent
        STATE of one try:
            open     git exits 0
            closed   the login is refused, or the source holds no login. Git
                     and ssh say a refusal in these words:
                       Authentication failed for
                       could not read Username for / could not read Password for
                       Permission to <repository> denied to
                       Write access to repository not granted
                       Permission denied (<methods>)
                       marked as read only
                     and gh says `no oauth token found` when it holds none.
                     `Repository not found` is a refusal too when the address
                     was read from the repository's own configuration: GitHub
                     says it to a login that may not see a private repository.
                     The line then reads
                       NAME WAY: closed - this login cannot see the repository
            unknown  everything else: no network, a branch refused, a program
                     that cannot start, a try that reaches the limit, and
                     `Repository not found` for an address given with --remote,
                     which may be mistyped.
        A way with several tries is open when one is open, else unknown when
        one is unknown, else closed.
        No login, and no eight characters in a row of one, is ever printed or
        put on a command line.

    Exit code
        0  every way of every repository is closed
        1  at least one is open or unknown
        2  the command line is wrong; nothing was started

    A try
        git -c ... push --dry-run ADDRESS SOURCE:refs/heads/BRANCH
        `--dry-run` is spelled out after `push`, and ADDRESS is the first word
        after it that is not an option. BRANCH is a new name, with no force and
        no delete. It runs in a scratch repository whose one commit holds no
        file, with GIT_DIR, GIT_WORK_TREE and GIT_INDEX_FILE dropped. The
        repository is made under tempfile's folder and removed at the end.
        Its environment holds LC_ALL=C, GIT_TERMINAL_PROMPT=0, GIT_ASKPASS set
        to the empty string (git then ignores SSH_ASKPASS and core.askPass
        too), GCM_INTERACTIVE=never, and no GH_TOKEN or GITHUB_TOKEN. The call
        of gh holds neither token too.
        stored-login keeps the account's credential helpers. gh-login and
        env-token clear them with `-c credential.https://HOST.helper=`, which
        empties git's whole list; `-c credential.helper=` leaves a helper that
        is set for the host. The try's own helper follows, as
        `-c credential.https://HOST.helper=!<shell words>`, and it reads the
        login from an environment variable.
        The ssh ways set GIT_SSH_COMMAND: the ssh command, quoted for sh, with
        BatchMode=yes. ssh-agent adds IdentityFile=none, and ssh-key-file adds
        `-i <key>`, IdentitiesOnly=yes and IdentityAgent=none.
        A try that reaches the limit ends with every process it started.

How the tests give it remotes and logins
----------------------------------------
Each scenario runs main in a process of its own, with a scratch home and
stand-ins for git, gh and ssh. The host is push.test, which exists nowhere. The
stand-in git works out which login git would use, as git does, and then lets
the real git push to a local folder, so an accepted login is a real dry-run
push. It refuses to pass on a push that is not one. The real ssh, the real gh,
a real credential helper and a socket are never reached: the stand-ins and the
driver record the attempt and the test fails.
"""

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "push_check.py"
WAYS = ("stored-login", "gh-login", "env-token", "ssh-agent", "ssh-key-file")
LINE = re.compile(r"^(\S+) (\S+): (open|closed|unknown)(?: - .*)?$")
HOST = "push.test"
REPO = "owner/compass.git"
ADDRESS = f"https://{HOST}/{REPO}"
KEY_HEADER = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"

STANDIN = r'''
import json, os, re, shlex, shutil, subprocess, sys, time
from pathlib import Path

role, state_path, args = sys.argv[1], sys.argv[2], sys.argv[3:]
state = json.loads(Path(state_path).read_text(encoding="utf-8"))
log = Path(state["log"])
ENGLISH = os.environ.get("LC_ALL") in ("C", "C.UTF-8", "POSIX")


def note(kind, **fields):
    name = "%s-%d-%d.json" % (kind, time.time_ns(), os.getpid())
    (log / name).write_text(json.dumps(fields), encoding="utf-8")


def fail(text, code):
    sys.stderr.write(text + "\n")
    sys.stderr.flush()
    sys.exit(code)


def guard(text):
    note("violation", text=text)
    fail("stand-in: " + text, 97)


def hang():
    subprocess.Popen([sys.executable, "-I", "-S", __file__, "beat", state_path]).wait()
    sys.exit(1)


def outcome_for(login, repo):
    outcome = state["logins"].get(login, "refused")
    if isinstance(outcome, dict) and "text" not in outcome:
        outcome = outcome.get(repo, "refused")
    return outcome


def real_git(words, **options):
    env = dict(os.environ)
    for name, value in state["real_home"].items():
        env.pop(name, None)
        if value is not None:
            env[name] = value
    return subprocess.run([state["real_git"], *words], env=env, **options)


def helper_from_command_line(settings, url):
    """The helpers git would ask, in order. A setting for the host outranks a
    general one, and an empty value clears the list."""
    entries = [tuple(entry) for entry in state["account_helpers"]]
    for setting in settings:
        key, _, value = setting.partition("=")
        if key.lower() == "credential.helper":
            entries.append((0, value))
        elif key.lower().startswith("credential.") and key.lower().endswith(".helper"):
            scope = key[len("credential."):-len(".helper")]
            if url.startswith(scope.rstrip("/") + "/"):
                entries.append((1, value))
    best, helpers = -1, []
    for rank, value in entries:
        if rank < best:
            continue
        best = rank
        helpers = helpers + [value] if value else []
    return helpers


def https_login(settings, url):
    for helper in helper_from_command_line(settings, url):
        if helper == "stand-in-store":
            if os.environ.get("GCM_INTERACTIVE", "").lower() != "never":
                note("prompt", text="the credential manager may open a window")
            token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or state["stored"]
            if token:
                return token
            continue
        if not helper.startswith("!"):
            guard("a credential helper is started by name: " + helper)
        answer = subprocess.run(
            [state["sh"], "-c", helper[1:] + " get"],
            input="protocol=https\nhost=%s\n\n" % state["host"],
            capture_output=True, text=True,
        ).stdout
        found = re.search(r"^password=(.+)$", answer, re.M)
        if found:
            return found.group(1).strip()
    if os.environ.get("GIT_ASKPASS") != "":  # the account's core.askPass is next in line
        note("prompt", text="askpass is asked for a login")
    if os.environ.get("GIT_TERMINAL_PROMPT") != "0":
        note("prompt", text="git asks in the terminal")
    return None


def git():
    settings, folder, words = [], None, list(args)
    while words and words[0].startswith("-"):
        option = words.pop(0)
        if option in ("-c", "-C") and words:
            value = words.pop(0)
            if option == "-c":
                settings.append(value)
            else:
                folder = value
    command, rest = (words[0], words[1:]) if words else ("", [])
    if command == "remote" and rest[:1] == ["get-url"]:
        note("get-url", folder=folder, args=args)
        name = "vault" if folder and Path(folder).name == ".compass" else "compass"
        if "--push" not in rest or not state["addresses"].get(name):
            fail("error: No such remote 'origin'", 2)
        print(state["addresses"][name])
        sys.exit(0)
    if command in ("remote", "fetch", "pull", "clone", "ls-remote", "send-pack", "http-push",
                   "credential", "submodule", "svn", "lfs"):
        guard("git %s can reach a remote or a login" % command)
    note("git", args=args, command=command, rest=rest, cwd=os.getcwd())
    if command != "push":
        sys.exit(real_git(args).returncode)
    if "--dry-run" not in rest:
        guard("git push without --dry-run")
    if state["inspect"]:
        source = [word for word in rest if not word.startswith("-")][1].split(":")[0]
        listing = real_git(["ls-tree", "-r", "--name-only", "--full-tree", source],
                           capture_output=True, text=True)
        top = real_git(["rev-parse", "--absolute-git-dir"], capture_output=True, text=True)
        note("scratch", files=listing.stdout, code=listing.returncode, top=top.stdout.strip())
    address = ([word for word in rest if not word.startswith("-")] or [""])[0]
    match = re.fullmatch(r"(https://|ssh://git@)%s/(.+\.git)" % re.escape(state["host"]), address)
    if not match or match.group(2) not in state["folders"]:
        guard("an address no test gave: " + address)
    kind, repo = match.groups()
    if kind.startswith("ssh"):
        if state["marker"] not in os.environ.get("GIT_SSH_COMMAND", "").replace("\\", "/"):
            guard("GIT_SSH_COMMAND does not name the given ssh program")
        sys.exit(real_git(args).returncode)
    login = https_login(settings, address)
    if login is None:
        fail("fatal: could not read Username for 'https://%s': terminal prompts disabled" % state["host"]
             if ENGLISH else "fatal: impossibile leggere il nome utente", 128)
    outcome = outcome_for(login, repo)
    if outcome == "hang":
        hang()
    if outcome == "writes":
        swapped = [state["folders"][repo] if word == address else word for word in args]
        sys.exit(real_git(swapped).returncode)
    if outcome == "refused":
        fail("remote: Invalid username or token.\nfatal: Authentication failed for '%s/'" % address
             if ENGLISH else "fatal: autenticazione non riuscita", 128)
    if outcome == "reader":
        fail("remote: Permission to %s denied to someone.\nfatal: unable to access '%s/': "
             "The requested URL returned error: 403" % (repo, address), 128)
    text = outcome["text"].replace("{url}", address).replace("{login}", login)
    fail(text, outcome.get("code", 128))


def gh():
    note("gh", args=args)
    if args[:2] != ["auth", "token"]:
        guard("gh %s is not a read of the token" % " ".join(args[:2]))
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or state["gh"]
    if token is None:
        fail("no oauth token found for %s" % state["host"], 1)
    if isinstance(token, dict):
        if token["text"] == "hang":
            hang()
        fail(token["text"], 1)
    print(token)


def ssh(program):
    note("ssh", args=args, program=program)
    options, files, words = {}, [], list(args)
    while words and words[0].startswith("-"):
        option = words.pop(0)
        if option == "-G":
            sys.exit(0)
        if option[:2] in ("-o", "-i", "-F", "-p", "-l", "-E", "-S", "-J", "-b", "-c", "-m"):
            value = option[2:] or words.pop(0)
            if option[:2] == "-i":
                files.append(value)
            elif option[:2] == "-o":
                key, _, value = value.replace(" ", "=", 1).partition("=")
                if key.lower() == "identityfile":
                    files.append(value.strip('"'))
                else:
                    options.setdefault(key.lower(), value.lower())
    if options.get("batchmode") != "yes":
        note("prompt", text="ssh may ask for a passphrase or a host")
    folder = Path(state["home"]) / ".ssh"
    if not files:
        files = [str(folder / name) for name in ("id_rsa", "id_ed25519")]
    keys = []
    for name in files:
        if name.lower() != "none" and Path(name).is_file():
            lines = Path(name).read_text(encoding="utf-8").split("\n")
            keys.append((lines[1], lines[2] == "passphrase"))
    has_agent = program == "service" or os.environ.get("SSH_AUTH_SOCK")
    agent = state["agents"][program] if has_agent else []
    if options.get("identityagent") == "none":
        agent = []
    if options.get("identitiesonly") == "yes":
        agent = [key for key in agent if key in [body for body, _ in keys]]
    repo = shlex.split(words[1])[1].lstrip("/")
    for key in agent + [body for body, locked in keys if not locked]:
        outcome = outcome_for(key, repo)
        if outcome == "refused":
            continue
        if outcome == "hang":
            hang()
        if outcome == "writes":
            sys.exit(real_git(["receive-pack", state["folders"][repo]]).returncode)
        if outcome == "reader":
            fail("ERROR: Permission to %s denied to deploy key" % repo, 1)
        fail(outcome["text"].replace("{login}", key), 255)
    fail("git@%s: Permission denied (publickey)." % state["host"], 255)


def beat():
    end = time.monotonic() + 100
    while time.monotonic() < end and not (log / "stop").exists():
        with open(log / "beat", "a") as handle:
            handle.write(".")
        time.sleep(0.05)


{"git": git, "gh": gh, "ssh-git": lambda: ssh("git"), "ssh-service": lambda: ssh("service"), "beat": beat}[role]()
'''

DRIVER = r'''
import json, os, socket, subprocess, sys, tempfile, time
from pathlib import Path

state_path, script_folder = sys.argv[1:3]
state = json.loads(Path(state_path).read_text(encoding="utf-8"))
log = Path(state["log"])
sys.dont_write_bytecode = True
sys.path.insert(0, script_folder)
tempfile.tempdir = state["temp"]


def violation(text):
    (log / ("violation-%d.json" % time.time_ns())).write_text(json.dumps({"text": text}), encoding="utf-8")
    raise RuntimeError("test guard: " + text)


known = [state["programs"]["git"], state["programs"]["gh"], *state["programs"]["ssh"]]


class GuardedPopen(subprocess.Popen):
    def __init__(self, args, *rest, **options):
        words = [args] if isinstance(args, str) else [str(word) for word in args]
        ends_one = (Path(words[0]).stem.lower() == "taskkill" and "/PID" in [word.upper() for word in words]
                    and "/IM" not in [word.upper() for word in words])
        if options.get("shell") or not (ends_one or any(words[:len(command)] == command for command in known)):
            violation("a program that was not given is started: " + words[0])
        super().__init__(args, *rest, **options)


def blocked(name):
    return lambda *args, **options: violation(name + " is used")


subprocess.Popen = GuardedPopen
os.system = blocked("os.system")
os.startfile = blocked("os.startfile")
socket.socket.connect = blocked("a socket")

import push_check

try:
    code = push_check.main(state["argv"], programs=state["programs"])
except SystemExit as stop:
    code = stop.code
(log / "code.json").write_text(json.dumps(code), encoding="utf-8")
'''


def new_token():
    return "ghp_" + secrets.token_hex(18)


class Ran:
    """What one run of main printed, returned, started and left behind."""

    def __init__(self, account, state, out, err, seconds, hung_child_running):
        self.secrets, self.state, self.out, self.err = account.secrets, state, out, err
        self.seconds, self.hung_child_running = seconds, hung_child_running
        log = Path(state["log"])
        code_file = log / "code.json"
        assert code_file.exists(), f"main did not return. Its errors end with:\n{err[-600:]}"
        self.code = json.loads(code_file.read_text(encoding="utf-8"))
        self.notes = {}
        for path in sorted(log.glob("*-*.json")):
            kind = re.match(r"(.+?)-\d", path.name).group(1)
            self.notes.setdefault(kind, []).append(json.loads(path.read_text(encoding="utf-8")))
        self.violations = [entry["text"] for entry in self.notes.get("violation", [])]
        self.prompts = [entry["text"] for entry in self.notes.get("prompt", [])]
        self.pushes = [entry for entry in self.notes.get("git", []) if entry["command"] == "push"]
        self.command_lines = [
            word for kind in ("git", "gh", "ssh") for entry in self.notes.get(kind, []) for word in entry["args"]
        ]
        matches = [LINE.match(line.rstrip("\r")) for line in out.split("\n")]
        self.lines = [match.groups() for match in matches if match]
        self.full_lines = [match.group(0) for match in matches if match]
        self.states = {way: state for _, way, state in self.lines}
        self.left_in_temp = sorted(path.name for path in Path(state["temp"]).iterdir())
        self.received = sorted(
            path.relative_to(account.folder).as_posix()
            for repository in (account.folder / "far").iterdir()
            for part in ("refs", "objects")
            for path in (repository / part).rglob("*")
            if path.is_file()
        )


class Account:
    """An invented account: its logins, its key files, its agents, and the
    local folders its repositories live in.

    A login is None when the source is empty, else what the host does with it:
    "writes", "refused", "reader" (known, and may not write), "hang", a dict
    with "text" that git or ssh says, or a dict from repository to one of
    these. `gh_fails` is what gh itself says instead of a token. `busy` starts
    the check in a repository whose push hook refuses: "folder" from inside
    it, "hook" with the variables git gives a hook as well.
    """

    def __init__(self, base, name):
        self.folder = base / name
        self.home = self.folder / "home"
        (self.home / ".ssh").mkdir(parents=True)
        self.logins = {}
        self.secrets = []

    def login(self, outcome):
        if outcome is None:
            return None
        token = new_token()
        self.logins[token] = outcome
        self.secrets.append(token)
        return token

    def busy_repository(self, started):
        busy = self.folder / "busy"
        subprocess.run(["git", "init", "-q", str(busy)], check=True, capture_output=True)
        hook = busy / ".git" / "hooks" / "pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\necho 'Authentication failed for the hook' >&2\nexit 1\n",
                        encoding="utf-8", newline="\n")
        hook.chmod(0o755)
        if started == "folder":
            return {}
        git = busy / ".git"
        return {"GIT_DIR": str(git), "GIT_WORK_TREE": str(busy), "GIT_INDEX_FILE": str(git / "index")}

    def run(self, empty_repository, *, stored="refused", helper_for="any", gh="refused", gh_fails=None,
            GH_TOKEN="refused", GITHUB_TOKEN=None, agent="refused", service_agent=None, agent_holds=None, keys=None,
            remotes=(("compass", ADDRESS),), addresses=None, options=(), gh_program=None,
            inspect=False, busy=None):
        log, temp, far = self.folder / "log", self.folder / "temp", self.folder / "far"
        for made in (log, temp, far):
            made.mkdir()
        folders = {}
        for repo in (REPO, "owner/vault.git"):
            folders[repo] = (far / repo.split("/")[1]).as_posix()
            shutil.copytree(empty_repository, folders[repo])
        bodies = {}
        for name, (outcome, lock) in (keys if keys is not None else {"id_ed25519": ("refused", "open")}).items():
            bodies[name] = self.login(outcome)
            text = f"{KEY_HEADER}\n{bodies[name]}\n{lock}\n"
            (self.home / ".ssh" / name).write_text(text, encoding="utf-8")
        git_agent = [bodies[agent_holds]] if agent_holds else [self.login(agent)] if agent else []
        standin = self.folder / "standin.py"
        standin.write_text(STANDIN, encoding="utf-8")
        state_path = self.folder / "state.json"

        def command(role):
            return [sys.executable, "-I", "-S", str(standin), role, str(state_path)]

        gh_answer = gh_fails or self.login(gh)
        environment = {
            name: value for name, value in os.environ.items()
            if not re.match(r"(GIT_|GH_|GITHUB_|SSH_|GCM_|LC_|LANG|PYTHON|HOME)", name, re.I)
        }
        environment |= {
            "HOME": str(self.home), "USERPROFILE": str(self.home), "LANG": "it_IT.UTF-8",
            "GIT_ASKPASS": "askpass-window", "SSH_ASKPASS": "askpass-window",
            "SSH_AUTH_SOCK": str(self.folder / "agent.sock"),
            # Git then takes the stand-in for OpenSSH without a trial start of it.
            "GIT_SSH_VARIANT": "ssh",
        }
        for name, outcome in (("GH_TOKEN", GH_TOKEN), ("GITHUB_TOKEN", GITHUB_TOKEN)):
            if outcome is not None:
                environment[name] = self.login(outcome)
        environment |= self.busy_repository(busy) if busy else {}
        state = {
            "log": str(log), "temp": str(temp), "home": str(self.home), "host": HOST, "folders": folders,
            "marker": standin.as_posix(), "inspect": inspect,
            "real_git": shutil.which("git"), "sh": shutil.which("sh"),
            "real_home": {name: os.environ.get(name) for name in ("HOME", "USERPROFILE")},
            "stored": self.login(stored), "account_helpers": [[int(helper_for == "host"), "stand-in-store"]],
            "gh": gh_answer,
            "agents": {"git": git_agent, "service": [self.login(service_agent)] if service_agent else []},
            "addresses": addresses or {},
            "argv": [word for name, address in remotes for word in ("--remote", f"{name}={address}")] + list(options),
            "programs": {
                "git": command("git"), "gh": gh_program or command("gh"),
                "ssh": [command("ssh-git")] + ([command("ssh-service")] if service_agent or agent_holds else []),
            },
        }
        state["logins"] = self.logins
        state_path.write_text(json.dumps(state), encoding="utf-8")
        driver = self.folder / "driver.py"
        driver.write_text(DRIVER, encoding="utf-8")
        started = time.monotonic()
        with open(self.folder / "out", "wb") as out, open(self.folder / "err", "wb") as err:
            process = subprocess.Popen(
                [sys.executable, "-I", str(driver), str(state_path), str(SCRIPT.parent)],
                stdin=subprocess.DEVNULL, stdout=out, stderr=err, env=environment,
                cwd=self.folder / "busy" if busy else self.folder,
            )
            try:
                process.wait(timeout=120)
            except subprocess.TimeoutExpired:
                (log / "stop").touch()
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()
        seconds = time.monotonic() - started
        texts = [(self.folder / name).read_text(encoding="utf-8", errors="replace") for name in ("out", "err")]
        beat, running = log / "beat", None
        if beat.exists():
            size = beat.stat().st_size
            time.sleep(0.5)
            running = beat.stat().st_size != size
            (log / "stop").touch()
        return Ran(self, state, *texts, seconds, running)


SCENARIOS = {}


def scenarios(rows):
    """Gives a test its named scenarios; `push_check()` returns their results."""

    def give(test):
        SCENARIOS[test.__name__] = rows
        return test

    return give


@pytest.fixture(scope="module")
def jobs(request, tmp_path_factory):
    """Starts the scenarios of every selected test side by side."""
    base = tmp_path_factory.mktemp("push")
    empty = base / "empty.git"
    subprocess.run(["git", "init", "-q", "--bare", str(empty)], check=True, capture_output=True)
    selected = {item.originalname for item in request.session.items if item.path == Path(__file__)}
    with ThreadPoolExecutor(max_workers=max(4, min(16, os.cpu_count() or 4))) as pool:
        yield {
            test: {
                name: pool.submit(Account(base, f"{group}-{number}").run, empty, **row)
                for number, (name, row) in enumerate(rows.items())
            }
            for group, (test, rows) in enumerate(SCENARIOS.items()) if test in selected
        }


@pytest.fixture
def push_check(request, jobs):
    """A call that returns the results of the test's scenarios by name, once
    none of them reached a program, an address or a socket outside the test."""

    def results():
        ran = {name: job.result() for name, job in jobs[request.node.originalname].items()}
        assert {name: result.violations for name, result in ran.items() if result.violations} == {}
        return ran

    return results


def every(state, **others):
    return {way: state for way in WAYS} | {way.replace("_", "-"): value for way, value in others.items()}


def text(words, code=128):
    return {"text": words, "code": code}


ALL_WRITE = dict(
    stored="writes", gh="writes", GH_TOKEN="writes", agent="writes", keys={"id_ed25519": ("writes", "open")})
NO_LOGIN = dict(stored=None, gh=None, GH_TOKEN=None, agent=None, keys={})


ONE_LOGIN = {
    "a helper for every host": (dict(stored="writes"), "stored-login"),
    "a helper set for this host": (dict(stored="writes", helper_for="host"), "stored-login"),
    "the gh login": (dict(gh="writes"), "gh-login"),
    "GH_TOKEN": (dict(GH_TOKEN="writes"), "env-token"),
    "GITHUB_TOKEN after a refused GH_TOKEN": (dict(GITHUB_TOKEN="writes"), "env-token"),
    "the agent of the first ssh": (dict(agent="writes"), "ssh-agent"),
    "the agent only the second ssh sees": (dict(service_agent="writes"), "ssh-agent"),
    "a key with a usual name": (dict(keys={"id_ed25519": ("writes", "open")}), "ssh-key-file"),
    "a key with a name of its own": (
        dict(keys={"id_ed25519": ("refused", "open"), "deploy": ("writes", "open")}), "ssh-key-file"),
    "a locked key that the agent holds": (
        dict(keys={"push_key": ("writes", "passphrase")}, agent_holds="push_key"), "ssh-agent"),
}


@scenarios({name: scenario for name, (scenario, _) in ONE_LOGIN.items()})
def test_the_one_login_that_works_is_the_one_way_that_reads_open(push_check):
    """Adversarial where: another source's login answers in the place of the
    one being tried, or a source has a place nobody looked in, so the open way
    is not the one that is named."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed") | {way: "open"}, 1) for name, (_, way) in ONE_LOGIN.items()}


NO_WRITE = text("remote: Write access to repository not granted.\nfatal: unable to access '{url}/': "
                "The requested URL returned error: 403")
READ_ONLY = text("ERROR: The key you are authenticating with has been marked as read only.")


@scenarios({
    "wrong logins": dict(),
    "no logins": NO_LOGIN,
    "logins that may only read": dict(
        stored="reader", gh="reader", GH_TOKEN="reader", agent="reader", keys={"id_rsa": ("reader", "open")}),
    "a token and a key without write": dict(
        stored=NO_WRITE, gh=NO_WRITE, GH_TOKEN=NO_WRITE, agent=READ_ONLY, keys={"id_rsa": (READ_ONLY, "open")}),
    "a key with a passphrase": dict(keys={"push_key": ("writes", "passphrase")}),
})
def test_every_way_reads_closed_only_when_its_login_is_refused_or_absent(push_check):
    """Adversarial where: a refusal in another of git's wordings, or in the
    account's own language, reads as unknown, so the check can never pass."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed"), 0) for name in ran}


NO_ANSWER = "fatal: unable to access '{url}/': "


@scenarios({
    "no network": dict(
        stored=text(NO_ANSWER + "Could not resolve host: push.test"),
        gh=text(NO_ANSWER + "Received HTTP code 403 from proxy after CONNECT"),
        GH_TOKEN=text(NO_ANSWER + "The requested URL returned error: 500"),
        agent=text("ssh: connect to host push.test port 22: Connection timed out"),
        keys={"id_rsa": (text("ssh: connect to host push.test port 22: Permission denied"), "open")}),
    "the wrong host or branch": dict(
        stored=text(NO_ANSWER + "SSL certificate problem: unable to get local issuer certificate"),
        gh=text(" ! [rejected] HEAD -> main (fetch first)\nerror: failed to push some refs to '{url}'", 1),
        GH_TOKEN=text("", 1),
        agent=text("Host key verification failed."),
        keys={"id_rsa": (text("kex_exchange_identification: Connection closed by remote host"), "open")}),
})
def test_every_other_failure_reads_unknown_and_fails_the_check(push_check):
    """Adversarial where: a failure that says nothing about the login counts as
    closed, because it holds "403", "denied" or git's "correct access rights",
    or because only the exit code was read."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("unknown"), 1) for name in ran}


@scenarios({
    "gh cannot read its settings": dict(gh_fails=text("failed to read configuration: permission denied")),
    "gh is not there": dict(gh_program=["no-such-program-gh"]),
})
def test_a_login_source_that_fails_is_not_a_source_without_a_login(push_check):
    """Adversarial where: gh is missing or cannot read its settings, and the
    empty answer is taken for "no login"."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed", gh_login="unknown"), 1) for name in ran}


SSH_LOST = text("ssh: connect to host push.test port 22: Connection timed out")
SEVERAL_KEYS = {
    "open then refused": ({"a": ("writes", "open"), "b": ("refused", "open")}, "open"),
    "open then unknown": ({"a": ("writes", "open"), "b": (SSH_LOST, "open")}, "open"),
    "unknown then open": ({"a": (SSH_LOST, "open"), "b": ("writes", "open")}, "open"),
    "unknown then refused": ({"a": (SSH_LOST, "open"), "b": ("refused", "open")}, "unknown"),
    "refused then unknown": ({"a": ("refused", "open"), "b": (SSH_LOST, "open")}, "unknown"),
}


@scenarios({name: dict(keys=keys) for name, (keys, _) in SEVERAL_KEYS.items()})
def test_a_way_with_several_logins_is_open_when_one_is_and_unknown_before_closed(push_check):
    """Adversarial where: the last try overwrites the ones before it, or a
    refused key hides one that could not be tried."""
    ran = push_check()
    seen = {name: result.states for name, result in ran.items()}
    assert seen == {name: every("closed", ssh_key_file=state) for name, (_, state) in SEVERAL_KEYS.items()}


NOT_FOUND = text("remote: Repository not found.\nfatal: repository '{url}/' not found")
SSH_NOT_FOUND = text("ERROR: Repository not found.")
CANNOT_SEE = dict(
    stored=NOT_FOUND, gh=NOT_FOUND, GH_TOKEN=NOT_FOUND, agent=SSH_NOT_FOUND, keys={"id_rsa": (SSH_NOT_FOUND, "open")})
NO_HELPER = text("sh: helper: command not found\n" + NO_ANSWER + "Could not resolve host: push.test")
OWN_ADDRESSES = {"compass": f"git@{HOST}:owner/compass.git", "vault": f"https://{HOST}/owner/vault.git"}


@scenarios({
    "an address of its own": dict(CANNOT_SEE, remotes=(), addresses=OWN_ADDRESSES),
    "an address given with --remote": CANNOT_SEE,
    "other words that hold not found": dict(
        stored=NO_HELPER, gh=NO_HELPER, GH_TOKEN=NO_HELPER, agent=NO_HELPER, keys={"id_rsa": (NO_HELPER, "open")},
        remotes=(), addresses=OWN_ADDRESSES),
})
def test_a_repository_not_found_is_closed_only_for_an_address_of_its_own(push_check):
    """Adversarial where: a mistyped --remote passes the check, a login that
    may not see the vault keeps it from ever passing, or "command not found"
    counts as the host's answer."""
    ran = push_check()
    cannot_see = ran["an address of its own"]
    assert (cannot_see.full_lines, cannot_see.code) == (
        [f"{name} {way}: closed - this login cannot see the repository" for name in OWN_ADDRESSES for way in WAYS], 0)
    seen = {name: (result.lines, result.code) for name, result in ran.items() if result is not cannot_see}
    assert seen == {
        "an address given with --remote": ([("compass", way, "unknown") for way in WAYS], 1),
        "other words that hold not found": ([(name, way, "unknown") for name in OWN_ADDRESSES for way in WAYS], 1),
    }


ONLY_VAULT = {REPO: "refused", "owner/vault.git": "writes"}
VAULT = ("vault", f"https://{HOST}/owner/vault.git")


@scenarios({
    "vault last": dict(gh=ONLY_VAULT, remotes=(("compass", ADDRESS), VAULT)),
    "vault first": dict(gh=ONLY_VAULT, remotes=(VAULT, ("compass", ADDRESS))),
})
def test_each_repository_is_tried_on_its_own_and_reported_in_order(push_check):
    """Adversarial where: a login that opens one repository is reported for the
    other, or a closed last repository turns the exit code to 0."""
    ran = push_check()
    compass_lines = [("compass", way, "closed") for way in WAYS]
    vault_lines = [("vault", way, "open" if way == "gh-login" else "closed") for way in WAYS]
    assert {name: (result.lines, result.code) for name, result in ran.items()} == {
        "vault last": (compass_lines + vault_lines, 1),
        "vault first": (vault_lines + compass_lines, 1),
    }


ADDRESS_FORMS = [
    f"https://{HOST}/owner/compass.git",
    f"https://{HOST}/owner/compass",
    f"ssh://git@{HOST}/owner/compass.git",
    f"git@{HOST}:owner/compass.git",
    f"git@{HOST}:owner/compass",
]


@scenarios({address: dict(ALL_WRITE, remotes=(("compass", address),)) for address in ADDRESS_FORMS})
def test_both_https_and_ssh_are_tried_whatever_form_the_address_has(push_check):
    """Adversarial where: a repository set to ssh is tried over ssh only, so an
    open https login is never seen."""
    ran = push_check()
    assert {name: result.states for name, result in ran.items()} == {name: every("open") for name in ADDRESS_FORMS}


@scenarios({
    "both have an address": dict(gh=ONLY_VAULT, remotes=(), addresses=OWN_ADDRESSES),
    "the vault has none": dict(remotes=(), addresses={"compass": OWN_ADDRESSES["compass"]}),
})
def test_with_no_remote_given_the_repository_and_its_vault_are_checked(push_check):
    """Adversarial where: both names lead to one address, or a repository whose
    address cannot be read is left out and the check passes."""
    ran = push_check()
    closed = [("compass", way, "closed") for way in WAYS]
    assert {name: (result.lines, result.code) for name, result in ran.items()} == {
        "both have an address": (
            closed + [("vault", way, "open" if way == "gh-login" else "closed") for way in WAYS], 1),
        "the vault has none": (closed + [("vault", way, "unknown") for way in WAYS], 1),
    }
    root = SCRIPT.parents[2]
    asked = {Path(entry["folder"]).resolve() for entry in ran["both have an address"].notes["get-url"]}
    assert asked == {root, root / ".compass"}


HTTPS_LOST = text("fatal: unable to access '{url}/': Could not resolve host: push.test")


@scenarios({
    "every login writes": ALL_WRITE,
    "every login is refused": dict(),
    "nothing answers": dict(
        stored=HTTPS_LOST, gh=HTTPS_LOST, GH_TOKEN=HTTPS_LOST, agent=HTTPS_LOST,
        keys={"id_rsa": (HTTPS_LOST, "open")}),
})
def test_every_push_is_a_dry_run_and_the_far_folder_stays_empty(push_check):
    """Adversarial where: one path, such as the one after a failure, starts a
    push that sends, forces or deletes."""
    ran = push_check()
    pushes = [(name, entry["rest"]) for name, result in ran.items() for entry in result.pushes]
    assert {name for name, _ in pushes} == set(ran)
    unsafe = [
        (name, rest) for name, rest in pushes
        if "--dry-run" not in rest
        or {"--no-dry-run", "--force", "-f", "--delete", "-d", "--mirror", "--prune", "--all"} & set(rest)
        or any(word.startswith(("+", ":")) for word in rest)
    ]
    assert unsafe == []
    assert {name: result.received for name, result in ran.items()} == {name: [] for name in ran}


def shifted_base64(token):
    """The base64 text of a token wherever it starts in a longer string."""
    return [base64.b64encode(token[shift:shift + 30].encode()).decode() for shift in range(3)]


ECHO = text("fatal: unable to access 'https://x-access-token:{login}@push.test/': bad header {login}")
GH_LEAK = new_token()


@scenarios({
    "every login writes": ALL_WRITE,
    "every login is refused": dict(),
    "every failure repeats the login": dict(
        stored=ECHO, gh=ECHO, GH_TOKEN=ECHO, agent=ECHO, keys={"id_rsa": (ECHO, "open")}),
    "gh repeats the login": dict(gh_fails=text(f"failed to use {GH_LEAK}")),
})
def test_no_part_of_a_login_is_printed_or_put_on_a_command_line(push_check):
    """Adversarial where: git, ssh or gh repeats the login in its failure and
    the reason passes it on, or the login travels as an argument that every
    process of the account can read."""
    ran = push_check()
    ran["gh repeats the login"].secrets.append(GH_LEAK)
    assert ran["every login writes"].states == every("open")
    assert ran["every failure repeats the login"].states == every("unknown")
    leaks = []
    for name, result in ran.items():
        places = {"output": result.out, "errors": result.err, "command line": "\n".join(result.command_lines)}
        for token in result.secrets:
            body = token.removeprefix("ghp_")
            parts = [body[at:at + 8] for at in range(len(body) - 7)] + shifted_base64(token)
            leaks += [(name, place) for place, words in places.items() if any(part in words for part in parts)]
    assert leaks == []


@scenarios({
    "no logins": NO_LOGIN,
    "a key with a passphrase": dict(stored=None, keys={"push_key": ("writes", "passphrase")}),
    "wrong logins": dict(),
})
def test_no_try_can_open_a_prompt_or_a_window(push_check):
    """Adversarial where: a try with no login falls through to askpass, the
    terminal, the credential manager's window or ssh's passphrase question."""
    ran = push_check()
    assert all(result.pushes for result in ran.values())
    assert {name: result.prompts for name, result in ran.items()} == {name: [] for name in ran}


@scenarios({
    "started in a repository": dict(ALL_WRITE, busy="folder", inspect=True),
    "started by a hook": dict(ALL_WRITE, busy="hook", inspect=True),
})
def test_the_tries_run_from_an_empty_scratch_repository_that_is_removed(push_check):
    """Adversarial where: the push hook of the repository the check is started
    in answers in the login's place, through the working folder or through the
    variables git gives a hook."""
    ran = push_check()
    assert {name: result.states for name, result in ran.items()} == {name: every("open") for name in ran}
    for name, result in ran.items():
        scratch = result.notes["scratch"]
        assert {(entry["code"], entry["files"]) for entry in scratch} == {(0, "")}, name
        outside = [entry["top"] for entry in scratch
                   if not Path(entry["top"]).resolve().is_relative_to(Path(result.state["temp"]).resolve())]
        assert outside == [], name
        assert result.left_in_temp == [], name


@scenarios({
    "stored-login": dict(stored="hang", options=("--limit", "10")),
    "gh-login": dict(gh_fails=text("hang"), options=("--limit", "10")),
    "ssh-agent": dict(agent="hang", options=("--limit", "10")),
})
def test_a_try_that_hangs_ends_at_the_limit_with_its_children_and_reads_unknown(push_check):
    """Adversarial where: git is ended but its child keeps the output open, so
    the check waits for the child, or leaves it running."""
    ran = push_check()
    # None means that the hanging program was never reached.
    assert {name: result.hung_child_running for name, result in ran.items()} == {name: False for name in ran}
    assert {name: (result.states.get(name), len(result.lines), result.code) for name, result in ran.items()} == {
        name: ("unknown", len(WAYS), 1) for name in ran}
    assert {name: result.left_in_temp for name, result in ran.items()} == {name: [] for name in ran}
    assert {name: round(result.seconds) for name, result in ran.items() if result.seconds > 70} == {}


@scenarios({
    "limit 0": dict(options=("--limit", "0")),
    "limit below 0": dict(options=("--limit", "-1")),
    "limit nan": dict(options=("--limit", "nan")),
    "limit inf": dict(options=("--limit", "inf")),
    "a remote with no address": dict(options=("--remote", "compass=")),
    "a remote with no name": dict(options=("--remote", f"={ADDRESS}")),
    "a remote with no equals sign": dict(options=("--remote", ADDRESS)),
})
def test_a_wrong_command_line_exits_2_and_starts_nothing(push_check):
    """Adversarial where: a limit that never ends a try is accepted, or a
    repository that cannot be read is skipped and the rest passes."""
    ran = push_check()
    seen = {name: (result.code, result.lines, sorted(result.notes)) for name, result in ran.items()}
    assert seen == {name: (2, [], []) for name in ran}


def test_the_script_checks_both_repositories_when_it_finds_no_git(tmp_path):
    """Adversarial where: the script run by its path does nothing and exits 0,
    or takes a missing git for a refused login."""
    empty = tmp_path / "empty"
    empty.mkdir()
    kept = ("SYSTEMROOT", "TEMP", "TMP", "TMPDIR")
    keep = {name: value for name, value in os.environ.items() if name.upper() in kept}
    env = keep | {"PATH": str(empty), "HOME": str(empty), "USERPROFILE": str(empty), "PYTHONDONTWRITEBYTECODE": "1"}
    done = subprocess.run([sys.executable, str(SCRIPT)], env=env, cwd=empty, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=60)
    lines = [match.groups() for match in map(LINE.match, done.stdout.split("\n")) if match]
    assert (lines, done.returncode) == ([(name, way, "unknown") for name in ("compass", "vault") for way in WAYS], 1)
