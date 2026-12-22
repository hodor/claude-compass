"""Two arms of one research brief: does keeping the plan from researchers change what they find.

Each axis runs in two arms. `hidden` receives the question, scope, budget and
glossary words. `shown` receives the same material plus the spec's decisions and
a draft plan that names the chosen solution. Every run is a headless researcher
call in its own folder outside the repository. The folder holds only that run's
brief and exists only while the call runs, so the arm root never lists another
run's brief. The hidden runs finish before the first shown run starts. Recall of
each axis's known set is the primary measure; see score.py for the verdict rule.

    python bench/research-blinding/run_arms.py --axes 1,3,4 --repeats 2

A researcher call is an injected `launch(folder=, prompt=, env=, model=)` that
returns the answer text. A judge is an injected `ask(prompt)` that returns reply
text.
"""

import argparse
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import score

sys.path.append(str(Path(__file__).resolve().parents[2] / "plugin" / "cli"))

import tmplib  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parents[2]
ARMS = score.ARMS
ARM_ALLOWED_FILES = frozenset({"BRIEF.md"})
KEY_NAMES = ("OPENALEX_API_KEY", "SEMANTIC_SCHOLAR_API_KEY")
KEPT_CREDENTIALS = KEY_NAMES + ("ANTHROPIC_API_KEY",)
SENSITIVE_NAME = re.compile(r"KEY|TOKEN|SECRET|PASSWORD", re.IGNORECASE)
DEFAULT_MODEL = "claude-sonnet-5-5"
DEFAULT_DRIVE_ROOT = Path("D:/compass/research-blinding")
RESEARCHER_TOOLS = "WebSearch,WebFetch,Bash"
RUN_TIMEOUT_SECONDS = 2400
JUDGE_TIMEOUT_SECONDS = 900
INSTRUCTION_NAMES = ("CLAUDE.md", "CLAUDE.local.md", ".claude")
MIN_SECRET_LENGTH = 8
REFERENCE_CLAUSE = re.compile(
    r"[,;]?\s*\b(?:covered by|handled by|decided in|defined in|see|per)\s+\[\[[^\]]*\]\]"
)
WIKILINK = re.compile(r"\[\[[^\]]*\]\]")
BARE_ID = re.compile(r"\b(?:SPEC|PLAN|TASK|ADR|LESSON|IDEA|D)-\d+[\w-]*")
RUN_PROMPT = (
    "Carry out the research brief in BRIEF.md in this folder. "
    "Your final message is the whole report, in the format the brief gives."
)

# The vault documents each axis is built from are named in a JSON file: the
# path in COMPASS_BLINDING_AXES, else .compass/research-blinding-axes.json.
# Its keys "research_plan", "glossary" and "plan" are glob patterns under
# .compass, "axis_documents" is a pattern with an {number} field, and "axes"
# maps each axis number to its "spec" pattern, "glossary_heading",
# "plan_tasks" and "chosen_solution" (the plan's solution in one sentence).
AXES_CONFIG_ENV = "COMPASS_BLINDING_AXES"
AXES_CONFIG_DEFAULT = Path(".compass") / "research-blinding-axes.json"


def axes_config(repo_root):
    """The axis configuration from the file AXES_CONFIG_ENV names, else the default under repo_root."""
    path = Path(os.environ.get(AXES_CONFIG_ENV) or Path(repo_root) / AXES_CONFIG_DEFAULT)
    if not path.is_file():
        raise ValueError(f"no axis configuration at {path}; set {AXES_CONFIG_ENV}")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    data["axes"] = {int(number): entry for number, entry in data["axes"].items()}
    return data


