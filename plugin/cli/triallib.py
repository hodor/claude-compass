"""The run folders of a token trial: a git worktree of a project that holds
Compass or has it taken out, and what one run in it did.

`prepare` makes the folder from a start commit, copies in the project's own
Claude Code files, puts Compass in or takes it out, and commits that state as
the run's base. A person then works in the folder with Claude Code. `finish`
reads the tokens of the folder's sessions, saves the run's changes as a patch,
runs the test command, keeps the result as `<name>.result.json` beside the
patch and removes the folder. `discard` saves the patch and removes the
folder, and `remove` tries again for a folder that was in use.

A run folder lies outside every checkout of the project, because Claude Code
reads every `CLAUDE.md` in the folders above its own, and its path is at most
`MAX_RUN_FOLDER` bytes, because git cannot make a worktree under a longer one.
Writes and removals stay inside it: a link on the way to a file is replaced by
a copy of what it points at. A refusal raises `TrialRunError` and leaves the
project as it was.

While a run folder exists, a file in `<Compass home>/trial-worktrees/` names
its project, so the worktree entry of a folder deleted by hand is pruned.
"""

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import time
from pathlib import Path
from typing import Any, Collection, Dict, List, Optional, Union

import proctree
import sessionslib
from commands import test_checkpoint
from compassapi import parts, tokens

ARMS = ("with", "without")
QUIET_SECONDS = 10
RESULT_SUFFIX = ".result.json"
MAX_RUN_FOLDER = 200
_LONGEST_NAME = len("t99-without-1-a99")

_MARKER = "compass-trial.json"
_PROJECT_NOTES = "trial-worktrees"
_INDEX = "compass-trial-index"
_OWN_DIRS = ("skills", "agents", "commands")
_TOOL_DIRS = ("cli", "obsidian", "vscode")
_IDENTITY = ("-c", "user.name=Compass trial",
             "-c", "user.email=trial@compass.invalid",
             "-c", "core.hooksPath=" + os.devnull)
_NO_VAULT = (".", ":(exclude).compass")
_DIFF_FLAGS = ("--binary", "--no-renames", "--no-ext-diff", "--no-textconv",
               "--no-color", "--src-prefix=a/", "--dst-prefix=b/")
_REPOSITORY_VARIABLES = ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                         "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY",
                         "GIT_NAMESPACE")
_IDENTITY_VARIABLES = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL",
                       "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_REMOVE_TRIES = 3
_BOM = b"\xef\xbb\xbf"
_HEADING = re.compile(rb"^#{1,2}(?:[ \t]|$)")
_COMPASS_HEADING = re.compile(rb"^##[ \t]+Compass[ \t]*#*[ \t]*$")
_FENCE = re.compile(rb"^ {0,3}(`{3,}|~{3,})")
_COMPASS_COMMAND = re.compile(r"cli[/\\]+compass(?![\w-])")
_COMMIT_LINE = re.compile(r"^\s*commit:\s*(\S*)", re.MULTILINE)


class TrialRunError(Exception):
    """A run folder cannot be prepared, read or saved."""


# ----- git

def _environment(drop: Collection[str]) -> Dict[str, str]:
    return {key: value for key, value in os.environ.items() if key not in drop}


def _git(cwd: Union[str, Path], *args: str, stdin: Optional[bytes] = None,
         index: Optional[Path] = None) -> "subprocess.CompletedProcess[bytes]":
    env = _environment(_REPOSITORY_VARIABLES + _IDENTITY_VARIABLES)
    if index is not None:
        env["GIT_INDEX_FILE"] = str(index)
    feed = {"input": stdin} if stdin is not None \
        else {"stdin": subprocess.DEVNULL}  # type: Dict[str, Any]
    try:
        return subprocess.run(
            ["git", "-C", str(cwd), *args], capture_output=True, env=env,
            creationflags=_NO_WINDOW, **feed)
    except OSError as exc:
        raise TrialRunError("git cannot run in %s: %s" % (cwd, exc))


