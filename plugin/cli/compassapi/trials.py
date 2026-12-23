"""Trials: keep a trial of a project's own tasks and compare its runs.

A trial is a fixed list of tasks, each a label, a prompt, a test command and a
start commit, run three times each: `with-1` of every task, then `with-2` of
every task, both with Compass, then `without-1` of every task. It lives in
`<Compass home>/token-trials/<project name>/<trial id>/`: `trial.json`, the
`runs/` folder of run folders and each run's saved files. Compass home is
`sessionslib.compass_home()`. The project name is at most 25 characters: the
start of the project folder's name and a hash of the main checkout's path, so
a subfolder or a linked worktree of the project finds the same trials, and a
run folder is short enough for git whatever that path is. The id is the UTC creation time `YYYYMMDD-HHMMSS`, with `-2`, `-3` added for
a second trial in the same second.

`new(project, label)` makes a trial, `add_task` adds a task until the first run
starts, and `load` and `listing` read trials back. `next_run(trial)` names the
run to do as `{task, slot, arm, attempt}`, `open_run` marks it open with its
folder and base commit, and `record_run` or `drop_run` closes it. A result
whose `arm_check` is not `ok` is kept under `rejected`, and its slot comes
again with the next attempt number; `run_name(run)` is the folder name of one
attempt. `leave`, `left` and `clear_left` keep the run folders still to remove.

`compare(trial)` gives the figures of each recorded run and three results over
the complete tasks, those with all three slots recorded. The measure is the
list-price cost, or the tokens when a recorded run holds a model with no price.
The chance change is the median size `abs(log ratio)` of `with-2 / with-1`,
the change an identical run shows. Compass's change is the median signed log
of `with-1 / without-1`, and counts only when its size is larger than the
chance change. The verdict on tests is a two-sided sign test on the tasks that
passed in one of `with-1` and `without-1` only, and counts only when those
tasks outnumber the tasks whose result differs between `with-1` and `with-2`.
The comparison holds labels, numbers and verdicts, and no prompt, command,
path or session id.
"""

import hashlib
import json
import math
import os
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

import sessionslib
import vaultlib
from compassapi import parts, readings

SCHEMA = 1
SUBDIR = "token-trials"
FILE = "trial.json"
LATEST = "latest"
MAX_TASK_LABEL = 40
_STEM = 12
_DIGEST = 12

SLOTS = (("with-1", "with"), ("with-2", "with"), ("without-1", "without"))
ARM_OK = "ok"
MIN_TASKS = 5
P_LIMIT = 0.05

MEASURE_COST = "cost"
MEASURE_TOKENS = "tokens"
TOO_FEW = "too few tasks"
COSTS_MORE = "Compass costs more"
COSTS_LESS = "Compass costs less"
INSIDE_CHANCE = "inside the chance change"
PASSES_MORE = "Compass passes more"
PASSES_FEWER = "Compass passes fewer"
NO_RESULT = "no result"

_COMMIT = re.compile(r"(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})")
_DAMAGED = "damaged"
_FIELDS = {"tasks": list, "started": dict, "recorded": list, "rejected": list,
           "left": list, "open": (dict, type(None)),
           "label": (str, type(None))}
_RUN_KEYS = ("task", "slot", "arm", "attempt")
_TEST_KEYS = ("exit", "passed", "failed", "timed_out")
_TOKEN_KEYS = ("input", "output", "cache_read", "cache_write",
               "cache_write_1h")


class TrialError(Exception):
    """A trial cannot be used or changed as asked. The message holds no label,
    prompt or test command."""


def _root(project: Union[str, Path]) -> Path:
    """The main checkout of the project holding `project`. A folder with no
    vault at or above it stands for the root of the git worktree around it."""
    start = Path(project).resolve()
    try:
        vaultlib.find_vault_root(start, honor_env=False)
    except FileNotFoundError:
        start = next((folder for folder in (start, *start.parents)
                      if (folder / ".git").exists()), start)
    return readings._project_root(start)


def _project_name(root: Path) -> str:
    """The folder name of the trials of the project at `root`: at most `_STEM`
    ASCII letters, digits and dashes of the folder's name, then `_DIGEST` hex
    digits of a SHA-256 of its whole resolved path."""
    root = root.resolve()
    digest = hashlib.sha256(os.path.normcase(str(root)).encode(
        "utf-8", "surrogatepass")).hexdigest()[:_DIGEST]
    stem = re.sub(r"[^A-Za-z0-9]+", "-", root.name)[:_STEM].strip("-")
    return "%s-%s" % (stem, digest) if stem else digest


def _trials_dir(project: Union[str, Path]) -> Path:
    return sessionslib.compass_home() / SUBDIR / _project_name(_root(project))


