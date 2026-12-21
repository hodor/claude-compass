"""Headless dispatch: one agent task on the cheapest model family that fits.

`run` walks the families the routing policy allows, one child process per
attempt, and stops at the first success. Each family has its own argv shape,
built by `build_argv`: DeepSeek is `dsh --profile headless <prompt>`, Claude
is `claude -p <prompt> --output-format json --strict-mcp-config` with the
agent's own installed `tools:` line passed as `--allowedTools`, Kimi is
`kimi -p <prompt> --output-format stream-json`, Gemini is
`gemini -p <prompt> --output-format stream-json` with an optional `-m <model>`,
and ChatGPT is
`codex exec --json -s workspace-write <prompt>`. A family whose command
`routinglib.launch_command` cannot find is skipped. Every child gets the
whole prompt as one argument, `stdin=DEVNULL` so a CLI that waits on a pipe
sees end of file at once, a hidden console on Windows, and the timeout from
`load_config`.

Failure is a code, never a message. A nonzero exit whose stderr carries
`dsh: <CODE>:` hands the task on with that code, as does a codex run printing
the usage-limit line or a `codex_error_info` field, a Kimi error title
(`Login required`, `No model configured`, `Provider rate limit`, `Provider
authentication error`), and a run past its timeout (`timeout`). A nonzero
exit with none of those markers is still a failed attempt and is recorded as
`exit`. Exit code 2, and an argv this module refuses to build, are dispatcher
bugs: the walk stops at once, because handing our own argument error to
another model would hide it.

A run may instead carry a brief for work that has no plan task: a one-line
instruction plus an explicit `files` declaration. The brief is the prompt in
place of the task's plan pointer, the scope check measures the run against
the `files` list instead of a plan line, and the run's `task` label still
names it on every route row. A brief and a plan may be given together, where
the plan still supplies the size and the declared files; `files` together
with a plan is refused, because two declarations of what the run may write
could let the scope check pass on the wrong one. An empty brief, a brief
that is not one line, and a brief given with no plan and no `files` are a
dispatcher error or an unmeasured run, never a model failure.

Each attempt appends one row to `.compass/meta/route-log.jsonl` (dispatch id,
time, agent, task, family, model, attempt, outcome, failure code, report
path). The last attempt's final message is written to
`.compass/tmp/dispatch/<dispatch id>/report.md`.

A run whose task line is in its plan also appends one station row when it
finishes, through `stationlib.dispatch_row`: the child's report supplies the
station and its counts, and the row adds the dispatch id, family, model,
outcome, scope, reason, dollars and cost state. The row is written once per
dispatch, and the attempts stay in the route log. A brief run with no plan
task writes no station row, because a synthetic label is not a plan task; its
route rows still record the run. The dollars come from `pricelib.price_row` on
the final attempt only when it succeeded, so a child's own figure or the
vendor table prices the row and a run with no usage records `usd: null` with
`cost_state: unknown`, never a zero.

A run always gives its child a worktree of its own:
`<repo>/.claude/worktrees/dispatch-<id>` at the commit HEAD named when the
run started. The child's working directory is that worktree, never the
checkout the orchestrator is reading, so a dispatched run cannot half-apply
work the human has not seen. A project that is not a git repository has no
worktree to give, and a worktree that cannot be created is no better: both
refuse the run with a message naming why, before any child starts. There is
no setting that runs a dispatch in the checkout. A refused run writes no
route row, because nothing ran.

A child that exits 0 is measured against the declaration it carries: the
task's own `files:` list in the plan, or a brief run's explicit `files`
list. `scope_check` reads every changed, added, renamed and deleted path from
`git status` in the child's worktree. Any path outside the list fails the run
and is named in the printed header, except Compass's own bookkeeping under
`.compass/` (usage record, capture settings, sync's indexes, run logs, the
`tmp/` scratch folder), which the child's hooks and CLI calls rewrite on
their own; any deletion under `.compass/` outside `tmp/` fails it whatever
the list declares; a task whose list is empty may change nothing. A
missing plan, a task line that names no files field, and a git command that
cannot answer all leave the run unmeasured, recorded as `scope: unknown` and
failed, because passing a run nobody measured is the defect this check
exists to catch. The scope state is written on the final route row when the
run changed anything or did not pass, and on the result and header always.

An isolated child gets an allowlisted environment rather than the whole
process environment: the variables an interpreter and a shell need to start,
the chosen family's own credential variable, and every `COMPASS_*` value.
A variable whose name carries `KEY`, `TOKEN`, `SECRET` or `PASSWORD` and is
not that family's credential is dropped, so one family's key never reaches
another family's child. A child running the researcher agent also keeps the
two research-source keys, `OPENALEX_API_KEY` and `SEMANTIC_SCHOLAR_API_KEY`,
and no other agent's child receives them.

The timeout is a project setting in `.compass/meta/dispatch.json` under
`timeout_seconds`; a missing, corrupt or partial file falls back to
`DEFAULT_CONFIG` in memory and never raises.
"""

import datetime
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import modelslib
import planlib
import pricelib
import proctree
import routinglib
import sourceslib
import stationlib
import vaultlib

# Tunables. `timeout_seconds` bounds one child; a dispatch that outlives it is
# killed and recorded as a `timeout` attempt. A run always takes a worktree
# of its own, so there is no setting that runs a dispatch in the checkout.
DEFAULT_CONFIG = {"timeout_seconds": 1800}

CONFIG_PARTS = ("meta", "dispatch.json")
LOG_PARTS = ("meta", "route-log.jsonl")
LOCK_PARTS = ("tmp", "route-log.lock")
REPORT_DIR_PARTS = ("tmp", "dispatch")
REPORT_NAME = "report.md"