def _output(cwd: Union[str, Path], *args: str, stdin: Optional[bytes] = None,
            index: Optional[Path] = None) -> bytes:
    """The output of a git command that must succeed."""
    done = _git(cwd, *args, stdin=stdin, index=index)
    if done.returncode != 0:
        raise TrialRunError("git failed in %s: %s" % (cwd, _message(done)))
    return done.stdout


def _message(done: "subprocess.CompletedProcess[bytes]") -> str:
    return done.stderr.decode("utf-8", errors="replace").strip()


def _line(cwd: Union[str, Path], *args: str) -> str:
    return _output(cwd, *args).decode("utf-8", errors="replace").strip()


def _main_checkout(project: Union[str, Path]) -> Path:
    done = _git(project, "rev-parse", "--show-toplevel")
    if done.returncode != 0:
        raise TrialRunError("%s is not a git repository" % project)
    top = done.stdout.decode("utf-8", errors="replace").strip()
    return sessionslib.main_checkout(Path(top)).resolve()


def _checkouts(main: Path) -> List[Path]:
    """The main checkout and every linked worktree of the repository."""
    listed = _output(main, "worktree", "list", "--porcelain")
    linked = [
        Path(line[len("worktree "):]).resolve()
        for line in listed.decode("utf-8", errors="replace").split("\n")
        if line.startswith("worktree ")]
    return list(dict.fromkeys([main] + linked))


def resolve_start(project: Union[str, Path], rev: str) -> str:
    """The full id of the commit `rev` names in the main checkout of the
    repository holding `project`."""
    main = _main_checkout(project)
    if not rev or rev.startswith("-"):
        raise TrialRunError("%r is not a revision" % rev)
    done = _git(main, "rev-parse", "--verify", "--quiet", rev + "^{commit}")
    if done.returncode != 0:
        raise TrialRunError("no commit %s in %s" % (rev, main))
    return done.stdout.decode("ascii").strip()


# ----- links, copies and removals

def _is_link(path: Union[str, Path]) -> bool:
    """Whether `path` is a symbolic link or a Windows junction. A trailing
    separator is dropped first, because on POSIX `readlink` of `link/` reads
    the folder the link points at and fails."""
    text = os.fspath(path)
    text = text.rstrip("/" + os.sep) or text
    try:
        os.readlink(text)
    except (OSError, ValueError):
        return False
    return True


def _unlink(path: Union[str, Path]) -> None:
    """Remove a link and leave what it points at."""
    try:
        os.unlink(path)
    except OSError:
        os.rmdir(path)


def _own(folder: Path, relative: str) -> Path:
    """The path `folder/relative`, each link on the way replaced by a copy of
    what it points at, so a write or a removal there stays inside `folder`."""
    path = folder
    for part in Path(relative).parts:
        path = path / part
        if not _is_link(path):
            continue
        if os.path.isdir(path):
            source = os.path.realpath(path)
            _unlink(path)
            shutil.copytree(source, path)
        elif os.path.isfile(path):
            content = path.read_bytes()
            _unlink(path)
            path.write_bytes(content)
        else:
            _unlink(path)
    return path


def _make_writable(function: Any, path: str, _info: Any) -> None:
    os.chmod(path, os.stat(path).st_mode | stat.S_IWRITE)
    function(path)


def _delete(path: Path) -> None:
    """Remove a file, a folder or a link; a link's target stays."""
    if _is_link(path):
        _unlink(path)
    elif path.is_dir():
        shutil.rmtree(path, onerror=_make_writable)
    elif os.path.lexists(path):
        path.unlink()


