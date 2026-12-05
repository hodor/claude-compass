"""`compass dispatch` - one agent task on the cheapest model family that fits.

`compass dispatch --explain <agent> --task TASK-NNN [--plan <plan file>]
[--complexity <letter>]` prints one line describing the routing choice for
that task and runs nothing: the agent, the task, its size letter, the model
families enabled and present on this machine, the starting family, its
resolved model from the model policy, the families the task may climb to,
and the reason. It reads the plan file and the project's model policy and
writes nothing: no route-log row, no report, no vault file.

`compass dispatch <agent> --task TASK-NNN [--plan <plan file>]
[--complexity <letter>]` runs the task: it walks the families the task's
ceiling allows, one headless child per family, stops at the first success,
records one row per attempt in `.compass/meta/route-log.jsonl`, writes the
last child's final message to `.compass/tmp/dispatch/<dispatch id>/report.md`,
and prints one header line naming the family, model, attempt count, scope and
reason, then the report. A child that exits 0 is measured against the task's
`files:` list in the plan; a path outside that list, a deletion under
`.compass/`, or a worktree whose changes cannot be read fails the run and
names the offending path. A walk that never succeeds, and a run whose scope
check does not pass, exits 1.

`--brief <one line>` and `--files <path[,path]>` carry work that has no plan
task: the brief is the child's instruction, the files list is what the scope
check measures, and the task id is the run's label on every route row.
`--brief` may be given with `--plan`, which still supplies the task's size and
declared files, but `--files` with `--plan` is refused, because two
declarations of what the run may write could let the scope check pass on the
wrong one. An empty or multi-line brief is a dispatcher error, and a brief
with neither a plan nor a files list leaves the run unmeasured.

`compass dispatch --probe` prints each model family with its CLI path or
`absent` and its version line when the CLI answers one cheaply. It asks
nothing and writes nothing.

The size letter comes from the task line of the plan named by `--plan`, or
from `--complexity` when that is given, which overrides the plan read for
ad-hoc work. A task whose letter is found nowhere is treated as medium with
a warning. The letter sets a ceiling on how far up the cost order a task may
climb, never where it starts: every task starts on the cheapest enabled
family present on this machine.
"""

import sys
from pathlib import Path

import dispatchlib
import modelslib
import planlib
import routinglib
import vaultlib

USAGE = """usage: compass dispatch --explain <agent> --task TASK-NNN [--plan <plan file>] [--complexity <letter>]
       compass dispatch <agent> --task TASK-NNN [--plan <plan file>] [--brief <one line>] [--complexity <letter>]
       compass dispatch <agent> --task <label> --brief <one line> --files <path[,path]> [--complexity <letter>]
       compass dispatch --probe

Choose the cheapest model family that fits one task. With --explain, print the
choice and run nothing. Without it, run the task on the first family of the
walk that succeeds and record every attempt. --brief carries a one-line
instruction for work with no plan task, --files declares the paths that work
may write, and --probe prints each family, its CLI path or absent, and its
version.
"""

# Argument flag -> the option key it fills. `--brief` and `--files` are read
# separately, because a brief may be empty up to the point it is validated and
# a files list may be empty.
_FLAGS = {"--task": "task", "--plan": "plan", "--complexity": "complexity"}


def records_usage(args):
    """`--explain` and `--probe` only read, so they record no invocation."""
    return not any(arg in ("--explain", "-e", "--probe") for arg in args)


def _split_files(value):
    """The paths a `--files` value names: comma separated, trimmed, with an
    empty value naming no path at all, so a run that may write nothing says
    so instead of writing unmeasured."""
    return [part.strip() for part in str(value).split(",") if part.strip()]


def _brief_problem(brief):
    """Why `brief` cannot be used, or None when it is one non-empty line."""
    if brief is None:
        return None
    if not brief.strip():
        return "the brief is empty; give one line of instruction"
    if "\n" in brief or "\r" in brief:
        return "the brief must be one line, since it travels as one argument"
    return None