# Where a dispatch's worktree sits under the repository root, and the prefix
# of its folder name.
DISPATCH_WORKTREE_DIR_PARTS = (".claude", "worktrees")
DISPATCH_WORKTREE_PREFIX = "dispatch-"

# The environment an isolated child gets: what an interpreter and a shell
# need to start. Everything else is dropped except the selected family's own
# credential variable and the `COMPASS_*` values the child needs.
ENV_ALLOWLIST = (
    "PATH", "PATHEXT", "SystemRoot", "SYSTEMROOT", "COMSPEC", "WINDIR",
    "HOME", "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "TEMP", "TMP", "TMPDIR",
    "APPDATA", "LOCALAPPDATA", "PROGRAMDATA", "PROGRAMFILES",
    "PROGRAMFILES(X86)", "COMMONPROGRAMFILES", "PROGRAMW6432",
    "NUMBER_OF_PROCESSORS", "PROCESSOR_ARCHITECTURE", "OS", "LANG", "LC_ALL",
    "LC_CTYPE", "PYTHONIOENCODING", "PYTHONUTF8", "PYTHONPATH", "PYTHONHOME",
    "VIRTUAL_ENV", "NODE_PATH", "NODE_OPTIONS", "TERM", "SHELL",
)

# The credential environment variables Compass passes to each family's CLI.
# Only DeepSeek names a credential variable here.
FAMILY_CREDENTIAL_ENV = {
    "deepseek": ("DEEPSEEK_API_KEY",),
    "claude": (),
    "kimi": (),
    "gemini": (),
    "chatgpt": (),
}

# The agent whose child receives the research-source keys, and the exact
# variable names it receives.
RESEARCH_KEY_AGENT = "researcher"
RESEARCH_KEY_ENV = ("OPENALEX_API_KEY", "SEMANTIC_SCHOLAR_API_KEY")

# The name parts that mark a value as a secret, so an unrelated key exported
# in the orchestrating process never reaches a child.
SENSITIVE_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.IGNORECASE)

# How long `probe` may spend on one `--version` inquiry, and how long a git
# command that writes a worktree may take.
PROBE_TIMEOUT_SECONDS = 10
GIT_TIMEOUT_SECONDS = 120

# The longest version line kept, so one chatty CLI cannot flood the probe.
VERSION_MAX_CHARS = 120

# The line a dsh child writes for a failure: `dsh: <CODE>: <message>`. dsh
# documents `code` as the machine-routable class to switch on, never the
# message; the terminal codes are QUOTA, AUTH, MISSING_CREDENTIAL,
# INVALID_CREDENTIAL, NO_ADAPTER and CONTEXT_WINDOW_EXCEEDED, and a code dsh
# retried in process (RATE_LIMIT, SERVER, TIMEOUT) that still ended the run
# reaches here too.
DSH_CODE_LINE = re.compile(r"^\s*dsh:\s*([A-Z][A-Z0-9_]*):", re.MULTILINE)

# codex's quota failure, read from the printed line (the apostrophe is a
# straight or a curly one depending on the CLI build) or from the run record
# field.
CODEX_USAGE_LIMIT_CODE = "usage_limit_exceeded"
CODEX_USAGE_LINE = re.compile(
    r"ERROR:\s*You.{0,2}ve hit your usage limit", re.IGNORECASE)
CODEX_ERROR_INFO = re.compile(r'"codex_error_info"\s*:\s*"([A-Za-z0-9_]+)"')

# Kimi's error titles, in the order the failure is looked for. Kimi prints a
# human title and no machine code, so the title is the recorded code.
KIMI_TITLES = (
    "Login required",
    "No model configured",
    "Provider rate limit",
    "Provider authentication error",
)

# Attempt outcomes on a route row.
OUTCOME_OK = "ok"
OUTCOME_FAILED = "failed"
OUTCOME_TIMEOUT = "timeout"
OUTCOME_ABSENT = "absent"
OUTCOME_DISPATCHER = "dispatcher"

# The failure codes that belong to the dispatcher rather than a model.
FAILURE_TIMEOUT = "timeout"
FAILURE_EXIT = "exit"
FAILURE_ABSENT = "absent"
FAILURE_DISPATCHER = "dispatcher"

# Scope results for a child that exited 0: every changed path is inside the
# task's files, at least one is not, or the worktree's changes could not be
# measured.
SCOPE_OK = "ok"
SCOPE_FAILED = "failed"
SCOPE_UNKNOWN = "unknown"

# The `files:` field of a task line, as an inline list.
_TASK_FILES = re.compile(r"(?:^|[\s,])files:\s*\[([^\]]*)\]")

# The frontmatter line naming an agent's tools.
_AGENT_TOOLS = re.compile(r"^tools:\s*(.+)$", re.MULTILINE)


class DispatcherError(Exception):
    """An attempt this build cannot make: an argv it refuses to build, a
    missing agent, task or vault. A dispatcher bug, never a model
    failure."""


def _config_path(vault_root):
    return Path(vault_root).joinpath(*CONFIG_PARTS)


def load_config(vault_root=None):
    """The dispatch config: `DEFAULT_CONFIG` overlaid with
    `.compass/meta/dispatch.json`. A missing vault, missing file, corrupt
    JSON or non-object value falls back to the shipped defaults. Never
    raises and never writes."""
    config = dict(DEFAULT_CONFIG)
    try:
        root = Path(vault_root) if vault_root else vaultlib.find_vault_root()
    except Exception:
        return config
    path = _config_path(root)
    if not path.is_file():
        return config
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return config
    if not isinstance(raw, dict):
        return config
    config.update(raw)
    return config


def timeout_seconds(config=None):
    """The positive timeout a child gets: `timeout_seconds` from the config,
    else the shipped default. A zero, negative, boolean or non-numeric value
    is refused in favor of the default."""
    value = None
    if isinstance(config, dict):
        value = config.get("timeout_seconds")
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or value <= 0):
        return float(DEFAULT_CONFIG["timeout_seconds"])
    return float(value)


