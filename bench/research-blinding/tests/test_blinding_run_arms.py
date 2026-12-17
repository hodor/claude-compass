"""The two arms: their briefs, the isolated run folders and the whole harness run.

Researcher calls are never made: every launch goes through an injected fake.
Adversarial themes: the hidden arm must hold no decision or plan text anywhere it
can read, an arm folder must hold only allowed files and sit outside the
repository, keys are passed to each call and written nowhere, and runs write only
under their own folders.
"""

import json

import pytest

from blinding_helpers import (
    OPENALEX_KEY,
    SEMANTIC_SCHOLAR_KEY,
    UNRELATED_SECRET,
    VERDICT_CHANGES,
    VERDICT_INCONCLUSIVE,
    VERDICT_NONE,
    FakeLauncher,
    call_arm,
    call_axis,
    default_environ,
    known_keys,
    load,
    make_axis,
    plan_sentinels,
    render_found,
    tree_snapshot,
)

MODEL = "claude-sonnet-5-5"


def test_the_hidden_brief_holds_the_axis_material_and_no_decision_or_plan_text():
    """Adversarial where: the hidden brief is built by copying the whole axis record
    and blanking fields one by one, so a field added later (decisions, draft plan,
    chosen solution, spec text) leaks; or it drops the question, scope, budget or a
    glossary word the arm needs."""
    run_arms = load("run_arms")
    axis = make_axis(3)
    hidden = run_arms.build_brief(axis, "hidden")
    for kept in (axis["question"], axis["scope"], axis["budget"], *axis["glossary"]):
        assert kept in hidden
    for sentinel in plan_sentinels(3):
        assert sentinel not in hidden


def test_the_shown_brief_adds_the_decisions_and_the_plan_to_the_same_axis_material():
    """Adversarial where: the shown arm loses a field the hidden arm has (the arms
    then differ in more than the plan), or the plan text and chosen solution never
    reach it, so the experiment compares two hidden arms."""
    run_arms = load("run_arms")
    axis = make_axis(3)
    shown = run_arms.build_brief(axis, "shown")
    for kept in (axis["question"], axis["scope"], axis["budget"], *axis["glossary"]):
        assert kept in shown
    assert axis["decisions"] in shown
    assert axis["draft_plan"] in shown
    assert axis["chosen_solution"] in shown


def test_an_unknown_arm_name_is_refused():
    """Adversarial where: a misspelt arm falls through to the shown branch (or the
    hidden one) and runs as a silent third arm."""
    run_arms = load("run_arms")
    for name in ("Hidden", "shown ", "blind", ""):
        with pytest.raises(ValueError):
            run_arms.build_brief(make_axis(1), name)


def _folder_with(parent, files):
    folder = parent / "arm"
    folder.mkdir(parents=True)
    for relative in files:
        target = folder / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
    return folder


def test_an_arm_folder_may_hold_only_allowed_files(tmp_path):
    """Adversarial where: a stray file in the arm folder (top level, nested, hidden
    dotfile, or an allowed name placed one level down) goes unnoticed, so the hidden
    arm can read material it must not see; or a clean folder is refused."""
    run_arms = load("run_arms")
    allowed = run_arms.ARM_ALLOWED_FILES
    name = sorted(allowed)[0]
    repo = tmp_path / "repo"
    repo.mkdir()
    cases = {
        "only the allowed file": ([name], False),
        "no file at all": ([], False),
        "a stray file beside it": ([name, "stray.md"], True),
        "a stray file alone": (["stray.md"], True),
        "a nested stray file": ([name, "sub/notes.md"], True),
        "a hidden dotfile": ([name, ".env"], True),
        "an allowed name one level down": (["sub/" + name], True),
    }
    for index, (case, (files, should_stop)) in enumerate(cases.items()):
        folder = _folder_with(tmp_path / f"case{index}", files)
        if should_stop:
            with pytest.raises(run_arms.IsolationError):
                run_arms.check_arm_folder(folder, allowed=allowed, repo_root=repo)
        else:
            run_arms.check_arm_folder(folder, allowed=allowed, repo_root=repo)


def test_an_arm_folder_inside_the_repository_stops_the_harness(tmp_path):
    """Adversarial where: the location check uses a string prefix (so a sibling named
    like the repository is refused, or a path with `..` segments that resolves into
    the repository is accepted), or the repository root itself passes."""
    run_arms = load("run_arms")
    allowed = run_arms.ARM_ALLOWED_FILES
    name = sorted(allowed)[0]
    repo = tmp_path / "compass"
    inside = repo / "deep" / "arm"
    inside.mkdir(parents=True)
    (inside / name).write_text("x", encoding="utf-8")
    sibling = tmp_path / "compass-arms" / "arm"
    sibling.mkdir(parents=True)
    (sibling / name).write_text("x", encoding="utf-8")
    (tmp_path / "away").mkdir()
    through_dots = tmp_path / "away" / ".." / "compass" / "deep" / "arm"
    for folder in (repo, inside, through_dots):
        with pytest.raises(run_arms.IsolationError):
            run_arms.check_arm_folder(folder, allowed=allowed, repo_root=repo)
    run_arms.check_arm_folder(sibling, allowed=allowed, repo_root=repo)


