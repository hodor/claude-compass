"""Ask a headless agent to write each content for each candidate from code alone.

For every candidate, content and run (two runs each) the agent gets the
content's story, the shared contract (`candidates/contract.md`) and the short
guide of the candidate, and answers with one code block. The block goes into a
page (`build_pages.py`), the page is loaded headless, and a build that fails
goes back for repair until the same error comes back twice (`score.should_stop_repair`).
Every round records its tokens from the call's usage, net of the fixed
overhead of one call (measured by a baseline call). The same agent also draws
each card's still SVG, the cost the animation is compared against.

The agent is called as `bench/note-kind/run_methods.py` calls claude: no tools,
an empty folder outside the repository, no session kept. Calls and their
outcomes are kept in `<work>/results/calls.jsonl`, so a run stopped midway
resumes without paying for a call twice.

    python write_animation.py --work <folder> [--candidates a,b] [--contents x,y] [--runs 2]
                              [--workers 4] [--dry-run]

Everything is written under `--work`. The Manim baseline renders through
`compassapi.render` into the tool environment of the Compass system folder.
"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TRIAL = Path(__file__).resolve().parent
sys.path.insert(0, str(TRIAL))
sys.path.insert(0, str(TRIAL.parents[1] / "plugin" / "cli"))

import build_pages  # noqa: E402
import score  # noqa: E402
import tmplib  # noqa: E402

CANDIDATES = ("waapi", "lottie", "theatre", "motion-canvas", "revideo", "manim")
EDITOR_ONLY = ("rive",)
CONTENTS = score.CONTENTS
ASK_TIMEOUT_SECONDS = 600
BASELINE_PROMPT = "Reply with the single word ok."
FENCE = re.compile(r"```[a-zA-Z]*\n(.*?)```", re.DOTALL)
RENDER_LOCK = threading.Lock()
LOG_LOCK = threading.Lock()
BUILD_LOCK = threading.Lock()


def read_text(path):
    return Path(path).read_text(encoding="utf-8")


def contract_text():
    return read_text(TRIAL / "candidates" / "contract.md")


def story_text(content):
    lines = [f"Card: {content['title']} ({content['shows']}).", "Steps, in order:"]
    for number, step in enumerate(content["steps"], 1):
        lines.append(f"{number}. {step['words']}: {step['picture']}. Elements to name: "
                     + ", ".join("m-" + name for name in step["ids"]) + ".")
    return "\n".join(lines)


def animation_prompt(candidate, content):
    """The prompt that asks for one candidate's animation of one content."""
    guide = read_text(TRIAL / "candidates" / candidate / "guide.md")
    if candidate == "manim":
        return (f"You write one animation as Manim code, from code alone.\n\n{guide}\n\n{story_text(content)}\n\n"
                "Words shown in the animation are the step words above. Reply with exactly one fenced python "
                "code block and nothing else.")
    return (f"You write one animation for a card on a review page, from code alone.\n\n{contract_text()}\n"
            f"Engine guide:\n{guide}\n\n{story_text(content)}\n\n"
            "The words shown in the animation are the step words above. Reply with exactly one fenced code "
            "block and nothing else.")


def still_prompt(content):
    """The prompt that asks for the still picture of one card."""
    return ("Draw the still picture of a card on a review page, from code alone: one SVG that shows what the "
            "card says as a picture of the idea, never sentences in boxes.\n\n"
            "Rules: `viewBox=\"0 0 960 540\"`; the root `svg` has `id=\"pic-" + content["id"] + "\"`, "
            "`role=\"img\"`, an `aria-label` and a `<title>` that say what it shows; at least three shapes "
            "(rect, circle, line, ellipse) besides words; every box is a `<g class=\"node\" id=\"...\">` and every "
            "arrow a `<g class=\"edge\" id=\"...\">`; dark look (background #11151c, strokes #5ec8ff, text "
            "#e8edf5, text at least 22 px); the words in the picture are short labels that are not copied from "
            "the card's text.\n\n" + story_text(content) +
            "\n\nShow the whole story at once in one still. Reply with exactly one fenced svg code block and nothing else.")


def repair_prompt(original, code, error):
    return (f"{original}\n\nYour previous answer:\n```\n{code}\n```\nIt failed with this error:\n{error}\n\n"
            "Reply with the full corrected code block only.")


def extract_code(text):
    blocks = FENCE.findall(text)
    return blocks[0].strip() if blocks else None