def _now(now=None):
    return now or datetime.datetime.now(datetime.timezone.utc)


def now_iso(now=None):
    """An ISO timestamp with a `Z` suffix, the shape the route log uses."""
    return _now(now).isoformat().replace("+00:00", "Z")


def dispatch_id(now=None):
    """One dispatch's id: its UTC start second plus a short random tail, so
    two dispatches started in the same second stay two records."""
    stamp = _now(now).strftime("%Y%m%dT%H%M%SZ")
    return f"d-{stamp}-{uuid.uuid4().hex[:6]}"


def report_parts(dispatch):
    """The vault-relative parts of a dispatch's report path."""
    return (*REPORT_DIR_PARTS, dispatch, REPORT_NAME)


def report_relpath(dispatch):
    """The project-relative report path recorded on every route row."""
    return Path(".compass").joinpath(*report_parts(dispatch)).as_posix()


def agent_definition(agent, project_root=None):
    """The installed agent definition's text, or None.

    The project's `.claude/agents/<agent>.md` is the installed copy a user
    runs. The templates directory beside this CLI serves a checkout where
    the install has not materialized yet."""
    name = agent if isinstance(agent, str) else ""
    if not name or "/" in name or "\\" in name or name.startswith("."):
        return None
    candidates = []
    if project_root:
        candidates.append(
            Path(project_root) / ".claude" / "agents" / f"{name}.md")
    candidates.append(
        Path(__file__).resolve().parent.parent / "templates" / "agents"
        / f"{name}.md")
    for path in candidates:
        try:
            if path.is_file():
                return path.read_text(encoding="utf-8-sig")
        except (OSError, ValueError):
            continue
    return None


def agent_tools(agent, project_root=None):
    """The `tools:` value of the agent's installed definition, or None when
    the definition or the line is absent. Only the frontmatter block is
    read, so a `tools:` mention in the body is never mistaken for it."""
    text = agent_definition(agent, project_root=project_root)
    if not text:
        return None
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    if not lines or lines[0].strip() != "---":
        return None
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return None
    match = _AGENT_TOOLS.search("\n".join(lines[1:end]))
    if not match:
        return None
    value = match.group(1).strip()
    return value or None


def build_prompt(agent, task, plan=None, brief=None):
    """The one-line instruction handed to a dispatched child.

    It names the agent and the task, points at the plan when one is known,
    and states the two rules a child keeps on any family: stay inside the
    task's declared files and finish with the report section the agent
    definition requires. One line, because the prompt travels as a single
    command-line argument on every family.

    A brief replaces the plan pointer with the caller's own instruction, so
    work that has no plan task still gets a prompt; when a plan is given too,
    the child reads it for the task's size and declared files as well. Raises
    DispatcherError for an empty or multi-line brief."""
    if brief is not None:
        brief = _checked_brief(brief)
        where = f"Read the plan at {plan}. " if plan else ""
        return (
            f"Run Compass task {task} as the {agent} agent. {where}"
            f"Brief: {brief} "
            f"Follow the agent definition installed in this project, change "
            f"only the files the task declares, and end with the report "
            f"section the agent definition requires.")
    where = (
        f"Read the plan at {plan} and its task line."
        if plan else
        "Read the Compass plan that carries this task.")
    return (
        f"Run Compass task {task} as the {agent} agent. {where} "
        f"Follow the agent definition installed in this project, change only "
        f"the files the task declares, and end with the report section the "
        f"agent definition requires.")


def _checked_brief(brief):
    """`brief` when it is one non-empty line, else DispatcherError. A brief
    travels as one command-line argument on every family, so a newline would
    be split by the shell and an empty one would leave the child no work."""
    if not isinstance(brief, str) or not brief.strip():
        raise DispatcherError("the brief is empty")
    if "\n" in brief or "\r" in brief:
        raise DispatcherError(
            "the brief must be one line, since it travels as one argument")
    return brief


def _checked_prompt(prompt):
    if not isinstance(prompt, str) or not prompt.strip():
        raise DispatcherError("the prompt is empty")
    if "\n" in prompt or "\r" in prompt:
        raise DispatcherError(
            "the prompt must be one line, since it travels as one argument")
    return prompt


def _model_flag(model):
    """True when the resolved model should be passed to the CLI. `inherit`
    means the model policy named no model for the family, which is the CLI's
    own default; passing the word `inherit` as a model name would not be."""
    return isinstance(model, str) and bool(model.strip()) and model != "inherit"


def _resolved_launch(launch, which=None):
    """`launch` with its command resolved to the path `which` found.

    `routinglib.launch_command` names the command (`dsh`, `node`, a family's
    CLI), which the shell resolves through PATH and PATHEXT. A child started
    without a shell needs the path itself, so the head is replaced by the
    resolved one when there is one; an unresolvable head is left as it was,
    so the launch failure is recorded as an absent family rather than
    raising."""
    command = list(launch or [])
    if not command:
        return command
    head = command[0]
    try:
        if Path(head).is_file():
            return command
    except (OSError, ValueError):
        return command
    finder = which or shutil.which
    try:
        resolved = finder(head)
    except Exception:
        resolved = None
    if resolved:
        command[0] = resolved
    return command