def _copy_missing(source: Path, target: Path, skip: Collection[str] = (),
                  repositories: bool = False) -> None:
    """Copy every file of `source` that `target` lacks, links followed. The
    top folders named in `skip` and every `.git` file stay behind; `.git`
    folders are copied only with `repositories`."""
    walked = {}  # type: Dict[str, List[Path]]
    for root, folders, files in os.walk(source, followlinks=True):
        relative = Path(root).relative_to(source)
        destination = target / relative
        if relative.parts and (_is_link(destination)
                               or destination.is_file()):
            folders[:] = []
            continue
        chain = walked.get(root, []) + [Path(os.path.realpath(root))]
        kept = []
        for name in folders:
            if not relative.parts and name in skip:
                continue
            if name == ".git" and not repositories:
                continue
            child = os.path.join(root, name)
            if _is_link(child):
                pointed = Path(os.path.realpath(child))
                if any(pointed == each or pointed in each.parents
                       for each in chain):
                    continue
            kept.append(name)
            walked[os.path.join(root, name)] = chain
        folders[:] = kept
        for name in files:
            found = os.path.join(root, name)
            copy = destination / name
            if name == ".git" or os.path.lexists(copy) \
                    or not os.path.isfile(found):
                continue
            destination.mkdir(parents=True, exist_ok=True)
            shutil.copy2(found, copy)


# ----- session files

def _normalized(path: Union[str, Path]) -> str:
    return os.path.normcase(os.path.normpath(str(path)))


def _session_folder(folder: Path) -> Path:
    """The Claude Code session folder of the run folder: the one named after
    its path, or, when that does not exist (Claude Code shortens a long name),
    the one whose sessions record it as their `cwd`."""
    resolved = folder.resolve()
    named = sessionslib.transcripts_dir(resolved)
    if os.path.isdir(named):
        return named
    wanted = _normalized(resolved)
    try:
        candidates = sorted(
            path for path in (sessionslib.config_dir() / "projects").iterdir()
            if path.is_dir())
    except OSError:
        return named
    for candidate in candidates:
        cwd = sessionslib.first_cwd(candidate)
        if cwd is not None and _normalized(cwd) == wanted:
            return candidate
    return named


def _files(folder: Path, pattern: str) -> List[Path]:
    return [path for path in folder.rglob(pattern) if path.is_file()]


# ----- the run folder and its worktree entry

def _check_length(folder: Path, arm: str) -> None:
    """Refuse a run folder whose path is too long for git. The length counted
    is that of the longest run name beside it, a run without Compass, so every
    run of a trial gets the same answer, before the first one starts."""
    longer = max(len(each) for each in ARMS) - len(arm)
    name = max(len(os.fsencode(folder.name)) + longer, _LONGEST_NAME)
    if len(os.fsencode(str(folder.parent))) + 1 + name > MAX_RUN_FOLDER:
        raise TrialRunError(
            "the run folder %s is too long for git: at most %d bytes with the "
            "longest run name, that of a run without Compass; set COMPASS_HOME "
            "to a shorter path" % (folder, MAX_RUN_FOLDER))


def _project_note(folder: Path) -> Path:
    """The file naming the project a run folder is a worktree of. It lies in
    Compass home, so it outlasts a run folder deleted by hand."""
    digest = hashlib.sha256(_normalized(folder).encode(
        "utf-8", "surrogatepass")).hexdigest()[:24]
    return sessionslib.compass_home() / _PROJECT_NOTES / digest


def _note_project(folder: Path, main: Path) -> None:
    note = _project_note(folder)
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_bytes(os.fsencode(str(main)))


def prune_worktree(project: Union[str, Path], folder: Union[str, Path]) -> bool:
    """Unlock the project's worktree entry of the run folder `folder` and prune
    its entries of folders that are gone. A `git worktree add` that was killed
    leaves its entry locked, and prune passes over a locked entry. Returns
    whether git pruned."""
    _git(project, "worktree", "unlock", str(Path(folder).resolve()))
    return _git(project, "worktree", "prune").returncode == 0


def _prune_entry(folder: Path) -> None:
    """Prune the project's worktree entry of a run folder that is gone, then
    remove the file naming the project. The file stays when git fails."""
    note = _project_note(folder)
    try:
        main = os.fsdecode(note.read_bytes())
        if prune_worktree(main, folder):
            note.unlink()
    except (OSError, UnicodeError, TrialRunError):
        pass  # no note, or one a later removal reads again


# ----- the prepared state