def folder(project: Union[str, Path], trial_id: str) -> Path:
    """The folder of the trial `trial_id`."""
    return _trials_dir(project) / trial_id


def _problem(data: Any) -> Optional[str]:
    """Why a parsed file is not a trial this module reads, or None."""
    if not isinstance(data, dict) or type(data.get("schema")) is not int:
        return _DAMAGED
    if data["schema"] > SCHEMA:
        return "of schema %d, and this Compass reads up to %d" % (
            data["schema"], SCHEMA)
    if not all(isinstance(data.get(name), kind)
               for name, kind in _FIELDS.items()):
        return _DAMAGED
    opened = [] if data["open"] is None else [data["open"]]
    runs = data["recorded"] + data["rejected"]
    if not all(isinstance(task, dict) and "label" in task
               for task in data["tasks"]) \
            or not all(isinstance(run, dict) and set(_RUN_KEYS) <= set(run)
                       for run in runs + opened) \
            or not all(isinstance(run.get("result"), dict) for run in runs):
        return _DAMAGED
    return None


def _read(path: Path) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    try:
        data = json.loads(path.read_bytes().decode("utf-8-sig"))
    except (OSError, ValueError, RecursionError):
        return None, _DAMAGED
    problem = _problem(data)
    return (None, problem) if problem else (data, None)


def _write(trial_folder: Path, trial: Dict[str, Any]) -> None:
    """Write `trial.json` under a temporary name and rename it."""
    temporary = trial_folder / (".%s.%d.tmp" % (FILE, os.getpid()))
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(trial, handle, indent=1)
            handle.write("\n")
        os.replace(temporary, trial_folder / FILE)
    finally:
        if temporary.exists():
            temporary.unlink()


def _save(project: Union[str, Path], trial: Dict[str, Any]) -> None:
    _write(folder(project, trial["id"]), trial)


def new(project: Union[str, Path], label: Optional[str] = None) -> str:
    """Make a trial with no task and return its id. Raises
    `readings.ReadingError` for a label out of rule."""
    label = readings.check_label(label)
    parent = _trials_dir(project)
    parent.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    number = 1
    while True:
        trial_id = stamp if number == 1 else "%s-%d" % (stamp, number)
        try:
            (parent / trial_id).mkdir()
            break
        except FileExistsError:
            number += 1
    (parent / trial_id / "runs").mkdir()
    _write(parent / trial_id, {
        "schema": SCHEMA, "id": trial_id, "label": label, "tasks": [],
        "started": {}, "open": None, "recorded": [], "rejected": [],
        "left": []})
    return trial_id


def _ids(project: Union[str, Path]) -> List[str]:
    """The ids of the project's trials, oldest first."""
    try:
        found = [path.name for path in _trials_dir(project).iterdir()
                 if readings._ID.match(path.name) and (path / FILE).is_file()]
    except OSError:
        return []
    return sorted(found, key=readings._order)


def listing(project: Union[str, Path]) -> List[Dict[str, Any]]:
    """The trials of the project, oldest first. A row has `id`, `damaged` and,
    for a trial that reads, `label`, `tasks` and `runs_done`; a damaged row
    has `reason`, which names the schema of a newer trial."""
    rows = []
    for trial_id in _ids(project):
        data, problem = _read(folder(project, trial_id) / FILE)
        if data is None:
            rows.append({"id": trial_id, "damaged": True, "reason": problem})
        else:
            rows.append({"id": trial_id, "damaged": False,
                         "label": data["label"], "tasks": len(data["tasks"]),
                         "runs_done": len(data["recorded"])})
    return rows


def load(project: Union[str, Path], trial_id: str = LATEST) -> Dict[str, Any]:
    """The trial `trial_id`, `latest` naming the newest whose file parses.
    Raises `TrialError` when there is none, the file is damaged or the trial
    has a higher schema."""
    if trial_id == LATEST:
        found = [row["id"] for row in listing(project)
                 if row.get("reason") != _DAMAGED]
        if not found:
            raise TrialError("no trial")
        trial_id = found[-1]
    elif not isinstance(trial_id, str) or not readings._ID.match(trial_id):
        raise TrialError("that is not the id of a trial")
    path = folder(project, trial_id) / FILE
    if not path.is_file():
        raise TrialError("no trial with that id")
    data, problem = _read(path)
    if data is None:
        raise TrialError("that trial is %s" % problem)
    data["id"] = trial_id
    return data


