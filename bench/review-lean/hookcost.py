"""What one `compass turn` hook costs a tool call, run as Claude Code runs it.

    python hookcost.py <plugin folder> [runs]

It copies the plugin's command line into a scratch project, then runs the
PreToolUse `turn` command of the plugin's `hooks.json` under bash with a tool
call on stdin, and prints the median wall time and processor time of the whole
process tree. Cases: the project has no review folder; its open review belongs
to another session; its open review belongs to the calling session.
"""

import ctypes
import json
import os
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

PLUGIN = Path(sys.argv[1]).resolve()
RUNS = int(sys.argv[2]) if len(sys.argv) > 2 else 40
BASH = shutil.which("bash")
KERNEL = ctypes.WinDLL("kernel32")
KERNEL.CreateJobObjectW.restype = wintypes.HANDLE


class Accounting(ctypes.Structure):
    _fields_ = [("user", ctypes.c_int64), ("kernel", ctypes.c_int64), ("period_user", ctypes.c_int64),
                ("period_kernel", ctypes.c_int64), ("faults", wintypes.DWORD), ("total", wintypes.DWORD),
                ("active", wintypes.DWORD), ("ended", wintypes.DWORD)]


def run_counted(command, text, env, cwd):
    """`(wall ms, processor ms, processes, stdout)` of one bash command."""
    job = KERNEL.CreateJobObjectW(None, None)
    began = time.perf_counter()
    process = subprocess.Popen([BASH, "-c", "read -r _; " + command], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=cwd)
    # The first line holds the command back until the process is in the job.
    KERNEL.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(process._handle)))
    out, err = process.communicate(b"go\n" + text)
    wall = (time.perf_counter() - began) * 1000
    spent = Accounting()
    KERNEL.QueryInformationJobObject(wintypes.HANDLE(job), 1, ctypes.byref(spent), ctypes.sizeof(spent), None)
    KERNEL.CloseHandle(wintypes.HANDLE(job))
    if process.returncode:
        raise SystemExit(f"the hook failed: {err.decode()}")
    return wall, (spent.user + spent.kernel) / 1e4, spent.total, out


def main():
    hooks = json.loads((PLUGIN / "hooks" / "hooks.json").read_text(encoding="utf-8"))["hooks"]["PreToolUse"]
    command = next(h["command"] for entry in hooks for h in entry["hooks"] if "turn" in h["command"])
    with tempfile.TemporaryDirectory() as folder:
        project = Path(folder).resolve() / "project"
        cli = project / ".claude" / "cli"
        shutil.copytree(PLUGIN / "cli", cli, ignore=shutil.ignore_patterns("tests", "__pycache__"))
        (project / ".compass").mkdir()
        env = {**os.environ, "CLAUDE_PROJECT_DIR": project.as_posix(), "COMPASS_HOME": str(Path(folder) / "home"),
               "COMPASS_NO_LAUNCH": "1"}
        event = json.dumps({"session_id": "session-one", "transcript_path": "/tmp/t.jsonl", "cwd": str(project),
                            "hook_event_name": "PreToolUse", "tool_name": "Bash",
                            "tool_input": {"command": "python -m pytest -q " + "x" * 400}}).encode("utf-8")

        def measure(label):
            run_counted(command, event, env, project)
            found = [run_counted(command, event, env, project) for _ in range(RUNS)]
            print(f"{label:34} wall {statistics.median(f[0] for f in found):6.1f} ms   processor "
                  f"{statistics.mean(f[1] for f in found):6.1f} ms   processes {found[-1][2]}", flush=True)

        measure("no review folder")
        setup = ("import sys; sys.path.insert(0, sys.argv[1]); import reviewlib\n"
                 "document = __import__('pathlib').Path(sys.argv[2]) / 'specs' / 'a.html'\n"
                 "document.parent.mkdir(exist_ok=True); document.write_text('<p>a</p>')\n"
                 "request, path = reviewlib.write_request(sys.argv[2], 'web', sys.argv[2], document, 'a',"
                 " commit='0' * 40, session=sys.argv[3], revisable=True)\n"
                 "reviewlib.set_owner(path, sys.argv[3])\n")
        for label, owner in (("review of another session", "session-two"), ("review of this session", "session-one")):
            subprocess.run([sys.executable, "-c", setup, str(cli), str(project / ".compass"), owner], check=True,
                           env=env)
            if owner == "session-one":
                # A turn under way in a process that runs, as a tool call finds it.
                record = project / ".compass" / "tmp" / "turns" / f"{owner}.json"
                record.parent.mkdir(parents=True, exist_ok=True)
                record.write_text(json.dumps({"state": "running", "at": 1.0, "ended_at": None, "pid": os.getpid(),
                                              "last": ""}), encoding="utf-8")
                measure(label)
                if json.loads(record.read_text(encoding="utf-8"))["at"] == 1.0:
                    raise SystemExit("the hook did not record the tool call")
            else:
                measure(label)


main()