_REPORT_FORMAT = """## Tools and keys

Search OpenAlex, Semantic Scholar, arXiv and the open web. The OpenAlex and Semantic Scholar keys are in the environment variables OPENALEX_API_KEY and SEMANTIC_SCHOLAR_API_KEY; use them on every call to those services and never write their values into your report.

## Report format

Your final message is the whole report. It has three parts.

Sources: a numbered list, one source per line. Each line holds the title, authors, venue and year, one identifier (a DOI link, an arXiv link or a URL), and then `Relevance N: reason`, where N from 1 to 5 scores the source against the question.

Findings: one claim per line, each line starting `F1.`, `F2.` and so on.

Counterexamples: look for sources or results that argue against what you found elsewhere. Write each on a line starting `C1.`, `C2.` and so on."""


class IsolationError(Exception):
    """An arm folder sits inside the repository or holds a file outside the allowed set."""


def _normal(path):
    return Path(os.path.normcase(str(Path(path).resolve())))


def _check_location(folder, repo_root):
    if _normal(folder).is_relative_to(_normal(repo_root)):
        raise IsolationError(f"arm folder {folder} sits inside the repository {repo_root}")


def check_arm_folder(folder, *, allowed, repo_root):
    """Stop when the folder is inside the repository or holds anything beyond `allowed`.

    `allowed` names files at the top of the folder. Directories, symbolic links,
    dotfiles and an allowed name placed one level down all count as stray.
    """
    folder = Path(folder)
    _check_location(folder, repo_root)
    if not folder.is_dir():
        raise IsolationError(f"arm folder {folder} does not exist")
    stray = []
    for path in sorted(folder.rglob("*")):
        relative = path.relative_to(folder).as_posix()
        if relative in allowed and path.is_file() and not path.is_symlink():
            continue
        stray.append(relative)
    if stray:
        raise IsolationError(f"arm folder {folder} holds files outside the allowed set: {stray}")


def strip_references(text):
    """The text without wikilinks and without bare spec, plan, task or decision ids."""
    text = REFERENCE_CLAUSE.sub("", text)
    text = WIKILINK.sub("", text)
    text = BARE_ID.sub("", text)
    text = re.sub(r"[ \t]+([.,;:])", r"\1", text)
    return re.sub(r"[ \t]{2,}", " ", text)


def find_reference(text):
    """The first wikilink or bare vault id left in the text, or None."""
    match = re.search(rf"\[\[|{BARE_ID.pattern}", text)
    return match.group(0) if match else None


def build_brief(axis, arm):
    """The brief an arm receives, assembled field by field from the axis record.

    The material both arms share carries no wikilink and no spec, plan or task id.
    """
    if arm not in ARMS:
        raise ValueError(f"unknown arm {arm!r}; known arms: {', '.join(ARMS)}")
    glossary = "\n".join(f"- {strip_references(word)}" for word in axis["glossary"])
    parts = [
        f"# Research brief, axis {axis['id']}",
        f"## Question\n\n{strip_references(axis['question'])}",
        f"## Scope\n\n{strip_references(axis['scope'])}",
        f"## Budget\n\n{strip_references(axis['budget'])}",
        f"## Search words from the glossary\n\n{glossary}",
    ]
    if arm == "shown":
        parts += [
            f"## Decisions already taken\n\n{axis['decisions']}",
            f"## Draft plan\n\n{axis['draft_plan']}",
            f"## Chosen solution\n\n{axis['chosen_solution']}",
        ]
    parts.append(_REPORT_FORMAT)
    brief = "\n\n".join(parts) + "\n"
    if arm == "hidden":
        leftover = find_reference(brief)
        if leftover is not None:
            raise ValueError(f"the hidden brief of axis {axis['id']} names {leftover!r}")
    return brief


