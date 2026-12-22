"""Stand-in model command-line tools and a sandbox for running `run_methods.py` against them.

`Sandbox` writes a fake `claude` and a fake `codex` into a folder that is the
only entry of PATH (plus the system folder a `.cmd` launcher needs), so a run
never reaches a real model. A fake reads the prompt from stdin, finds the note
after `NOTE:`, and answers by markers inside the note text:

    [[research]]    {"call": "research"}
    [[flip]]        claude answers research the first time it sees the note
                    and no research after; codex always answers research
    [[empty]]       an empty reply
    [[prose]]       a reply with no JSON
    [[maybe]]       {"call": "maybe"}
    [[unsure]]      {"call": "unsure"}
    [[echo]]        a reply that quotes the note text
    [[nullresult]]  claude's JSON wrapper holding "result": null
    [[exit2]]       exit status 2
    [[hang]]        sleep 20 seconds
    (no marker)     {"call": "no research"}

`FAKE_FAIL_AT=<n>` makes the n-th invocation of a sandbox log exit with 1, the
way a lapsed sign-in does. Every invocation is appended to the log file as a
JSON line: family, note, cwd and the arguments.
"""

import json
import os
import subprocess
import sys

from note_kind_helpers import NOTE_KIND_DIR, load_module

FAKE_SCRIPT = r'''
import json, os, re, sys, time
sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
family = sys.argv[1]
prompt = sys.stdin.read()
note = prompt.split("NOTE:", 1)[1].strip()
log = os.environ["FAKE_LOG"]
prior = []
if os.path.exists(log):
    with open(log, encoding="utf-8") as handle:
        prior = [json.loads(line) for line in handle if line.strip()]
index = len(prior) + 1
seen = sum(1 for p in prior if p["family"] == family and p["note"] == note)
with open(log, "a", encoding="utf-8") as handle:
    handle.write(json.dumps({"family": family, "note": note, "cwd": os.getcwd(),
                             "argv": sys.argv[2:], "pid": os.getpid()}) + "\n")
fail_at = os.environ.get("FAKE_FAIL_AT")
if fail_at and index == int(fail_at):
    sys.stderr.write("fake: not signed in\n")
    sys.exit(1)
marks = set(re.findall(r"\[\[(\w+)\]\]", note))
def answer(call):
    return json.dumps({"call": call})
if "exit2" in marks:
    sys.stderr.write("fake: boom\n")
    sys.exit(2)
if "hang" in marks:
    time.sleep(20)
    sys.exit(1)
if "empty" in marks:
    reply = ""
elif "prose" in marks:
    reply = "I think this needs more research."
elif "maybe" in marks:
    reply = answer("maybe")
elif "unsure" in marks:
    reply = answer("unsure")
elif "echo" in marks:
    reply = "I cannot classify this note: " + note
elif "nullresult" in marks:
    reply = None
elif "flip" in marks:
    first = family != "claude" or seen == 0
    reply = answer("research" if first else "no research")
elif "research" in marks:
    reply = answer("research")
else:
    reply = answer("no research")
if family == "claude":
    sys.stdout.write(json.dumps({"type": "result", "is_error": False, "result": reply}))
else:
    sys.stdout.write(reply or "")
'''


def load_run_methods():
    """`run_methods.py` loaded from its file, with its sibling modules importable."""
    folder = str(NOTE_KIND_DIR)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return load_module("run_methods")


def make_notes_with_markers(*texts):
    """Notes n1, n2, ... holding the given texts."""
    return [{"id": f"n{n}", "text": text} for n, text in enumerate(texts, start=1)]


class Sandbox:
    """A scratch repository folder, fake model tools and a place to run from."""

    def __init__(self, root, claude=True, codex=True):
        self.root = root
        self.bin = root / "bin"
        self.logs = root / "logs"
        self.work = root / "work"
        self.out = root / ".compass" / "tmp" / "note-kind"
        for folder in (self.bin, self.logs, self.work, self.out):
            folder.mkdir(parents=True, exist_ok=True)
        script = self.bin / "fake_model.py"
        script.write_text(FAKE_SCRIPT, encoding="utf-8")
        for family, wanted in (("claude", claude), ("codex", codex)):
            if wanted:
                self._launcher(family, script)

    def _launcher(self, family, script):
        if os.name == "nt":
            path = self.bin / f"{family}.cmd"
            path.write_text(
                f'@echo off\r\n"{sys.executable}" "{script}" {family} %*\r\n'
                "exit /b %ERRORLEVEL%\r\n",
                encoding="utf-8",
            )
        else:
            path = self.bin / family
            path.write_text(
                f'#!/bin/sh\nexec "{sys.executable}" "{script}" {family} "$@"\n',
                encoding="utf-8",
            )
            path.chmod(0o755)

    def path_value(self):
        system = (
            [os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32")]
            if os.name == "nt"
            else ["/usr/bin", "/bin"]
        )
        return os.pathsep.join([str(self.bin)] + system)

    def env(self, log, fail_at=None):
        env = os.environ.copy()
        env["PATH"] = self.path_value()
        env["FAKE_LOG"] = str(self.logs / f"{log}.jsonl")
        env.pop("FAKE_FAIL_AT", None)
        if fail_at is not None:
            env["FAKE_FAIL_AT"] = str(fail_at)
        return env

    def write_sample(self, notes):
        (self.out / "sample.json").write_text(json.dumps(notes), encoding="utf-8")

    def run(self, *args, log="run", fail_at=None, script="run_methods.py", timeout=240):
        """Run a script of the note-kind folder from the work folder, with the fakes on PATH."""
        return subprocess.run(
            [sys.executable, str(NOTE_KIND_DIR / script), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            cwd=self.work,
            env=self.env(log, fail_at),
            timeout=timeout,
        )

    def run_methods(self, *args, **kwargs):
        return self.run("--dir", str(self.out), *args, **kwargs)

    def invocations(self, log):
        path = self.logs / f"{log}.jsonl"
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]

    def calls(self):
        return json.loads((self.out / "calls.json").read_text(encoding="utf-8"))


def tree(root):
    """Every file under root as a set of POSIX-style relative paths."""
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def recorded_calls_for(folder, note_id):
    """Every research or no-research value any JSON file under `folder` holds for `note_id`.

    Finds `{"<id>": "<call>"}` entries and `{"id": "<id>", ...: "<call>"}` records at any depth.
    """
    found = []

    def walk(node):
        if isinstance(node, dict):
            for key, value in node.items():
                if key == note_id and isinstance(value, str):
                    found.append(value)
            if node.get("id") == note_id:
                found.extend(v for v in node.values() if isinstance(v, str))
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for path in folder.rglob("*"):
        if path.is_file() and path.suffix in (".json", ".jsonl"):
            for line in path.read_text(encoding="utf-8-sig").splitlines():
                try:
                    walk(json.loads(line))
                except ValueError:
                    pass
            try:
                walk(json.loads(path.read_text(encoding="utf-8-sig")))
            except ValueError:
                pass
    return [value for value in found if value in ("research", "no research")]