def _read_settings(path: Path) -> Dict[str, Any]:
    """The object of a Claude Code settings file; {} when there is none."""
    if not path.is_file():
        return {}
    try:
        found = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise TrialRunError("cannot read %s: %s" % (path, exc))
    if not isinstance(found, dict):
        raise TrialRunError("%s does not hold a JSON object" % path)
    return found


def _write_settings(path: Path, settings: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(settings, indent=2, ensure_ascii=False) + "\n"
    path.write_bytes(text.encode("utf-8"))


def _compass_plugins(path: Path) -> List[str]:
    """The `compass@...` plugins a settings file turns on."""
    try:
        enabled = _read_settings(path).get("enabledPlugins")
    except TrialRunError:
        return []
    if not isinstance(enabled, dict):
        return []
    return [key for key, on in enabled.items()
            if key.startswith("compass@") and on is True]


def _runs_compass(hook: Any) -> bool:
    command = hook.get("command") if isinstance(hook, dict) else None
    return isinstance(command, str) and bool(_COMPASS_COMMAND.search(command))


def _strip_hooks(settings: Dict[str, Any]) -> bool:
    """Take every hook that runs Compass's CLI out of `settings`; a group or
    event left empty goes with it. Returns whether anything went."""
    events = settings.get("hooks")
    if not isinstance(events, dict):
        return False
    changed = False
    for event, groups in list(events.items()):
        if not isinstance(groups, list):
            continue
        kept = []
        for group in groups:
            hooks = group.get("hooks") if isinstance(group, dict) else None
            if isinstance(hooks, list):
                others = [hook for hook in hooks if not _runs_compass(hook)]
                if len(others) != len(hooks):
                    changed = True
                    if not others:
                        continue
                    group = dict(group, hooks=others)
            kept.append(group)
        if kept:
            events[event] = kept
        elif groups:
            del events[event]
    return changed


def _strip_section(content: bytes) -> bytes:
    """`CLAUDE.md` without its `## Compass` section, which ends at the next
    heading of level 1 or 2 outside a code fence. Every other byte stays."""
    kept = []
    inside = False
    fence = b""
    for number, line in enumerate(content.splitlines(keepends=True)):
        text = line.rstrip(b"\r\n")
        if number == 0 and text.startswith(_BOM):
            text = text[len(_BOM):]
        marker = _FENCE.match(text)
        if not fence:
            if _HEADING.match(text):
                inside = bool(_COMPASS_HEADING.match(text))
            if marker:
                fence = marker.group(1)
        elif (marker and marker.group(1).startswith(fence)
              and not text[marker.end():].strip()):
            fence = b""
        if not inside:
            kept.append(line)
    return b"".join(kept)


def _take_out_compass(main: Path, folder: Path) -> None:
    listed = parts.load_manifest()
    claude = folder / ".claude"
    _delete(folder / ".compass")
    _own(folder, ".claude/rules")
    _own(folder, ".claude/hooks")
    shipped = (
        [claude / "skills" / name for name in listed["skills"]]
        + [claude / "agents" / (name + ".md") for name in listed["agents"]]
        + [claude / "rules" / name for name in listed["rules"]]
        + [claude / "commands" / name for name in listed["slash_commands"]]
        + [claude / name for name in _TOOL_DIRS]
        + [claude / "hooks" / "hooks.json"])
    for path in shipped:
        _delete(path)

    plugins = set(_compass_plugins(sessionslib.config_dir() / "settings.json"))
    for name in ("settings.json", "settings.local.json"):
        plugins.update(_compass_plugins(main / ".claude" / name))
        path = _own(folder, ".claude/" + name)
        plugins.update(_compass_plugins(path))
        settings = _read_settings(path)
        if _strip_hooks(settings):
            _write_settings(path, settings)
    if plugins:
        local = claude / "settings.local.json"
        settings = _read_settings(local)
        enabled = settings.get("enabledPlugins")
        enabled = dict(enabled) if isinstance(enabled, dict) else {}
        enabled.update({key: False for key in plugins})
        settings["enabledPlugins"] = enabled
        _write_settings(local, settings)

    if (folder / "CLAUDE.md").is_file():
        instructions = _own(folder, "CLAUDE.md")
        content = instructions.read_bytes()
        stripped = _strip_section(content)
        if stripped != content:
            instructions.write_bytes(stripped)


def _fill(main: Path, folder: Path, arm: str) -> None:
    claude = _own(folder, ".claude")
    _copy_missing(main / ".claude", claude, skip=("worktrees",))
    for name in _OWN_DIRS:
        _own(folder, ".claude/" + name).mkdir(parents=True, exist_ok=True)

    # Auto memory is shared by every worktree of a repository, and a local
    # setting outranks the project's.
    shared = _own(folder, ".claude/settings.json")
    settings = _read_settings(shared)
    settings["autoMemoryEnabled"] = False
    _write_settings(shared, settings)
    local = _own(folder, ".claude/settings.local.json")
    settings = _read_settings(local)
    if "autoMemoryEnabled" in settings:
        settings["autoMemoryEnabled"] = False
        _write_settings(local, settings)

    if arm == "without":
        _take_out_compass(main, folder)
        return
    vault = folder / ".compass"
    if _is_link(vault):
        _unlink(vault)
    if not vault.is_dir() or not any(vault.iterdir()):
        _copy_missing(main / ".compass", vault, skip=("tmp",),
                      repositories=True)


def _installed_commit(folder: Path) -> Optional[str]:
    """The `commit:` of the Compass install recorded in the folder's vault."""
    try:
        text = (folder / ".compass" / "meta" / "plugin.yaml").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        return None
    found = _COMMIT_LINE.search(text)
    return found.group(1) if found else None


def _marker(folder: Path) -> Path:
    """The record `prepare` keeps in the worktree's own git dir, where the run
    does not see it and the removal of the worktree takes it along."""
    return Path(_line(folder, "rev-parse", "--absolute-git-dir")) / _MARKER


def prepare(project: Union[str, Path], folder: Union[str, Path], start: str,
            arm: str) -> str:
    """Make `folder` a detached worktree of the project at `start`, with
    Compass in it (`arm` of `with`) or taken out (`without`), commit that state
    and return the commit's id, the base of the run."""
    if arm not in ARMS:
        raise TrialRunError("the arm is %s, not %r" % (" or ".join(ARMS), arm))
    _check_length(Path(folder).resolve(), arm)
    main = _main_checkout(project)
    if os.path.lexists(folder):
        raise TrialRunError("the run folder %s already exists" % folder)
    folder = Path(folder).resolve()
    for checkout in _checkouts(main):
        if folder == checkout or checkout in folder.parents:
            raise TrialRunError(
                "the run folder %s is inside the project at %s"
                % (folder, checkout))
    if _files(_session_folder(folder), "*"):
        raise TrialRunError(
            "Claude Code already holds session files for %s" % folder)
    commit = resolve_start(main, start)

    try:
        folder.parent.mkdir(parents=True, exist_ok=True)
        _note_project(folder, main)
        _output(main, "worktree", "add", "--detach", str(folder), commit)
        _fill(main, folder, arm)
        _output(folder, "-c", "core.safecrlf=false", "add", "-A")
        _output(folder, *_IDENTITY, "commit", "--allow-empty", "--no-verify",
                "--no-gpg-sign", "-m",
                "Prepare a trial run %s Compass" % arm)
        _marker(folder).write_text(
            json.dumps({"installed": _installed_commit(folder)}),
            encoding="utf-8")
        return _line(folder, "rev-parse", "HEAD")
    except BaseException as exc:
        try:
            remove(folder)
        except (OSError, TrialRunError):
            pass  # the failure that stopped the preparation is the one raised
        if isinstance(exc, (OSError, shutil.Error)):
            raise TrialRunError(
                "the run folder %s cannot be prepared: %s" % (folder, exc))
        raise


# ----- the end of a run

def _save_patch(folder: Path, base: str, out_dir: Path, name: str) -> str:
    """Write the run's changes against `base`, new files included and the
    vault left out, as `<name>.patch`. The run's own index stays as it is."""
    if not (folder / ".git").is_file():
        raise TrialRunError("%s is not a run folder" % folder)
    gitdir = Path(_line(folder, "rev-parse", "--absolute-git-dir"))
    index = gitdir / _INDEX
    try:
        shutil.copy2(gitdir / "index", index)
        keep = ("-c", "core.safecrlf=false")
        _output(folder, *keep, "add", "-u", index=index)
        listed = _output(folder, "ls-files", "-z", "--others",
                         "--exclude-standard", "--", *_NO_VAULT, index=index)
        new = []  # type: List[bytes]
        for entry in listed.split(b"\0"):
            if not entry.endswith(b"/"):
                new.append(entry)
                continue
            # A repository made inside the run is listed as one folder.
            for root, folders, files in os.walk(
                    folder / os.fsdecode(entry)):
                folders[:] = [each for each in folders if each != ".git"]
                new.extend(os.fsencode(
                    (Path(root) / each).relative_to(folder).as_posix())
                    for each in files)
        if any(new):
            _output(folder, *keep, "update-index", "--add", "-z", "--stdin",
                    stdin=b"".join(each + b"\0" for each in new if each),
                    index=index)
        patch = _output(folder, "diff", "--cached", *_DIFF_FLAGS, base, "--",
                        *_NO_VAULT, index=index)
        out_dir.mkdir(parents=True, exist_ok=True)
        saved = name + ".patch"
        (out_dir / saved).write_bytes(patch)
    except OSError as exc:
        raise TrialRunError(
            "the changes of %s cannot be saved: %s" % (folder, exc))
    finally:
        if index.exists():
            index.unlink()
    return saved


def _run_tests(folder: Path, command: str, output: Path,
               timeout: float) -> Dict[str, Any]:
    """Run the test command in the folder, its whole output going to `output`,
    and count the tests its per-test lines report."""
    env = _environment(_REPOSITORY_VARIABLES)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    timed_out = False
    try:
        with open(output, "wb") as stream:
            process = subprocess.Popen(
                command, shell=True, cwd=str(folder), env=env,
                stdin=subprocess.DEVNULL, stdout=stream,
                stderr=subprocess.STDOUT,
                **proctree.popen_kwargs())
            job = proctree.assign(process)
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                timed_out = True
            finally:
                if process.poll() is None:
                    proctree.kill(process, job)
                proctree.release(job)
            code = process.wait(timeout=proctree.KILL_WAIT_SECONDS)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise TrialRunError("the tests of %s cannot run: %s" % (folder, exc))
    statuses = test_checkpoint._tests_by_class_and_name(
        test_checkpoint._parse_run_evidence(
            output.read_bytes().decode("utf-8", errors="replace")))
    passed = failed = None
    if statuses:
        found = list(statuses.values())
        passed = found.count("ok")
        failed = found.count("fail") + found.count("error")
    return {"exit": (code or 1) if timed_out else code, "passed": passed,
            "failed": failed, "timed_out": timed_out}


def _keep_result(path: Path, result: Dict[str, Any]) -> None:
    """Write the result of a run under a temporary name and rename it."""
    temporary = path.with_name(path.name + ".tmp")
    try:
        temporary.write_bytes(json.dumps(result).encode("utf-8"))
        os.replace(temporary, path)
    except OSError as exc:
        raise TrialRunError(
            "the result of the run cannot be kept at %s: %s" % (path, exc))
    finally:
        if temporary.exists():
            temporary.unlink()


def finish(folder: Union[str, Path], test: str, base: str,
           out_dir: Union[str, Path], arm: str, name: str,
           timeout: float = 1800) -> Dict[str, Any]:
    """End the run in `folder`: read the tokens of its sessions, save its
    changes, run `test` in it and remove it. Returns `tests`, `reading`,
    `arm_check`, `compass_changed`, `patch`, `output` and `removed`. Before the
    removal the same result, `removed` false, is written to `out_dir` as
    `<name>.result.json`, so it outlasts a process that ends while removing.
    Refuses, with the folder left as it is, while its sessions are missing,
    still being written or hold no request, or the result cannot be written."""
    if arm not in ARMS:
        raise TrialRunError("the arm is %s, not %r" % (" or ".join(ARMS), arm))
    if _is_link(folder):
        raise TrialRunError("%s is a link, not a run folder" % folder)
    folder = Path(folder).resolve()
    out_dir = Path(out_dir).resolve()
    if not folder.is_dir():
        raise TrialRunError("the run folder %s is gone" % folder)
    sessions = _session_folder(folder)
    written = _files(sessions, "*.jsonl")
    if not written:
        raise TrialRunError("no Claude Code session found in the run folder")
    try:
        newest = max(path.stat().st_mtime for path in written)
    except OSError:  # a file that goes away belongs to a running session
        newest = time.time()
    if time.time() - newest < QUIET_SECONDS:
        raise TrialRunError(
            "close the Claude Code session in the run folder first")
    try:
        record = json.loads(_marker(folder).read_text(encoding="utf-8"))
        installed = record["installed"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise TrialRunError(
            "%s holds no record of its preparation: %s" % (folder, exc))
    reading = tokens.read_folder(sessions)
    if not reading.totals["requests"]:
        raise TrialRunError(
            "the Claude Code sessions of the run folder hold no request")

    changed = _installed_commit(folder) != installed
    patch = _save_patch(folder, base, out_dir, name)
    output = name + ".tests.txt"
    tests = _run_tests(folder, test, out_dir / output, timeout)

    held = reading.by_group[parts.GROUP_COMPASS]["tokens"]["total"]
    arm_check = "ok"
    if arm == "without" and held:
        arm_check = "Compass text in a run without Compass"
    elif arm == "with" and not held:
        arm_check = "no Compass text in a run with Compass"
    result = {"tests": tests, "reading": reading.as_dict(),
              "arm_check": arm_check, "compass_changed": changed,
              "patch": patch, "output": output, "removed": False}
    _keep_result(out_dir / (name + RESULT_SUFFIX), result)
    result["removed"] = remove(folder)
    return result


def discard(folder: Union[str, Path], base: str, out_dir: Union[str, Path],
            name: str) -> bool:
    """Save the run's changes as `finish` does and remove the folder, with no
    test run and no session read. Returns whether the folder is gone."""
    if _is_link(folder):
        raise TrialRunError("%s is a link, not a run folder" % folder)
    folder = Path(folder).resolve()
    if folder.is_dir():
        _save_patch(folder, base, Path(out_dir).resolve(), name)
    return remove(folder)


def remove(folder: Union[str, Path]) -> bool:
    """Remove a run folder and its worktree entry, the entry also when the
    folder was deleted by hand. Returns False when the folder is still there,
    as when a window or shell has it open on Windows, or is not a run folder: a
    link, or a repository of its own."""
    if _is_link(folder):
        return False
    folder = Path(folder).resolve()
    if (folder / ".git").is_dir():
        return False
    repository = None
    if (folder / ".git").is_file():
        done = _git(folder, "rev-parse", "--git-common-dir")
        if done.returncode == 0:
            repository = folder / os.fsdecode(done.stdout.strip())
            repository = repository.resolve()
    try:
        # git and rmtree may follow a junction into the folder it points at.
        for root, folders, files in os.walk(folder):
            for each in folders + files:
                path = os.path.join(root, each)
                if _is_link(path):
                    _unlink(path)
                    if each in folders:
                        folders.remove(each)
    except OSError:
        return False
    selected = ("--git-dir", str(repository)) if repository else ()
    for attempt in range(_REMOVE_TRIES):
        if attempt:
            time.sleep(0.2)
        if repository and folder.exists():
            _git(repository, *selected, "worktree", "remove", "--force",
                 str(folder))
        try:
            _delete(folder)
        except OSError:
            continue
        break
    if repository:
        _git(repository, *selected, "worktree", "prune")
    if os.path.lexists(folder):
        return False
    _prune_entry(folder)
    return True