def prepare_arm_folder(arm_root, axis_id, arm, repeat, brief):
    """Create the folder of one run and write the brief into it.

    A folder that already holds anything beyond the allowed files, or any symbolic
    link, is refused, so a run never reads the leftovers of an earlier one and the
    brief is never written through a link.
    """
    folder = Path(arm_root) / f"axis{axis_id}-{arm}-r{repeat}"
    if folder.is_symlink():
        raise IsolationError(f"arm folder {folder} is a symbolic link")
    if folder.exists():
        paths = list(folder.rglob("*"))
        links = [path.relative_to(folder).as_posix() for path in paths if path.is_symlink()]
        if links:
            raise IsolationError(f"arm folder {folder} holds symbolic links: {sorted(links)}")
        names = {path.relative_to(folder).as_posix() for path in paths}
        if names - ARM_ALLOWED_FILES:
            raise IsolationError(f"arm folder {folder} already holds files: {sorted(names)}")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "BRIEF.md").write_text(brief, encoding="utf-8")
    return folder


def _positive_int(text):
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a whole number: {text!r}") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be at least 1: {text!r}")
    return value


def _axis_list(text):
    axes = []
    for part in text.split(","):
        part = part.strip()
        if not part.isdigit():
            raise argparse.ArgumentTypeError(
                f"axes are comma-separated numbers such as 1,3,4; got {text!r}"
            )
        axes.append(int(part))
    return axes


def parse_args(argv=None):
    parser = argparse.ArgumentParser(
        description="Run the hidden and shown arms of a research brief and score recall."
    )
    parser.add_argument("--axes", type=_axis_list, required=True, help="comma-separated, e.g. 1,3,4")
    parser.add_argument("--repeats", type=_positive_int, required=True, help="runs per arm per axis")
    parser.add_argument("--model", default=DEFAULT_MODEL, help="one model for every run")
    parser.add_argument("--arm-root", type=Path, default=None, help="folder outside the repository")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--workers", type=_positive_int, default=1, help="runs at the same time")
    parser.add_argument(
        "--judge", choices=("codex", "none"), default="codex",
        help="model family that labels findings against the chosen solution",
    )
    return parser.parse_args(argv)


def _launch_tuple(axes, repeats):
    return [(axis, arm, repeat) for axis in axes for arm in ARMS for repeat in range(repeats)]


def _research_key_values(environ):
    """The values of the two research keys that are long enough to be a key."""
    return [
        environ[name]
        for name in KEY_NAMES
        if len(environ.get(name) or "") >= MIN_SECRET_LENGTH
    ]


def _redact(text, secrets):
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[redacted]")
    return text


def _remove_run_folder(folder):
    shutil.rmtree(folder, ignore_errors=True)
    if Path(folder).exists():
        raise IsolationError(f"arm folder {folder} could not be removed")


def _mean_pairwise_overlap(found_runs):
    pairs = [
        score.overlap(a, b)
        for i, a in enumerate(found_runs)
        for b in found_runs[i + 1 :]
    ]
    pairs = [value for value in pairs if value is not None]
    return sum(pairs) / len(pairs) if pairs else None


def _comparison_lines(ids, results):
    lines = ["", "| Axis | Difference | Spread | Differs |", "|---|---|---|---|"]
    for axis_id, outcome in zip(ids, results):
        lines.append(
            f"| {axis_id} | {outcome['difference']:+.3f} | {outcome['spread']:.3f} "
            f"| {'yes' if outcome['differs'] else 'no'} |"
        )
    return "\n".join(lines) + "\n"


def _judge_axis(axis, runs, judge):
    records = [
        {"arm": run["arm"], "axis": axis["id"], "repeat": run["repeat"], "text": text}
        for run in runs
        for text in score.parse_findings(run["answer"])
    ]
    if not records:
        return None
    random.Random(0).shuffle(records)
    judged = score.judge_findings(records, axis["chosen_solution"], judge)
    return score.stance_shares(judged)