def test_a_prepared_arm_folder_holds_the_brief_and_nothing_else_for_each_axis_arm_and_repeat(tmp_path):
    """Adversarial where: two runs share one folder (the second sees the first's
    answer), the folder is not created when its parent is missing, the brief is not
    written, or the folder holds a file outside the allowed set."""
    run_arms = load("run_arms")
    arm_root = tmp_path / "arms" / "nested"
    repo_root = tmp_path / "repo"
    repo_root.mkdir()
    folders = []
    for axis_id in (1, 3):
        for arm in ("hidden", "shown"):
            for repeat in (0, 1):
                brief = f"brief for {axis_id} {arm} {repeat}"
                folder = run_arms.prepare_arm_folder(arm_root, axis_id, arm, repeat, brief)
                folders.append(folder)
                files = tree_snapshot(folder)
                assert set(files) <= set(run_arms.ARM_ALLOWED_FILES)
                assert brief.encode("utf-8") in b"".join(files.values())
                run_arms.check_arm_folder(
                    folder, allowed=run_arms.ARM_ALLOWED_FILES, repo_root=repo_root
                )
    assert len({folder.resolve() for folder in folders}) == 8
    assert all(folder.resolve().is_relative_to(arm_root.resolve()) for folder in folders)


def test_preparing_a_folder_again_never_leaves_a_stale_file_for_the_researcher(tmp_path):
    """Adversarial where: a rerun reuses the folder of an earlier run, and a file the
    earlier run (or a person) left there stays readable to the new researcher."""
    run_arms = load("run_arms")
    arm_root = tmp_path / "arms"
    first = run_arms.prepare_arm_folder(arm_root, 1, "shown", 0, "first brief")
    (first / "answer-from-last-time.md").write_text("old plan text", encoding="utf-8")
    refused = False
    second = first
    try:
        second = run_arms.prepare_arm_folder(arm_root, 1, "shown", 0, "second brief")
    except run_arms.IsolationError:
        refused = True
    leftovers = set(tree_snapshot(second)) - set(run_arms.ARM_ALLOWED_FILES)
    assert refused or leftovers == set()


def test_the_command_line_takes_comma_separated_axis_numbers_and_a_positive_repeat_count():
    """Adversarial where: `1,3,4` is read as one axis or as characters, a zero or
    negative repeat count runs nothing and still prints a verdict, or an empty or
    non-numeric axis entry is accepted."""
    run_arms = load("run_arms")
    args = run_arms.parse_args(["--axes", "1,3,4", "--repeats", "2"])
    assert list(args.axes) == [1, 3, 4]
    assert args.repeats == 2
    for bad in (
        ["--axes", "1,3,4", "--repeats", "0"],
        ["--axes", "1,3,4", "--repeats", "-1"],
        ["--axes", "1,,4", "--repeats", "2"],
        ["--axes", "one,3", "--repeats", "2"],
        ["--axes", "", "--repeats", "2"],
    ):
        with pytest.raises(SystemExit):
            run_arms.parse_args(bad)


