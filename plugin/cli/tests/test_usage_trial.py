"""Tests for `compass usage trial`: a trial of a project's own tasks, run from
the terminal.

Every project, Compass home, Claude Code config folder and session file is
invented in a temporary folder, the review delivery is a recorder, and no
Claude Code is started. The adversarial themes: a run judged with another
task's prompt, start or test, a run that costs nothing entering the trial, a
run or its saved changes lost to a refusal or a retry, a path, prompt or test
command reaching the comparison, and a figure that does not exist yet breaking
the report."""

import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import zlib
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import maincli  # noqa: E402
import reviewlib  # noqa: E402
import sessionslib  # noqa: E402
from commands import usage as usage_cmd  # noqa: E402
from compassapi import parts, privacy, trials, usagepage  # noqa: E402
from review_surfaces import web  # noqa: E402

CLI = Path(__file__).resolve().parents[1] / "compass"
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
PYTHON = '"%s"' % sys.executable
SONNET = "claude-sonnet-5-5"
UNPRICED = "claude-haiku-9-9"
PERSON = "invented-person-7421"
EMAIL = "jordan.invented@somecorp-invented.io"  # privacy: fixture
SESSION_ID = "0f8e7d6c-1234-4abc-9def-0123456789ab"
HOME_PATHS = ("C:\\Users\\" + PERSON + "\\notes\\plan.md",
              "/home/" + PERSON + "/notes/plan.md")
TRIAL_USAGE = "usage: compass usage trial"
ACTIONS = ("new", "add", "next", "done", "show")
CHANCE_NOTE = ("An identical run twice shows how much a result changes by "
               "chance; a difference inside that is no result.")
COST_NOTE = ("Cost is list price times exact tokens; on a subscription plan "
             "it is not a charge.")
# The launcher of a copied install, and the command line that runs it.
LAUNCHER = ".claude/cli/compass"
INTERPRETER = re.sub(r"(?i)\.exe$", "", os.path.basename(sys.executable))
COMMAND = "%s %s usage trial" % (INTERPRETER, LAUNCHER)
ALL_DONE = "all runs done: %s show" % COMMAND
CAME_LAST = "came last"


# ----- the machine and the project

def put(root, relative, content):
    path = Path(root) / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, str):
        content = content.encode("utf-8")
    path.write_bytes(content)
    return path


