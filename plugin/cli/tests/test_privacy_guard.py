"""Tests for the privacy guard (`compassapi/privacy.py`) and its git hooks.

Adversarial themes: private text in an added line, a commit message and a file
path; a denylist that is missing, empty, malformed or full of near-miss terms;
output that must never echo a denylist entry; a fixture marker that must work
in a test file and nowhere else; a diff that is not UTF-8; hooks that must
install once, keep a project's own hook, and block a real commit and push.

Every private-looking string is built at run time from parts, so no line of
this file holds one.
"""

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from commands import code, doctor  # noqa: E402
from compassapi import privacy  # noqa: E402

SECRET_TERM = "zebrafinch"
MARKER = "privacy: " + "fixture"
BS = chr(92)
WIN_HOME = "C:" + BS + "Users" + BS + "alice" + BS + "notes"
POSIX_HOME = "/" + "home" + "/alice/work"
MAC_HOME = "/" + "Users" + "/alice/work"
GITBASH_HOME = "/c/" + "Users" + "/alice/work"
ENCODED_HOME = "C" + "--" + "Users" + "-alice-proj"
EMAIL = "pat" + "@" + "corp-mail.io"
UUID = "0a1b2c3d-1111-4222-8333-444455556666"
PRIVACY_PY = Path(privacy.__file__).resolve()


@pytest.fixture
def home(tmp_path, monkeypatch):
    """A temp HOME with a denylist folder; the denylist env override is cleared."""
    h = tmp_path / "home"
    (h / ".compass" / "private").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(h))
    monkeypatch.setenv("USERPROFILE", str(h))
    monkeypatch.delenv(privacy.DENYLIST_ENV, raising=False)
    return h


def write_denylist(home_dir, text):
    path = home_dir / ".compass" / "private" / "denylist.txt"
    path.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
    return path


def list_kinds(findings):
    return sorted({f.kind for f in findings})


def run_git(repo, *args, env=None, check=True, input_bytes=None):
    proc = subprocess.run(
        ["git", *args], cwd=str(repo), capture_output=True, env=env, input=input_bytes
    )
    if check and proc.returncode != 0:
        raise AssertionError(proc.stderr.decode("utf-8", "replace"))
    return proc


@pytest.fixture
def repo(tmp_path, home):
    r = tmp_path / "repo"
    r.mkdir()
    run_git(r, "init", "-q")
    run_git(r, "config", "user.email", "owner" + "@" + "owner-mail.io")
    run_git(r, "config", "user.name", "Owner")
    run_git(r, "config", "commit.gpgsign", "false")
    run_git(r, "config", "compass.privacyGuard", "true")
    return r


def stage(repo, name, data):
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    run_git(repo, "add", name)


# --- scan_text: generic classes ---------------------------------------------


@pytest.mark.parametrize("path", [WIN_HOME, POSIX_HOME, MAC_HOME, GITBASH_HOME, ENCODED_HOME])
def test_home_directory_path_with_a_user_name_is_found(home, path):
    found = privacy.scan_text(f"see {path} for details", "notes.md")
    assert list_kinds(found) == ["home-path"]
    assert found[0].line == 1


@pytest.mark.parametrize(
    "text",
    [
        "C:" + BS + "Users" + BS + "<name>" + BS + "x",
        "C:" + BS + "Users" + BS + "%USERNAME%",
        "/" + "home" + "/user/project",
        "/" + "Users" + "/you/project",
        "GET /" + "home" + "/index.html",
        "https://example.test/" + "home" + "/alice",
        "~/projects and $HOME/projects",
    ],
)
def test_placeholder_and_url_paths_are_not_home_paths(home, text):
    assert privacy.scan_text(text, "notes.md") == []