def _parse(args):
    """`(options, error)` from the arguments, without raising."""
    options = {"explain": False, "probe": False, "agent": None, "task": None,
               "plan": None, "complexity": None, "brief": None,
               "files": None}
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg in ("--explain", "-e"):
            options["explain"] = True
            continue
        if arg == "--probe":
            options["probe"] = True
            continue
        name, separator, inline = arg.partition("=")
        if name == "--brief":
            if separator:
                value = inline
            elif rest:
                value = rest.pop(0)
            else:
                return None, "--brief needs a value"
            if not separator and value.startswith("-"):
                return None, "--brief needs a value"
            options["brief"] = value
            continue
        if name == "--files":
            if separator:
                value = inline
            elif rest:
                value = rest.pop(0)
            else:
                return None, "--files needs a value"
            if not separator and value.startswith("-"):
                return None, "--files needs a value"
            options["files"] = _split_files(value)
            continue
        if name in _FLAGS:
            if separator:
                value = inline
            elif rest:
                value = rest.pop(0)
            else:
                return None, f"{name} needs a value"
            if not value or value.startswith("-"):
                return None, f"{name} needs a value"
            options[_FLAGS[name]] = value
            continue
        if arg.startswith("-"):
            return None, f"unknown argument {arg}"
        if options["agent"] is None:
            options["agent"] = arg
        else:
            return None, (f"more than one agent named: {options['agent']} "
                          f"and {arg}")
    return options, None


def _has_space(value):
    """Whether a name carries whitespace, which would break the one-line
    report and names no real agent or task."""
    return any(char.isspace() for char in value)


def _task_letter(task, plan_path, complexity, warnings):
    """`(letter, source or None, error or None)` for the task's size.

    `source` is the clause the printed reason names: where the letter came
    from, or why the task was treated as medium. A size read from
    `--complexity` wins over the plan. A task whose size is missing,
    unreadable or unknown is treated as medium, with a warning naming why.
    Only a plan file that cannot be read at all is an error.
    """
    if complexity is not None:
        letter = complexity.strip().upper()
        if letter in routinglib.CLIMB_CEILING:
            return letter, "--complexity", None
        warnings.append(
            f"the size '{complexity}' given by --complexity is not XS, S, M "
            f"or L, so the task is treated as medium")
        return (routinglib.MEDIUM_LETTER,
                f"--complexity said '{complexity}', which is not a size", None)
    if plan_path is None:
        warnings.append(
            f"no --plan file and no --complexity were given, so {task} is "
            f"treated as medium")
        return (routinglib.MEDIUM_LETTER,
                "no --plan file and no --complexity were given", None)
    try:
        text = Path(plan_path).read_text(encoding="utf-8-sig")
    except (OSError, ValueError) as exc:
        return None, None, f"cannot read the plan file {plan_path}: {exc}"
    name = Path(plan_path).name
    wanted = task.strip().upper()
    for task_id, letter in planlib.task_letters(text).items():
        if task_id.strip().upper() != wanted:
            continue
        if not letter:
            warnings.append(
                f"{task} names no size in {name}, so it is treated as medium")
            return (routinglib.MEDIUM_LETTER,
                    f"plan {name} names no size for it", None)
        value = letter.strip().upper()
        if value in routinglib.CLIMB_CEILING:
            return value, f"plan {name}", None
        warnings.append(
            f"{task} names the size '{letter}' in {name}, which is not XS, S, "
            f"M or L, so it is treated as medium")
        return (routinglib.MEDIUM_LETTER,
                f"plan {name} said '{letter}', which is not a size", None)
    warnings.append(
        f"{task} is not a task line of {name}, so it is treated as medium")
    return (routinglib.MEDIUM_LETTER,
            f"{task} is not a task line of {name}", None)


def _render(choice):
    """The one-line choice: every field a reader needs, the reason last."""
    enabled = ",".join(choice["enabled"]) or "none"
    walk = ",".join(choice["walk"]) or "none"
    return (
        f"explain: agent={choice['agent']} task={choice['task']} "
        f"size={choice['letter']} enabled={enabled} "
        f"start={choice['family'] or 'none'} host={choice['host'] or 'none'} "
        f"model={choice['model'] or 'none'} walk={walk} "
        f"reason={choice['reason']}")


def _probe_rows():
    """Print one line per family and return 0. Read-only."""
    for row in dispatchlib.probe():
        cli = row["cli"] if row["present"] and row["cli"] else "absent"
        version = row["version"] or "none"
        sys.stdout.write(
            f"probe: family={row['family']} cli={cli} version={version}\n")
    return 0


def _header(result):
    """The one line a run prints before its report."""
    family = result["family"] or "none"
    model = result["model"] or "none"
    scope = result.get("scope") or "none"
    return (
        f"dispatch: id={result['id']} agent={result['agent']} "
        f"task={result['task']} family={family} model={model} "
        f"attempts={len(result['attempts'])} scope={scope} "
        f"reason={result['reason']}")


