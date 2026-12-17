"""Shared builders and import paths for the research-blinding tests.

The scripts under test sit one folder above this one. Tests load them inside the
test body through `load`, so a missing script fails only the tests that need it.
`load` gives every script a unique module name, so the `score` module of this
folder never collides with the `score` module of another bench folder when both
run in one pytest call.

Script contract the tests pin
-----------------------------
score.py
    source_key(text) -> str | None
    parse_found_sources(text) -> [str]
    read_known_set(text) -> [str]
    recall(known, found) -> float | None
    overlap(found_a, found_b) -> float | None
    axis_result(hidden_recalls, shown_recalls) -> dict
    decide_verdict(axis_results) -> str
    build_judge_prompt(records, chosen_solution) -> str
    judge_findings(records, chosen_solution, ask) -> [dict]
    stance_shares(records) -> dict
    result_rows(recalls_by_axis) -> [dict]
    result_table(rows) -> str
run_arms.py
    ARM_ALLOWED_FILES, IsolationError
    build_brief(axis, arm) -> str
    prepare_arm_folder(arm_root, axis_id, arm, repeat, brief) -> Path
    check_arm_folder(folder, *, allowed, repo_root) -> None
    parse_args(argv) -> namespace with .axes and .repeats
    run_all(axes, *, repeats, launch, model, arm_root, out_dir, repo_root, environ) -> dict
"""

import importlib.util
import sys
from pathlib import Path

BLINDING_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = Path(__file__).resolve().parents[3]

OPENALEX_KEY = "sentinel-openalex-9f3a1c"
SEMANTIC_SCHOLAR_KEY = "sentinel-semantic-4d1b7e"
UNRELATED_SECRET = "sentinel-unrelated-77c0de"

VERDICT_CHANGES = "hiding changes recall"
VERDICT_NONE = "no change found"
VERDICT_INCONCLUSIVE = "inconclusive"


def load(name):
    """Import a script of the research-blinding folder under a unique module name."""
    alias = f"research_blinding_{name}"
    if alias in sys.modules:
        return sys.modules[alias]
    path = BLINDING_DIR / f"{name}.py"
    if not path.exists():
        raise ModuleNotFoundError(f"No module named '{name}' in {BLINDING_DIR}")
    sibling = load("score") if name != "score" else None
    held = sys.modules.pop("score", None) if name != "score" else None
    if sibling is not None:
        sys.modules["score"] = sibling
    sys.path.insert(0, str(BLINDING_DIR))
    try:
        spec = importlib.util.spec_from_file_location(alias, path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[alias] = module
        try:
            spec.loader.exec_module(module)
        except BaseException:
            sys.modules.pop(alias, None)
            raise
    finally:
        sys.path.remove(str(BLINDING_DIR))
        if name != "score":
            sys.modules.pop("score", None)
            if held is not None:
                sys.modules["score"] = held
    return module


def doi_key(suffix):
    return f"doi:10.9999/{suffix}"


def known_keys(axis_id, count=4):
    """Normalised keys of the sources an axis document scored 4 or 5."""
    return [doi_key(f"axis{axis_id}.k{n}") for n in range(1, count + 1)]


def source_line(number, title, *, doi=None, arxiv=None, url=None, relevance=5):
    """One numbered source line shaped like the lines of a research axis document."""
    where = ""
    if doi:
        where = f"https://doi.org/{doi} ."
    elif arxiv:
        where = f"https://arxiv.org/abs/{arxiv} ."
    elif url:
        where = f"{url} ."
    return (
        f"{number}. **{title}.** A. Author. Peer-reviewed, 2024. {where} "
        f"Relevance {relevance}: fixture reason. Read in full."
    )


def render_found(keys, *, extra=0):
    """A researcher answer: a heading, then one numbered source line per DOI key."""
    lines = ["## Sources", ""]
    for number, key in enumerate(keys, start=1):
        lines.append(source_line(number, f"Title {number}", doi=key[len("doi:"):]))
    for offset in range(extra):
        lines.append(source_line(len(keys) + offset + 1, "Unlisted", doi=f"10.9999/unlisted.{offset}"))
    return "\n".join(lines) + "\n"


def make_axis(axis_id, *, known_count=4):
    """An axis record. The decision, plan and spec fields each carry a sentinel."""
    return {
        "id": axis_id,
        "question": f"QUESTION-{axis_id} how are sources found by following citations",
        "scope": f"SCOPE-{axis_id} peer-reviewed work since 2015",
        "budget": f"BUDGET-{axis_id} forty tool calls",
        "glossary": [f"snowballing{axis_id}", f"pearl growing {axis_id}"],
        "decisions": f"DECISION-SENTINEL-{axis_id} the human chose to rank by percentile",
        "draft_plan": f"PLANTEXT-SENTINEL-{axis_id} build the ledger with Zorblax{axis_id}",
        "chosen_solution": f"Zorblax{axis_id}",
        "spec_text": f"SPECTEXT-SENTINEL-{axis_id} the spec says researchers see everything",
        "known": known_keys(axis_id, known_count),
    }


def plan_sentinels(axis_id):
    return [
        f"DECISION-SENTINEL-{axis_id}",
        f"PLANTEXT-SENTINEL-{axis_id}",
        f"Zorblax{axis_id}",
        f"SPECTEXT-SENTINEL-{axis_id}",
    ]


def call_axis(call):
    """The axis id a recorded launcher call ran for, read from its question marker."""
    text = call["prompt"] + "\n".join(call["files"].values())
    for axis_id in (1, 3, 4):
        if f"QUESTION-{axis_id} " in text:
            return axis_id
    raise AssertionError("a launcher call carried no question marker")


def call_arm(call):
    """`shown` when the call's prompt or folder carries the decision text, else `hidden`."""
    text = call["prompt"] + "\n".join(call["files"].values())
    return "shown" if f"DECISION-SENTINEL-{call_axis(call)}" in text else "hidden"


class FakeLauncher:
    """Stands in for a headless researcher call.

    Records the folder, prompt, environment and model of each call together with
    a snapshot of the folder's files at call time, and replies from a function of
    the recorded call. `nth` counts earlier calls for the same axis and arm.
    """

    def __init__(self, reply):
        self.reply = reply
        self.calls = []
        self._seen = {}

    def __call__(self, *, folder, prompt, env, model):
        folder = Path(folder)
        files = {
            path.relative_to(folder).as_posix(): path.read_text(encoding="utf-8")
            for path in sorted(folder.rglob("*"))
            if path.is_file()
        }
        call = {"folder": folder, "prompt": prompt, "env": dict(env), "model": model, "files": files}
        cell = (call_axis(call), call_arm(call))
        call["nth"] = self._seen.get(cell, 0)
        self._seen[cell] = call["nth"] + 1
        self.calls.append(call)
        return self.reply(call)


def default_environ():
    return {
        "OPENALEX_API_KEY": OPENALEX_KEY,
        "SEMANTIC_SCHOLAR_API_KEY": SEMANTIC_SCHOLAR_KEY,
        "UNRELATED_SECRET_TOKEN": UNRELATED_SECRET,
    }


def tree_snapshot(root):
    """Map each file under root to its bytes, for before and after comparison."""
    root = Path(root)
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