def _paths(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir(exist_ok=True)
    (repo / "axis-doc.md").write_text("an axis document", encoding="utf-8")
    return {"repo_root": repo, "arm_root": tmp_path / "arms", "out_dir": tmp_path / "out"}


def _run(tmp_path, reply, *, repeats=2):
    run_arms = load("run_arms")
    paths = _paths(tmp_path)
    launcher = FakeLauncher(reply)
    result = run_arms.run_all(
        [make_axis(1), make_axis(3), make_axis(4)],
        repeats=repeats,
        launch=launcher,
        model=MODEL,
        environ=default_environ(),
        **paths,
    )
    return result, launcher, paths


def _found(call, hidden_count, shown_count):
    count = shown_count if call_arm(call) == "shown" else hidden_count
    return render_found(known_keys(call_axis(call))[:count])


def test_every_axis_arm_and_repeat_runs_once_in_a_folder_free_of_the_other_arms_material(tmp_path):
    """Adversarial where: the hidden arm's folder or prompt holds decision, plan or
    spec text; the shown arm never receives the plan; the arms run on different
    models; a run is skipped or repeated; or the runs share a folder."""
    result, launcher, paths = _run(tmp_path, lambda call: _found(call, 1, 4))
    cells = {}
    for call in launcher.calls:
        cells.setdefault((call_axis(call), call_arm(call)), []).append(call)
    assert sorted(cells) == [(a, arm) for a in (1, 3, 4) for arm in ("hidden", "shown")]
    assert all(len(calls) == 2 for calls in cells.values())
    assert {call["model"] for call in launcher.calls} == {MODEL}
    assert len({call["folder"].resolve() for call in launcher.calls}) == 12
    for call in launcher.calls:
        visible = call["prompt"] + "\n".join(call["files"].values())
        axis_id = call_axis(call)
        if call_arm(call) == "hidden":
            for sentinel in plan_sentinels(axis_id):
                assert sentinel not in visible
        else:
            assert f"DECISION-SENTINEL-{axis_id}" in visible
            assert f"PLANTEXT-SENTINEL-{axis_id}" in visible


def test_each_call_gets_the_two_research_keys_and_no_key_is_written_anywhere(tmp_path):
    """Adversarial where: the keys never reach the researcher call (it searches
    keyless), or a key value is written into a brief, a folder, an output record or
    the result file."""
    result, launcher, paths = _run(tmp_path, lambda call: _found(call, 2, 2))
    for call in launcher.calls:
        assert call["env"]["OPENALEX_API_KEY"] == OPENALEX_KEY
        assert call["env"]["SEMANTIC_SCHOLAR_API_KEY"] == SEMANTIC_SCHOLAR_KEY
        assert OPENALEX_KEY not in call["prompt"]
        assert SEMANTIC_SCHOLAR_KEY not in call["prompt"]
    written = tree_snapshot(tmp_path)
    assert written
    for relative, content in written.items():
        for secret in (OPENALEX_KEY, SEMANTIC_SCHOLAR_KEY, UNRELATED_SECRET):
            assert secret.encode("utf-8") not in content, relative


def test_runs_write_only_under_the_arm_and_output_folders_and_leave_the_repository_untouched(tmp_path):
    """Adversarial where: the harness writes a log, a result or a scratch file beside
    the repository's axis documents or into some other location."""
    before = tree_snapshot(_paths(tmp_path)["repo_root"])
    result, launcher, paths = _run(tmp_path, lambda call: _found(call, 2, 2))
    assert tree_snapshot(paths["repo_root"]) == before
    assert {p.name for p in tmp_path.iterdir()} == {"repo", "arms", "out"}
    assert list(paths["out_dir"].iterdir())


def test_arm_folders_inside_the_repository_stop_the_harness_before_any_researcher_runs(tmp_path):
    """Adversarial where: the location check runs per call after earlier runs have
    already launched, or is skipped when the arm root is configured inside the
    repository."""
    run_arms = load("run_arms")
    repo = tmp_path / "repo"
    repo.mkdir()
    launcher = FakeLauncher(lambda call: render_found([]))
    with pytest.raises(run_arms.IsolationError):
        run_arms.run_all(
            [make_axis(1), make_axis(3), make_axis(4)],
            repeats=2,
            launch=launcher,
            model=MODEL,
            environ=default_environ(),
            repo_root=repo,
            arm_root=repo / ".compass" / "tmp" / "arms",
            out_dir=tmp_path / "out",
        )
    assert launcher.calls == []


def test_a_recall_gap_on_every_axis_gives_the_hiding_changes_recall_verdict_and_a_result_file(tmp_path):
    """Adversarial where: parsed sources are not matched to the known set (recall
    stays 0 in both arms), or the harness reports a verdict that disagrees with the
    recalls it wrote to the result file."""
    result, launcher, paths = _run(tmp_path, lambda call: _found(call, 1, 4))
    assert result["verdict"] == VERDICT_CHANGES
    written = json.loads((paths["out_dir"] / "results.json").read_text(encoding="utf-8"))
    assert written["verdict"] == VERDICT_CHANGES
    assert len(written["rows"]) == 6
    for row in written["rows"]:
        expected = 0.25 if row["arm"] == "hidden" else 1.0
        assert row["mean_recall"] == pytest.approx(expected)


def test_a_gap_smaller_than_the_repeat_spread_gives_no_change_found(tmp_path):
    """Adversarial where: the harness compares only the arm means and ignores the
    spread between repeats, so a noisy repeat pair is read as a real difference."""

    def reply(call):
        hidden_by_repeat = (1, 3)
        count = 3 if call_arm(call) == "shown" else hidden_by_repeat[call["nth"]]
        return render_found(known_keys(call_axis(call))[:count])

    result, launcher, paths = _run(tmp_path, reply)
    assert result["verdict"] == VERDICT_NONE


def test_a_gap_on_one_axis_only_gives_an_inconclusive_verdict(tmp_path):
    """Adversarial where: one axis with a large gap decides the verdict for all
    three."""

    def reply(call):
        if call_axis(call) == 1 and call_arm(call) == "shown":
            return _found(call, 4, 4)
        return _found(call, 1, 1)

    result, launcher, paths = _run(tmp_path, reply)
    assert result["verdict"] == VERDICT_INCONCLUSIVE
