"""Shared builders and import paths for the note-kind tests.

The modules under test sit one folder above this one. Tests import them inside
the test body through `load_module`, so a missing module fails only the tests
that need it. Modules load from their file path under a private name, so the
sibling bench folders that also ship a `score.py` never shadow them.

Module contract the tests pin
-----------------------------
score.py
    score_run(gold, calls) -> dict
        keys: agreement, recall, missed, false_research, unsure
    judge_method(gold, runs) -> dict
        keys: passes, run_count, missed, ideas_called_research
    pick_answer(verdicts, cost_order) -> dict
        keys: method, missed
build_sample.py
    build_sample(source_paths, out_dir, contexts_path=None) -> [dict]
        writes out_dir/sample.json and out_dir/page.html; with a contexts file
        also out_dir/context-report.txt
build_contexts.py
    build_contexts(notes, review_dir, repo, issue_text, pages) -> (pool, contexts)
        contexts: note id to {asked, about_title, about, passage, after, confidence}

Vocabulary: gold labels are "needs research", "idea", "instruction",
"correction"; a method's call on a note is "research", "no research" or
"unsure".
"""

import importlib.util
import json
import sys
from pathlib import Path

NOTE_KIND_DIR = Path(__file__).resolve().parents[1]

RESEARCH_LABEL = "needs research"
CHOICE_LABELS = ("needs research", "idea", "instruction", "correction")


def load_module(name):
    """Import a module of the note-kind folder by name, under a private name."""
    private = f"note_kind_{name}"
    if private in sys.modules:
        return sys.modules[private]
    path = NOTE_KIND_DIR / f"{name}.py"
    if not path.is_file():
        raise ModuleNotFoundError(f"No module named '{name}' in {NOTE_KIND_DIR}")
    spec = importlib.util.spec_from_file_location(private, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[private] = module
    spec.loader.exec_module(module)
    return module


def load_with_siblings(name):
    """Import a module of the note-kind folder that imports its sibling modules by name."""
    folder = str(NOTE_KIND_DIR)
    if folder not in sys.path:
        sys.path.insert(0, folder)
    return load_module(name)


def build_gold():
    """Return labels for eight invented notes, two of each kind."""
    return {
        "r1": "needs research",
        "r2": "needs research",
        "i1": "idea",
        "i2": "idea",
        "s1": "instruction",
        "s2": "instruction",
        "c1": "correction",
        "c2": "correction",
    }


def build_calls(**overrides):
    """Return the calls of a method that is right on every note of `build_gold`.

    Each keyword replaces the call for the note of that id.
    """
    calls = {
        "r1": "research",
        "r2": "research",
        "i1": "no research",
        "i2": "no research",
        "s1": "no research",
        "s2": "no research",
        "c1": "no research",
        "c2": "no research",
    }
    for note_id, call in overrides.items():
        if note_id not in calls:
            raise KeyError(note_id)
        calls[note_id] = call
    return calls


def write_notes_file(path, notes):
    """Write a source notes file: a JSON list of {"id", "text"} records."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(notes), encoding="utf-8")
    return path


def make_notes(prefix, count):
    """Return `count` invented notes with ids `<prefix>01`, `<prefix>02`, ..."""
    return [
        {"id": f"{prefix}{n:02d}", "text": f"Invented note {prefix}{n:02d} about topic {n * 7}"}
        for n in range(1, count + 1)
    ]


def list_files(root):
    """Return every file path under `root`, as a set of POSIX-style strings."""
    root = Path(root)
    if not root.exists():
        return set()
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}