def build_argv(family, model, prompt, launch=None, tools=None, which=None):
    """The full argv for one attempt at `family`.

    `launch` is the prefix `routinglib.launch_command` returned; when it is
    None it is resolved for `family` on this machine. Raises DispatcherError
    for a family this build does not know, a family that cannot be launched,
    and a prompt that is not one non-empty line.
    """
    prompt = _checked_prompt(prompt)
    if family not in routinglib.FAMILIES:
        raise DispatcherError(f"unknown model family '{family}'")
    prefix = list(launch if launch is not None
                  else (routinglib.launch_command(family, which) or []))
    if not prefix:
        raise DispatcherError(f"no command is present to launch {family}")
    if not all(isinstance(part, str) and part for part in prefix):
        raise DispatcherError(f"the launch command for {family} is malformed")
    if tools is not None and not isinstance(tools, str):
        raise DispatcherError("the agent's tools must be a string")

    if family == "deepseek":
        return prefix + ["--profile", "headless", prompt]
    if family == "claude":
        argv = prefix + ["-p", prompt, "--output-format", "json",
                         "--strict-mcp-config"]
        if _model_flag(model):
            argv += ["--model", model]
        if tools:
            argv += ["--allowedTools", tools]
        return argv
    if family == "kimi":
        argv = prefix + ["-p", prompt, "--output-format", "stream-json"]
        if _model_flag(model):
            argv += ["--model", model]
        return argv
    if family == "gemini":
        argv = prefix + ["-p", prompt, "--output-format", "stream-json"]
        if _model_flag(model):
            argv += ["-m", model]
        return argv
    if family == "chatgpt":
        argv = prefix + ["exec", "--json", "-s", "workspace-write"]
        if _model_flag(model):
            argv += ["-m", model]
        return argv + [prompt]
    raise DispatcherError(f"no argv shape exists for '{family}'")


def _text(value):
    """A captured stream as text: bytes decoded, None as the empty string."""
    if isinstance(value, bytes):
        return value.decode("utf-8", "replace")
    if isinstance(value, str):
        return value
    return ""


def classify(returncode, stdout="", stderr="", timed_out=False):
    """`(outcome, failure)` for one finished attempt.

    A timeout is `timeout`; exit 0 is `ok`; exit 2 is `dispatcher`, since our
    own argv shape is the only thing a correct child could reject that way;
    the dsh code line, the codex usage-limit markers and the Kimi titles are
    model failures carrying their code; any other nonzero exit is `failed`
    with the code `exit`. Never raises.
    """
    if timed_out:
        return OUTCOME_TIMEOUT, FAILURE_TIMEOUT
    if returncode == 0:
        return OUTCOME_OK, None
    if returncode == 2:
        return OUTCOME_DISPATCHER, FAILURE_DISPATCHER
    stderr_text = _text(stderr)
    stdout_text = _text(stdout)
    combined = stderr_text + "\n" + stdout_text
    match = DSH_CODE_LINE.search(combined)
    if match:
        return OUTCOME_FAILED, match.group(1)
    if CODEX_USAGE_LINE.search(combined):
        return OUTCOME_FAILED, CODEX_USAGE_LIMIT_CODE
    info = CODEX_ERROR_INFO.search(combined)
    if info:
        return OUTCOME_FAILED, info.group(1)
    for title in KIMI_TITLES:
        if title in combined:
            return OUTCOME_FAILED, title
    return OUTCOME_FAILED, FAILURE_EXIT


def final_message(family, stdout="", stderr=""):
    """The child's final message: a Claude result envelope's `result` when
    the output is one, else the raw stdout. A failed child that printed
    nothing yields the empty string. The other families' structured output
    is passed through verbatim by this stage."""
    text = _text(stdout).strip()
    if family == "claude" and text:
        try:
            parsed = json.loads(text)
        except ValueError:
            parsed = None
        if isinstance(parsed, dict) and isinstance(parsed.get("result"), str):
            return parsed["result"]
    return text


def reported_claude_model(stdout=""):
    """The actual model id a Claude result envelope names in `modelUsage`, or
    None. The route row names the policy's tier alias (`sonnet`), which the
    rate table does not carry, so the envelope is the machine's word for the
    model that ran. Never raises."""
    text = _text(stdout).strip()
    if not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if not isinstance(parsed, dict):
        return None
    usage = parsed.get("modelUsage")
    if not isinstance(usage, dict):
        return None
    for name in usage:
        if isinstance(name, str) and name.strip():
            return name.strip()
    return None


def pricing_attempt(attempt):
    """A copy of `attempt` whose model a price can be read for.

    A Claude child reports its own cost and the model that ran in its result
    envelope, while the route row names the model policy's tier alias. The
    copy names the reported model when there is one, so the child's own
    figure is kept instead of being lost to an unpriced alias. Every other
    family is priced from its route row as it stands. Never raises.
    """
    if not isinstance(attempt, dict):
        return attempt
    if attempt.get("family") != "claude":
        return attempt
    reported = reported_claude_model(attempt.get("stdout"))
    if reported is None or reported == attempt.get("model"):
        return attempt
    copy = dict(attempt)
    copy["model"] = reported
    return copy


