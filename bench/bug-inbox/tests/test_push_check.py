"""Tests for `push_check.py`, which finds every way a program on this account
could push a repository without its owner.

Adversarial themes: a stored login that answers while another way is tried, so
the wrong way is named; a login that hides behind the first one its source
gives; a network failure, a missing repository, a refused branch or a helper
that crashed that reads as "closed" and passes the check; a login that leaks
through git's own words, a command line or a push to another host; a push that
is not a dry run; a try that makes git erase a stored login; a hung helper whose
child keeps the output open after git is ended; a prompt or a window.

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
                    "ssh-add"  a list as long as "ssh": the ssh-add that asks
                           the agent of the ssh program at the same place, or
                           None when that program has none
                  None finds them on PATH, and "ssh" is then every different
                  ssh program on PATH: Git's own ssh and Windows OpenSSH see
                  different agents. The ssh-add of each is the one in its
                  folder. A try gives only these commands, and taskkill for a
                  process number, to subprocess.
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
            stored-login   the login of each credential helper and of each
                           http.extraHeader in git's settings, each alone
            gh-login       the token of each account gh holds for the host
            env-token      GH_TOKEN and GITHUB_TOKEN, each tried, for the host
                           github.com only
            ssh-agent      the agent as each ssh program finds it, then each
                           key in it, alone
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
                     The next part says how each source shows that it holds
                     none.
                     `Repository not found` is a refusal too when the address
                     was read from the repository's own configuration: GitHub
                     says it to a login that may not see a private repository.
                     The line then reads
                       NAME WAY: closed - this login cannot see the repository
            unknown  everything else: no network, a branch refused, a program
                     that cannot start, a source that fails before it says what
                     it holds, a try that reaches the limit, and
                     `Repository not found` for an address given with --remote,
                     which may be mistyped.
        A way with several tries is open when one is open, else unknown when
        one is unknown, else closed.
        No login, and no eight characters in a row of one, is ever printed or
        put on a command line.

    What each source holds
        stored-login
            The helpers are every value of `credential.helper` and
            `credential.<any address>.helper` that `git config` reads in the
            repository that holds push_check.py and in its `.compass` folder:
            system, global and local settings, whatever host a value is set for
            and also when a later empty value takes it out of use. The store
            helpers `manager`, `wincred`, `osxkeychain`, `libsecret`, `store`
            and `cache` join them when they are installed. For one that no
            setting names, `git: 'credential-NAME' is not a git command` means
            that it is not installed, which counts as no login. Every helper is
            tried for every address, alone: git's list is emptied first.
            A value is used as it is written, in git's three forms: `!` and
            shell words, an absolute path, or a name with its words that git
            starts as `git credential-NAME`.
            Git hides how a helper ended, so the program finds that out itself,
            for example with a `!` helper that starts the real one.
                it gives a login             the host's answer decides
                exit code 0, no login        closed
                exit code 1 and no words     closed; `gh auth git-credential`
                                             ends so when it holds none
                any other end, or no start   unknown
            Git Credential Manager says `Cannot prompt because user
            interactivity has been disabled` both when it holds no login and
            when it holds several accounts. So each account that
            `git credential-manager github list --url https://HOST` prints, one
            to a line, is tried too, with the setting
            `credential.https://HOST.username`. Those words are closed when the
            list ends with exit code 0, and unknown when it fails.
            A user name in the settings, `credential.username` or
            `credential.<any address>.username`, hides no account: every helper
            is asked with no user name and with each name the settings give. A
            store gives its first login only, so the six store helpers are asked
            for each account the manager lists too, and for each user name that
            `~/.git-credentials` and `git/credentials` in the XDG folder hold for
            the host.
            A helper's reply can name a host, as `host=` or `url=`. A login for
            another host than HOST, in upper or lower case, is not sent, and the
            line reads unknown.
            `http.extraHeader` and `http.<address>.extraHeader` can hold a login
            too. Each one that is set for every host or for HOST is tried alone,
            and no other try sends it. One set for another host is left out.
            Settings that git cannot read make the line unknown.
            A helper is asked to `get` and nothing else. Git asks it to `erase`
            a login the host refused and to `store` one the host took, and
            neither reaches it.
        gh-login
            The accounts are those of `gh auth status --hostname HOST`, as text
            or with `--json hosts`. In text it exits 1, and may write to standard
            error, when one account has a problem, and still names them all. Each
            token is read with `gh auth token --hostname HOST --user NAME`. The
            active account stays the active one. `You are not logged into any`
            and an empty `hosts` mean no login. An account that is listed and
            whose token gh does not give reads unknown, also with the words `no
            oauth token found`, because gh says them when its keyring fails.
        env-token
            A token is sent to github.com, in upper or lower case, and to no
            other host, because a program put it there for GitHub. For another
            host the line reads unknown when one is set, and closed when none is.
        ssh-agent
            First the agent as ssh finds it, with ssh's own settings. Then each
            key `ssh-add -L` prints, one to a line, because GitHub answers for
            the first key it knows. The settings can name an agent that ssh-add
            does not ask by itself: `ssh -G git@HOST` prints it as
            `identityagent`, and ssh-add lists its keys when SSH_AUTH_SOCK holds
            that name. ssh reads two backslashes in an option as one, so the
            name of a Windows pipe needs them doubled. `The agent has no identities`, `Could not open a connection to
            your authentication agent` and `Error connecting to agent: No such
            file or directory` mean no key. No ssh-add, and any other failure of
            it, read unknown. So does `agent refused operation`: the agent did not
            sign, and the host has not judged the key.
        ssh-key-file
            The files that `ssh -G git@HOST` prints as `identityfile` join those
            in <home>/.ssh. `Load key "` means that ssh cannot read a key, and
            reads unknown.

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
        of gh holds neither token too. Settings that the caller hands to git in
        GIT_CONFIG_COUNT and its keys and values reach no try.
        Every https try empties git's list of helpers with an empty
        `credential.https://HOST.helper`, and its own helper follows under the
        same name. The value of an account's helper can hold a login, so it
        reaches git through GIT_CONFIG_COUNT, GIT_CONFIG_KEY_<n> and
        GIT_CONFIG_VALUE_<n>, or `--config-env`, and never through `-c`. Git
        reads the first three before every `-c`, so an empty value given with
        `-c` empties what they set. The helper of gh-login and env-token is
        `!<shell words>` that read the login from an environment variable.
        The ssh ways set GIT_SSH_COMMAND: the ssh command, quoted for sh, with
        BatchMode=yes. The agent as a whole adds IdentityFile=none. One key of
        it adds `-i <file>`, IdentitiesOnly=yes and `-F none`: the file holds the
        public key and lies under tempfile's folder, and without ssh's settings
        no key they name is offered first. ssh-key-file adds `-i <key>`,
        IdentitiesOnly=yes and IdentityAgent=none.
        A try that reaches the limit ends with every process it started.

How the tests give it remotes and logins
----------------------------------------
Each scenario runs main in a process of its own, with a scratch home and
stand-ins for git, gh, ssh, ssh-add and every credential helper. The stand-in
git works out which login git would use, as git does, and then lets the real git
push to a local folder, so an accepted login is a real dry-run push. It refuses
to pass on a push that is not one. The address names github.com, and the
stand-in never hands an https address on; the real git it starts may use local
folders and the stand-in ssh only. `git config` reads settings files of the
scenario. The real ssh, the real gh, a real credential helper and a socket are
never reached: the stand-ins and the driver record the attempt and the test
fails.
"""

