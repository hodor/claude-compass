"""The human's real notes stay under `.compass/tmp/note-kind/`.

Adversarial themes: an output folder that only looks like the scratch folder, a
script that writes a log, cache or partial file beside it, an error message that
quotes a note or a model reply that quotes one, a half-written output left after
a failure, and a result document that carries a home path, a dash or a plain
table of text rows.
"""

import json
import os
import re
import subprocess
import sys

import pytest

from note_kind_fakes import Sandbox, make_notes_with_markers, tree
from note_kind_helpers import NOTE_KIND_DIR, list_files, load_module, make_notes, write_notes_file

SECRET = "PRIVATE-NOTE-7731"
RESEARCH_DOC = NOTE_KIND_DIR.parents[1].joinpath(
    os.environ.get("COMPASS_NOTE_KIND_REPORT") or ".compass/research/RESEARCH-note-kind-prototype.md"
)


def run_build(args, cwd):
    return subprocess.run(
        [sys.executable, str(NOTE_KIND_DIR / "build_sample.py"), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=cwd,
    )


def test_an_output_folder_that_only_resembles_the_scratch_folder_is_refused_and_left_empty(tmp_path):
    """Adversarial where: the folder test matches a name prefix, a parent, or a
    path that climbs out after naming the scratch folder, so note text lands in
    a folder that is not `.compass/tmp/note-kind`."""
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "sources" / "a.json", make_notes("g", 40))
    rows = {
        "name prefix": ".compass/tmp/note-kind-old",
        "name suffix": ".compass/tmp/old-note-kind",
        "parent only": ".compass/tmp",
        "climbs out": ".compass/tmp/note-kind/../../../escaped",
        "climbs out to a sibling": ".compass/tmp/note-kind/../research",
        "wrong order of parts": "note-kind/tmp/.compass",
    }
    for name, relative in rows.items():
        target = tmp_path / relative
        with pytest.raises(ValueError):
            sample.build_sample([source], target)
        assert not (tmp_path / "escaped").exists(), name
        assert not target.exists() or list_files(target) == set(), name