def add_task(project: Union[str, Path], trial_id: str, label: str,
             prompt: str, test: str, start: str) -> int:
    """Add a task and return its number, counted from 1. `label` is at most 40
    printable ASCII characters and `start` a full commit id. Raises
    `TrialError` once a run has started."""
    trial = load(project, trial_id)
    if trial["started"]:
        raise TrialError("a run has started, so the list of tasks is fixed")
    if not isinstance(label, str) or len(label) > MAX_TASK_LABEL \
            or not all(32 <= ord(char) < 127 for char in label):
        raise TrialError("a task label is at most %d printable ASCII "
                         "characters" % MAX_TASK_LABEL)
    if not isinstance(start, str) or not _COMMIT.fullmatch(start):
        raise TrialError("the start of a task is a full commit id")
    trial["tasks"].append(
        {"label": label, "prompt": prompt, "test": test, "start": start})
    _save(project, trial)
    return len(trial["tasks"])


def _slot_key(task: int, slot: str) -> str:
    return "%d:%s" % (task, slot)


def next_run(trial: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """The open run when there is one, else the first slot with no recorded
    result, slot by slot over the whole list of tasks; None when every slot is
    recorded."""
    if trial["open"] is not None:
        return {key: trial["open"][key] for key in _RUN_KEYS}
    recorded = {(run["task"], run["slot"]) for run in trial["recorded"]}
    for slot, arm in SLOTS:
        for task in range(1, len(trial["tasks"]) + 1):
            if (task, slot) not in recorded:
                attempt = trial["started"].get(_slot_key(task, slot), 0) + 1
                return {"task": task, "slot": slot, "arm": arm,
                        "attempt": attempt}
    return None


def run_name(run: Dict[str, Any]) -> str:
    """The folder name of one attempt at a run: `t<task>-<slot>-a<attempt>`."""
    return "t%d-%s-a%d" % (run["task"], run["slot"], run["attempt"])


def open_run(project: Union[str, Path], trial_id: str, run: Dict[str, Any],
             folder: Union[str, Path], base: str) -> None:
    """Mark `run`, the one `next_run` names, as open in `folder` at the commit
    `base`."""
    trial = load(project, trial_id)
    if trial["open"] is not None:
        raise TrialError("a run is already open")
    named = {key: run.get(key) for key in _RUN_KEYS}
    if named != next_run(trial):
        raise TrialError("that is not the next run of the trial")
    trial["started"][_slot_key(named["task"], named["slot"])] = named["attempt"]
    trial["open"] = dict(named, folder=str(folder), base=str(base))
    _save(project, trial)


def _open_trial(project: Union[str, Path], trial_id: str) -> Dict[str, Any]:
    trial = load(project, trial_id)
    if trial["open"] is None:
        raise TrialError("no run is open")
    return trial


def record_run(project: Union[str, Path], trial_id: str,
               result: Dict[str, Any]) -> None:
    """Store the result of the open run and close it. A result whose
    `arm_check` is not `ok` goes under `rejected` with that as its reason."""
    trial = _open_trial(project, trial_id)
    entry = dict(trial["open"], result=result)
    if result["arm_check"] == ARM_OK:
        trial["recorded"].append(entry)
    else:
        trial["rejected"].append(dict(entry, reason=result["arm_check"]))
    trial["open"] = None
    _save(project, trial)


def drop_run(project: Union[str, Path], trial_id: str) -> None:
    """Close the open run with no result, so its slot comes again."""
    trial = _open_trial(project, trial_id)
    trial["open"] = None
    _save(project, trial)


def leave(project: Union[str, Path], trial_id: str,
          folder: Union[str, Path]) -> None:
    """Keep a run folder that could not be removed."""
    trial = load(project, trial_id)
    if str(folder) not in trial["left"]:
        trial["left"].append(str(folder))
        _save(project, trial)


def left(trial: Dict[str, Any]) -> List[Path]:
    """The run folders still to remove."""
    return [Path(one) for one in trial["left"]]


def clear_left(project: Union[str, Path], trial_id: str,
               folder: Union[str, Path]) -> None:
    """Forget a left run folder once it is removed."""
    trial = load(project, trial_id)
    kept = [one for one in trial["left"] if Path(one) != Path(folder)]
    if kept != trial["left"]:
        trial["left"] = kept
        _save(project, trial)


def _unpriced(reading: Dict[str, Any]) -> bool:
    return bool(reading.get("unpriced_models")) or reading.get("cost_usd") is None


def _figures(result: Dict[str, Any], measure: str) -> Dict[str, Any]:
    reading = result["reading"]
    share = "token_share" if measure == MEASURE_TOKENS else "cost_share"
    group = reading["by_group"].get(parts.GROUP_COMPASS) or {}
    tests = {key: result["tests"].get(key) for key in _TEST_KEYS}
    return {"tokens": sum(reading["totals"].get(key, 0) for key in _TOKEN_KEYS),
            "cost_usd": reading.get("cost_usd"),
            "requests": reading["totals"]["requests"],
            "compass_share": group.get(share),
            "tests": tests,
            "passed": tests["exit"] == 0 and not tests["timed_out"]}


def _ratio(runs: Dict[str, Dict[str, Any]], top: str, bottom: str,
           measure: str) -> Optional[float]:
    key = "tokens" if measure == MEASURE_TOKENS else "cost_usd"
    above = runs.get(top, {}).get(key)
    below = runs.get(bottom, {}).get(key)
    if not above or not below:
        return None
    return above / below


def _percent(log_ratio: Optional[float]) -> Optional[float]:
    return None if log_ratio is None else (math.exp(log_ratio) - 1) * 100


def _middle(values: List[float]) -> Optional[float]:
    return statistics.median(values) if values else None


def _sign_test(one: int, other: int) -> Optional[float]:
    """The two-sided probability of a split at least this uneven when either
    side is as likely, None with nothing split."""
    count = one + other
    if not count:
        return None
    tail = sum(math.comb(count, i) for i in range(min(one, other) + 1))
    return min(1.0, 2 * tail / 2 ** count)


def _cost_verdict(complete: int, change: Optional[float],
                  chance: Optional[float]) -> str:
    if complete < MIN_TASKS or change is None or chance is None:
        return TOO_FEW
    if abs(change) > chance and not math.isclose(abs(change), chance):
        return COSTS_MORE if change > 0 else COSTS_LESS
    return INSIDE_CHANCE


def _tests_verdict(complete: int, with_only: int, without_only: int,
                   flips: int, p: Optional[float]) -> str:
    if complete < MIN_TASKS:
        return TOO_FEW
    if with_only + without_only > flips and p is not None and p < P_LIMIT:
        return PASSES_MORE if with_only > without_only else PASSES_FEWER
    return NO_RESULT


def _warnings(trial: Dict[str, Any], measure: str) -> List[str]:
    found = []
    if any(run["arm"] == "without" for run in trial["recorded"]):
        found.append("The runs without Compass came last, so what was learned "
                     "in the earlier runs helps them.")
    rejected = len(trial["rejected"])
    if rejected:
        found.append("%d %s rejected." % (
            rejected, "run was" if rejected == 1 else "runs were"))
    if any(run["result"].get("compass_changed")
           for run in trial["recorded"] + trial["rejected"]):
        found.append("Compass updated itself during a run.")
    if measure == MEASURE_TOKENS:
        found.append("A model has no price, so the runs are compared by tokens.")
    return found


def compare(trial: Dict[str, Any]) -> Dict[str, Any]:
    """The comparison of a loaded trial, as the module doc describes: the
    counts, `per_task`, `chance` (`percent`, `flips`), `change` (`percent`,
    `with_only`, `without_only`, `p`), `verdicts` (`cost`, `tests`) and
    `warnings`. A figure with nothing to rest on is None."""
    results = {(run["task"], run["slot"]): run["result"]
               for run in trial["recorded"]}
    measure = MEASURE_TOKENS if any(
        _unpriced(result["reading"])
        for result in results.values()) else MEASURE_COST
    per_task = []
    for number, task in enumerate(trial["tasks"], 1):
        runs = {slot: _figures(results[(number, slot)], measure)
                for slot, _arm in SLOTS if (number, slot) in results}
        per_task.append({
            "task": number, "label": task["label"],
            "complete": len(runs) == len(SLOTS), "runs": runs,
            "chance_ratio": _ratio(runs, "with-2", "with-1", measure),
            "compass_ratio": _ratio(runs, "with-1", "without-1", measure)})

    complete = [entry for entry in per_task if entry["complete"]]
    chance = _middle([abs(math.log(entry["chance_ratio"])) for entry in complete
                      if entry["chance_ratio"] is not None])
    change = _middle([math.log(entry["compass_ratio"]) for entry in complete
                      if entry["compass_ratio"] is not None])
    passed = [{slot: run["passed"] for slot, run in entry["runs"].items()}
              for entry in complete]
    flips = sum(one["with-1"] != one["with-2"] for one in passed)
    with_only = sum(one["with-1"] and not one["without-1"] for one in passed)
    without_only = sum(one["without-1"] and not one["with-1"] for one in passed)
    p = _sign_test(with_only, without_only)
    return {
        "kind": "trial", "schema": SCHEMA, "id": trial["id"],
        "label": trial["label"], "measure": measure,
        "tasks": len(per_task), "complete": len(complete),
        "runs_done": len(results), "runs_needed": len(SLOTS) * len(per_task),
        "rejected": len(trial["rejected"]), "per_task": per_task,
        "chance": {"percent": _percent(chance), "flips": flips},
        "change": {"percent": _percent(change), "with_only": with_only,
                   "without_only": without_only, "p": p},
        "verdicts": {
            "cost": _cost_verdict(len(complete), change, chance),
            "tests": _tests_verdict(len(complete), with_only, without_only,
                                    flips, p)},
        "warnings": _warnings(trial, measure)}