def test_email_is_found_but_the_repos_own_author_and_reserved_domains_pass(home):
    assert list_kinds(privacy.scan_text(f"contact {EMAIL}", "a.md", own=[])) == ["email"]
    assert privacy.scan_text(f"contact {EMAIL}", "a.md", own=[EMAIL.upper()]) == []
    assert privacy.scan_text("mail " + "you" + "@" + "example.com", "a.md", own=[]) == []
    assert privacy.scan_text("git clone git" + "@" + "github.com:org/repo.git", "a.md", own=[]) == []
    assert privacy.scan_text("cache version pkg@1.2.3 and @scope/pkg", "a.md", own=[]) == []


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-" + "A1b2C3d4E5f6G7h8I9j0K1l2",
        "ghp_" + "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8",
        "AKIA" + "ABCDEFGHIJKLMNOP",
        "eyJ" + "hbGciOiJIUzI1" + ".eyJ" + "zdWIiOiIxMjM0" + ".abcdef" + "ghijklmn",
        "Bearer " + "abcdefghijklmnopqrstuvwx12",
        'api_key = "' + "abcd1234efgh5678ijkl9012mnop" + '"',
    ],
)
def test_credential_shapes_are_found(home, secret):
    assert list_kinds(privacy.scan_text(f"value: {secret}", "cfg.py", own=[])) == ["token"]


def test_a_git_sha_and_a_bare_uuid_are_not_secrets(home):
    sha = "a" * 40
    assert privacy.scan_text(f"commit {sha} and id {UUID}", "a.md", own=[]) == []


@pytest.mark.parametrize(
    "text",
    [
        f"projects/x/{UUID}.jsonl",
        f"transcripts/{UUID}",
        f"sessions/proj/{UUID}",
        f"C-tmp-{UUID}-scratchpad",
    ],
)
def test_session_uuid_in_a_transcript_path_is_found(home, text):
    assert list_kinds(privacy.scan_text(text, "a.md", own=[])) == ["session-id"]


def test_the_path_of_a_file_is_scanned_at_line_zero(home):
    found = privacy.scan_text("clean body", f"exports/{UUID}.jsonl", own=[])
    assert [(f.line, f.kind) for f in found] == [(0, "session-id")]


# --- denylist ----------------------------------------------------------------


def test_denylist_literal_blocks_case_insensitively_and_carries_no_text(home):
    write_denylist(home, f"# comment\n\n{SECRET_TERM}\n")
    found = privacy.scan_text(f"we met a {SECRET_TERM.upper()} today", "a.md", own=[])
    assert list_kinds(found) == ["denylist"]
    assert SECRET_TERM not in repr(found).lower()


def test_denylist_literal_does_not_match_inside_a_longer_word(home):
    write_denylist(home, "cat\n")
    assert privacy.scan_text("category and concatenate", "a.md", own=[]) == []
    assert list_kinds(privacy.scan_text("a cat sat", "a.md", own=[])) == ["denylist"]


def test_denylist_regex_line_matches(home):
    write_denylist(home, "re:proj(ect)?-[0-9]{3}\n")
    assert list_kinds(privacy.scan_text("see proj-123", "a.md", own=[])) == ["denylist"]
    assert privacy.scan_text("see proj-12", "a.md", own=[]) == []


def test_malformed_regex_line_is_skipped_and_the_rest_still_works(home):
    write_denylist(home, f"re:([unclosed\n{SECRET_TERM}\n")
    denylist = privacy.load_denylist()
    assert denylist.skipped == 1
    assert list_kinds(privacy.scan_text(f"{SECRET_TERM}", "a.md", own=[])) == ["denylist"]


def test_missing_and_empty_denylist_both_leave_the_generic_classes_working(home):
    assert privacy.scan_text(f"at {POSIX_HOME}", "a.md", own=[])[0].kind == "home-path"
    write_denylist(home, "")
    assert privacy.scan_text(f"at {POSIX_HOME}", "a.md", own=[])[0].kind == "home-path"
    write_denylist(home, "# only a comment\n\n")
    assert privacy.scan_text("plain text", "a.md", own=[]) == []


def test_denylist_with_bom_and_a_non_utf8_byte_still_loads(home):
    write_denylist(home, b"\xef\xbb\xbf" + SECRET_TERM.encode() + b"\n\xff\xfe junk\n")
    assert list_kinds(privacy.scan_text(SECRET_TERM, "a.md", own=[])) == ["denylist"]