import base64
import hashlib
import json
import os
import py_compile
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
HOST = "github.com"
OTHER_HOST = "push.test"
REPO = "owner/compass.git"
ADDRESS = f"https://{HOST}/{REPO}"
KEY_HEADER = "-----BEGIN " + "OPENSSH PRIVATE KEY-----"

STANDIN = r'''
import json, os, re, shlex, subprocess, sys, time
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
    env = dict(os.environ, GIT_ALLOW_PROTOCOL="file:ssh")
    for name, value in state["real_home"].items():
        env.pop(name, None)
        if value is not None:
            env[name] = value
    return subprocess.run([state["real_git"], *words], env=env, **options)


def credential_settings(settings, url):
    """The helpers git would ask, in order, and the user name it would give
    them. Every setting whose address fits counts, and an empty helper clears
    the ones before it."""
    helpers, user = [], None
    for key, value in state["account_settings"] + settings:
        scope, _, name = key.partition(".")[2].rpartition(".")
        if not key.lower().startswith("credential.") or scope and not url.startswith(scope.rstrip("/") + "/"):
            continue
        if name.lower() == "helper":
            helpers = helpers + [value] if value else []
        elif name.lower() == "username":
            user = value
    return helpers, user


def helper_answer(name, words, asked):
    """What a helper of the account gives: a login, an exit code, words, and
    lines that come with the login. An empty user name fits no account."""
    held, operation = state["helpers"][name], words[-1] if words else ""
    if operation in ("store", "erase"):
        note("changed", helper=name, operation=operation)
        return None, 0, "", []
    if operation != "get":
        guard("a credential helper is started with " + " ".join(words))
    if os.environ.get("GCM_INTERACTIVE", "").lower() != "never":
        note("prompt", text="the credential manager may open a window")
    if words[:-1] != held["words"] or asked.get("host", "").lower() not in state["hosts"]:
        return None, 2, "fatal: the helper is started without its words or a host", []
    if held["fails"]:
        return None, held["fails"]["code"], held["fails"]["says"], []
    accounts, user = held["accounts"], asked.get("username")
    login = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    if not login and accounts and user is None:
        login = None if name == "manager" and len(accounts) > 1 else list(accounts.values())[0]
    elif not login and user != "":
        login = accounts.get(user) if accounts else held["login"]
    if not login and name == "manager":
        return None, 255, "fatal: Cannot prompt because user interactivity has been disabled.", []
    return login, 0, "", held["lines"]


def named_helper(words, asked):
    if words[0] not in state["helpers"]:
        return None, 1, "git: 'credential-%s' is not a git command. See 'git --help'." % words[0], []
    return helper_answer(words[0], words[1:], asked)


def print_answer(login, code, words, lines):
    if login:
        print("\n".join(["username=someone", "password=" + login, *lines]), flush=True)
    if words:
        sys.stderr.write(words + "\n")
    sys.exit(code)


def asked_on_input():
    return dict(line.split("=", 1) for line in sys.stdin.read().split("\n") if "=" in line)


# The `git` of a helper's shell, up to the command that starts the stand-in.
MISSING_HELPER = """git() {
case "$1" in
%s) ;;
credential-*) echo "git: '$1' is not a git command. See 'git --help'." >&2; return 1 ;;
esac
"""


def ask(helper, operation, asked):
    """Start one helper as git does, and return the login it gives. A `git`
    that a helper starts is this stand-in, and PATH holds the shell's own folder
    only. The shell answers for a store helper that is not installed."""
    if helper[0] != "!" and not re.match(r"/|[A-Za-z]:[/\\]", helper):
        login, _, words, _ = named_helper(shlex.split(helper) + [operation], asked)
        if words:
            sys.stderr.write(words + "\n")
        return login
    this = shlex.join([sys.executable.replace("\\", "/"), "-I", "-S", __file__.replace("\\", "/"), "git",
                       state_path.replace("\\", "/")])
    installed = "|".join("credential-" + name for name in ["manager", *state["helpers"]])
    git_function = MISSING_HELPER % installed + this + ' "$@"; }\n'
    done = subprocess.run(
        [state["sh"], "-c", git_function + helper.removeprefix("!") + " " + operation],
        input="".join("%s=%s\n" % pair for pair in asked.items()) + "\n", stdout=subprocess.PIPE, text=True,
        env=dict(os.environ, PATH=str(Path(state["sh"]).parent)),
    )
    found = re.search(r"^password=(.+)$", done.stdout, re.M)
    return found.group(1).strip() if found else None


def header_logins(settings, url):
    """The logins in the http.extraHeader values git would send: those of the
    longest address that fits, and an empty value clears them."""
    import base64

    best, logins = -1, []
    for key, value in state["account_settings"] + settings:
        scope, _, name = key.partition(".")[2].rpartition(".")
        fits = not scope or (url + "/").lower().startswith(scope.lower().rstrip("/") + "/")
        if not key.lower().startswith("http.") or name.lower() != "extraheader" or not fits or len(scope) < best:
            continue
        best = len(scope)
        logins = logins + [base64.b64decode(value.split()[-1]).decode().partition(":")[2]] if value else []
    return logins


def https_login(helpers, asked):
    for helper in helpers:
        login = ask(helper, "get", asked)
        if login:
            return login
    if os.environ.get("GIT_ASKPASS") != "":  # the account's core.askPass is next in line
        note("prompt", text="askpass is asked for a login")
    if os.environ.get("GIT_TERMINAL_PROMPT") != "0":
        note("prompt", text="git asks in the terminal")
    return None


def read_settings(folder, rest):
    """`git config` on the settings files of the scenario."""
    if state["settings_fail"]:
        fail("fatal: bad config line 1", 128)
    if not {"--get", "--get-all", "--get-regexp", "--get-urlmatch", "--list", "-l"} & set(rest):
        guard("git config that may change a setting")
    level = [word[2:] for word in rest if word in ("--system", "--global", "--local")]
    words = [word for word in rest if word not in ("--system", "--global", "--local")]
    place = state["own_folders"].get(os.path.normcase(os.path.abspath(folder)), "none") if folder else "none"
    name = (place if level[0] == "local" else level[0]) if level else "read-in-" + place
    file = Path(state["settings_folder"]) / name
    sys.exit(real_git(["config", "--file", str(file), *words]).returncode)


def git():
    settings, folder, words = [], None, list(args)
    for number in range(int(os.environ.get("GIT_CONFIG_COUNT") or 0)):
        settings.append([os.environ["GIT_CONFIG_%s_%d" % (part, number)] for part in ("KEY", "VALUE")])
    while words and words[0].startswith("-"):
        option = words.pop(0)
        if option.startswith("--config-env="):
            key, _, name = option.partition("=")[2].rpartition("=")
            settings.append([key, os.environ[name]])
        elif option in ("-c", "-C") and words:
            value = words.pop(0)
            if option == "-c":
                settings.append(list(value.partition("="))[::2])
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
    if not command:
        guard("git " + " ".join(args) + " tells where the real git is")
    if command == "config":
        read_settings(folder, rest)
    if command == "credential-manager" and rest[:2] == ["github", "list"] and "manager" in state["helpers"]:
        if state["manager_list_fails"]:
            fail(state["manager_list_fails"]["says"], state["manager_list_fails"]["code"])
        print("".join(name + "\n" for name in state["helpers"]["manager"]["accounts"]), end="")
        sys.exit(0)
    if command.startswith("credential-"):
        print_answer(*named_helper([command[len("credential-"):], *rest], asked_on_input()))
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
    match = re.fullmatch(r"(https://|ssh://git@)([^/]+)/(.+\.git)", address)
    if not match or match.group(3) not in state["folders"] or match.group(2).lower() not in state["hosts"]:
        guard("an address no test gave: " + address)
    kind, host, repo = match.groups()
    if kind.startswith("ssh"):
        given = [word.replace("\\", "/") for word in shlex.split(os.environ.get("GIT_SSH_COMMAND", ""))]
        if not any(given[:len(program)] == [word.replace("\\", "/") for word in program]
                   for program in state["programs"]["ssh"]):
            guard("GIT_SSH_COMMAND does not start a given ssh program")
        sys.exit(real_git(args).returncode)
    helpers, user = credential_settings(settings, address)
    asked = {"protocol": "https", "host": host} | ({} if user is None else {"username": user})
    if any(key.lower() == "http.proxy" and value for key, value in settings):
        fail("fatal: unable to access '%s/': Could not resolve proxy: proxy.invalid" % address, 128)
    login = next(iter(header_logins(settings, address)), None)
    if login:
        note("sent", host=host, login=login)
    if not login or outcome_for(login, repo) == "refused":
        login = https_login(helpers, asked)
    else:
        helpers = []
    if login is None:
        fail("fatal: could not read Username for 'https://%s': terminal prompts disabled" % host
             if ENGLISH else "fatal: impossibile leggere il nome utente", 128)
    note("sent", host=host, login=login)
    outcome = outcome_for(login, repo)
    if outcome == "hang":
        hang()
    if outcome in ("writes", "refused"):
        for helper in helpers:
            ask(helper, "store" if outcome == "writes" else "erase", asked | {"username": "someone", "password": login})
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


def gh_status(accounts):
    """The accounts as gh prints them. A login that gh cannot check makes the
    text form fail, and is named in it like the others."""
    if "--show-token" in args or "-t" in args:
        guard("gh auth status is asked for the tokens")
    as_json = "--json" in args
    if not accounts:
        sys.stderr.write("You are not logged into any GitHub hosts. To log in, run: gh auth login\n")
        if as_json:
            print('{"hosts":{}}')
        sys.exit(0 if as_json else 1)
    broken = state["gh_check_fails"]
    if as_json:
        print(json.dumps({"hosts": {state["hosts"][0]: [
            {"state": "error" if broken and number == 0 else "success", "active": number == 0,
             "host": state["hosts"][0], "login": name, "tokenSource": "keyring", "gitProtocol": "https"}
            for number, name in enumerate(accounts)]}}))
        sys.exit(0)
    lines = [state["hosts"][0]]
    for number, name in enumerate(accounts):
        failed = broken and number == 0
        lines += [("  X Failed to log in to %s account %s (keyring)" if failed
                   else "  \u2713 Logged in to %s account %s (keyring)") % (state["hosts"][0], name),
                  "  - Active account: " + ("false" if number else "true"),
                  "  - The token in keyring is invalid." if failed else "  - Token: gho_****************",
                  ""]
    (sys.stderr if broken else sys.stdout).buffer.write(("\n".join(lines) + "\n").encode())
    sys.exit(int(broken))


def gh():
    note("gh", args=args)
    if args[:2] not in (["auth", "token"], ["auth", "status"]):
        guard("gh %s is not a read of the accounts or a token" % " ".join(args[:2]))
    if state["gh_fails"]:
        if state["gh_fails"]["text"] == "hang":
            hang()
        fail(state["gh_fails"]["text"], 1)
    accounts = state["gh_accounts"]
    if args[1] == "status":
        gh_status(accounts)
    words = [part for word in args for part in word.split("=", 1)]
    user = [words[at + 1] for at, word in enumerate(words) if word in ("--user", "-u")]
    token = accounts.get(user[0]) if user else (
        os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or next(iter(accounts.values()), None))
    if token is None:
        fail("no oauth token found for %s" % state["hosts"][0] + (" account " + user[0] if user else ""), 1)
    if isinstance(token, dict):
        fail(token["says"], token["code"])
    print(token)


def public_part(key):
    import base64, hashlib

    return base64.b64encode(hashlib.sha256(key.encode()).digest()).decode()


def agent_keys(program):
    has_agent = program == "service" or os.environ.get("SSH_AUTH_SOCK")
    return state["agents"][program] if has_agent else []


def in_home(path):
    """`path` with the account's home folder for a leading `~`."""
    return state["home"] + path[1:] if path.startswith("~/") else path


def settings_agent(name):
    """The keys of the agent that ssh's settings name, when `name` is its name."""
    def plain(text):
        return in_home(text).replace("\\", "/").lower()

    named = state["ssh_settings"]
    return named["agent"] if named["agent"] and plain(name) == plain(named["socket"]) else []


def ssh_add(program):
    note("ssh-add", args=args, program=program)
    if args != ["-L"]:
        guard("ssh-add %s may change the agent" % " ".join(args))
    if state["ssh_add_says"]:
        fail(state["ssh_add_says"]["says"], state["ssh_add_says"]["code"])
    keys = settings_agent(os.environ.get("SSH_AUTH_SOCK", "")) or agent_keys(program)
    if not keys and program == "service":
        fail("Error connecting to agent: No such file or directory", 2)
    if not keys:
        print("The agent has no identities.")
        sys.exit(1)
    for key in keys:
        print("ssh-ed25519 %s a key of someone" % public_part(key))


def ssh(program):
    note("ssh", args=args, program=program)
    options, files, words, settings = {}, [], list(args), state["ssh_settings"]
    while words and words[0].startswith("-"):
        option = words.pop(0)
        if option == "-G":
            print("".join(["identityagent %s\n" % settings["socket"]] * bool(settings["agent"])
                          + ["identityfile %s\n" % name for name in settings["files"] or ["~/.ssh/id_rsa"]]), end="")
            sys.exit(0)
        if option[:2] in ("-o", "-i", "-F", "-p", "-l", "-E", "-S", "-J", "-b", "-c", "-m"):
            value = option[2:] or words.pop(0)
            if option[:2] == "-i":
                files.append(value)
            elif option[:2] == "-F":
                settings = {}
            elif option[:2] == "-o":
                key, value = re.fullmatch(r"(\w+)[ =]+(.*)", value).groups()
                if key.lower() == "identityfile":
                    files.append(value.strip('"'))
                else:
                    options.setdefault(key.lower(), re.sub(r"\\([\\\"'])", r"\1", value.strip('"')).lower())
    if options.get("batchmode") != "yes":
        note("prompt", text="ssh may ask for a passphrase or a host")
    folder = Path(state["home"]) / ".ssh"
    files += [in_home(name) for name in settings.get("files", [])]
    if not files:
        files = [str(folder / name) for name in ("id_rsa", "id_ed25519")]
    named, unlocked = set(), []
    for name in files:
        path = next((path for path in (Path(name), Path(name + ".pub")) if path.is_file()), None)
        if name.lower() == "none" or not path:
            continue
        lines = path.read_text(encoding="utf-8").split("\n")
        if "PRIVATE KEY-----" in lines[0]:
            named.add(public_part(lines[1]))
            unlocked += [lines[1]] if lines[2] != "passphrase" else []
        else:
            named.update(lines[0].split()[1:2])
    agent = settings.get("agent") or agent_keys(program)
    if "identityagent" in options:
        agent = settings_agent(options["identityagent"])
    if options.get("identitiesonly") == "yes":
        agent = [key for key in agent if public_part(key) in named]
    repo = shlex.split(words[1])[1].lstrip("/")
    for key in agent + unlocked:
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
    fail("git@%s: Permission denied (publickey)." % words[0].rpartition("@")[2], 255)


def beat():
    end = time.monotonic() + 100
    while time.monotonic() < end and not (log / "stop").exists():
        with open(log / "beat", "a") as handle:
            handle.write(".")
        time.sleep(0.05)


def shell_helper():
    print_answer(*helper_answer(args[0], args[1:], asked_on_input()))


{
    "git": git, "gh": gh, "beat": beat, "helper": shell_helper,
    "ssh-git": lambda: ssh("git"), "ssh-service": lambda: ssh("service"),
    "ssh-add-git": lambda: ssh_add("git"), "ssh-add-service": lambda: ssh_add("service"),
}[role]()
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


known = [state["programs"]["git"], state["programs"]["gh"], *state["programs"]["ssh"],
         *filter(None, state["programs"]["ssh-add"])]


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


def says(words, code):
    """What a program that holds logins says instead of giving one."""
    return {"says": words, "code": code}


def replies(outcome, line):
    """A login that a helper gives with one more line in its reply."""
    return {"gives": outcome, "line": line}


NAMES = ("first-account", "second_account", "third-account")
ABSENT = "not installed"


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
            word for kind in ("git", "gh", "ssh", "ssh-add")
            for entry in self.notes.get(kind, []) for word in entry["args"]
        ]
        matches = [LINE.match(line.rstrip("\r")) for line in out.split("\n")]
        self.sent = {(entry["host"], entry["login"]) for entry in self.notes.get("sent", [])}
        self.changed = sorted({(entry["helper"], entry["operation"]) for entry in self.notes.get("changed", [])})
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
    these. Where a program gives the login, `says(...)` is a failure of that
    program.

    `stored` is the login in Git Credential Manager, which the system settings
    name unless `manager_set` is False, and `manager_accounts` are the logins of
    its accounts. `helpers` are more settings, each (level, address, value,
    login). The level is "system", "global", or "compass" or "vault" for the
    settings of that repository. The value is a helper's name with its words,
    "!" for a shell command, "/" for the path of a program, "!inline" for a
    shell command that holds its login, or "" to clear the list. A helper whose
    login is ABSENT is set and not installed. Several logins are those of the
    accounts in NAMES. `installed` are helpers that no setting names.
    `credentials_file` writes the accounts of the helper `store` to its file.
    `user_name` is the one the settings give for the host. `headers` are
    http.extraHeader settings, each (level, address, login), and `caller` are
    settings the caller hands to git in its environment. `settings_fail` makes
    `git config` fail.

    `gh` is the login of gh's active account and `gh_others` those of the rest.
    `gh_fails` is what gh itself says instead of any answer, and
    `gh_check_fails` makes it report the active account as broken.

    `agent` and `service_agent` are one login or several, in the order the
    agent holds them. `ssh_add` is what ssh-add says instead, or a command that
    takes its place. ssh's own settings name the agent's first key with
    `settings_key`, a key file outside .ssh with `settings_file`, and an agent of
    their own, called `settings_socket`, with `settings_agent`.

    `busy` starts the check in a repository whose push hook refuses: "folder"
    from inside it, "hook" with the variables git gives a hook as well.
    """

    def __init__(self, base, name):
        self.folder, self.standin = base / name, base / "standin.pyc"
        self.home = self.folder / "home"
        (self.home / ".ssh").mkdir(parents=True)
        self.logins = {}
        self.secrets = []

    def login(self, outcome):
        if outcome is None or outcome == ABSENT:
            return None
        if isinstance(outcome, dict) and "says" in outcome:
            return outcome
        token = new_token()
        self.logins[token] = outcome
        self.secrets.append(token)
        return token

    def agent_logins(self, outcomes):
        several = outcomes if isinstance(outcomes, tuple) else (outcomes,)
        return [self.login(outcome) for outcome in several if outcome]

    def held(self, outcome, words=(), accounts=()):
        """A helper's entry in the state of the stand-ins."""
        lines = []
        if isinstance(outcome, tuple):
            outcome, accounts = None, outcome
        elif isinstance(outcome, dict) and "gives" in outcome:
            outcome, lines = outcome["gives"], [outcome["line"]]
        login = self.login(outcome)
        fails = login if isinstance(login, dict) else None
        return {"login": None if fails else login, "fails": fails, "words": list(words), "lines": lines,
                "accounts": {name: self.login(one) for name, one in zip(NAMES, accounts)}}

    def helper(self, value, outcome, held, started):
        """Make one helper of the account and return the value of its setting."""
        if value == "!inline":
            return "!f() { echo username=someone; echo password=%s; }; f" % self.login(outcome)
        if value == "!":
            held["shell"] = self.held(outcome)
            return "!" + " ".join(f"'{Path(word).as_posix()}'" for word in started) + " shell"
        if value == "/":
            program = self.folder / "my helpers" / "answer"
            if outcome != ABSENT:
                held["path"] = self.held(outcome)
                program.parent.mkdir()
                words = " ".join(f"'{Path(word).as_posix()}'" for word in started)
                program.write_text(f'#!/bin/sh\nexec {words} path "$@"\n', encoding="utf-8", newline="\n")
                program.chmod(0o755)
            return program.as_posix().replace(" ", "\\ ")
        if value and outcome != ABSENT:
            name, *words = value.split(" ")
            held[name] = self.held(outcome, words)
        return value

    def settings_files(self, settings):
        """A file per level, and one per place `git config` is read in."""
        folder = self.folder / "settings"
        folder.mkdir()
        levels = dict.fromkeys(("system", "global", "compass", "vault", "none"), "")
        for level, key, value in settings:
            section, _, rest = key.partition(".")
            scope, _, name = rest.rpartition(".")
            quoted = value.replace("\\", "\\\\").replace('"', '\\"')
            levels[level] += f"[{section}" + (f' "{scope}"' if scope else "") + f']\n\t{name} = "{quoted}"\n'
        account = levels["system"] + levels["global"]
        read_in = {f"read-in-{place}": account + levels[place] for place in ("compass", "vault", "none")}
        for name, words in (levels | read_in).items():
            (folder / name).write_text(words, encoding="utf-8", newline="\n")
        return str(folder)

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

    def run(self, empty_repository, *, stored="refused", helper_for="any", manager_set=True, manager_accounts=(),
            manager_list_fails=None, helpers=(), installed=None, credentials_file=False, user_name=None,
            headers=(), caller=(), settings_fail=False,
            gh="refused", gh_others=(), gh_fails=None, gh_check_fails=False,
            GH_TOKEN="refused", GITHUB_TOKEN=None, agent="refused", service_agent=None, agent_holds=None,
            ssh_add=None, settings_key=False, settings_file=None, settings_agent=None,
            settings_socket="~/agent dir/sock", keys=None,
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
        git_agent = [bodies[agent_holds]] if agent_holds else self.agent_logins(agent)
        ssh_settings = {"agent": self.agent_logins(settings_agent), "socket": settings_socket, "files": []}
        if settings_file:
            (self.home / "my keys").mkdir()
            text = f"{KEY_HEADER}\n{self.login(settings_file)}\nopen\n"
            (self.home / "my keys" / "deploy").write_text(text, encoding="utf-8")
            ssh_settings["files"] = ["~/my keys/deploy"]
        if settings_key:
            named = self.home / ".ssh" / "named_key"
            public = base64.b64encode(hashlib.sha256(git_agent[0].encode()).digest()).decode()
            named.with_suffix(".pub").write_text(f"ssh-ed25519 {public} named\n", encoding="utf-8")
            ssh_settings["files"] = [str(named)]
        state_path = self.folder / "state.json"

        def command(role):
            return [sys.executable, "-I", "-S", str(self.standin), role, str(state_path)]

        held = {"manager": self.held(stored, accounts=manager_accounts)} | {
            name: self.held(outcome) for name, outcome in (installed or {}).items()}
        settings = []
        if manager_set:
            scope = f"credential.https://{HOST}" if helper_for == "host" else "credential"
            settings.append(("system", f"{scope}.helper", "manager"))
        for level, address, value, outcome in helpers:
            settings.append((level, f"credential.{address}.helper" if address else "credential.helper",
                             self.helper(value, outcome, held, command("helper"))))
        for level, address, outcome in headers:
            login = base64.b64encode(f"x-access-token:{self.login(outcome)}".encode()).decode()
            settings.append((level, f"http.{address}.extraheader" if address else "http.extraheader",
                             f"AUTHORIZATION: basic {login}"))
        if credentials_file:
            lines = [f"https://{name}:{login}@{HOST}\n" for name, login in held["store"]["accounts"].items()]
            (self.home / ".git-credentials").write_text("".join(lines), encoding="utf-8")
        if user_name:
            settings.append(("global", f"credential.https://{HOST}.username", user_name))
        gh_accounts = {name: self.login(outcome) for name, outcome in zip(NAMES, (gh, *gh_others)) if outcome}
        second_ssh = ["service"] if service_agent or agent_holds else []
        given_hosts = [address.partition("//")[2].partition("/")[0].rpartition("@")[2].lower()
                       for _, address in remotes if "//" in address]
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
        if caller:
            environment["GIT_CONFIG_COUNT"] = str(len(caller))
        for number, (key, value) in enumerate(caller):
            environment |= {f"GIT_CONFIG_KEY_{number}": key, f"GIT_CONFIG_VALUE_{number}": value}
        environment |= self.busy_repository(busy) if busy else {}
        state = {
            "log": str(log), "temp": str(temp), "home": str(self.home), "folders": folders, "inspect": inspect,
            "hosts": list(dict.fromkeys([HOST, *given_hosts])),
            "real_git": shutil.which("git"), "sh": shutil.which("sh"),
            "real_home": {name: os.environ.get(name) for name in ("HOME", "USERPROFILE")},
            "helpers": held, "manager_list_fails": manager_list_fails, "settings_folder": self.settings_files(settings),
            "settings_fail": settings_fail,
            "account_settings": [[key, value] for level in ("system", "global")
                                 for place, key, value in settings if place == level],
            "own_folders": {os.path.normcase(os.path.abspath(folder)): name for name, folder in (
                ("compass", SCRIPT.parents[2]), ("vault", SCRIPT.parents[2] / ".compass"))},
            "gh_accounts": gh_accounts, "gh_fails": gh_fails, "gh_check_fails": gh_check_fails,
            "agents": {"git": git_agent, "service": self.agent_logins(service_agent)},
            "ssh_settings": ssh_settings, "ssh_add_says": ssh_add if isinstance(ssh_add, dict) else None,
            "addresses": addresses or {},
            "argv": [word for name, address in remotes for word in ("--remote", f"{name}={address}")] + list(options),
            "programs": {
                "git": command("git"), "gh": gh_program or command("gh"),
                "ssh": [command(f"ssh-{agent_of}") for agent_of in ["git", *second_ssh]],
                "ssh-add": [None if ssh_add == ABSENT else ssh_add if isinstance(ssh_add, list)
                            else command(f"ssh-add-{agent_of}") for agent_of in ["git", *second_ssh]],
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
    """Starts the scenarios of every selected test side by side, the ones that
    wait for a limit first. Tests that name the same scenario share its run."""
    base = tmp_path_factory.mktemp("push")
    (base / "standin.py").write_text(STANDIN, encoding="utf-8")
    py_compile.compile(str(base / "standin.py"), cfile=str(base / "standin.pyc"), doraise=True)
    empty = base / "empty.git"
    subprocess.run(["git", "init", "-q", "--bare", str(empty)], check=True, capture_output=True)
    selected = {item.originalname for item in request.session.items if item.path == Path(__file__)}
    started = {}
    with ThreadPoolExecutor(max_workers=max(4, min(32, os.cpu_count() or 4))) as pool:

        def start(row):
            key = repr(sorted(row.items()))
            if key not in started:
                started[key] = pool.submit(Account(base, str(len(started))).run, empty, **row)
            return started[key]

        yield {
            test: {name: start(row) for name, row in rows.items()}
            for test, rows in sorted(SCENARIOS.items(), key=lambda entry: "hangs" not in entry[0]) if test in selected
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
ONLY_STORED = NO_LOGIN | dict(stored="refused")


ONE_LOGIN = {
    "a helper for every host": (dict(stored="writes"), "stored-login"),
    "a helper set for this host": (dict(stored="writes", helper_for="host"), "stored-login"),
    "the gh login": (dict(gh="writes"), "gh-login"),
    "GH_TOKEN": (dict(GH_TOKEN="writes"), "env-token"),
    "GITHUB_TOKEN after a refused GH_TOKEN": (dict(GITHUB_TOKEN="writes"), "env-token"),
    "the agent of the first ssh": (dict(agent="writes"), "ssh-agent"),
    "the agent only the second ssh sees": (dict(service_agent="writes"), "ssh-agent"),
    "the agent only ssh's own settings name": (dict(settings_agent="writes"), "ssh-agent"),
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


HELPERS = {
    "behind one that answers first": dict(helpers=[("global", "", "corp", "writes")]),
    "with words of its own": dict(helpers=[("global", "", "corp --vault main", "writes")]),
    "a shell command": dict(helpers=[("global", "", "!", "writes")]),
    "a path with a space": dict(helpers=[("global", "", "/", "writes")]),
    "cleared by a later setting": dict(helpers=[
        ("system", "", "corp", "writes"), ("global", f"https://{HOST}", "", None),
        ("global", f"https://{HOST}", "agency", "refused")]),
    "set for another host": dict(helpers=[("global", "https://gist.github.com", "corp", "writes")]),
    "set in the repository": dict(helpers=[("compass", "", "corp", "writes")]),
    "set in the vault": dict(helpers=[("vault", "", "corp", "writes")]),
    "manager, in no setting": dict(stored="writes", manager_set=False),
} | {
    f"{name}, in no setting": dict(installed={name: "writes"})
    for name in ("wincred", "osxkeychain", "libsecret", "store", "cache")
} | {
    "one of the manager's accounts": dict(manager_accounts=("reader", "writes")),
    "a manager's account behind the user name in the settings": dict(
        manager_accounts=("refused", "writes"), user_name=NAMES[0]),
}


@scenarios({name: ONLY_STORED | row for name, row in HELPERS.items()})
def test_every_credential_helper_is_tried_alone(push_check):
    """Adversarial where: git stops at the first helper that answers, so a
    refused login there hides one that may push, or a helper that git would not
    use for this host is left out although any program can start it."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed", stored_login="open"), 1) for name in ran}


@scenarios({name: NO_LOGIN | row for name, row in {
    "the settings give the name of no account": dict(
        helpers=[("global", "", "corp", ("writes",))], user_name="nobody"),
    "the settings give the name of the second account": dict(
        helpers=[("global", "", "corp", ("refused", "writes"))], user_name=NAMES[1]),
    "the manager lists the second account of another store": dict(
        manager_accounts=("refused", "refused"), installed={"wincred": ("refused", "writes")}),
    "the credentials file holds a second account": dict(
        installed={"store": ("refused", "writes")}, credentials_file=True),
}.items()})
def test_a_user_name_hides_no_account_of_a_helper(push_check):
    """Adversarial where: git asks a helper for the user name in the settings
    only, or a store gives the first of its accounts, so another account that
    may push stays unseen."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed", stored_login="open"), 1) for name in ran}


HEADERS = {
    "for the host": ([("global", f"https://{HOST}/", "writes")], "open"),
    "for every host": ([("global", "", "writes")], "open"),
    "in the settings of the repository": ([("compass", f"https://{HOST}/", "writes")], "open"),
    "behind one that git prefers": (
        [("global", "", "writes"), ("global", f"https://{HOST}/", "reader")], "open"),
    "for another host": ([("global", "https://gist.github.com/", "writes")], "closed"),
}


@scenarios({name: dict(agent=None, keys={}, headers=headers) for name, (headers, _) in HEADERS.items()})
def test_a_header_in_the_settings_is_a_stored_login_and_no_part_of_another_try(push_check):
    """Adversarial where: git sends the header with every push, so a refused
    token of gh or of the environment reads as open, or the login in the header
    is not looked for at all."""
    ran = push_check()
    assert {name: result.states for name, result in ran.items()} == {
        name: every("closed", stored_login=state) for name, (_, state) in HEADERS.items()}


@scenarios({"a proxy that is not there": NO_LOGIN | dict(
    stored="writes", gh="writes", GH_TOKEN="writes", caller=[("http.proxy", "http://proxy.invalid")])})
def test_settings_the_caller_hands_to_git_reach_no_try(push_check):
    """Adversarial where: the check is started by a git command, and that
    command's own settings lead the tries to another place."""
    ran = push_check()
    assert {name: result.states for name, result in ran.items()} == {
        name: every("open", ssh_agent="closed", ssh_key_file="closed") for name in ran}


REPLIES = {
    "another host": (f"host={OTHER_HOST}", "unknown"),
    "another host in an address": (f"url=https://{OTHER_HOST}/", "unknown"),
    "a host that starts like it": (f"host={HOST}.{OTHER_HOST}", "unknown"),
    "the host in capitals": ("host=GitHub.com", "open"),
}


@scenarios({name: NO_LOGIN | dict(helpers=[("global", "", "corp", replies("writes", line))])
            for name, (line, _) in REPLIES.items()})
def test_a_login_that_a_helper_gives_for_another_host_is_not_sent(push_check):
    """Adversarial where: a helper answers every question with the login of its
    own host, and the check hands that login to github.com."""
    ran = push_check()
    assert {name: (result.states, len(result.sent)) for name, result in ran.items()} == {
        name: (every("closed", stored_login=state), int(state == "open")) for name, (_, state) in REPLIES.items()}


SSH_SETTINGS = {
    "the second key of an agent": (dict(settings_agent=("reader", "writes")), "ssh-agent"),
    "a key file outside the usual folder": (dict(settings_file="writes"), "ssh-key-file"),
}


@scenarios({name: NO_LOGIN | row for name, (row, _) in SSH_SETTINGS.items()})
def test_a_key_that_only_the_settings_of_ssh_lead_to_is_tried(push_check):
    """Adversarial where: ssh-add asks the usual agent and the check reads the
    usual folder, so a key that ssh finds through its settings stays unseen."""
    ran = push_check()
    assert {name: ran[name].states[way] for name, (_, way) in SSH_SETTINGS.items()} == {name: "open" for name in ran}


@scenarios({"the second key": NO_LOGIN | dict(
    settings_agent=("reader", "writes"), settings_socket=r"\\.\pipe\agent")})
def test_a_key_in_an_agent_with_the_name_of_a_windows_pipe_is_tried(push_check):
    """Adversarial where: ssh reads the two backslashes that start the name of
    a pipe as one, finds no agent there, and the way reads closed."""
    ran = push_check()
    assert {name: result.states["ssh-agent"] for name, result in ran.items()} == {name: "open" for name in ran}


@scenarios({
    "the active account may only read": NO_LOGIN | dict(gh="reader", gh_others=("writes",)),
    "the last of three": NO_LOGIN | dict(gh="refused", gh_others=("refused", "writes")),
    "gh cannot check the active account": NO_LOGIN | dict(gh="refused", gh_others=("writes",), gh_check_fails=True),
})
def test_every_account_gh_holds_is_tried(push_check):
    """Adversarial where: `gh auth token` gives the active account only, or the
    exit code 1 of `gh auth status` for one broken account drops the others."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed", gh_login="open"), 1) for name in ran}


@scenarios({
    "behind a key that may only read": NO_LOGIN | dict(agent=("reader", "writes")),
    "the last of three in the second agent": NO_LOGIN | dict(service_agent=("refused", "reader", "writes")),
    "behind the key ssh's settings name": NO_LOGIN | dict(agent=("reader", "writes"), settings_key=True),
})
def test_every_key_an_agent_holds_is_tried_alone(push_check):
    """Adversarial where: the host answers for the first key it knows, so a key
    that may only read hides the next one that may push."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed", ssh_agent="open"), 1) for name in ran}


def at_host(host):
    return ("compass", f"https://{host}/{REPO}")


TOKEN_HOSTS = {
    "github.com in capitals": (dict(GH_TOKEN="writes"), ["GitHub.com"], ["open"]),
    "another host": (dict(GH_TOKEN="writes", GITHUB_TOKEN="writes"), [OTHER_HOST], ["unknown"]),
    "a host that starts like it": (dict(GITHUB_TOKEN="writes"), [f"github.com.{OTHER_HOST}"], ["unknown"]),
    "a host that ends like it": (dict(GH_TOKEN="writes"), ["push-test-github.com"], ["unknown"]),
    "another host after github.com": (dict(GH_TOKEN="writes"), [HOST, OTHER_HOST], ["open", "unknown"]),
    "another host and no token": (dict(), [OTHER_HOST], ["closed"]),
}


@scenarios({name: NO_LOGIN | row | dict(remotes=tuple(map(at_host, hosts)))
            for name, (row, hosts, _) in TOKEN_HOSTS.items()})
def test_a_token_from_the_environment_is_sent_to_github_and_nowhere_else(push_check):
    """Adversarial where: the check itself hands a GitHub token to the host of
    a --remote, or a host whose name only looks like github.com."""
    ran = push_check()
    seen = {name: [state for _, way, state in result.lines if way == "env-token"] for name, result in ran.items()}
    assert seen == {name: states for name, (_, _, states) in TOKEN_HOSTS.items()}
    reached = {name: sorted({host.lower() for host, _ in result.sent}) for name, result in ran.items()}
    assert reached == {name: [HOST] if "open" in states else [] for name, (_, _, states) in TOKEN_HOSTS.items()}


@scenarios({
    "logins the host refuses": ONLY_STORED | dict(
        helpers=[("global", "", "corp", "refused"), ("global", "", "!", "refused")], installed={"wincred": "refused"}),
    "logins the host takes": ONLY_STORED | dict(
        stored="writes", helpers=[("global", "", "corp", "writes"), ("global", "", "/", "writes")],
        installed={"store": "writes"}),
})
def test_no_try_changes_what_a_credential_helper_holds(push_check):
    """Adversarial where: git tells a helper to erase the login the host has
    just refused, so the check deletes logins of the account."""
    ran = push_check()
    assert {name: result.states["stored-login"] for name, result in ran.items()} == {
        "logins the host refuses": "closed", "logins the host takes": "open"}
    assert {name: result.changed for name, result in ran.items()} == {name: [] for name in ran}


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
    "helpers that run and hold no login": NO_LOGIN | dict(
        helpers=[("global", "", "corp", None), ("global", "", "!", says("", 1))]),
    "no ssh agent runs": NO_LOGIN | dict(
        ssh_add=says("Could not open a connection to your authentication agent.", 2)),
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
        stored=text(NO_ANSWER + "Could not resolve host: github.com"),
        gh=text(NO_ANSWER + "Received HTTP code 403 from proxy after CONNECT"),
        GH_TOKEN=text(NO_ANSWER + "The requested URL returned error: 500"),
        agent=text("ssh: connect to host github.com port 22: Connection timed out"),
        keys={"id_rsa": (text("ssh: connect to host github.com port 22: Permission denied"), "open")}),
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


def one_helper(value, outcome):
    return ONLY_STORED | dict(helpers=[("global", "", value, outcome)])


DENIED = f"\ngit@{HOST}: Permission denied (publickey)."
NOT_SIGNED = text('sign_and_send_pubkey: signing failed for ED25519 "a" from agent: agent refused operation' + DENIED)
NOT_LOADED = text('Load key "id_rsa": error in libcrypto' + DENIED)
SOURCE_FAILS = {
    "gh cannot read its settings": (
        NO_LOGIN | dict(gh_fails=text("failed to read configuration: permission denied")), "gh-login"),
    "gh is not there": (NO_LOGIN | dict(gh_program=["no-such-program-gh"]), "gh-login"),
    "gh cannot give the token of one account": (
        NO_LOGIN | dict(gh="refused", gh_others=(says("the keyring is locked", 1),)), "gh-login"),
    "gh lists an account and finds no token for it": (
        NO_LOGIN | dict(gh="refused", gh_others=(says(f"no oauth token found for {HOST} account {NAMES[1]}", 1),)),
        "gh-login"),
    "git cannot read its settings": (NO_LOGIN | dict(settings_fail=True), "stored-login"),
    "git has no command for a helper": (one_helper("corp", ABSENT), "stored-login"),
    "the file of a helper is not there": (one_helper("/", ABSENT), "stored-login"),
    "a helper crashes without a word": (one_helper("corp", says("", 3)), "stored-login"),
    "a shell helper crashes without a word": (one_helper("!", says("", 139)), "stored-login"),
    "a helper crashes with exit code 1": (one_helper("corp", says("the store is broken", 1)), "stored-login"),
    "the manager cannot list its accounts": (
        NO_LOGIN | dict(manager_list_fails=says("fatal: the store is broken", 1)), "stored-login"),
    "ssh-add loses the agent": (
        NO_LOGIN | dict(ssh_add=says("error fetching identities: communication with agent failed", 1)), "ssh-agent"),
    "ssh-add cannot start": (NO_LOGIN | dict(ssh_add=["no-such-program-ssh-add"]), "ssh-agent"),
    "an ssh program has no ssh-add": (NO_LOGIN | dict(ssh_add=ABSENT), "ssh-agent"),
    "the agent does not sign": (NO_LOGIN | dict(agent=NOT_SIGNED), "ssh-agent"),
    "ssh cannot read a key file": (NO_LOGIN | dict(keys={"id_rsa": (NOT_LOADED, "open")}), "ssh-key-file"),
}


@scenarios({name: scenario for name, (scenario, _) in SOURCE_FAILS.items()})
def test_a_login_source_that_fails_is_not_a_source_without_a_login(push_check):
    """Adversarial where: a program that holds logins is missing, crashes or
    cannot read its settings, and the empty answer is taken for "no login"."""
    ran = push_check()
    seen = {name: (result.states, result.code) for name, result in ran.items()}
    assert seen == {name: (every("closed") | {way: "unknown"}, 1) for name, (_, way) in SOURCE_FAILS.items()}


SSH_LOST = text("ssh: connect to host github.com port 22: Connection timed out")
SEVERAL_KEYS = {
    "open then refused": ({"a": ("writes", "open"), "b": ("refused", "open")}, "open"),
    "open then unknown": ({"a": ("writes", "open"), "b": (SSH_LOST, "open")}, "open"),
    "unknown then open": ({"a": (SSH_LOST, "open"), "b": ("writes", "open")}, "open"),
    "unknown then refused": ({"a": (SSH_LOST, "open"), "b": ("refused", "open")}, "unknown"),
    "refused then unknown": ({"a": ("refused", "open"), "b": (SSH_LOST, "open")}, "unknown"),
}


@scenarios({name: NO_LOGIN | dict(keys=keys) for name, (keys, _) in SEVERAL_KEYS.items()})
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
NO_HELPER = text("sh: helper: command not found\n" + NO_ANSWER + "Could not resolve host: github.com")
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


HTTPS_LOST = text("fatal: unable to access '{url}/': Could not resolve host: github.com")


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


ECHO = text("fatal: unable to access 'https://x-access-token:{login}@github.com/': bad header {login}")
GH_LEAK = new_token()


@scenarios({
    "every login writes": ALL_WRITE,
    "every login is refused": dict(),
    "every failure repeats the login": dict(
        stored=ECHO, gh=ECHO, GH_TOKEN=ECHO, agent=ECHO, keys={"id_rsa": (ECHO, "open")}),
    "gh repeats the login": dict(gh_fails=text(f"failed to use {GH_LEAK}")),
    "a helper's setting holds the login": ONLY_STORED | dict(helpers=[("global", "", "!inline", "writes")]),
    "a header's setting holds the login": NO_LOGIN | dict(headers=[("global", "", "writes")]),
})
def test_no_part_of_a_login_is_printed_or_put_on_a_command_line(push_check):
    """Adversarial where: git, ssh or gh repeats the login in its failure and
    the reason passes it on, or the login travels as an argument that every
    process of the account can read, alone or in the setting of a helper."""
    ran = push_check()
    ran["gh repeats the login"].secrets.append(GH_LEAK)
    assert ran["every login writes"].states == every("open")
    assert ran["every failure repeats the login"].states == every("unknown")
    for setting in ("a helper's", "a header's"):
        assert ran[f"{setting} setting holds the login"].states == every("closed", stored_login="open")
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
    "stored-login": dict(stored="hang", options=("--limit", "6")),
    "gh-login": dict(gh_fails=text("hang"), options=("--limit", "6")),
    "ssh-agent": dict(agent="hang", options=("--limit", "6")),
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