def test_a_folder_that_links_out_of_the_scratch_folder_is_refused(tmp_path):
    """Adversarial where: `.compass/tmp/note-kind` is a link to another folder,
    so a check of the written path passes while the note text is written to the
    link's target, which can be a tracked folder."""
    target = tmp_path / "tracked"
    target.mkdir()
    link = tmp_path / ".compass" / "tmp" / "note-kind"
    link.parent.mkdir(parents=True)
    try:
        if os.name == "nt":
            made = subprocess.run(
                ["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True
            )
            if made.returncode != 0:
                pytest.skip("cannot create a directory junction here")
        else:
            link.symlink_to(target, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create a link here")
    sample = load_module("build_sample")
    source = write_notes_file(tmp_path / "sources" / "a.json", make_notes("g", 40))
    with pytest.raises(ValueError):
        sample.build_sample([source], link)
    assert list_files(target) == set()


def test_unusable_sources_fail_with_a_message_a_note_never_appears_in_and_nothing_written(tmp_path):
    """Adversarial where: a bad source ends in a traceback or an error line that
    quotes the note text, or leaves a partly written scratch folder behind."""
    short = [{"id": f"s{n}", "text": f"{SECRET} {n}"} for n in range(29)]
    no_text = [{"id": f"s{n}", "text": f"{SECRET} {n}"} for n in range(40)]
    no_text[7] = {"id": "s7"}
    not_list = {"id": "s1", "text": SECRET}
    rows = {
        "pool of 29": short,
        "record without text": no_text,
        "object instead of a list": not_list,
    }
    for name, notes in rows.items():
        work = tmp_path / name.replace(" ", "-")
        source = write_notes_file(work / "source.json", notes)
        out = work / ".compass" / "tmp" / "note-kind"
        done = run_build([str(source), "--out", str(out)], work)
        assert done.returncode != 0, name
        assert "Traceback" not in done.stderr, name
        assert SECRET not in done.stdout + done.stderr, name
        assert not out.exists() or list_files(out) == set(), name
    binary = tmp_path / "binary.json"
    binary.write_bytes(b"\xff\xfe\x00[")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    for argument in (str(binary), str(tmp_path / "missing.json"), str(tmp_path)):
        done = run_build([argument, "--out", str(out)], tmp_path)
        assert done.returncode != 0, argument
        assert "Traceback" not in done.stderr, argument
    assert not out.exists() or list_files(out) == set()


def test_a_note_that_cannot_be_encoded_leaves_no_half_written_folder(tmp_path):
    """Adversarial where: a note holding a lone surrogate, which JSON allows,
    makes the page write fail after the sample file is written, leaving a sample
    without its page or an empty page that looks finished."""
    notes = make_notes("g", 30)
    notes[4]["text"] = "broken \ud800 text"
    sample = load_module("build_sample")
    source = tmp_path / "source.json"
    source.write_text(json.dumps(notes), encoding="utf-8")
    out = tmp_path / ".compass" / "tmp" / "note-kind"
    try:
        sample.build_sample([source], out)
    except ValueError:
        pass
    files = list_files(out)
    assert files == set() or files == {"sample.json", "page.html"}
    for name in files:
        assert (out / name).stat().st_size > 0, name


def test_a_full_run_writes_only_inside_the_scratch_folder_and_prints_no_note_text(tmp_path):
    """Adversarial where: the run leaves a log, cache or partial file beside the
    scratch folder or in the working folder, runs a model tool with the work
    folder or the scratch folder as its working directory, or prints note text."""
    box = Sandbox(tmp_path)
    box.write_sample(
        make_notes_with_markers(f"{SECRET} one [[research]]", f"{SECRET} two", f"{SECRET} three")
    )
    before = tree(tmp_path) - {p for p in tree(tmp_path) if p.startswith(("logs/", "bin/"))}
    done = box.run_methods("--methods", "claude,second,both")
    assert done.returncode == 0, done.stderr
    after = tree(tmp_path)
    created = {
        p for p in after - before if not p.startswith(("logs/", "bin/"))
    }
    assert created, "nothing was written"
    assert all(p.startswith(".compass/tmp/note-kind/") for p in created), created
    assert SECRET not in done.stdout + done.stderr
    work = str(box.work.resolve()).lower()
    scratch = str(box.out.resolve()).lower()
    repo = str(NOTE_KIND_DIR.parents[1]).lower()
    for call in box.invocations("run"):
        cwd = os.path.realpath(call["cwd"]).lower()
        assert not cwd.startswith((work, scratch)), cwd
        assert not cwd.startswith(repo) or cwd.startswith(os.path.join(repo, ".tmp-tests")), cwd


def test_an_error_about_a_model_reply_does_not_quote_the_note(tmp_path):
    """Adversarial where: a reply that repeats the note, as a refusal often does,
    is copied into the error line, so the note text reaches the terminal and any
    log the run is piped to."""
    box = Sandbox(tmp_path)
    box.write_sample(make_notes_with_markers(f"{SECRET} [[echo]]"))
    done = box.run_methods("--methods", "claude")
    assert done.returncode != 0
    assert SECRET not in done.stdout + done.stderr


def test_score_py_writes_nothing_and_its_output_names_notes_by_id_only(tmp_path):
    """Adversarial where: the scorer leaves a results file beside its inputs or
    prints a note's text when it reports misses."""
    box = Sandbox(tmp_path)
    labels = tmp_path / "labels.json"
    labels.write_text(json.dumps({"r1": "needs research", "i1": "idea"}), encoding="utf-8")
    calls = tmp_path / "calls.json"
    run = {"r1": "no research", "i1": "research"}
    calls.write_text(json.dumps({m: [run, run] for m in ("claude", "second", "both")}), encoding="utf-8")
    before = tree(tmp_path)
    done = box.run("--labels", str(labels), "--calls", str(calls), script="score.py")
    assert done.returncode == 0, done.stderr
    assert tree(tmp_path) == before
    assert "r1" in done.stdout and "i1" in done.stdout


def test_the_result_document_holds_no_home_path_dash_or_plain_table_and_its_commands_exist():
    """Adversarial where: the document carries a home path or user name, an em or
    en dash, a plain table of text rows the human bans, a script that does not
    exist, or a flag the scripts do not accept."""
    if not RESEARCH_DOC.is_file():
        pytest.skip(f"the repository's own research document is absent: {RESEARCH_DOC}")
    text = RESEARCH_DOC.read_text(encoding="utf-8")
    assert "\u2013" not in text and "\u2014" not in text
    assert not re.search(r"[A-Za-z]:[\\/]|/Users/|/home/", text)
    assert not [line for line in text.splitlines() if line.lstrip().startswith("|")]
    scripts = set(re.findall(r"bench/note-kind/(\w+\.py)", text))
    assert scripts >= {"build_sample.py", "run_methods.py", "score.py"}
    for script in scripts:
        assert (NOTE_KIND_DIR / script).is_file(), script
        helptext = subprocess.run(
            [sys.executable, str(NOTE_KIND_DIR / script), "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout
        used = {
            flag
            for line in text.splitlines()
            if f"bench/note-kind/{script}" in line
            for flag in re.findall(r"(--[a-z][a-z-]*)", line)
        }
        for flag in used:
            assert flag in helptext, (script, flag)