def test_env_override_names_the_denylist_file(home, tmp_path, monkeypatch):
    other = tmp_path / "elsewhere.txt"
    other.write_text(SECRET_TERM + "\n", encoding="utf-8")
    monkeypatch.setenv(privacy.DENYLIST_ENV, str(other))
    assert list_kinds(privacy.scan_text(SECRET_TERM, "a.md", own=[])) == ["denylist"]


def test_a_denylist_term_in_a_file_name_is_masked_in_every_printed_line(home):
    write_denylist(home, SECRET_TERM + "\n")
    found = privacy.scan_text(f"also {POSIX_HOME}", f"notes/{SECRET_TERM}-plan.md", own=[])
    printed = "\n".join(privacy.format_findings(found))
    assert found and SECRET_TERM not in printed.lower() and "***" in printed


# --- fixture marker ----------------------------------------------------------


def test_fixture_marker_passes_a_line_of_a_test_file_only(home):
    line = f"path = '{POSIX_HOME}'  # {MARKER}"
    assert privacy.scan_text(line, "plugin/cli/tests/test_x.py", own=[]) == []
    assert privacy.scan_text(line, "docs/guide.md", own=[]) != []
    assert privacy.scan_text(line, None, own=[]) != []


def test_fixture_marker_exempts_only_its_own_line(home):
    text = f"ok {POSIX_HOME} {MARKER}\nbad {POSIX_HOME}\n"
    found = privacy.scan_text(text, "tests/test_y.py", own=[])
    assert [f.line for f in found] == [2]


def test_fixture_marker_never_passes_a_commit_message(home):
    assert privacy.scan_message(f"note {POSIX_HOME} {MARKER}", own=[]) != []


# --- output ------------------------------------------------------------------


def test_printed_lines_name_file_line_and_class_and_never_the_matched_text(home):
    found = privacy.scan_text(f"a\nb {WIN_HOME}\n", "docs/n.md", own=[])
    assert privacy.format_findings(found) == ["privacy guard: docs/n.md:2: home-path"]
    assert "alice" not in "\n".join(privacy.format_findings(found))


def test_output_is_capped_with_a_count_of_the_rest(home):
    many = [privacy.Finding("f", n, "email", "x") for n in range(1, privacy.MAX_PRINTED + 8)]
    lines = privacy.format_findings(many)
    assert len(lines) == privacy.MAX_PRINTED + 1 and "7 more" in lines[-1]


# --- staged diff -------------------------------------------------------------


def test_staged_user_path_blocks_with_the_real_line_number(repo):
    stage(repo, "docs/a.md", f"one\ntwo\nsee {WIN_HOME}\n")
    found = privacy.scan_staged(str(repo))
    assert [(f.file, f.line, f.kind) for f in found] == [("docs/a.md", 3, "home-path")]


def test_staged_email_blocks_and_the_repo_author_email_passes(repo):
    stage(repo, "a.md", f"x {EMAIL}\ny owner" + "@" + "owner-mail.io\n")
    found = privacy.scan_staged(str(repo))
    assert [(f.line, f.kind) for f in found] == [(1, "email")]


def test_staged_denylist_literal_blocks(repo, home):
    write_denylist(home, SECRET_TERM + "\n")
    stage(repo, "a.md", f"fine\nthe {SECRET_TERM} project\n")
    assert [(f.line, f.kind) for f in privacy.scan_staged(str(repo))] == [(2, "denylist")]


def test_only_added_lines_count_not_context_or_removed_lines(repo):
    (repo / "a.md").write_text(f"old {POSIX_HOME}\nkeep\n", encoding="utf-8")
    run_git(repo, "add", "a.md")
    run_git(repo, "commit", "-q", "-m", "seed")
    (repo / "a.md").write_text("keep\nnew clean line\n", encoding="utf-8")
    run_git(repo, "add", "a.md")
    assert privacy.scan_staged(str(repo)) == []


def test_fixture_marked_staged_line_in_a_test_file_passes(repo):
    stage(repo, "plugin/cli/tests/test_z.py", f"p = '{POSIX_HOME}'  # {MARKER}\n")
    assert privacy.scan_staged(str(repo)) == []