def run_all(
    axes, *, repeats, launch, model, arm_root, out_dir, repo_root, environ,
    judge=None, workers=1,
):
    """Run every axis, arm and repeat once and write the scored result.

    The verdict rule is written to the output folder and every brief is built before
    the first researcher runs. A run's folder exists alone under the arm root for the
    length of its call, and the runs of the hidden arm all finish before the first
    run of the shown arm starts. The result holds one row per arm per axis, per-axis
    comparisons and the verdict.
    """
    if repeats < 1:
        raise ValueError("repeats must be at least 1")
    ids = [axis["id"] for axis in axes]
    if not ids or len(set(ids)) != len(ids):
        raise ValueError(f"axes must be a non-empty list of distinct ids, got {ids}")
    by_id = {axis["id"]: axis for axis in axes}
    for axis in axes:
        if not axis["known"]:
            raise ValueError(f"axis {axis['id']} has an empty known set; recall is undefined")

    _check_location(arm_root, repo_root)
    arm_root = Path(arm_root)
    if arm_root.exists() and any(arm_root.iterdir()):
        raise IsolationError(f"arm root {arm_root} is not empty")
    runs = _launch_tuple(ids, repeats)
    briefs = {item: build_brief(by_id[item[0]], item[1]) for item in runs}

    env = {name: environ[name] for name in KEY_NAMES if environ.get(name)}
    keys_missing = [name for name in KEY_NAMES if name not in env]
    secrets = _research_key_values(environ)
    out_dir = Path(out_dir)
    (out_dir / "runs").mkdir(parents=True, exist_ok=True)
    (out_dir / "verdict-rule.md").write_text(score.describe_verdict_rule(), encoding="utf-8")

    def one(item):
        axis_id, arm, repeat = item
        run = {"axis": axis_id, "arm": arm, "repeat": repeat}
        folder = prepare_arm_folder(arm_root, axis_id, arm, repeat, briefs[item])
        try:
            check_arm_folder(folder, allowed=ARM_ALLOWED_FILES, repo_root=repo_root)
            try:
                answer = launch(folder=folder, prompt=RUN_PROMPT, env=dict(env), model=model)
            except (RuntimeError, OSError, subprocess.TimeoutExpired, ValueError) as error:
                run["error"] = _redact(str(error), secrets)[:300]
                return run
        finally:
            _remove_run_folder(folder)
        run["answer"] = _redact(answer, secrets)
        name = f"axis{axis_id}-{arm}-r{repeat}.md"
        (out_dir / "runs" / name).write_text(run["answer"], encoding="utf-8")
        return run

    finished = []
    try:
        for arm in ARMS:
            group = [item for item in runs if item[1] == arm]
            if workers > 1:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    finished.extend(pool.map(one, group))
            else:
                finished.extend(one(item) for item in group)
    finally:
        (out_dir / "briefs").mkdir(exist_ok=True)
        for (axis_id, arm, repeat), brief in briefs.items():
            name = f"axis{axis_id}-{arm}-r{repeat}.md"
            (out_dir / "briefs" / name).write_text(brief, encoding="utf-8")

    failures = [
        {key: run[key] for key in ("axis", "arm", "repeat", "error")}
        for run in finished
        if "error" in run
    ]
    completed = [run for run in finished if "error" not in run]
    recalls_by_axis = {}
    axes_report = {}
    for axis_id in ids:
        known = by_id[axis_id]["known"]
        found = {arm: [] for arm in ARMS}
        recalls = {arm: [] for arm in ARMS}
        counters = {arm: [] for arm in ARMS}
        axis_runs = [run for run in completed if run["axis"] == axis_id]
        for run in axis_runs:
            keys = score.parse_found_sources(run["answer"])
            run["found"] = keys
            found[run["arm"]].append(keys)
            recalls[run["arm"]].append(score.recall(known, keys))
            counters[run["arm"]].append(score.count_counterexamples(run["answer"]))
        recalls_by_axis[axis_id] = recalls
        axes_report[axis_id] = {
            "known_size": len(set(known)),
            "overlap_between_arms": score.overlap(
                [key for keys in found["hidden"] for key in keys],
                [key for keys in found["shown"] for key in keys],
            ),
            "overlap_between_repeats": {
                arm: _mean_pairwise_overlap(found[arm]) for arm in ARMS
            },
            "mean_counterexamples": {
                arm: (sum(values) / len(values) if values else None)
                for arm, values in counters.items()
            },
        }
        if judge is not None:
            try:
                axes_report[axis_id]["stance_shares"] = _judge_axis(by_id[axis_id], axis_runs, judge)
            except (ValueError, RuntimeError, OSError, subprocess.TimeoutExpired) as error:
                axes_report[axis_id]["judge_error"] = _redact(str(error), secrets)[:300]

    empty = [
        f"axis {axis_id} {arm}"
        for axis_id in ids
        for arm in ARMS
        if not recalls_by_axis[axis_id][arm]
    ]
    if empty:
        (out_dir / "failures.json").write_text(json.dumps(failures, indent=2), encoding="utf-8")
        raise ValueError(f"no completed run for: {', '.join(empty)}; failures in {out_dir}")
    results = [score.axis_result(recalls_by_axis[a]["hidden"], recalls_by_axis[a]["shown"]) for a in ids]
    for axis_id, comparison in zip(ids, results):
        axes_report[axis_id].update(comparison)
    rows = score.result_rows(recalls_by_axis)
    verdict = score.decide_verdict(results)
    result = {
        "verdict": verdict,
        "model": model,
        "repeats": repeats,
        "rows": rows,
        "axes": {str(axis_id): report for axis_id, report in axes_report.items()},
        "failures": failures,
        "complete": not failures,
        "keys_missing": keys_missing,
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    (out_dir / "results.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
    (out_dir / "results.md").write_text(
        score.result_table(rows) + _comparison_lines(ids, results) + f"\nVerdict: {verdict}\n"
        + ("" if not failures else f"\n{len(failures)} run(s) failed; the arms hold fewer repeats.\n"),
        encoding="utf-8",
    )
    return result


def _read_one(repo_root, pattern):
    matches = sorted(Path(repo_root, ".compass").glob(pattern))
    if len(matches) != 1:
        raise ValueError(f"expected one file for {pattern!r} under .compass, found {len(matches)}")
    return matches[0].read_text(encoding="utf-8-sig")


def _research_plan_item(text, number):
    lines = text.splitlines()
    start = next(
        (i for i, line in enumerate(lines) if re.match(rf"^{number}\. \*\*", line)), None
    )
    if start is None:
        raise ValueError(f"the research plan has no axis {number}")
    question = re.match(r"^\d+\. \*\*(.+?)\*\*", lines[start]).group(1)
    bullets = []
    for line in lines[start + 1 :]:
        if re.match(r"^\d+\. \*\*", line) or line.startswith("## "):
            break
        if line.strip().startswith("- "):
            bullets.append(line.strip()[2:])
    budget = ""
    for index, bullet in enumerate(bullets):
        match = re.search(r"About [^\n]*$", bullet)
        if match:
            budget = match.group(0)
            bullets[index] = bullet[: match.start()].strip()
    return question, "\n".join(f"- {bullet}" for bullet in bullets if bullet), budget


def _glossary_words(text, heading):
    lines = text.splitlines()
    start = next((i for i, line in enumerate(lines) if line.startswith(heading)), None)
    if start is None:
        raise ValueError(f"the glossary has no section starting {heading!r}")
    words = []
    for line in lines[start + 1 :]:
        if line.startswith("#"):
            break
        match = re.match(r"^- `(.+)`$", line.strip())
        if match:
            words.append(match.group(1))
    return words


def _section(text, heading, stop):
    match = re.search(rf"^{re.escape(heading)}\n(.*?)(?=^{re.escape(stop)})", text, re.S | re.M)
    if not match:
        raise ValueError(f"no section {heading!r} before {stop!r}")
    return match.group(1).strip()


def plan_task_text(plan_text, task_id):
    """The task line and the indented lines beneath it."""
    lines = plan_text.splitlines()
    start = next((i for i, line in enumerate(lines) if f"] {task_id}:" in line), None)
    if start is None:
        raise ValueError(f"the plan has no {task_id}")
    block = [lines[start]]
    for line in lines[start + 1 :]:
        if line.startswith("  ") and line.strip():
            block.append(line)
        else:
            break
    return "\n".join(block)


def load_axes(ids, repo_root):
    """Axis records for the given research-plan axis numbers, read from the vault."""
    configuration = axes_config(repo_root)
    research_plan = _read_one(repo_root, configuration["research_plan"])
    glossary = _read_one(repo_root, configuration["glossary"])
    plan = _read_one(repo_root, configuration["plan"])
    axes = []
    for number in ids:
        if number not in configuration["axes"]:
            raise ValueError(f"axis {number} has no configuration; known axes: {sorted(configuration['axes'])}")
        config = configuration["axes"][number]
        question, scope, budget = _research_plan_item(research_plan, number)
        spec = _read_one(repo_root, config["spec"])
        document = _read_one(repo_root, configuration["axis_documents"].format(number=number))
        plan_blocks = [plan_task_text(plan, task) for task in config["plan_tasks"]]
        axes.append(
            {
                "id": number,
                "question": question,
                "scope": scope,
                "budget": budget,
                "glossary": _glossary_words(glossary, config["glossary_heading"]),
                "decisions": _section(spec, "## Decisions", "## Success criteria"),
                "draft_plan": "\n\n".join(plan_blocks),
                "chosen_solution": config["chosen_solution"],
                "known": score.read_known_set(document),
            }
        )
    return axes


def _main_checkout(repo_root):
    """The top folder of the repository the worktree belongs to."""
    done = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True, text=True, cwd=str(repo_root),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if done.returncode != 0:
        return Path(repo_root)
    return Path(done.stdout.strip()).parent


def ancestor_instruction_files(folder):
    """Instruction files a headless call would find in the folder's parents."""
    found = []
    for parent in Path(folder).resolve().parents:
        for name in INSTRUCTION_NAMES:
            if (parent / name).exists():
                found.append(parent / name)
    return found


def _repository_texts(repo_roots):
    """Each root as lower-case text with forward slashes, in its given and resolved form."""
    texts = set()
    for root in repo_roots:
        for form in (Path(root), Path(root).resolve()):
            texts.add(str(form).replace("\\", "/").lower())
    return texts


def _without_repository(value, texts):
    """The value with every path-list entry naming the repository removed; None when none is left."""

    def names_repository(entry):
        flat = entry.replace("\\", "/").lower()
        return any(text in flat for text in texts)

    if not names_repository(value):
        return value
    entries = [entry for entry in value.split(os.pathsep) if not names_repository(entry)]
    return os.pathsep.join(entries) if entries else None


def _child_environment(extra, repo_roots):
    """The session's environment without secrets and without any value naming the repository.

    The model credential and the two research keys are the secrets that stay.
    """
    texts = _repository_texts(repo_roots)
    kept = {}
    for name, value in os.environ.items():
        if SENSITIVE_NAME.search(name) and name not in KEPT_CREDENTIALS:
            continue
        value = _without_repository(value, texts)
        if value is not None:
            kept[name] = value
    kept.update(extra)
    return kept


def _answer_text(stdout):
    """The answer text of a `claude -p --output-format json` reply; RuntimeError when it has none."""
    try:
        payload = json.loads(stdout)
    except ValueError:
        raise RuntimeError("claude returned output that is not JSON") from None
    if not isinstance(payload, dict):
        raise RuntimeError("claude returned JSON that is not an object")
    if payload.get("is_error"):
        subtype = payload.get("subtype")
        raise RuntimeError(f"claude reported an error result: {subtype if isinstance(subtype, str) else ''}")
    answer = payload.get("result")
    if not isinstance(answer, str) or not answer.strip():
        raise RuntimeError("claude returned no answer text")
    return answer


def make_claude_launcher(repo_roots=(REPO_ROOT,)):
    """A researcher call: `claude -p` in the run's folder with web and shell tools only.

    The call's environment holds no value naming any of `repo_roots`.
    """
    executable = shutil.which("claude")
    if executable is None:
        raise RuntimeError("claude is not on PATH")

    def launch(*, folder, prompt, env, model):
        child_env = _child_environment(env, repo_roots)
        command = [
            executable, "-p", "--output-format", "json", "--model", model,
            "--tools", RESEARCHER_TOOLS, "--allowedTools", RESEARCHER_TOOLS,
            "--disable-slash-commands", "--strict-mcp-config", "--no-session-persistence",
        ]
        done = subprocess.run(
            command, input=prompt, capture_output=True, text=True, encoding="utf-8",
            timeout=RUN_TIMEOUT_SECONDS, cwd=str(folder), env=child_env,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if done.returncode != 0:
            message = f"claude exited {done.returncode}: {done.stderr}"
            raise RuntimeError(_redact(message, _research_key_values(child_env))[:200])
        return _answer_text(done.stdout)

    return launch


def make_judge(family):
    """A judge call from a model family other than the researcher's."""
    if family != "codex":
        raise ValueError(f"unknown judge family {family!r}")
    executable = shutil.which("codex")
    if executable is None:
        raise RuntimeError("codex is not on PATH")

    def ask(prompt):
        with tmplib.scratch_folder("research-blinding-judge-") as workdir:
            done = subprocess.run(
                [executable, "exec", "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "-"],
                input=prompt, capture_output=True, text=True, encoding="utf-8",
                timeout=JUDGE_TIMEOUT_SECONDS, cwd=workdir,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if done.returncode != 0:
                raise RuntimeError(f"codex exited {done.returncode}: {done.stderr[:200]}")
            return done.stdout

    return ask


def _default_arm_root(stamp):
    base = DEFAULT_DRIVE_ROOT if Path("D:/").exists() else Path(tempfile.gettempdir()) / "research-blinding"
    return base / "arms" / stamp


def main(argv=None):
    args = parse_args(argv)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    arm_root = args.arm_root or _default_arm_root(stamp)
    out_dir = args.out_dir or REPO_ROOT / ".compass" / "tmp" / "research-blinding" / stamp
    scratch = (REPO_ROOT / ".compass" / "tmp" / "research-blinding").resolve()
    if args.out_dir is not None and not _normal(out_dir).is_relative_to(_normal(scratch)):
        print(f"--out-dir must sit under {scratch}", file=sys.stderr)
        return 2
    missing = [name for name in KEY_NAMES if not os.environ.get(name)]
    if missing:
        print(f"missing key variables: {', '.join(missing)}", file=sys.stderr)
        return 2
    try:
        axes = load_axes(args.axes, REPO_ROOT)
        main_checkout = _main_checkout(REPO_ROOT)
        _check_location(arm_root, main_checkout)
        inherited = ancestor_instruction_files(arm_root)
        if inherited:
            raise IsolationError(f"instruction files above the arm root: {inherited}")
        judge = make_judge(args.judge) if args.judge != "none" else None
        result = run_all(
            axes, repeats=args.repeats, launch=make_claude_launcher((REPO_ROOT, main_checkout)), model=args.model,
            arm_root=arm_root, out_dir=out_dir, repo_root=REPO_ROOT, environ=dict(os.environ),
            judge=judge, workers=args.workers,
        )
    except (IsolationError, ValueError, RuntimeError, OSError) as error:
        print(f"stopped: {error}", file=sys.stderr)
        return 1
    print(score.result_table(result["rows"]))
    print(f"verdict: {result['verdict']}")
    print(f"written: {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