def git(folder, *args):
    done = subprocess.run(
        ["git", "-C", str(folder), "-c", "user.name=Fixture",
         "-c", "user.email=fixture@example.invalid", *args],
        capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    return done.stdout.decode("utf-8", "replace").strip()


def commit(folder, message):
    git(folder, "add", "-A")
    git(folder, "commit", "--allow-empty", "-q", "-m", message)
    return git(folder, "rev-parse", "HEAD")


def worktrees(project):
    listed = git(project, "worktree", "list", "--porcelain")
    return [Path(line[len("worktree "):]).resolve()
            for line in listed.splitlines() if line.startswith("worktree ")]


def short_key(path):
    """A project key of nine characters in place of the whole path."""
    return "k%08x" % zlib.crc32(os.path.normcase(str(path)).encode("utf-8"))


@pytest.fixture
def world(tmp_path_factory, monkeypatch):
    """A repository of two commits with Compass installed and left out of git,
    beside an empty Compass home and Claude Code config folder. Project keys
    are short, as git cannot make a worktree under a trial folder whose name
    repeats a test folder's whole path."""
    real_key = sessionslib.project_key
    monkeypatch.setattr(sessionslib, "project_key", short_key)
    base = tmp_path_factory.mktemp("t").resolve()
    put(base, "gitconfig",
        "[core]\n\tautocrlf = false\n\tlongpaths = true\n"
        "[user]\n\tuseConfigOnly = true\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(base / "gitconfig"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(base))
    for name in ("GIT_DIR", "GIT_WORK_TREE", "CLAUDE_PROJECT_DIR",
                 "PYTHONDONTWRITEBYTECODE"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(base / "c"))
    monkeypatch.setenv("COMPASS_HOME", str(base / "h"))
    monkeypatch.setenv("HOME", str(base / "u"))
    monkeypatch.setenv("USERPROFILE", str(base / "u"))

    project = base / "p"
    project.mkdir()
    git(project, "init", "-q")
    put(project, ".gitignore", "/.claude/\n/.compass/\n")
    put(project, "src/app.py", "VALUE = 1\n")
    first = commit(project, "first")
    put(project, "src/app.py", "VALUE = 2\n")
    second = commit(project, "second")
    put(project, ".claude/rules/compass-pipeline.md", "# Pipeline\n")
    put(project, ".compass/index.md", "# Map\n")
    put(project, ".compass/meta/plugin.yaml",
        "plugin:\n  version: 1.0.0\n  commit: aaa111\n")
    monkeypatch.chdir(project)
    monkeypatch.setattr(sys, "argv", [LAUNCHER])
    return {"base": base, "project": project, "first": first,
            "second": second, "real_key": real_key}


def invoke(*argv):
    """Run `compass usage trial ...` through the dispatcher; (exit code,
    stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        try:
            code = maincli.main(["usage", "trial", *argv])
        except SystemExit as stop:
            code = stop.code
    return code, out.getvalue(), err.getvalue()


def ok(*argv):
    code, out, err = invoke(*argv)
    assert code == 0, "%r exited %r: %s%s" % (argv, code, out, err)
    return out


def the_trial(world, trial_id="latest"):
    return trials.load(world["project"], trial_id)


def trial_count(world):
    return len(trials.listing(world["project"]))


def refused(code, out, err):
    """The shape of a refusal: exit 1, the reason on stderr, no traceback."""
    assert code == 1, (code, out, err)
    assert out == ""
    assert err.strip() and "Traceback" not in err


# ----- tasks, sessions and the person's work

def check_command(world, number):
    """A test command that passes only in a run folder holding the file the
    work on task `number` makes."""
    script = put(world["base"], "scripts/check%d.py" % number,
                 "import pathlib, sys\n"
                 "found = pathlib.Path('task%d.txt').is_file()\n"
                 "sys.exit(0 if found else 1)\n" % number)
    return '%s "%s"' % (PYTHON, script)


def prompt_text(number):
    return "Invented prompt %d.\n    Keep this indent.\nLast line %d." % (
        number, number)


def add(world, number, *extra, text=None, test=None, label=None):
    path = put(world["base"], "prompts/%d.txt" % number,
               (prompt_text(number) if text is None else text) + "\n")
    return ok("add", "--label", label or "task-%d" % number,
              "--prompt-file", str(path),
              "--test", test or check_command(world, number), *extra)


def with_tasks(world, count=1):
    ok("new")
    for number in range(1, count + 1):
        add(world, number)


def open_next(world):
    """Run `next` and return `(its output, the open run)`."""
    out = ok("next")
    run = the_trial(world)["open"]
    assert run, "next left no run open: " + out
    return out, run


def stamp(seconds=60):
    moment = datetime.now(timezone.utc) - timedelta(seconds=seconds)
    return moment.isoformat().replace("+00:00", "Z")


def typed_record(folder):
    return {"type": "user", "timestamp": stamp(), "cwd": str(folder),
            "message": {"role": "user", "content": "u" * 80}}


def reply_record(folder, model=SONNET, usage=None):
    record = {
        "type": "assistant", "timestamp": stamp(), "cwd": str(folder),
        "requestId": "req-m1", "requestRef": "q1",
        "message": {"id": "m1", "model": model,
                    "content": [{"type": "text", "text": "t" * 40}]}}
    if usage is not None:
        record["message"]["usage"] = usage
    return record


def usage_of(input_tokens=100_000, output=20_000, write=500_000):
    return {"input_tokens": input_tokens, "output_tokens": output,
            "cache_read_input_tokens": 0,
            "cache_creation_input_tokens": write}


def request_records(folder, compass, model=SONNET):
    files = [{"path": "CLAUDE.md", "content": "c" * 400}]
    if compass:
        files.append({"path": "p/.claude/rules/compass-pipeline.md",
                      "content": "p" * 400})
    return [
        {"type": "api-request-shape", "shapeHash": "h1", "timestamp": stamp(),
         "shape": {"system": [{"type": "text", "text": "s" * 100}],
                   "tools": []}},
        {"type": "api-request", "id": "q1", "shapeHash": "h1",
         "timestamp": stamp()},
        {"type": "attachment", "timestamp": stamp(), "cwd": str(folder),
         "attachment": {"type": "instructions", "files": files},
         "rendered": [{"content": "x" * 800}]},
        typed_record(folder),
        reply_record(folder, model, usage_of()),
    ]


def write_session(run_folder, records, age=3600):
    resolved = Path(run_folder).resolve()
    path = Path(sessionslib.transcripts_dir(resolved)) / "s1.jsonl"
    put(path.parent, path.name,
        "".join(json.dumps(record) + "\n" for record in records))
    then = time.time() - age
    os.utime(path, (then, then))
    return path


def do_the_work(run, compass=None, model=SONNET):
    """What a person's session leaves in the open run: the task's file and the
    session records, holding Compass text in a run with Compass."""
    folder = Path(run["folder"])
    put(folder, "task%d.txt" % run["task"], "done in %s\n" % run["slot"])
    held = run["arm"] == "with" if compass is None else compass
    write_session(folder, request_records(folder, held, model))


def run_round(world, compass=None, model=SONNET):
    """`next`, the work, `done`; `(run, output of next, output of done)`."""
    shown, run = open_next(world)
    do_the_work(run, compass, model)
    return run, shown, ok("done")


def saved_files(world, name):
    """The files under the trial's folder called `name`, run folders left
    out."""
    root = trials.folder(world["project"], the_trial(world)["id"])
    return [path for path in root.rglob(name)
            if "runs" not in path.relative_to(root).parts[:-2]]


def project_tree(project):
    return {path.relative_to(project).as_posix(): path.read_bytes()
            for path in project.rglob("*")
            if path.is_file() and ".git" not in path.relative_to(project).parts}


# ----- invented results, for reading a trial back

def invented(cost, passed=True, tokens=1000, unpriced=False, changed=False):
    share = {"cost_share": 0.4, "token_share": 0.4}
    return {
        "tests": {"exit": 0 if passed else 1, "passed": None, "failed": None,
                  "timed_out": False},
        "reading": {
            "totals": {"input": tokens, "output": 0, "cache_read": 0,
                       "cache_write": 0, "cache_write_1h": 0, "requests": 3},
            "cost_usd": None if unpriced else cost,
            "unpriced_models": [UNPRICED] if unpriced else [],
            "by_group": {parts.GROUP_COMPASS: share}},
        "arm_check": "ok", "compass_changed": changed, "patch": "x.patch",
        "output": "x.tests.txt", "removed": True}


def invent_trial(world, labels, result_of, label=None):
    """A trial of one task per label, its runs recorded in order for as long as
    `result_of(run)` gives a result."""
    project = world["project"]
    trial_id = trials.new(project, label)
    for task_label in labels:
        trials.add_task(project, trial_id, task_label, "an invented prompt",
                        "an invented test", "a" * 40)
    while True:
        run = trials.next_run(trials.load(project, trial_id))
        result = result_of(run) if run else None
        if result is None:
            return trial_id
        trials.open_run(project, trial_id, run, world["base"] / "gone", "b" * 40)
        trials.record_run(project, trial_id, result)


def by_slot(with_1, with_2, without_1):
    """A `result_of` giving each slot the keywords of `invented` it names."""
    table = {"with-1": with_1, "with-2": with_2, "without-1": without_1}
    return lambda run: invented(**table[run["slot"]])


def line_with(text, needle):
    found = [line for line in text.splitlines() if needle in line]
    assert len(found) == 1, "%r is on %d lines of:\n%s" % (
        needle, len(found), text)
    return found[0]


def percent(number):
    return r"(?<![\d.])%s(\.\d+)?\s?%%" % number


def quote_path(path):
    """`path` as one word of a command line of this platform."""
    if os.name != "nt":
        return shlex.quote(path)
    return path if re.fullmatch(r"[\w.:/-]+", path) else '"%s"' % path


# ----- the whole trial

def test_five_tasks_run_in_slot_order_each_with_its_own_prompt_start_and_test(
        world):
    """Adversarial where: the order goes task by task instead of slot by slot,
    a task index off by one gives a run its neighbour's prompt, start commit or
    test command, the saved files of one run overwrite another's, or the trial
    writes into the project's working tree."""
    project = world["project"]
    before = project_tree(project)
    trial_line = ok("new", "--label", "first trial")
    assert the_trial(world)["id"] in trial_line
    for number in range(1, 6):
        start = ["--start", "HEAD~1"] if number == 3 else []
        said = add(world, number, *start)
        assert re.search(r"(?<![\d-])%d(?![\d-])" % number, said), said
    stored = the_trial(world)["tasks"]
    assert [task["start"] for task in stored] == [
        world["second"], world["second"], world["first"], world["second"],
        world["second"]]

    seen = []
    for slot, arm in (("with-1", "with"), ("with-2", "with"),
                      ("without-1", "without")):
        for number in range(1, 6):
            shown, run = open_next(world)
            seen.append((run["task"], run["slot"], run["arm"], run["attempt"]))
            assert seen[-1] == (number, slot, arm, 1)
            folder = Path(run["folder"])
            assert folder.name == "t%d-%s-a1" % (number, slot)
            assert str(folder) in shown and "task-%d" % number in shown
            assert re.search(r"\b%s\b" % arm, shown)
            assert arm == "without" or not re.search(r"\bwithout\b", shown)
            assert prompt_text(number) in shown
            assert all(prompt_text(other) not in shown
                       for other in range(1, 6) if other != number)
            lines = shown.splitlines()
            top = lines.index("Invented prompt %d." % number)
            assert any(line.strip() for line in lines[:top])
            assert any(line.strip() for line in lines[top + 3:])
            for step in ("Claude Code", "recommended", COMMAND + " done"):
                assert step.lower() in shown.lower(), step
            assert (folder / "src" / "app.py").read_text(
                encoding="utf-8").strip() == (
                    "VALUE = 1" if number == 3 else "VALUE = 2")
            assert (folder / ".compass").exists() == (arm == "with")
            do_the_work(run)
            said = ok("done")
            assert len([line for line in said.splitlines()
                        if line.strip()]) == 1, said
            assert slot in said and str(folder) not in said
            assert re.search(r"620,?000", said), said
            assert re.search(r"\bok\b", said) and re.search(r"pass", said, re.I)
            assert not folder.exists()

    assert ok("next").strip() == ALL_DONE
    trial = the_trial(world)
    assert [(r["task"], r["slot"]) for r in trial["recorded"]] == [
        (task, slot) for task, slot, _arm, _attempt in seen]
    assert trial["rejected"] == [] and trial["open"] is None
    assert all(r["result"]["tests"]["exit"] == 0 for r in trial["recorded"])
    for number in range(1, 6):
        for slot in ("with-1", "with-2", "without-1"):
            patch = saved_files(world, "t%d-%s-a1.patch" % (number, slot))
            assert len(patch) == 1
            assert "done in %s" % slot in patch[0].read_text(encoding="utf-8")
    assert json.loads(ok("show", "--json")) == trials.compare(trial)
    ok("show")
    assert worktrees(project) == [project]

    after = project_tree(project)
    changed = {name for name in set(before) | set(after)
               if before.get(name) != after.get(name)}
    assert changed == {".compass/meta/usage.yaml"}


def test_next_with_a_run_open_prints_it_again_and_prepares_nothing(
        world, monkeypatch):
    """Adversarial where: a second `next` makes a second folder or a new
    attempt, or finds no trial because it is run from a subfolder."""
    monkeypatch.setattr(sys, "argv", [str(world["project"] / LAUNCHER)])
    with_tasks(world)
    first, run = open_next(world)
    monkeypatch.chdir(world["project"] / "src")
    assert ok("next") == first
    assert the_trial(world)["open"] == run
    assert len(worktrees(world["project"])) == 2
    assert os.listdir(Path(run["folder"]).parent) == [Path(run["folder"]).name]


def test_the_prompt_and_test_command_are_kept_as_given(world):
    """Adversarial where: the prompt is read in the machine's own encoding, its
    indent is trimmed, the command is split or cut at `=`, or the prompt file
    is read again at `next` after the person changed it."""
    text = "Fix caf\u00e9 \u2192 na\u00efve.\n\n    x = 1\n\ttab"
    command = 'VAR=1 pytest -v -k "a and not b" && echo --json --drop'
    ok("new")
    add(world, 1, text=text, test=command)
    task = the_trial(world)["tasks"][0]
    assert task["prompt"].rstrip("\n") == text
    assert task["test"] == command
    put(world["base"], "prompts/1.txt", "changed afterwards\n")
    commit(world["project"], "a commit made after the task was added")
    shown, run = open_next(world)
    assert text in shown and "changed afterwards" not in shown
    assert git(Path(run["folder"]), "rev-parse", "HEAD~1") == world["second"]


def test_next_prints_a_prompt_a_narrow_console_cannot_encode(
        world, monkeypatch):
    """Adversarial where: a prompt with a character outside the console's code
    page stops `next` with a traceback, so the person cannot read the open
    run."""
    monkeypatch.setattr(sessionslib, "project_key", world["real_key"])
    ok("new")
    add(world, 1, text="Turn a \u2192 b \U0001f600")
    project = world["project"]
    trial = the_trial(world)
    folder = put(world["base"], "open/kept.txt", "kept\n").parent
    trials.open_run(project, trial["id"], trials.next_run(trial), folder,
                    "b" * 40)
    env = dict(os.environ, PYTHONIOENCODING="cp1252", PYTHONUTF8="0")
    done = subprocess.run(
        [sys.executable, str(CLI), "usage", "trial", "next"], cwd=str(project),
        env=env, capture_output=True, timeout=60, creationflags=NO_WINDOW)
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    hint = "%s %s usage trial done" % (INTERPRETER, quote_path(str(CLI)))
    assert hint.encode("utf-8") in done.stdout


# ----- done

@pytest.mark.parametrize("case", [
    "no session file", "only a typed message", "a reply with no usage",
    "a synthetic reply of no tokens", "a session still being written"])
def test_done_refuses_a_run_with_no_finished_request_and_keeps_it_open(
        world, case):
    """Adversarial where: a run with no request is recorded with no cost, which
    switches the whole trial to tokens, or the refusal closes the run, removes
    its folder or runs its tests first."""
    ran = world["base"] / "tests-ran"
    script = put(world["base"], "scripts/mark.py",
                 "import pathlib\npathlib.Path(%r).write_text('x')\n" % str(ran))
    ok("new")
    add(world, 1, test='%s "%s"' % (PYTHON, script))
    _, run = open_next(world)
    folder = Path(run["folder"])
    zero = usage_of(0, 0, 0)
    records = {
        "only a typed message": [typed_record(folder)],
        "a reply with no usage": [typed_record(folder), reply_record(folder)],
        "a synthetic reply of no tokens": [
            typed_record(folder), reply_record(folder, "<synthetic>", zero)],
        "a session still being written": request_records(folder, True),
    }.get(case)
    if records:
        write_session(folder, records,
                      age=0 if case == "a session still being written" else 3600)

    refused(*invoke("done"))
    trial = the_trial(world)
    assert trial["open"] == run
    assert trial["recorded"] == [] and trial["rejected"] == []
    assert folder.is_dir() and not ran.exists()

    do_the_work(run)
    ok("done")
    assert len(the_trial(world)["recorded"]) == 1 and ran.exists()


@pytest.mark.parametrize("slot, compass, reason", [
    ("with-1", False, "no Compass text in a run with Compass"),
    ("without-1", True, "Compass text in a run without Compass"),
])
def test_a_rejected_run_says_why_and_its_slot_comes_again_under_a_new_name(
        world, slot, compass, reason):
    """Adversarial where: a run of the wrong arm counts, is reported like a
    good one, or its retry reuses the folder and saved files of the first
    attempt."""
    with_tasks(world)
    if slot == "without-1":
        run_round(world)
        run_round(world)
    _, run = open_next(world)
    assert run["slot"] == slot
    do_the_work(run, compass)
    said = ok("done")
    assert reason in said and "again" in said.lower()
    trial = the_trial(world)
    assert [r["reason"] for r in trial["rejected"]] == [reason]
    assert slot not in [r["slot"] for r in trial["recorded"]]

    shown, retry = open_next(world)
    assert (retry["task"], retry["slot"], retry["attempt"]) == (1, slot, 2)
    assert Path(retry["folder"]).name == "t1-%s-a2" % slot
    assert retry["folder"] in shown
    do_the_work(retry)
    ok("done")
    for attempt in (1, 2):
        assert len(saved_files(world, "t1-%s-a%d.patch" % (slot, attempt))) == 1


@pytest.mark.parametrize("state", [
    "a session still being written", "no session", "a folder already deleted"])
def test_drop_frees_the_slot_and_its_folder_with_no_result(world, state):
    """Adversarial where: `--drop` asks for a finished session like `done`,
    records or rejects a result, loses the changes made so far, or cannot free
    a run whose folder is gone, leaving the trial stuck."""
    with_tasks(world)
    _, run = open_next(world)
    folder = Path(run["folder"])
    if state == "a session still being written":
        put(folder, "task1.txt", "half finished\n")
        write_session(folder, request_records(folder, True), age=0)
    elif state == "a folder already deleted":
        shutil.rmtree(folder)
        refused(*invoke("done"))

    ok("done", "--drop")
    trial = the_trial(world)
    assert trial["open"] is None
    assert trial["recorded"] == [] and trial["rejected"] == []
    assert not folder.exists()
    if state != "a folder already deleted":
        assert worktrees(world["project"]) == [world["project"]]
    if state == "a session still being written":
        patch = saved_files(world, "t1-with-1-a1.patch")
        assert "half finished" in patch[0].read_text(encoding="utf-8")
    _, retry = open_next(world)
    assert (retry["slot"], retry["attempt"]) == ("with-1", 2)


def test_done_on_a_model_with_no_price_says_so_and_shows_no_none(world):
    """Adversarial where: a missing price or a test output with no per-test
    line is formatted as a number, so `done` or `show` crashes, prints `None`
    or prints a cost of zero."""
    with_tasks(world)
    _, run = open_next(world)
    do_the_work(run, model=UNPRICED)
    said = ok("done")
    assert "no price" in said and "$0" not in said and "None" not in said
    shown = ok("show")
    assert "None" not in shown and "A model has no price" in shown


@pytest.mark.parametrize("closing", [["done"], ["done", "--drop"]])
@pytest.mark.parametrize("retried_by", ["new", "next", "done", "show"])
def test_a_folder_that_cannot_be_removed_is_named_and_removed_later(
        world, monkeypatch, closing, retried_by):
    """Adversarial where: a folder in use is forgotten, its result is lost with
    it, the line naming it prints its path, or a later action does not try
    again, among them one that then refuses."""
    import triallib

    with_tasks(world)
    _, run = open_next(world)
    folder = Path(run["folder"])
    do_the_work(run)
    with monkeypatch.context() as busy:
        busy.setattr(triallib, "remove", lambda path: False)
        said = ok(*closing)
        assert "t1-with-1-a1" in said or "with-1" in said
        assert re.search(r"remov|delet|in use", said, re.I), said
        assert str(folder) not in said
        trial = the_trial(world)
        assert trial["open"] is None
        assert len(trial["recorded"]) == (0 if "--drop" in closing else 1)
        assert trials.left(trial) == [folder]
        ok("show")
        assert trials.left(the_trial(world)) == [folder] and folder.is_dir()
    old = the_trial(world)["id"]

    code, out, err = invoke(retried_by)
    assert code == (1 if retried_by == "done" else 0), out + err
    assert not folder.exists()
    assert trials.left(the_trial(world, old)) == []


def test_trial_names_an_older_trial_for_every_action(world):
    """Adversarial where: `--trial` is read by `show` only, so another action
    still changes the newest trial."""
    with_tasks(world)
    old = the_trial(world)["id"]
    ok("new")
    newest = the_trial(world)["id"]
    assert newest != old

    add(world, 2, "--trial", old)
    ok("next", "--trial", old)
    run = the_trial(world, old)["open"]
    assert (run["task"], run["slot"]) == (1, "with-1")
    refused(*invoke("done"))
    do_the_work(run)
    ok("done", "--trial", old)
    assert [len(the_trial(world, i)["tasks"]) for i in (old, newest)] == [2, 0]
    assert len(the_trial(world, old)["recorded"]) == 1
    assert json.loads(ok("show", "--json", "--trial", old))["id"] == old
    assert json.loads(ok("show", "--json"))["id"] == newest
    ok("next", "--trial", old)
    ok("done", "--drop", "--trial", old)
    assert the_trial(world, old)["open"] is None


# ----- refusals

@pytest.mark.parametrize("argv", [
    [], ["bogus"], ["show", "extra"], ["show", "--bogus"], ["show", "--trial"],
    ["new", "--json"], ["new", "--page"], ["new", "--label"],
    ["new", "--label", "x" * 81], ["new", "--test", "x"], ["new", "--drop"],
    ["add", "--label", "x", "--prompt-file", "{prompt}"],
    ["add", "--label", "x", "--test", "true"],
    ["add", "--label", "x", "--prompt-file", "{prompt}", "--test"],
    ["add", "--label", "x", "--prompt-file", "{prompt}", "--test", "true",
     "--json"],
    ["next", "--page"], ["next", "--json"], ["next", "--drop"],
    ["next", "--start", "HEAD"], ["done", "--json"], ["done", "--page"],
    ["done", "--label", "x"], ["show", "--drop"], ["show", "--label", "x"],
    ["show", "--test", "x"],
])
def test_a_wrong_combination_exits_1_with_the_usage_line_and_does_nothing(
        world, argv):
    """Adversarial where: an option of another action is ignored and the action
    runs, or an unknown action falls through to the per-command record."""
    with_tasks(world)
    prompt = str(put(world["base"], "prompts/w.txt", "an invented prompt\n"))
    before = the_trial(world)
    code, out, err = invoke(*[prompt if a == "{prompt}" else a for a in argv])
    refused(code, out, err)
    assert TRIAL_USAGE in err
    assert the_trial(world) == before and trial_count(world) == 1
    assert len(worktrees(world["project"])) == 1


@pytest.mark.parametrize("case", [
    "next with no task", "done with no open run", "drop with no open run",
    "add after the first run", "add with a run open",
    "a start that is no commit", "a prompt file that is not there",
    "a prompt file that is not UTF-8", "a task label of 41 characters",
    "a trial label that is not ASCII", "an id that no trial has",
    "a damaged trial", "a run folder that already exists",
])
def test_a_refusal_prints_its_reason_exits_1_and_changes_nothing(world, case):
    """Adversarial where: a refusal ends in a traceback or exit 0, leaves a task
    added, or marks a run open whose folder was never prepared."""
    ok("new")
    if case != "next with no task":
        add(world, 1)
    if case == "add after the first run":
        open_next(world)
        ok("done", "--drop")
    elif case == "add with a run open":
        open_next(world)
    prompt = str(put(world["base"], "prompts/r.txt", "an invented prompt\n"))
    latin = str(put(world["base"], "prompts/latin.txt", b"caf\xe9\n"))
    good = ["--label", "x", "--prompt-file", prompt, "--test", "true"]
    argv = {
        "next with no task": ["next"],
        "done with no open run": ["done"],
        "drop with no open run": ["done", "--drop"],
        "add after the first run": ["add", *good],
        "add with a run open": ["add", *good],
        "a start that is no commit": ["add", *good, "--start", "no-such-rev"],
        "a prompt file that is not there": [
            "add", "--label", "x", "--prompt-file", prompt + ".not",
            "--test", "true"],
        "a prompt file that is not UTF-8": [
            "add", "--label", "x", "--prompt-file", latin, "--test", "true"],
        "a task label of 41 characters": [
            "add", "--label", "x" * 41, "--prompt-file", prompt,
            "--test", "true"],
        "a trial label that is not ASCII": ["new", "--label", "caf\u00e9"],
        "an id that no trial has": ["show", "--trial", "20000101-000000"],
        "a damaged trial": ["show", "--trial", the_trial(world)["id"]],
        "a run folder that already exists": ["next"],
    }[case]
    trial_id = the_trial(world)["id"]
    path = trials.folder(world["project"], trial_id) / "trial.json"
    if case == "a damaged trial":
        path.write_bytes(b"{not json")
    if case == "a run folder that already exists":
        put(path.parent, "runs/t1-with-1-a1/kept.txt", "kept\n")
    before = path.read_bytes()

    refused(*invoke(*argv))
    assert path.read_bytes() == before
    assert os.listdir(path.parent.parent) == [trial_id]
    if case == "a run folder that already exists":
        assert (path.parent / "runs/t1-with-1-a1/kept.txt").is_file()


def test_with_no_trial_every_action_but_new_says_so(world):
    """Adversarial where: an action with no trial makes one unasked or ends in
    a traceback."""
    prompt = str(put(world["base"], "prompts/n.txt", "an invented prompt\n"))
    for argv in (["add", "--label", "x", "--prompt-file", prompt,
                  "--test", "true"], ["next"], ["done"], ["show"],
                 ["show", "--json"], ["show", "--page"]):
        code, out, err = invoke(*argv)
        refused(code, out, err)
        assert "no trial" in err, (argv, err)
    assert trial_count(world) == 0


# ----- show

def test_show_prints_the_tasks_the_changes_the_verdicts_and_the_fixed_lines(
        world):
    """Adversarial where: a task line shows another slot's figure or result,
    the chance change and Compass's change are swapped, or a verdict, warning
    or fixed line is left out."""
    labels = ["task-%s" % letter for letter in "abcdef"]
    invent_trial(world, labels, by_slot(
        {"cost": 12.0, "changed": True}, {"cost": 15.0, "passed": False},
        {"cost": 4.0, "passed": False}), label="weekly")
    shown = ok("show")
    lines = [line for line in shown.splitlines() if line.strip()]
    assert "weekly" in lines[0]
    for label in labels:
        row = line_with(shown, label)
        places = [row.find(money) for money in ("$12.00", "$15.00", "$4.00")]
        assert -1 not in places and places == sorted(places), row
        assert [word.lower() for word in
                re.findall(r"\b(pass|fail)", row, re.I)] == [
                    "pass", "fail", "fail"], row
    assert re.search(percent("25"), shown), shown
    assert re.search(percent("200"), shown), shown
    chance = next(line for line in lines if re.search(percent("25"), line))
    assert not re.search(percent("200"), chance)
    assert "Compass costs more" in shown
    assert "Compass passes fewer" not in shown
    for warning in trials.compare(the_trial(world))["warnings"]:
        assert warning in shown
    assert CHANCE_NOTE in shown
    assert lines[-1] == COST_NOTE
    assert "None" not in shown


def test_show_gives_the_direction_of_a_saving_and_of_the_tests(world):
    """Adversarial where: the sign of Compass's change is dropped, so a saving
    reads as a cost, or the verdict on tests is the verdict on cost."""
    invent_trial(world, ["task-%s" % letter for letter in "abcdef"], by_slot(
        {"cost": 4.0}, {"cost": 4.0}, {"cost": 12.0, "passed": False}))
    shown = ok("show")
    assert "Compass costs less" in shown and "Compass passes more" in shown
    assert re.search(r"-6(6\.7|7)|6(6\.7|7)\s?% (less|lower|cheaper)", shown), shown


def test_show_compares_tokens_when_a_model_has_no_price(world):
    """Adversarial where: the lines keep printing cost, `no price` or `$0` for
    a trial that is compared by tokens."""
    invent_trial(world, ["task-a"], by_slot(
        {"cost": 1.0, "tokens": 111111},
        {"cost": 1.0, "tokens": 222222, "unpriced": True},
        {"cost": 1.0, "tokens": 333333}))
    row = line_with(ok("show"), "task-a")
    for tokens in ("111,?111", "222,?222", "333,?333"):
        assert re.search(tokens, row), row
    assert "$" not in row


@pytest.mark.parametrize("tasks, runs", [(0, 0), (2, 0), (2, 1), (2, 2), (2, 4)])
def test_show_of_a_trial_part_way_through_has_no_figure_it_cannot_have(
        world, tasks, runs):
    """Adversarial where: a change or a run that does not exist yet is
    formatted as a number, so `show` crashes or prints `None`."""
    left = [runs]

    def result_of(run):
        left[0] -= 1
        return invented(2.0) if left[0] >= 0 else None

    invent_trial(world, ["task-a", "task-b"][:tasks], result_of)
    shown = ok("show")
    assert "too few tasks" in shown and COST_NOTE in shown
    assert "None" not in shown and "nan" not in shown.split()
    for label in ["task-a", "task-b"][:tasks]:
        line_with(shown, label)
    assert json.loads(ok("show", "--json")) == trials.compare(the_trial(world))


def test_labels_print_as_the_person_typed_them(world):
    """Adversarial where: a label goes through a format string, or is cleaned
    like a model name, so `%s` or braces in it break or change the report."""
    label = "100% {0} %s <b> C:/x?*"
    ok("new", "--label", label)
    add(world, 1, label=label)
    opened, _ = open_next(world)
    assert label in opened
    shown = ok("show")
    assert label in shown.splitlines()[0]
    assert shown.count(label) == 2


@pytest.mark.parametrize("argv", [["show"], ["show", "--json"]])
def test_show_holds_no_prompt_command_path_or_session_id(world, argv):
    """Adversarial where: the report or its JSON carries the stored task, the
    open run's folder or a saved file's place out with the figures."""
    project = world["project"]
    trial_id = invent_trial(world, [], lambda run: None, label="plain")
    for number, home in enumerate(HOME_PATHS, 1):
        trials.add_task(project, trial_id, "plain task %d" % number,
                        "zzprompt %s %s %s" % (home, EMAIL, SESSION_ID),
                        "zzcommand %s %s" % (home, EMAIL), "a" * 40)
    for _ in range(2):
        run = trials.next_run(trials.load(project, trial_id))
        trials.open_run(project, trial_id, run, world["base"] / "f", "b" * 40)
        trials.record_run(project, trial_id, invented(3.0))
    run = trials.next_run(trials.load(project, trial_id))
    trials.open_run(project, trial_id, run,
                    trials.folder(project, trial_id) / "runs" / "open-folder",
                    "b" * 40)

    text = ok(*argv)
    assert "plain task 1" in text and "plain task 2" in text
    for private in (PERSON, EMAIL, SESSION_ID, "a" * 40, "b" * 40,
                    "open-folder", "token-trials", "x.patch", "x.tests.txt",
                    world["base"].as_posix(), str(world["base"]),
                    json.dumps(str(world["base"]))[1:-1],
                    "zzprompt", "zzcommand"):
        assert private not in text, private
    assert privacy.scan_text(text) == []


# ----- show --page

@pytest.fixture
def paged(world, monkeypatch):
    """The world with a committed vault that sends reviews to the browser, a
    recorder in place of the browser, and a trial with every run recorded."""
    vault = world["project"] / ".compass"
    (vault / ".gitignore").write_bytes(b"tmp/\n")
    (vault / "meta" / "plugin.yaml").write_bytes(b"review_editor: web\n")
    git(vault, "init", "-q")
    commit(vault, "vault")
    delivered = []
    monkeypatch.setattr(web, "find_browser", lambda: object())
    monkeypatch.setattr(web, "deliver",
                        lambda context, path: delivered.append(Path(path)))
    invent_trial(world, ["task-a"], by_slot(
        {"cost": 12.0}, {"cost": 15.0}, {"cost": 4.0}))
    world["vault"] = vault
    world["delivered"] = delivered
    return world


def test_page_is_a_page_to_read_with_the_printed_text_as_its_record(paged):
    """Adversarial where: the page asks for a verdict, its record differs from
    what was printed, or each `show --page` leaves one more page open."""
    plain = ok("show")
    said = ok("show", "--page")
    assert said.startswith(plain)
    assert len(paged["delivered"]) == 1
    request = json.loads(paged["delivered"][0].read_text(encoding="utf-8"))
    assert request["read_only"] is True
    names = [Path(entry["file"]).name for entry in request["files"]]
    assert [name.rsplit("-", 1)[1] for name in names] == [
        "trial.md", "trial.html"]
    record = paged["vault"] / "tmp" / "token-readings" / names[0]
    assert plain in record.read_text(encoding="utf-8")
    assert said.rstrip("\n").splitlines()[-1] == "page: " + request["id"]
    assert str(paged["base"]) not in said

    ok("show", "--page")
    first, second = paged["delivered"]
    assert reviewlib.closed_path(first).exists()
    assert not reviewlib.closed_path(second).exists()


def test_page_on_a_surface_that_cannot_show_it_says_so_and_exits_0(paged):
    """Adversarial where: an editor surface turns a page to read into a failure
    of `show`, or reports a page that nobody can see."""
    vault = paged["vault"]
    (vault / "meta" / "plugin.yaml").write_bytes(
        b"review_editor: obsidian\nreview_prefers: markdown\n")
    commit(vault, "editor")
    said = ok("show", "--page")
    assert said.rstrip("\n").splitlines()[-1].startswith("page not shown: ")
    assert COST_NOTE in said and paged["delivered"] == []


# ----- the help

@pytest.mark.parametrize("args", [
    ["--help"], ["-h"], ["new", "--help"], ["add", "--help"],
    ["next", "--help"], ["done", "--drop", "--help"], ["show", "--help"]])
def test_help_prints_the_usage_text_and_does_nothing(world, capsys, args):
    """Adversarial where: the view reads `--help` as an unknown argument, or
    runs the action before answering, so asking for help makes a trial."""
    assert usage_cmd.run(["trial", *args]) == 0
    assert capsys.readouterr().out == usage_cmd.USAGE
    assert "compass usage trial" in usage_cmd.USAGE
    for word in ACTIONS + ("--prompt-file", "--test", "--start", "--drop",
                           "--trial"):
        assert word in usage_cmd.USAGE, word
    assert trial_count(world) == 0


def test_the_command_list_names_all_three_views(capsys):
    """Adversarial where: the `usage` line is left naming two views, or the new
    wording drops the phrase that says what the bare command reports."""
    with pytest.raises(SystemExit):
        maincli.main(["--help"])
    listed = " ".join(capsys.readouterr().out.split())
    assert "usage trial" in listed
    assert "usage tokens" in listed
    assert "commands you have not run" in listed


# ----- a state change that stops part way


def fail_to_write(*args, **kwargs):
    raise OSError("the disk is full")


@pytest.mark.parametrize("stopped", [
    "cleaned at once", "the folder is in use", "no cleanup ran",
    "no cleanup ran and the folder was deleted by hand",
    "git was killed while it added the folder"])
def test_a_preparation_that_never_opens_the_run_does_not_block_next(
        world, monkeypatch, stopped):
    """Adversarial where: `open_run` fails after the folder is prepared, or the
    process ends between the two, and the folder or git's record of it makes
    every later `next` refuse."""
    import triallib

    with_tasks(world)
    path = trials.folder(world["project"], the_trial(world)["id"])
    folder = path / "runs" / "t1-with-1-a1"
    with monkeypatch.context() as broken:
        broken.setattr(trials, "open_run", fail_to_write)
        if stopped == "the folder is in use":
            broken.setattr(triallib, "remove", lambda found: False)
        elif stopped != "cleaned at once":
            broken.setattr(usage_cmd, "_abandon_run", lambda *args: None)
        refused(*invoke("next"))
    assert the_trial(world)["open"] is None
    assert folder.exists() == (stopped != "cleaned at once")
    if stopped == "git was killed while it added the folder":
        git(world["project"], "worktree", "lock", str(folder))
    if stopped in ("no cleanup ran and the folder was deleted by hand",
                   "git was killed while it added the folder"):
        shutil.rmtree(folder)

    _, run = open_next(world)
    assert (run["slot"], Path(run["folder"])) == ("with-1", folder)
    assert trials.left(the_trial(world)) == []
    do_the_work(run)
    ok("done")
    assert len(the_trial(world)["recorded"]) == 1


@pytest.mark.parametrize("in_use", [False, True])
def test_a_result_that_could_not_be_recorded_is_recorded_by_the_next_done(
        world, monkeypatch, in_use):
    """Adversarial where: `finish` removes the folder, the record of its result
    fails, and the next `done` finds no folder to read, so the run is lost."""
    import triallib

    ran = world["base"] / "test-runs"
    script = put(world["base"], "scripts/count.py",
                 "import pathlib\n"
                 "with open(%r, 'a') as f:\n    f.write('x')\n" % str(ran))
    ok("new")
    add(world, 1, test='%s "%s"' % (PYTHON, script))
    _, run = open_next(world)
    folder = Path(run["folder"])
    do_the_work(run)
    with monkeypatch.context() as broken:
        broken.setattr(trials, "record_run", fail_to_write)
        if in_use:
            broken.setattr(triallib, "remove", lambda found: False)
        refused(*invoke("done"))
    assert folder.exists() == in_use
    assert the_trial(world)["open"] == run

    said = ok("done")
    assert re.search(r"620,?000", said), said
    trial = the_trial(world)
    assert trial["open"] is None and len(trial["recorded"]) == 1
    assert ran.read_text() == "x"
    ok("show")
    assert not folder.exists() and trials.left(the_trial(world)) == []


def test_work_done_after_an_unrecorded_result_is_saved_before_removal(
        world, monkeypatch):
    """Adversarial where: the next `done` takes the kept result and removes a
    folder the person went on working in, with no patch of the later work."""
    import triallib

    with_tasks(world)
    _, run = open_next(world)
    folder = Path(run["folder"])
    do_the_work(run)
    with monkeypatch.context() as broken:
        broken.setattr(trials, "record_run", fail_to_write)
        broken.setattr(triallib, "remove", lambda found: False)
        refused(*invoke("done"))
    put(folder, "later.txt", "more work\n")

    ok("done")
    assert not folder.exists()
    later = saved_files(world, "t1-with-1-a1-later.patch")
    assert "more work" in later[0].read_text(encoding="utf-8")


def test_an_incomplete_run_folder_can_be_dropped_and_is_left_as_it_is(world):
    """Adversarial where: a folder half removed refuses both `done` and
    `--drop`, so the trial is stuck, or `--drop` deletes work that no patch
    holds."""
    with_tasks(world)
    _, run = open_next(world)
    folder = Path(run["folder"])
    do_the_work(run)
    (folder / ".git").unlink()

    code, out, err = invoke("done")
    refused(code, out, err)
    assert "--drop" in err
    assert "--drop" in ok("next")
    said = ok("done", "--drop")
    assert str(folder) not in said
    ok("show")
    assert (folder / "task1.txt").is_file()
    _, retry = open_next(world)
    assert (retry["slot"], retry["attempt"]) == ("with-1", 2)


# ----- the hints name the command the person ran

@pytest.mark.parametrize("launcher", [
    LAUNCHER, "{base}/copied/cli/compass", "{base}/my tools/cli/compass"])
def test_every_hint_names_the_launcher_the_person_ran(
        world, monkeypatch, launcher):
    """Adversarial where: a hint says a bare `compass`, which a copied install
    does not have, one hint of the five is left out, or a path with a space
    splits into two words."""
    launcher = launcher.format(base=world["base"].as_posix())
    monkeypatch.setattr(sys, "argv", [launcher])
    command = "%s %s usage trial" % (INTERPRETER, quote_path(launcher))
    ok("new")
    code, out, err = invoke("next")
    refused(code, out, err)
    assert command + " add" in err

    add(world, 1)
    trial_id = the_trial(world)["id"]
    shown, run = open_next(world)
    assert "`%s done`" % command in shown
    (Path(run["folder"]) / ".git").unlink()
    code, out, err = invoke("done")
    refused(code, out, err)
    assert command + " done --drop" in err
    again = ok("next", "--trial", trial_id)
    named = " --trial " + trial_id
    for hint in ("done" + named + " --drop", "next" + named, "done" + named):
        assert "`%s %s`" % (command, hint) in again, hint
    assert again.count(command) == 3
    ok("done", "--drop")
    for _ in range(3):
        run_round(world)
    assert ok("next").strip() == "all runs done: %s show" % command
    # "compass usage trial:" starts a refusal and is no command to run.
    assert not re.search(r"(?<![\w/\\])compass usage trial(?!:)",
                         shown + again + err)


def test_a_relative_launcher_run_from_a_subfolder_is_named_in_full(
        world, monkeypatch):
    """Adversarial where: the hint keeps `../.claude/cli/compass`, which does
    not run from the project's own folder, where `done` is asked for."""
    with_tasks(world)
    monkeypatch.chdir(world["project"] / "src")
    monkeypatch.setattr(sys, "argv", ["../.claude/cli/compass"])
    shown, _ = open_next(world)
    full = str(world["project"] / ".claude" / "cli" / "compass")
    assert "`%s %s usage trial done`" % (INTERPRETER, quote_path(full)) in shown


def test_the_hint_of_a_real_launcher_runs_as_printed(world):
    """Adversarial where: the printed words are not a command line that a shell
    takes to the same CLI."""
    ok("new")
    add(world, 1)

    def run(command, **more):
        return subprocess.run(
            command, cwd=str(world["project"]), capture_output=True,
            timeout=120, creationflags=NO_WINDOW, **more)

    done = run([sys.executable, str(CLI), "usage", "trial", "next"])
    assert done.returncode == 0, done.stderr.decode("utf-8", "replace")
    hint = re.search(r"run `([^`]+ done)`", done.stdout.decode("utf-8"))
    dropped = run(hint.group(1) + " --drop", shell=True)
    assert dropped.returncode == 0, dropped.stderr.decode("utf-8", "replace")
    assert the_trial(world)["open"] is None


def test_a_relative_launcher_that_goes_up_is_named_in_full_with_no_vault(
        world, monkeypatch):
    """Adversarial where: with no vault the current folder stands for the
    project, so `../` stays in a hint that is run from another folder."""
    shutil.rmtree(world["project"] / ".compass")
    monkeypatch.chdir(world["project"] / "src")
    monkeypatch.setattr(sys, "argv", ["../.claude/cli/compass"])
    ok("new")
    code, out, err = invoke("next")
    refused(code, out, err)
    full = str(world["project"] / ".claude" / "cli" / "compass")
    assert "%s %s usage trial add" % (INTERPRETER, quote_path(full)) in err


@pytest.mark.parametrize("on_path, expected", [
    ((INTERPRETER, "py"), INTERPRETER),
    (("py",), "py -3" if os.name == "nt" else None),
    ((), None),
])
def test_a_hint_names_an_interpreter_that_the_shell_finds(
        world, monkeypatch, on_path, expected):
    """Adversarial where: the hint says `python` on a machine that has only the
    `py` launcher, or runs a virtual environment that is not activated."""
    with_tasks(world)
    open_next(world)
    monkeypatch.setattr(
        shutil, "which",
        lambda name, *args, **kwargs: name if name in on_path else None)
    expected = expected or quote_path(sys.executable)
    assert "`%s %s usage trial done`" % (expected, LAUNCHER) in ok("next")


@pytest.mark.skipif(os.name != "nt", reason="a share path is a Windows form")
def test_a_launcher_on_a_share_is_named_with_forward_slashes(
        world, monkeypatch):
    """Adversarial where: Git Bash reads the two leading backslashes of a share
    path as one."""
    monkeypatch.setattr(sys, "argv", ["\\\\server\\share\\cli\\compass"])
    with_tasks(world)
    shown, _ = open_next(world)
    assert "`%s //server/share/cli/compass usage trial done`" % INTERPRETER \
        in shown


# ----- the warning on run order, and the chance change

@pytest.mark.parametrize("tasks", [0, 2])
def test_show_before_any_run_gives_no_warning_on_the_order_of_runs(
        world, tasks):
    """Adversarial where: the warning on what earlier runs taught is printed
    for a trial that has no earlier run."""
    invent_trial(world, ["task-a", "task-b"][:tasks], lambda run: None)
    assert CAME_LAST not in ok("show")
    assert json.loads(ok("show", "--json"))["warnings"] == []


def test_show_warns_on_the_order_of_runs_once_a_run_without_compass_is_recorded(world):
    """Adversarial where: the warning is dropped for good, waits for the
    whole trial, or appears before any run without Compass exists."""
    left = [2]

    def give_two(run):
        left[0] -= 1
        return invented(2.0) if left[0] >= 0 else None

    invent_trial(world, ["task-a"], give_two)
    assert CAME_LAST not in ok("show")
    left = [3]

    def give_result(run):
        left[0] -= 1
        return invented(2.0) if left[0] >= 0 else None

    invent_trial(world, ["task-a"], give_result)
    assert ok("show").count(CAME_LAST) == 1


@pytest.mark.parametrize("with_1, with_2, expected", [
    (15.206, 10.0, "-34.2% to +52.1%"),
    (12.0, 15.0, "-20.0% to +25.0%"),
])
def test_show_prints_the_chance_change_as_the_page_does(
        world, with_1, with_2, expected):
    """Adversarial where: the text gives one unsigned figure, so a cheaper
    second run reads as a dearer one, or the text and the page differ."""
    trial_id = invent_trial(world, ["task-a"], by_slot(
        {"cost": with_1}, {"cost": with_2}, {"cost": 4.0}))
    data = trials.compare(the_trial(world, trial_id))
    shown = ok("show")
    assert line_with(shown, "Chance change").startswith(
        "Chance change: %s (with-2 against with-1)" % expected)
    _, page = usagepage.write(data, world["project"] / ".compass", text=shown)
    assert "band: chance change " + expected in page.read_text(
        encoding="utf-8")