def test_non_utf8_staged_file_is_scanned_without_crashing(repo):
    body = b"\xff\xfe bad bytes\n" + f"see {POSIX_HOME}\n".encode() + b"\x80\x81\n"
    stage(repo, "data.txt", body)
    assert list_kinds(privacy.scan_staged(str(repo))) == ["home-path"]


def test_a_binary_file_adds_no_lines_and_no_crash(repo):
    stage(repo, "blob.bin", bytes(range(256)) * 4)
    assert privacy.scan_staged(str(repo)) == []


def test_a_private_file_name_is_found_at_line_zero(repo):
    stage(repo, f"exports/{UUID}.jsonl", "x\n")
    assert [(f.line, f.kind) for f in privacy.scan_staged(str(repo))] == [(0, "session-id")]


# --- commit message ----------------------------------------------------------


def test_commit_message_hit_blocks_on_any_line_including_one_that_starts_with_a_hash(home):
    write_denylist(home, SECRET_TERM + "\n")
    msg = f"Fix the parser\n\nMentions {SECRET_TERM} here\n# {SECRET_TERM} as a heading\n"
    found = privacy.scan_message(msg, own=[])
    assert [(f.file, f.line, f.kind) for f in found] == [
        ("commit-message", 3, "denylist"),
        ("commit-message", 4, "denylist"),
    ]


def test_the_comment_block_git_adds_to_an_editor_message_is_cut_before_the_scan(home, tmp_path):
    write_denylist(home, SECRET_TERM + "\n")
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(
        f"Add a parser\n\n# Please enter the commit message for your changes.\n# On branch {SECRET_TERM}\n",
        encoding="utf-8",
    )
    assert privacy.main(["commit-msg", str(message)]) == 0