def _attempt_notes(result):
    """One stderr line per attempt that did not start a model run cleanly."""
    for row in result["attempts"]:
        if row["outcome"] == dispatchlib.OUTCOME_OK:
            continue
        failure = f" ({row['failure']})" if row.get("failure") else ""
        sys.stderr.write(
            f"compass dispatch: attempt {row['attempt']} on {row['family']} "
            f"ended {row['outcome']}{failure}\n")


def _scope_note(result):
    """One stderr line when the scope check did not pass, naming the paths
    that made the run fail."""
    state = result.get("scope")
    if state not in (dispatchlib.SCOPE_FAILED, dispatchlib.SCOPE_UNKNOWN):
        return
    message = result.get("scope_message") or "the run could not be measured"
    sys.stderr.write(f"compass dispatch: scope {state}: {message}\n")


def _run_path(options, choice, config, warnings):
    """Run the chosen walk, print the header and report, and return the exit
    code: 0 only when an attempt succeeded."""
    if not choice["walk"]:
        sys.stderr.write(
            f"compass dispatch: no enabled family's command is present on "
            f"this machine, so nothing can run {options['task']}; --probe "
            f"names what is missing\n")
        for warning in warnings:
            sys.stderr.write(f"compass dispatch: {warning}\n")
        return 1
    try:
        vault_root = vaultlib.find_vault_root()
    except Exception as exc:
        sys.stderr.write(
            f"compass dispatch: no .compass vault to record the dispatch "
            f"into: {exc}\n")
        return 1
    plan = None
    if options["plan"] is not None:
        plan = str(Path(options["plan"]).resolve())
    try:
        result = dispatchlib.run(
            options["agent"], options["task"], choice["walk"],
            config=dispatchlib.load_config(vault_root),
            vault_root=vault_root, project_root=vault_root.parent,
            plan=plan, brief=options["brief"], files=options["files"],
            model_config=config)
    except dispatchlib.DispatcherError as exc:
        sys.stderr.write(f"compass dispatch: {exc}\n")
        return 1
    warnings.extend(w for w in result["warnings"] if w not in warnings)
    sys.stdout.write(_header(result) + "\n")
    if result["report"]:
        sys.stdout.write(result["report"])
        if not result["report"].endswith("\n"):
            sys.stdout.write("\n")
    _attempt_notes(result)
    _scope_note(result)
    for warning in warnings:
        sys.stderr.write(f"compass dispatch: {warning}\n")
    succeeded = (result["outcome"] == dispatchlib.OUTCOME_OK
                 and result.get("scope") == dispatchlib.SCOPE_OK)
    return 0 if succeeded else 1


def run(args):
    options, error = _parse(args)
    if error:
        sys.stderr.write(f"compass dispatch: {error}\n{USAGE}")
        return 1
    agent = options["agent"]
    warnings = []
    if options["probe"]:
        return _probe_rows()
    policy, policy_warnings = routinglib.load_policy()
    warnings.extend(policy_warnings)
    if not agent:
        sys.stderr.write(f"compass dispatch: name one agent\n{USAGE}")
        return 1
    if _has_space(agent):
        sys.stderr.write(
            "compass dispatch: the agent name must be one word\n")
        return 1
    if not options["task"]:
        if options["explain"]:
            sys.stderr.write(
                f"compass dispatch: --explain needs --task TASK-NNN\n{USAGE}")
        else:
            sys.stderr.write(
                f"compass dispatch: needs --task TASK-NNN\n{USAGE}")
        return 1
    if _has_space(options["task"]):
        sys.stderr.write(
            "compass dispatch: the task id must be one word\n")
        return 1
    if options["files"] is not None and options["plan"] is not None:
        sys.stderr.write(
            "compass dispatch: --files and --plan both declare what this run "
            "may write, so give one of them\n")
        return 1
    problem = _brief_problem(options["brief"])
    if problem:
        sys.stderr.write(f"compass dispatch: {problem}\n")
        return 1

    letter, letter_source, error = _task_letter(
        options["task"], options["plan"], options["complexity"], warnings)
    if error:
        sys.stderr.write(f"compass dispatch: {error}\n")
        return 1
    config, config_warnings = modelslib.load_project_config()
    warnings.extend(config_warnings)
    choice = routinglib.choose(
        agent, options["task"], letter, policy, config=config,
        letter_source=letter_source, warnings=warnings)
    if not options["explain"]:
        return _run_path(options, choice, config, warnings)
    sys.stdout.write(_render(choice) + "\n")
    for warning in warnings:
        sys.stderr.write(f"compass dispatch: {warning}\n")
    return 0
