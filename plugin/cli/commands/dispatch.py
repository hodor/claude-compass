"""`compass dispatch` - one agent task on the cheapest model family that fits.

`compass dispatch --explain <agent> --task TASK-NNN [--plan <plan file>]
[--complexity <letter>]` prints one line describing the routing choice for
that task and runs nothing: the agent, the task, its size letter, the model
families enabled and present on this machine, the starting family, its
resolved model from the model policy, the families the task may climb to,
and the reason. It reads the plan file and the project's model policy and
writes nothing: no route-log row, no report, no vault file.

The size letter comes from the task line of the plan named by `--plan`, or
from `--complexity` when that is given, which overrides the plan read for
ad-hoc work. A task whose letter is found nowhere is treated as medium with
a warning. The letter sets a ceiling on how far up the cost order a task may
climb, never where it starts: every task starts on the cheapest enabled
family present on this machine.

A dispatch without `--explain` writes that requirement to stderr and exits 1.
"""

import sys
from pathlib import Path

import modelslib
import planlib
import routinglib

USAGE = """usage: compass dispatch --explain <agent> --task TASK-NNN [--plan <plan file>] [--complexity <letter>]

Print the routing choice for one task without running anything.
"""

# Argument flag -> the option key it fills.
_FLAGS = {"--task": "task", "--plan": "plan", "--complexity": "complexity"}


def records_usage(args):
    """`--explain` only reads, so it records no invocation."""
    return "--explain" not in args and "-e" not in args


def _parse(args):
    """`(options, error)` from the arguments, without raising."""
    options = {"explain": False, "agent": None, "task": None, "plan": None,
               "complexity": None}
    rest = list(args)
    while rest:
        arg = rest.pop(0)
        if arg in ("--explain", "-e"):
            options["explain"] = True
            continue
        name, separator, inline = arg.partition("=")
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


def run(args):
    options, error = _parse(args)
    if error:
        sys.stderr.write(f"compass dispatch: {error}\n{USAGE}")
        return 1
    agent = options["agent"]
    if not agent:
        sys.stderr.write(f"compass dispatch: name one agent\n{USAGE}")
        return 1
    if _has_space(agent):
        sys.stderr.write(
            "compass dispatch: the agent name must be one word\n")
        return 1
    if not options["explain"]:
        sys.stderr.write(
            "compass dispatch: the run path is not built yet; --explain "
            "prints the routing choice for one task and runs nothing\n")
        return 1
    if not options["task"]:
        sys.stderr.write(
            f"compass dispatch: --explain needs --task TASK-NNN\n{USAGE}")
        return 1
    if _has_space(options["task"]):
        sys.stderr.write(
            "compass dispatch: the task id must be one word\n")
        return 1

    warnings = []
    letter, letter_source, error = _task_letter(
        options["task"], options["plan"], options["complexity"], warnings)
    if error:
        sys.stderr.write(f"compass dispatch: {error}\n")
        return 1
    policy, policy_warnings = routinglib.load_policy()
    warnings.extend(policy_warnings)
    config, config_warnings = modelslib.load_project_config()
    warnings.extend(config_warnings)
    choice = routinglib.choose(
        agent, options["task"], letter, policy, config=config,
        letter_source=letter_source, warnings=warnings)
    sys.stdout.write(_render(choice) + "\n")
    for warning in warnings:
        sys.stderr.write(f"compass dispatch: {warning}\n")
    return 0