def launch_once(argv, cwd, environ, timeout):
    """Run one child and classify its result.

    The child is the root of its own process tree, gets `stdin=DEVNULL` (a
    CLI that waits on a pipe sees end of file), a pipe for each output, no
    console window on Windows, and `timeout` seconds. A run past the timeout
    is killed with its descendants and recorded as `timeout`. Returns a dict
    with `outcome`, `failure`, `returncode`, `stdout`, `stderr` and
    `seconds`. A launch that cannot start is `absent`; never raises."""
    started = time.monotonic()
    env = dict(environ) if isinstance(environ, dict) else dict(os.environ)
    try:
        proc = subprocess.Popen(
            list(argv),
            cwd=str(cwd) if cwd else None,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            **proctree.popen_kwargs(),
        )
    except OSError as exc:
        return {
            "outcome": OUTCOME_ABSENT,
            "failure": FAILURE_ABSENT,
            "returncode": None,
            "stdout": "",
            "stderr": str(exc),
            "seconds": round(time.monotonic() - started, 3),
        }
    job = None
    try:
        job = proctree.assign(proc)
    except Exception:
        job = None
    try:
        try:
            stdout, stderr = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            proctree.kill(proc, job)
            try:
                stdout, stderr = proc.communicate(
                    timeout=proctree.KILL_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                stdout, stderr = "", ""
            return {
                "outcome": OUTCOME_TIMEOUT,
                "failure": FAILURE_TIMEOUT,
                "returncode": None,
                "stdout": _text(stdout),
                "stderr": _text(stderr),
                "seconds": round(time.monotonic() - started, 3),
            }
    finally:
        proctree.release(job)
    outcome, failure = classify(proc.returncode, stdout, stderr)
    return {
        "outcome": outcome,
        "failure": failure,
        "returncode": proc.returncode,
        "stdout": _text(stdout),
        "stderr": _text(stderr),
        "seconds": round(time.monotonic() - started, 3),
    }


def _ends_with_newline(path):
    """True for a missing or empty log, or one whose last byte is a
    newline."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                return True
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) == b"\n"
    except FileNotFoundError:
        return True


def append_route_row(vault_root, row):
    """Append `row` as one JSON line to the vault's route log, creating the
    meta folder when absent. The tail check and the write run under the
    station log's sidecar lock, so concurrent dispatch runs never interleave
    their rows."""
    path = Path(vault_root).joinpath(*LOG_PARTS)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = (json.dumps(row) + "\n").encode("utf-8")
    lock_path = Path(vault_root).joinpath(*LOCK_PARTS)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with stationlib.file_lock(lock_path):
        if not _ends_with_newline(path):
            line = b"\n" + line
        flags = (os.O_WRONLY | os.O_APPEND | os.O_CREAT
                 | getattr(os, "O_BINARY", 0))
        handle = os.open(path, flags, 0o644)
        try:
            os.write(handle, line)
        finally:
            os.close(handle)


def read_route_rows(vault_root):
    """Every route-log row this vault holds; a malformed line is skipped."""
    path = Path(vault_root).joinpath(*LOG_PARTS)
    rows = []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return rows
    for line in text.splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def write_report(vault_root, dispatch, text):
    """Write one dispatch's report and return its absolute path."""
    path = Path(vault_root).joinpath(*report_parts(dispatch))
    path.parent.mkdir(parents=True, exist_ok=True)
    vaultlib.write_text_lf(path, _text(text))
    return path


def _route_row(dispatch, agent, task, family, model, attempt, outcome,
               failure, report_path, now=None):
    """One route-log row, carrying exactly the fields the record promises."""
    return {
        "dispatch_id": dispatch,
        "ts": now_iso(now),
        "agent": agent,
        "task": task,
        "family": family,
        "model": model,
        "attempt": attempt,
        "outcome": outcome,
        "failure": failure,
        "report": report_path,
    }


def _reason(attempts, outcome, dispatcher_error=None):
    """The one-sentence reason the printed header carries: which attempt
    succeeded, or why the walk stopped."""
    if dispatcher_error:
        attempt = attempts[-1]["attempt"] if attempts else 0
        return (f"stopped at attempt {attempt}: {dispatcher_error}; this is a "
                f"dispatcher bug and is never handed to another model")
    if outcome == OUTCOME_OK and attempts:
        final = attempts[-1]
        head = f"{final['family']} exited 0 on attempt {final['attempt']}"
        failed = [row for row in attempts[:-1] if row.get("failure")]
        if not failed:
            return head
        trail = " then ".join(
            f"{row['family']} failed ({row['failure']})" for row in failed)
        return f"{head} after {trail}"
    if not attempts:
        return ("no enabled family inside the task's ceiling can run this "
                "task here")
    trail = ", ".join(
        f"{row['family']} {row['outcome']}"
        + (f" ({row['failure']})"
           if row.get("failure") and row["failure"] != row["outcome"] else "")
        for row in attempts)
    return f"no family succeeded: {trail}"


def _git(project_root, *args, timeout=None):
    """One git command started in `project_root`, or None when git cannot be
    run at all. The command is resolved through PATH and PATHEXT first, so a
    `git` launcher that is not an `.exe` is still found. Never raises."""
    command = shutil.which("git") or "git"
    try:
        return subprocess.run(
            [command, "-C", str(project_root), *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout or PROBE_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def git_toplevel(project_root):
    """The working tree root that holds `project_root`, or None when the
    folder is not inside a git repository or git cannot answer."""
    proc = _git(project_root, "rev-parse", "--show-toplevel")
    if proc is None or proc.returncode != 0:
        return None
    text = _text(proc.stdout).strip()
    return Path(text) if text else None


def git_head(project_root):
    """The commit HEAD names in `project_root`, or None when git cannot
    answer it."""
    proc = _git(project_root, "rev-parse", "HEAD")
    if proc is None or proc.returncode != 0:
        return None
    return _text(proc.stdout).strip() or None


def task_files(text, task):
    """The `files:` list of `task` in a plan's text, or None when the text
    names no such task line.

    A task line with an empty `files: []` yields the empty list, which
    permits no change. A task line that carries no `files:` field at all is
    read the same way, because a task that declares no files may write none.
    The first task line with the id counts, as it does elsewhere in the CLI,
    and fenced code is ignored. Never raises.
    """
    if not isinstance(text, str):
        return None
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    stripped, _unterminated = vaultlib.strip_fenced_code(text)
    wanted = str(task).strip().upper() if isinstance(task, str) else ""
    for line in stripped.split("\n"):
        match = planlib.TASK_LINE.match(line)
        if not match or match.group(1).strip().upper() != wanted:
            continue
        found = _TASK_FILES.findall(line)
        if not found:
            return []
        names = vaultlib._split_inline_list(found[-1])
        return [name.strip() for name in names if name.strip()]
    return None


def plan_declares_task(plan, task):
    """Whether `plan` holds a task line for `task`.

    A missing or unreadable plan, and a brief run with no plan at all, both
    read as False. A task line with no `files:` field still counts, because
    the line exists and the run is measured against what it declares. Never
    raises.
    """
    if not plan:
        return False
    try:
        text = Path(plan).read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        return False
    return task_files(text, task) is not None


def _normalize_path(value):
    """A repository-relative path with forward slashes and no leading `./`."""
    path = str(value).replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    return path


def _path_key(value):
    """The key two path spellings are compared by. Windows paths are
    case-insensitive; other platforms keep their case."""
    path = _normalize_path(value)
    return path.casefold() if os.name == "nt" else path


def _is_vault_path(path):
    """True for a path at or under the vault directory, compared by
    `_path_key`."""
    path = _path_key(path)
    return path == ".compass" or path.startswith(".compass/")


def _vault_rel(path):
    """The vault-relative part of a repository path under `.compass/`, or
    None for a path outside the vault."""
    path = _normalize_path(path)
    return path[len(".compass/"):] if _is_vault_path(path) and path != ".compass" else None


def _is_bookkeeping_path(path):
    """True for a file under `.compass/` that Compass's hooks and CLI calls
    write on their own in any session, the child's included."""
    rel = _vault_rel(path)
    return rel is not None and vaultlib.is_bookkeeping(rel)


def _is_scratch_path(path):
    """True for a file in one of the vault's runtime scratch folders."""
    rel = _vault_rel(path)
    if rel is None:
        return False
    if os.name == "nt":
        rel = rel.casefold()
    return rel.startswith(vaultlib.BOOKKEEPING_DIRS)


def _status_paths(worktree):
    """`[(path, deleted)]` for every worktree change, or None when git cannot
    report them.

    `git status --porcelain=v1 -z` names one path per entry, and a rename or
    copy names the new path then the original. A copy keeps its original, so
    only a rename marks the second path deleted. Paths are used verbatim, so
    spaces and non-ASCII names need no unquoting.
    """
    proc = _git(worktree, "status", "--porcelain=v1", "-z",
                "--untracked-files=all")
    if proc is None or proc.returncode != 0:
        return None
    tokens = _text(proc.stdout).split("\0")
    paths = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token or len(token) < 4 or token[2] != " ":
            continue
        code = token[:2]
        paths.append((token[3:], "D" in code))
        if code[0] in "RC" or code[1] in "RC":
            original = tokens[index] if index < len(tokens) else ""
            index += 1
            if original and code[0] == "R":
                paths.append((original, True))
    return paths


def _phrase(paths):
    """The paths as one readable clause, each quoted so a space is visible."""
    names = [f"'{path}'" for path in paths]
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + f", and {names[-1]}"


def scope_check(worktree, task, plan=None, files=None):
    """Measure a finished child's worktree against its declared files.

    Returns `{"scope", "paths", "message"}`. `scope` is `ok` when every
    changed path is declared and no `.compass/` file was deleted, `failed`
    when a path is outside the list or a `.compass/` file was deleted, and
    `unknown` when the declaration or the worktree's status cannot be read.
    `paths` is the offending paths on a failure and every changed path on a
    success. Compass's own bookkeeping under `.compass/` (the files
    `vaultlib.is_bookkeeping` names, which hooks and CLI calls in the child's
    session rewrite) is neither declared nor counted, though deleting one
    outside the scratch folders still fails the run. `files` supplies the declaration directly, as a brief run's
    `--files` list does; otherwise `plan` names the file to read. Never
    raises.
    """
    if files is None:
        if not plan:
            return {
                "scope": SCOPE_UNKNOWN,
                "paths": [],
                "message": (f"no plan file names {task}'s files, so this run "
                            f"cannot be measured"),
            }
        try:
            text = Path(plan).read_text(encoding="utf-8-sig")
        except (OSError, ValueError) as exc:
            return {
                "scope": SCOPE_UNKNOWN,
                "paths": [],
                "message": (f"the plan file {plan} cannot be read ({exc}), so "
                            f"this run cannot be measured"),
            }
        files = task_files(text, task)
        if files is None:
            return {
                "scope": SCOPE_UNKNOWN,
                "paths": [],
                "message": (f"the plan {plan} carries no task line for "
                            f"{task}, so this run's declared files are "
                            f"unknown"),
            }

    entries = _status_paths(worktree)
    if entries is None:
        return {
            "scope": SCOPE_UNKNOWN,
            "paths": [],
            "message": (f"git cannot report the worktree at {worktree}, so "
                        f"this run's scope is unknown"),
        }

    declared = {_path_key(path) for path in files}
    changed = []
    outside = []
    vault_deleted = []
    for path, deleted in entries:
        path = _normalize_path(path)
        if not path:
            continue
        if deleted and _is_vault_path(path) and not _is_scratch_path(path):
            if path not in vault_deleted:
                vault_deleted.append(path)
        if _is_bookkeeping_path(path):
            continue
        if path not in changed:
            changed.append(path)
        if _path_key(path) not in declared and path not in outside:
            outside.append(path)

    if vault_deleted:
        return {
            "scope": SCOPE_FAILED,
            "paths": vault_deleted,
            "message": (f"the run deleted {_phrase(vault_deleted)} under "
                        f".compass, which no task may delete"),
        }
    if outside:
        return {
            "scope": SCOPE_FAILED,
            "paths": outside,
            "message": (f"the run changed {_phrase(outside)}, which {task} "
                        f"does not declare in its files list"),
        }
    return {"scope": SCOPE_OK, "paths": changed, "message": ""}


def prepare_worktree(project_root, dispatch, head=None):
    """Create `<repo>/.claude/worktrees/dispatch-<id>` at `head` (HEAD when
    omitted) and return `{"path", "repo", "head"}`.

    Raises DispatcherError, naming the reason, when the project is not a git
    repository, when HEAD cannot be read, when the folder already exists, or
    when `git worktree add` fails. A run that cannot get a worktree refuses
    rather than writing into the checkout."""
    root = Path(project_root)
    top = git_toplevel(root)
    if top is None:
        raise DispatcherError(
            f"{root} is not inside a git repository, so a dispatch has no "
            f"place to put its own worktree; refusing to run in the checkout")
    target = top.joinpath(*DISPATCH_WORKTREE_DIR_PARTS,
                          f"{DISPATCH_WORKTREE_PREFIX}{dispatch}")
    commit = head if head else git_head(top)
    if not commit:
        raise DispatcherError(
            f"the git repository at {top} has no readable HEAD, so the "
            f"dispatch cannot start its worktree at a commit")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DispatcherError(
            f"the dispatch worktree folder {target.parent} cannot be "
            f"created: {exc}")
    if target.exists():
        raise DispatcherError(
            f"the dispatch worktree {target} already exists, so this run "
            f"would reuse another run's files")
    proc = _git(top, "worktree", "add", "--detach", str(target), commit,
                timeout=GIT_TIMEOUT_SECONDS)
    if proc is None:
        raise DispatcherError(
            f"git could not be run to create the worktree {target}")
    if proc.returncode != 0:
        reason = _text(proc.stderr).strip() or _text(proc.stdout).strip()
        raise DispatcherError(
            f"git worktree add failed for {target}: "
            f"{reason or 'no reason was printed'}")
    return {"path": target, "repo": top, "head": commit}


def redact_child_output(text, environ=None):
    """`text` with the value of each forwarded research-source key replaced
    by the redaction mark, so a child that quotes a keyed request URL or
    header never puts the key in a report, a route record or the terminal."""
    return sourceslib.redact_keys(text, environ=environ, names=RESEARCH_KEY_ENV)


def build_environment(family, base=None, agent=None):
    """The environment an isolated child of `family` running `agent` gets.

    An allowlisted name is kept, the family's own credential variable is
    kept, and every `COMPASS_*` value is kept. A name matching KEY, TOKEN,
    SECRET or PASSWORD is dropped unless it is the family's own credential,
    so a key another family needs never reaches this child. When `agent` is
    the researcher, the two research-source key names in `RESEARCH_KEY_ENV`
    are kept as well, each only when the parent holds it. Never raises."""
    source = base if isinstance(base, dict) else os.environ
    allowed = {name.upper() for name in ENV_ALLOWLIST}
    credential = {name.upper()
                  for name in FAMILY_CREDENTIAL_ENV.get(family, ())}
    if agent == RESEARCH_KEY_AGENT:
        credential |= set(RESEARCH_KEY_ENV)
    environment = {}
    for name, value in source.items():
        if not isinstance(name, str) or not isinstance(value, str):
            continue
        upper = name.upper()
        if SENSITIVE_NAME.search(upper) and upper not in credential:
            continue
        if (upper in allowed or upper in credential
                or upper.startswith("COMPASS_")):
            environment[name] = value
    return environment


def run(agent, task, walk, config=None, vault_root=None, project_root=None,
        plan=None, brief=None, files=None, which=None, environ=None,
        model_config=None, now=None):
    """Walk `walk` (the families the routing ceiling allows, cheapest first),
    one attempt per family, recording every attempt.

    Returns a result dict: `id`, `agent`, `task`, `attempts` (route rows),
    `outcome` and `failure` of the last attempt, `family` and `model` of the
    last attempt, `report_path` (project relative) and `report` text,
    `reason`, `warnings`, `worktree` (the folder the child ran in),
    `worktree_head`, `isolated`, `scope`, `scope_paths` and `scope_message`
    from the scope check of a child that exited 0, and `dispatcher_error`
    when the walk stopped on a dispatcher bug. A success stops the walk, as
    does a scope check that did not pass. An absent family is skipped with an
    `absent` row. A child past the timeout is killed and recorded as
    `timeout`.

    `brief` replaces the plan pointer in the child's prompt with the
    caller's own one-line instruction; `files` declares the paths the run may
    write when there is no task line, and is measured by the scope check. A
    brief and a plan may be given together, but `files` with a plan is
    refused, and so is an empty or multi-line brief. `task` is the label the
    route rows carry, so work with no plan task still has a name.

    Every run takes its own git worktree; there is no route to running in
    the checkout. Raises DispatcherError, naming why, when the project is
    not a git repository, when the worktree cannot be created, when there is
    no vault to record into, when the agent or task is missing, when the
    brief is malformed, or when a declaration is given twice.
    """
    name = agent if isinstance(agent, str) else ""
    identifier = task if isinstance(task, str) else ""
    if not name or any(char.isspace() for char in name):
        raise DispatcherError("one agent name is required")
    if not identifier or any(char.isspace() for char in identifier):
        raise DispatcherError("one task id is required")
    if files is not None and plan:
        raise DispatcherError(
            "a plan and a files list both declare what this run may write, "
            "so give one of them")
    if files is not None and not isinstance(files, (list, tuple)):
        raise DispatcherError("the files declaration must be a list of paths")
    if vault_root is None:
        try:
            vault_root = vaultlib.find_vault_root()
        except Exception as exc:
            raise DispatcherError(
                f"no .compass vault to record the dispatch into: {exc}")
    vault_root = Path(vault_root)
    root = Path(project_root) if project_root else vault_root.parent
    config = config if isinstance(config, dict) else load_config(vault_root)
    timeout = timeout_seconds(config)
    environ = environ if isinstance(environ, dict) else os.environ

    warnings = []
    if model_config is None:
        model_config, config_warnings = modelslib.load_project_config(vault_root)
        warnings.extend(config_warnings)

    dispatch = dispatch_id(now)
    report_path = report_relpath(dispatch)
    prompt = build_prompt(agent, task, plan, brief=brief)
    tools = agent_tools(agent, project_root=root)

    families = list(walk or [])
    isolation = None
    if families:
        isolation = prepare_worktree(root, dispatch)
    child_cwd = isolation["path"] if isolation is not None else root

    attempts = []
    dispatcher_error = None
    scope = None
    last = None
    for index, family in enumerate(families, start=1):
        launch = None
        try:
            launch = _resolved_launch(
                routinglib.launch_command(family, which), which)
        except Exception:
            launch = None
        model, _host = None, None
        if family in routinglib.FAMILIES:
            try:
                model, _host = routinglib.resolve_model(
                    agent, family, config=model_config, environ=environ,
                    warnings=warnings)
            except Exception:
                model = None
        if not launch:
            row = _route_row(dispatch, agent, task, family, model, index,
                             OUTCOME_ABSENT, FAILURE_ABSENT, report_path,
                             now=now)
            append_route_row(vault_root, row)
            attempts.append({**row, "stdout": "", "stderr": "", "seconds": 0})
            last = attempts[-1]
            continue
        try:
            argv = build_argv(family, model, prompt, launch=launch, tools=tools)
        except DispatcherError as exc:
            dispatcher_error = str(exc)
            row = _route_row(dispatch, agent, task, family, model, index,
                             OUTCOME_DISPATCHER, FAILURE_DISPATCHER,
                             report_path, now=now)
            append_route_row(vault_root, row)
            attempts.append({**row, "stdout": "", "stderr": "", "seconds": 0})
            last = attempts[-1]
            break
        result = launch_once(
            argv, child_cwd, build_environment(family, environ, name), timeout)
        result["stdout"] = redact_child_output(result.get("stdout", ""), environ)
        result["stderr"] = redact_child_output(result.get("stderr", ""), environ)
        scope = None
        if result["outcome"] == OUTCOME_OK:
            scope = scope_check(child_cwd, task, plan=plan, files=files)
        row = _route_row(dispatch, agent, task, family, model, index,
                         result["outcome"], result["failure"], report_path,
                         now=now)
        if scope is not None and (scope["scope"] != SCOPE_OK
                                  or scope["paths"]):
            row["scope"] = scope["scope"]
        append_route_row(vault_root, row)
        entry = {**row, **result}
        if scope is not None:
            entry["scope"] = scope["scope"]
            entry["scope_paths"] = list(scope["paths"])
            entry["scope_message"] = scope["message"]
        attempts.append(entry)
        last = attempts[-1]
        if result["outcome"] == OUTCOME_DISPATCHER:
            dispatcher_error = (
                f"{family} exited 2, which a correct child only does for a bad "
                f"command line")
            break
        if result["outcome"] == OUTCOME_OK:
            break

    report = ""
    if last is not None:
        report = final_message(last["family"], last.get("stdout", ""),
                               last.get("stderr", ""))
        write_report(vault_root, dispatch, report)

    outcome = last["outcome"] if last is not None else OUTCOME_ABSENT
    failure = last["failure"] if last is not None else FAILURE_ABSENT
    reason = _reason(attempts, outcome, dispatcher_error)
    if scope is not None and scope["scope"] != SCOPE_OK:
        reason = (f"{reason} The scope check {scope['scope']}: "
                  f"{scope['message']}.")
    if isolation is not None:
        reason = f"{reason} It ran in the worktree {isolation['path']}."
    scope_state = scope["scope"] if scope is not None else None
    if last is not None and plan_declares_task(plan, task):
        priced = None
        if outcome == OUTCOME_OK:
            try:
                priced = pricelib.price_row(pricing_attempt(last))
            except Exception:
                priced = None
        stationlib.append_row(vault_root, stationlib.dispatch_row(
            agent, task, dispatch, last["family"], last["model"], outcome,
            scope_state, reason, priced=priced, report=report))
    return {
        "id": dispatch,
        "agent": agent,
        "task": task,
        "families": families,
        "attempts": attempts,
        "outcome": outcome,
        "failure": failure,
        "family": last["family"] if last is not None else None,
        "model": last["model"] if last is not None else None,
        "report_path": report_path if last is not None else None,
        "report": report,
        "reason": reason,
        "warnings": warnings,
        "dispatcher_error": dispatcher_error,
        "worktree": str(isolation["path"]) if isolation is not None else None,
        "worktree_head": isolation["head"] if isolation is not None else None,
        "isolated": isolation is not None,
        "scope": scope_state,
        "scope_paths": list(scope["paths"]) if scope is not None else [],
        "scope_message": scope["message"] if scope is not None else "",
    }


def _version_line(launch, timeout=None):
    """The first non-empty line a CLI answers `--version` with, or None when
    it answers nothing cheaply."""
    try:
        proc = subprocess.run(
            list(launch) + ["--version"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout or PROBE_TIMEOUT_SECONDS,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0:
        return None
    text = _text(proc.stdout).strip() or _text(proc.stderr).strip()
    for line in text.splitlines():
        if line.strip():
            return line.strip()[:VERSION_MAX_CHARS]
    return None


def probe(which=None, timeout=None):
    """One row per known family, cheapest first: the family, its CLI path or
    None, and its version line when the CLI answers one cheaply. Never asks
    a question and writes nothing."""
    rows = []
    for family in routinglib.SHIPPED_ORDER:
        launch = _resolved_launch(
            routinglib.launch_command(family, which), which)
        path = routinglib.cli_path(family, which)
        rows.append({
            "family": family,
            "cli": path,
            "present": bool(launch),
            "version": _version_line(launch, timeout) if launch else None,
        })
    return rows