def test_commit_msg_command_reads_the_message_file_and_reports_one_line(home, repo, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    write_denylist(home, SECRET_TERM + "\n")
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_bytes(f"subject\n\nbody about {SECRET_TERM}\n".encode())
    assert privacy.main(["commit-msg", str(message)]) == 1
    err = capsys.readouterr().err
    assert "commit-message:3: denylist" in err and SECRET_TERM not in err.lower()


def test_commit_msg_command_passes_a_clean_message(home, repo, tmp_path, monkeypatch):
    monkeypatch.chdir(repo)
    message = tmp_path / "msg"
    message.write_text("Add a parser\n\nIt reads the file once.\n", encoding="utf-8")
    assert privacy.main(["commit-msg", str(message)]) == 0


# --- ranges and pushes -------------------------------------------------------


def commit(repo, name, text, message):
    stage(repo, name, text)
    run_git(repo, "commit", "-q", "--no-verify", "-m", message)
    return run_git(repo, "rev-parse", "HEAD").stdout.decode().strip()


def test_range_scan_checks_every_commit_diff_and_message(repo):
    base = commit(repo, "a.md", "clean\n", "Start")
    leak_diff = commit(repo, "b.md", f"x {POSIX_HOME}\n", "Add b")
    leak_msg = commit(repo, "c.md", "clean too\n", f"Add c about {EMAIL}")
    found = privacy.scan_range(f"{base}..HEAD", str(repo))
    assert {(f.file, f.line, f.kind) for f in found} == {
        (f"{leak_diff[:8]}:b.md", 1, "home-path"),
        (f"{leak_msg[:8]}:commit-message", 1, "email"),
    }


def test_range_scan_of_clean_commits_is_empty(repo):
    base = commit(repo, "a.md", "clean\n", "Start")
    commit(repo, "b.md", "also clean\n", "Add b")
    assert privacy.scan_range(f"{base}..HEAD", str(repo)) == []


def test_push_scan_of_a_new_ref_covers_commits_no_remote_has(repo):
    commit(repo, "a.md", f"x {POSIX_HOME}\n", "Start")
    sha = run_git(repo, "rev-parse", "HEAD").stdout.decode().strip()
    stdin = f"refs/heads/main {sha} refs/heads/main {'0' * 40}\n"
    found = privacy.scan_push("origin", stdin, str(repo))
    assert [f.kind for f in found] == ["home-path"]


def test_push_scan_ignores_a_branch_deletion(repo):
    stdin = f"(delete) {'0' * 40} refs/heads/old {'1' * 40}\n"
    assert privacy.scan_push("origin", stdin, str(repo)) == []


# --- command line ------------------------------------------------------------


def test_unknown_and_missing_commands_exit_nonzero_without_a_traceback():
    assert privacy.main([]) == 2
    assert privacy.main(["nonsense"]) == 2


def test_pre_commit_command_outside_a_repo_passes_silently(home, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    assert privacy.main(["pre-commit"]) == 0
    assert capsys.readouterr().err == ""


# --- discovery and install ---------------------------------------------------


def test_compass_code_list_shows_the_privacy_module():
    names = dict(code.list_modules())
    assert "privacy" in names and names["privacy"]


def test_install_writes_three_executable_hooks_and_is_idempotent(repo):
    first = privacy.install_hooks(str(repo))
    assert first == {name: "installed" for name in privacy.HOOK_NAMES}
    hooks = repo / ".git" / "hooks"
    for name in privacy.HOOK_NAMES:
        text = (hooks / name).read_text(encoding="utf-8")
        assert text.startswith("#!/bin/sh\n") and privacy.GUARD_BEGIN in text
        assert "\r" not in text
    again = privacy.install_hooks(str(repo))
    assert set(again.values()) == {"unchanged"}
    assert privacy.read_hooks_status(str(repo)) == {name: True for name in privacy.HOOK_NAMES}


def test_install_keeps_a_projects_own_shell_hook_and_skips_a_foreign_one(repo):
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\necho own-check\n", encoding="utf-8", newline="\n")
    (hooks / "pre-push").write_text("#!/usr/bin/env python3\nprint('own')\n", encoding="utf-8")
    result = privacy.install_hooks(str(repo))
    assert result["pre-commit"] == "updated"
    assert result["pre-push"].startswith("skipped")
    text = (hooks / "pre-commit").read_text(encoding="utf-8")
    assert "echo own-check" in text and privacy.GUARD_BEGIN in text
    assert text.index(privacy.GUARD_BEGIN) < text.index("echo own-check")
    assert "own" in (hooks / "pre-push").read_text(encoding="utf-8")
    assert privacy.read_hooks_status(str(repo))["pre-push"] is False


def test_install_follows_core_hooks_path(repo):
    run_git(repo, "config", "core.hooksPath", ".githooks")
    privacy.install_hooks(str(repo))
    assert (repo / ".githooks" / "pre-commit").is_file()
    assert not (repo / ".git" / "hooks" / "pre-commit").exists()


def test_install_outside_a_git_repo_reports_it_and_writes_nothing(tmp_path):
    plain = tmp_path / "plain"
    plain.mkdir()
    result = privacy.install_hooks(str(plain))
    assert all(state.startswith("skipped") for state in result.values())
    assert list(plain.iterdir()) == []


# --- doctor row --------------------------------------------------------------


def test_doctor_row_warns_when_hooks_are_missing_and_is_ok_once_installed(repo):
    row = doctor._check_git_hooks(repo)
    assert row.status == doctor.WARN and "pre-commit" in row.detail
    privacy.install_hooks(str(repo))
    assert doctor._check_git_hooks(repo).status == doctor.OK


def test_doctor_row_is_ok_for_a_folder_that_is_not_a_git_repo(tmp_path):
    assert doctor._check_git_hooks(tmp_path).status == doctor.OK


# --- the installed hooks, end to end -----------------------------------------


@pytest.fixture
def hooked(repo):
    guard = repo / ".claude" / "cli" / "compassapi"
    guard.mkdir(parents=True)
    shutil.copy2(PRIVACY_PY, guard / "privacy.py")
    privacy.install_hooks(str(repo))
    return repo


def test_installed_pre_commit_blocks_a_leaking_commit_and_allows_a_clean_one(hooked, home):
    write_denylist(home, SECRET_TERM + "\n")
    stage(hooked, "a.md", f"fine\nsee {POSIX_HOME}\n")
    blocked = run_git(hooked, "commit", "-m", "Add a", check=False)
    err = blocked.stderr.decode("utf-8", "replace")
    assert blocked.returncode != 0 and "a.md:2: home-path" in err
    stage(hooked, "a.md", "fine\nnothing private\n")
    assert run_git(hooked, "commit", "-m", "Add a", check=False).returncode == 0


def test_installed_commit_msg_blocks_a_private_message_without_printing_the_term(hooked, home):
    write_denylist(home, SECRET_TERM + "\n")
    stage(hooked, "a.md", "clean\n")
    blocked = run_git(hooked, "commit", "-m", f"Add a for {SECRET_TERM}", check=False)
    err = blocked.stderr.decode("utf-8", "replace")
    assert blocked.returncode != 0 and "commit-message:1: denylist" in err
    assert SECRET_TERM not in err.lower()


def test_installed_pre_push_blocks_a_leaking_commit_made_without_the_hooks(hooked, tmp_path):
    remote = tmp_path / "remote.git"
    run_git(tmp_path, "init", "-q", "--bare", str(remote))
    run_git(hooked, "remote", "add", "origin", str(remote))
    commit(hooked, "a.md", f"x {POSIX_HOME}\n", "Add a")
    blocked = run_git(hooked, "push", "origin", "HEAD:refs/heads/main", check=False)
    err = blocked.stderr.decode("utf-8", "replace")
    assert blocked.returncode != 0 and "a.md:1: home-path" in err


def test_installed_pre_push_allows_a_clean_push(hooked, tmp_path):
    remote = tmp_path / "remote.git"
    run_git(tmp_path, "init", "-q", "--bare", str(remote))
    run_git(hooked, "remote", "add", "origin", str(remote))
    commit(hooked, "a.md", "nothing private\n", "Add a")
    assert run_git(hooked, "push", "origin", "HEAD:refs/heads/main", check=False).returncode == 0


def test_a_hook_with_no_guard_script_warns_and_lets_the_commit_through(repo):
    privacy.install_hooks(str(repo))
    stage(repo, "a.md", f"see {POSIX_HOME}\n")
    done = run_git(repo, "commit", "-m", "Add a", check=False)
    assert done.returncode == 0 and b"check skipped" in done.stderr


# --- regressions found in review ----------------------------------------------


@pytest.mark.parametrize(
    "path",
    ["/mnt/c/" + "Users" + "/alice/work", "/var" + "/home" + "/alice/work"],
)
def test_wsl_and_prefixed_home_paths_are_found(home, path):
    assert list_kinds(privacy.scan_text(path, "a.md", own=[])) == ["home-path"]


def test_an_unquoted_mixed_case_secret_assignment_is_found_but_a_long_identifier_is_not(home):
    secret = "Ab3" + "dEf6gHi9jKl2mNo5pQr8sTu1"
    assert list_kinds(privacy.scan_text(f"API_KEY={secret}", "a.env", own=[])) == ["token"]
    assert privacy.scan_text("api_key = get_api_key_from_the_environment_now", "a.py", own=[]) == []


@pytest.mark.parametrize(
    "text",
    ["logo" + "@" + "2x.png", "W" + "@" + "x.sum()", "see sk" + "-learn-pipeline-transformers-extra", "mat" + "@" + "model.T"],
)
def test_ordinary_code_and_asset_names_are_not_flagged(home, text):
    assert privacy.scan_text(text, "a.py", own=[]) == []


def test_a_pure_rename_to_a_private_path_is_found(repo):
    commit(repo, "plain.jsonl", "x\n", "Seed")
    run_git(repo, "mv", "plain.jsonl", f"{UUID}.jsonl")
    assert [(f.line, f.kind) for f in privacy.scan_staged(str(repo))] == [(0, "session-id")]


def test_an_empty_new_file_with_a_private_name_is_found(repo):
    stage(repo, f"{UUID}.jsonl", "")
    assert [(f.line, f.kind) for f in privacy.scan_staged(str(repo))] == [(0, "session-id")]


def test_a_merge_commit_conflict_resolution_line_is_scanned(repo):
    commit(repo, "a.md", "base\n", "Base")
    run_git(repo, "checkout", "-q", "-b", "side")
    commit(repo, "a.md", "side\n", "Side")
    run_git(repo, "checkout", "-q", "-")
    commit(repo, "a.md", "main\n", "Main")
    run_git(repo, "merge", "-q", "side", check=False)
    (repo / "a.md").write_text(f"resolved {POSIX_HOME}\n", encoding="utf-8")
    run_git(repo, "add", "a.md")
    run_git(repo, "commit", "-q", "--no-verify", "--no-edit")
    found = privacy.scan_range("HEAD~1..HEAD", str(repo))
    assert any(f.kind == "home-path" and f.file.endswith(":a.md") for f in found)


def test_a_pre_push_hook_of_the_project_still_reads_the_refs_after_the_guard(hooked, tmp_path):
    seen = tmp_path / "refs-seen.txt"
    hook = hooked / ".git" / "hooks" / "pre-push"
    hook.write_text("#!/bin/sh\ncat > '" + seen.as_posix() + "'\n", encoding="utf-8", newline="\n")
    privacy.install_hooks(str(hooked))
    remote = tmp_path / "remote.git"
    run_git(tmp_path, "init", "-q", "--bare", str(remote))
    run_git(hooked, "remote", "add", "origin", str(remote))
    commit(hooked, "a.md", "nothing private\n", "Add a")
    assert run_git(hooked, "push", "origin", "HEAD:refs/heads/main", check=False).returncode == 0
    assert "refs/heads/main" in seen.read_text(encoding="utf-8")


# --- the guard runs only where a repository turns it on ----------------------


def test_installed_hooks_pass_a_leaking_commit_where_the_guard_is_off(hooked, home):
    write_denylist(home, SECRET_TERM + "\n")
    run_git(hooked, "config", "--unset", "compass.privacyGuard")
    stage(hooked, "notes.md", "the " + SECRET_TERM + " build\n")
    proc = run_git(hooked, "commit", "-q", "-m", "Add notes", check=False)
    assert proc.returncode == 0, proc.stderr.decode("utf-8", "replace")


def test_hook_commands_pass_where_the_guard_is_off(repo, home, monkeypatch):
    write_denylist(home, SECRET_TERM + "\n")
    run_git(repo, "config", "compass.privacyGuard", "false")
    stage(repo, "notes.md", "the " + SECRET_TERM + " build\n")
    monkeypatch.chdir(repo)
    assert privacy.main(["pre-commit"]) == 0
    message = repo / "msg.txt"
    message.write_text("Mention " + SECRET_TERM + "\n", encoding="utf-8")
    assert privacy.main(["commit-msg", str(message)]) == 0
    run_git(repo, "config", "compass.privacyGuard", "true")
    assert privacy.main(["pre-commit"]) == 1


def test_remove_hooks_keeps_the_projects_own_lines_and_deletes_guard_only_hooks(repo):
    hooks = repo / ".git" / "hooks"
    hooks.mkdir(parents=True, exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\necho own-check\n", encoding="utf-8", newline="\n")
    privacy.install_hooks(str(repo))
    run_git(repo, "config", "--unset", "compass.privacyGuard")
    result = privacy.remove_hooks(str(repo))
    assert result == {"pre-commit": "removed", "commit-msg": "deleted", "pre-push": "deleted"}
    kept = (hooks / "pre-commit").read_text(encoding="utf-8")
    assert "echo own-check" in kept and privacy.GUARD_BEGIN not in kept
    assert not (hooks / "commit-msg").exists() and not (hooks / "pre-push").exists()
    assert privacy.remove_hooks(str(repo)) == {
        "pre-commit": "absent", "commit-msg": "absent", "pre-push": "absent"}


def test_remove_hooks_leaves_a_repository_that_turns_the_guard_on(repo):
    privacy.install_hooks(str(repo))
    result = privacy.remove_hooks(str(repo))
    assert all(state.startswith("skipped:") for state in result.values())
    assert all(privacy.read_hooks_status(str(repo)).values())