def make_ask(model=None):
    """A call of the headless agent: `ask(prompt) -> (text, usage)`."""
    command = ["claude", "-p", "--output-format", "json", "--tools", "", "--no-session-persistence"]
    if model:
        command += ["--model", model]
    executable = shutil.which(command[0])
    if executable is None:
        raise RuntimeError("claude is not on PATH")
    command[0] = executable

    def ask(prompt):
        with tmplib.scratch_folder("engine-trial-") as workdir:
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                done = subprocess.run(command, input=prompt, text=True, encoding="utf-8", stdout=out, stderr=err,
                                      timeout=ASK_TIMEOUT_SECONDS, cwd=workdir,
                                      creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                out.seek(0)
                err.seek(0)
                stdout = out.read().decode("utf-8", errors="replace")
                stderr = err.read().decode("utf-8", errors="replace")
            if done.returncode != 0:
                raise RuntimeError(f"claude exited {done.returncode}: {stderr[:200]}")
            data = json.loads(stdout)
            if data.get("is_error") or not isinstance(data.get("result"), str):
                raise RuntimeError("claude reported an error")
            usage = data.get("usage", {})
            total_input = sum(usage.get(key, 0) for key in
                              ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
            return data["result"], {"input_tokens": total_input, "output_tokens": usage.get("output_tokens", 0),
                                    "model": next(iter(data.get("modelUsage", {})), None)}

    return ask


class CallLog:
    """Calls and their outcomes, one JSON line each, found again by key."""

    def __init__(self, path):
        self.path = Path(path)
        self.rows = {}
        if self.path.exists():
            for line in read_text(self.path).splitlines():
                if line.strip():
                    row = json.loads(line)
                    self.rows[row["key"]] = row

    def get(self, key, prompt):
        row = self.rows.get(key)
        return row if row and row.get("prompt_sha") == hashlib.sha256(prompt.encode()).hexdigest() else None

    def put(self, row):
        with LOG_LOCK:
            self.rows[row["key"]] = row
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8", newline="\n") as handle:
                handle.write(json.dumps(row) + "\n")


def call(ask, log, baseline, key, prompt):
    """One agent call, or its logged answer. Returns `(text, input, output)`
    with the input tokens net of the baseline overhead."""
    row = log.get(key, prompt)
    if row is None:
        text, usage = ask(prompt)
        row = {"key": key, "prompt_sha": hashlib.sha256(prompt.encode()).hexdigest(), "text": text, **usage}
        log.put(row)
    return row["text"], max(row["input_tokens"] - baseline, 0), row["output_tokens"]


def plan_calls(candidates, contents, runs):
    """The calls a full run plans, as `(kind, candidate, content, run)`."""
    planned = [("baseline", None, None, 0)]
    planned += [("still", None, content, run) for content in contents for run in range(1, runs + 1)]
    planned += [("animation", candidate, content, run) for candidate in candidates
                for content in contents for run in range(1, runs + 1)]
    return planned


def write_still(ask, log, baseline, work, content_id, run):
    """The still of a content for one run: its svg, base page and tokens."""
    content = build_pages.load_content(content_id)
    base_prompt = still_prompt(content)
    prompt = base_prompt
    rounds, errors, svg = [], [], None
    while True:
        key = f"still|{content_id}|r{run}|{len(rounds)}"
        text, tokens_in, tokens_out = call(ask, log, baseline, key, prompt)
        svg = extract_code(text)
        error = None
        base = None
        if svg is None:
            error = "the answer held no fenced code block"
        else:
            with BUILD_LOCK:
                try:
                    base = build_pages.build_base_page(work, content_id, svg)
                except build_pages.BuildError as problem:
                    error = str(problem)
            if base is not None:
                keep = Path(work) / "base" / f"{content_id}-r{run}.html"
                keep.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(base, keep)
                base = keep
        rounds.append({"input_tokens": tokens_in, "output_tokens": tokens_out, "error": error})
        if error is None:
            (Path(work) / "base" / f"{content_id}-r{run}.svg").write_text(svg, encoding="utf-8", newline="\n")
            return {"built": True, "rounds": rounds, "base": str(base)}
        errors.append(error)
        if score.should_stop_repair(errors):
            return {"built": False, "rounds": rounds, "base": None}
        prompt = repair_prompt(base_prompt, svg or text, error)


def render_manim(work, content_id, run, code, round_number):
    """Render the Manim scene and return `(video path, error)`."""
    from compassapi import render

    folder = Path(work) / "manim" / f"{content_id}-r{run}-{round_number}"
    folder.mkdir(parents=True, exist_ok=True)
    scene = folder / "scene.py"
    scene.write_text(code, encoding="utf-8", newline="\n")
    with RENDER_LOCK:
        result = render.run(
            ["python", "-m", "manim", "-qm", "-r", "960,540", "--fps", "24", "--format", "mp4",
             "--media_dir", str(folder / "media"), str(scene), "Animation"],
            tool="manim", timeout=600, lines=25)
    if result.code != 0:
        return None, render.format(result)[-900:]
    videos = sorted((folder / "media").rglob("Animation.mp4"))
    return (videos[0], None) if videos else (None, "manim exited 0 but wrote no Animation.mp4")


def write_animation(ask, log, baseline, work, candidate, content_id, run, base_page):
    """One run of the agent for a candidate and a content, repairs included."""
    content = build_pages.load_content(content_id)
    base_prompt = animation_prompt(candidate, content)
    prompt = base_prompt
    rounds, errors = [], []
    outcome = {"built": False}
    while True:
        key = f"animation|{candidate}|{content_id}|r{run}|{len(rounds)}"
        text, tokens_in, tokens_out = call(ask, log, baseline, key, prompt)
        code = extract_code(text)
        error, built = None, None
        if code is None:
            error = "the answer held no fenced code block"
        elif candidate == "manim":
            video, error = render_manim(work, content_id, run, code, len(rounds))
            if video is not None:
                with BUILD_LOCK:
                    built = build_pages.build_and_check(work, "manim", content_id, run, base_page, video=video)
                error = built["error"]
                outcome["video_bytes"] = Path(video).stat().st_size
        else:
            built = build_pages.build_and_check(work, candidate, content_id, run, base_page, code=code)
            error = built["error"]
        rounds.append({"input_tokens": tokens_in, "output_tokens": tokens_out, "error": error})
        if error is None:
            outcome.update({"built": True, "page": built["page"], "page_bytes": built["page_bytes"],
                            "deck": built["deck"]})
            break
        errors.append(error)
        if score.should_stop_repair(errors):
            break
        prompt = repair_prompt(base_prompt, code or text, error)
    outcome["rounds"] = rounds
    return outcome


def main(argv=None):
    parser = argparse.ArgumentParser(description="Write each content for each candidate with a headless agent.")
    parser.add_argument("--work", required=True)
    parser.add_argument("--candidates", default=",".join(CANDIDATES))
    parser.add_argument("--contents", default=",".join(CONTENTS))
    parser.add_argument("--runs", type=int, default=2)
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--model", default=None)
    parser.add_argument("--dry-run", action="store_true", help="list the planned calls and write nothing")
    args = parser.parse_args(argv)
    candidates = [name for name in args.candidates.split(",") if name]
    contents = [name for name in args.contents.split(",") if name]
    for name in candidates:
        if name in EDITOR_ONLY:
            parser.error(f"{name} is editor-only and is recorded without a call")
    planned = plan_calls(candidates, contents, args.runs)
    if args.dry_run:
        for kind, candidate, content, run in planned:
            print(f"{kind:9} candidate={candidate or '-':14} content={content or '-':8} run={run}")
        print(f"{len(planned)} first-round calls planned; repairs add rounds until an error repeats or "
              f"{score.MAX_REPAIR_ROUNDS} rounds. Nothing was written or called.")
        return 0
    work = Path(args.work)
    log = CallLog(work / "results" / "calls.jsonl")
    ask = make_ask(args.model)
    call(ask, log, 0, "baseline", BASELINE_PROMPT)
    baseline = log.rows["baseline"]["input_tokens"]
    print(f"baseline overhead: {baseline} input tokens", flush=True)
    stills = {}
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {(c, r): pool.submit(write_still, ask, log, baseline, work, c, r)
                   for c in contents for r in range(1, args.runs + 1)}
        for key, future in futures.items():
            stills[key] = future.result()
    (work / "results").mkdir(parents=True, exist_ok=True)
    still_tokens = {c: [sum(x["input_tokens"] + x["output_tokens"] for x in stills[(c, r)]["rounds"])
                        for r in range(1, args.runs + 1)] for c in contents}
    (work / "results" / "stills.json").write_text(json.dumps(
        {"tokens": still_tokens, "runs": {f"{c}-r{r}": v for (c, r), v in stills.items()}}, indent=2), encoding="utf-8")
    writing_file = work / "results" / "writing.json"
    writing = json.loads(read_text(writing_file)) if writing_file.exists() else {}
    for name in candidates:
        writing[name] = {c: [None] * args.runs for c in contents}
    with ThreadPoolExecutor(args.workers) as pool:
        jobs = []
        for name in candidates:
            for c in contents:
                for r in range(1, args.runs + 1):
                    if stills[(c, r)]["built"]:
                        jobs.append((name, c, r, pool.submit(write_animation, ask, log, baseline, work, name, c, r,
                                                             stills[(c, r)]["base"])))
        for name, c, r, future in jobs:
            writing[name][c][r - 1] = future.result()
            print(f"{name} {c} r{r}: built={writing[name][c][r - 1]['built']} "
                  f"rounds={len(writing[name][c][r - 1]['rounds'])}", flush=True)
    writing_file.write_text(json.dumps(writing, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
