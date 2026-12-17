"""Tests for `compass sources --practitioners`: the shipped practitioner
source list per field, the per-project change file, and the reachability
check.

Contract pinned here: `plugin/cli/practitioners.yaml` holds one list per
field in the row layout `sources.yaml` uses (a field header at zero indent,
`  - name: "..."` rows, `    key: value` lines); `compass sources
--practitioners [--field F]` prints the merged list; a project changes the
list in `.compass/meta/practitioners.yaml` (an entry adds by name, an entry
with `remove: true` drops a shipped one); `--check --live` probes each
machine-readable URL and `--check` alone opens no connection.

Adversarial themes: a loader that reads the project file's `remove: false` as
truthy, a project change leaking into the shipped file or into a later run, a
field lookup that matches on a prefix, a probe that calls any 200 reachable
although it landed on another host, a redirect rule so broad that a move
within one host also reads `redirected`, a `--check` that opens a connection
without `--live`, and a shipped file with a source missing its `tested` result
or one of its machine-readable forms.

No test opens a connection: a socket guard is installed for every test and
the probe runs through a fake opener.
"""

import io
import os
import re
import socket
import subprocess
import sys
import urllib.error
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

SHIPPED = CLI_DIR / "practitioners.yaml"

AI_ENGINEERING_NAMES = [
    "AI Engineer",
    "HumanLayer",
    "Anthropic",
    "OpenAI",
    "DeepSeek",
    "Google DeepMind",
    "Cursor",
]


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    """Run every test inside an empty project, with no real key set and every
    socket connection refused."""
    project = tmp_path / "project"
    (project / ".compass" / "meta").mkdir(parents=True)
    monkeypatch.chdir(project)
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(project))
    monkeypatch.delenv("OPENALEX_API_KEY", raising=False)
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY", raising=False)

    def refuse_connection(*args, **kwargs):
        raise AssertionError("a test opened a network connection")

    monkeypatch.setattr(socket.socket, "connect", refuse_connection)
    monkeypatch.setattr(socket, "create_connection", refuse_connection)
    return project


def write_project_file(text):
    path = Path(os.getcwd()) / ".compass" / "meta" / "practitioners.yaml"
    path.write_text(text, encoding="utf-8")
    return path


def run_sources(args):
    """Run `compass sources` in-process; return (exit code, stdout, stderr)."""
    from commands import sources

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sources.run(args)
    return code, out.getvalue(), err.getvalue()


def find_lines_naming(text, name):
    return [line for line in text.splitlines() if name in line]


def build_fake_response(url, final_url=None, status=200, body="{}"):
    response = mock.MagicMock()
    response.status = status
    response.getcode.return_value = status
    final = final_url or url
    response.geturl.return_value = final
    response.url = final
    response.headers = {"Content-Type": "application/json"}
    response.read.return_value = body.encode("utf-8")
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


def read_request_url(target):
    return getattr(target, "full_url", target)


def probe_live(args, decide):
    """Run `compass sources` with every probe answered by `decide(url)`, which
    returns a response or raises. Returns (code, stdout, stderr, urls)."""
    urls = []

    def fake_open(self, target, *rest, **named):
        url = read_request_url(target)
        urls.append(url)
        return decide(url)

    with mock.patch("urllib.request.OpenerDirector.open", fake_open):
        code, out, err = run_sources(args)
    return code, out, err, urls


def split_shipped_blocks():
    text = SHIPPED.read_text(encoding="utf-8")
    parts = re.split(r"^  - name:", text, flags=re.MULTILINE)
    return {
        part.strip().split("\n", 1)[0].strip().strip("\"'"): part
        for part in parts[1:]
    }


def test_shipped_ai_engineering_list_names_the_seven_sources():
    """Adversarial where: a shipped list that drops one of the seven named
    practitioner sources, or lists them under another field, leaves a
    research run on that field without the source."""
    code, out, _ = run_sources(["--practitioners", "--field", "ai-engineering"])
    assert code == 0
    for name in AI_ENGINEERING_NAMES:
        assert find_lines_naming(out, name), f"{name} missing from:\n{out}"


def test_listing_without_field_covers_the_shipped_fields():
    """Adversarial where: `--practitioners` without `--field` that prints
    nothing, or demands a field, hides the shipped list from the plain call."""
    code, out, _ = run_sources(["--practitioners"])
    assert code == 0
    for name in AI_ENGINEERING_NAMES:
        assert find_lines_naming(out, name), f"{name} missing from:\n{out}"


def test_plain_sources_listing_does_not_print_practitioners():
    """Adversarial where: a practitioner list merged into the plain
    `compass sources` catalog table changes the output of the existing call."""
    code, out, _ = run_sources([])
    assert code == 0
    assert "HumanLayer" not in out


def test_unknown_field_exits_one_naming_the_known_fields():
    """Adversarial where: an unknown field that prints an empty list and
    exits 0 reads as a field with no sources, and the researcher never learns
    the field name was wrong."""
    code, out, err = run_sources(["--practitioners", "--field", "no-such-field"])
    assert code == 1
    assert "ai-engineering" in out + err


def test_field_name_matching_a_prefix_is_unknown():
    """Adversarial where: a field lookup by prefix (`startswith`) accepts
    `ai-engineer` as `ai-engineering` and hides a typo."""
    code, out, err = run_sources(["--practitioners", "--field", "ai-engineer"])
    assert code == 1
    assert "HumanLayer" not in out


def test_project_file_adds_an_entry_and_keeps_the_shipped_ones():
    """Adversarial where: a project file that replaces the shipped list
    instead of merging into it silently drops every shipped source."""
    write_project_file(
        'ai-engineering:\n'
        '  - name: "Latent Space"\n'
        '    kinds: "podcast, blog"\n'
        '    home: "https://www.latent.space/"\n'
    )
    code, out, _ = run_sources(["--practitioners", "--field", "ai-engineering"])
    assert code == 0
    assert find_lines_naming(out, "Latent Space")
    for name in AI_ENGINEERING_NAMES:
        assert find_lines_naming(out, name), f"{name} missing from:\n{out}"


def test_project_file_remove_true_drops_only_that_shipped_entry():
    """Adversarial where: a removal that ignores the name match drops every
    shipped entry, or none of them."""
    write_project_file(
        'ai-engineering:\n'
        '  - name: "Cursor"\n'
        '    remove: true\n'
    )
    code, out, _ = run_sources(["--practitioners", "--field", "ai-engineering"])
    assert code == 0
    assert not find_lines_naming(out, "Cursor"), out
    for name in AI_ENGINEERING_NAMES:
        if name != "Cursor":
            assert find_lines_naming(out, name), f"{name} missing from:\n{out}"


def test_project_file_remove_false_keeps_the_shipped_entry():
    """Adversarial where: a hand-rolled reader that treats the text `false`
    as a set flag (any non-empty value is truthy) drops an entry whose
    `remove` is explicitly false."""
    write_project_file(
        'ai-engineering:\n'
        '  - name: "Cursor"\n'
        '    remove: false\n'
    )
    code, out, _ = run_sources(["--practitioners", "--field", "ai-engineering"])
    assert code == 0
    assert find_lines_naming(out, "Cursor"), out


def test_project_file_removing_an_unknown_name_changes_nothing():
    """Adversarial where: a removal naming no shipped entry raises, or drops
    a neighbouring entry, instead of being a no-op."""
    write_project_file(
        'ai-engineering:\n'
        '  - name: "Nobody Of That Name"\n'
        '    remove: true\n'
    )
    code, out, _ = run_sources(["--practitioners", "--field", "ai-engineering"])
    assert code == 0
    for name in AI_ENGINEERING_NAMES:
        assert find_lines_naming(out, name), f"{name} missing from:\n{out}"


def test_project_change_does_not_alter_the_shipped_file_or_later_runs():
    """Adversarial where: a project removal written back into the shipped
    file, or cached at module level, changes every later run and every other
    project."""
    before = SHIPPED.read_text(encoding="utf-8")
    path = write_project_file(
        'ai-engineering:\n'
        '  - name: "Cursor"\n'
        '    remove: true\n'
    )
    run_sources(["--practitioners", "--field", "ai-engineering"])
    assert SHIPPED.read_text(encoding="utf-8") == before
    path.unlink()
    code, out, _ = run_sources(["--practitioners", "--field", "ai-engineering"])
    assert code == 0
    assert find_lines_naming(out, "Cursor"), out


def test_check_without_live_opens_no_connection():
    """Adversarial where: `--check` read before `--live` gates it makes real
    requests for every machine-readable URL."""

    def refuse(url):
        raise AssertionError(f"probed {url} without --live")

    code, out, err, urls = probe_live(
        ["--practitioners", "--field", "ai-engineering", "--check"], refuse
    )
    assert code == 0
    assert urls == []
    assert find_lines_naming(out, "HumanLayer"), out


def test_plain_listing_opens_no_connection():
    """Adversarial where: a plain listing that checks reachability as a side
    effect opens a connection on every call."""

    def refuse(url):
        raise AssertionError(f"probed {url} on a plain listing")

    code, out, _, urls = probe_live(["--practitioners"], refuse)
    assert code == 0
    assert urls == []
    assert find_lines_naming(out, "HumanLayer"), out


def test_unknown_field_with_check_live_opens_no_connection():
    """Adversarial where: validating the field after the probe loop starts
    spends calls on a request that was rejected."""

    def refuse(url):
        raise AssertionError(f"probed {url} for an unknown field")

    code, _, _, urls = probe_live(
        ["--practitioners", "--field", "no-such-field", "--check", "--live"], refuse
    )
    assert code == 1
    assert urls == []


def test_check_live_probes_the_machine_readable_forms_of_the_shipped_list():
    """Adversarial where: a probe that tests only the home page never checks
    the `llms.txt` and collection URLs a research run reads."""
    code, out, _, urls = probe_live(
        ["--practitioners", "--field", "ai-engineering", "--check", "--live"],
        lambda url: build_fake_response(url),
    )
    assert code == 0
    shipped_text = SHIPPED.read_text(encoding="utf-8")
    assert urls
    for url in urls:
        assert url in shipped_text, f"{url} is not in the shipped list"
    llms = {url for url in urls if url.endswith("llms.txt")}
    assert len(llms) >= 2, urls


def test_redirect_to_another_host_reads_redirected_for_that_source_only():
    """Adversarial where: a probe that calls any 200 reachable although the
    response landed on another host hides that Cursor's pages moved, and a
    verdict applied to the whole run marks every source redirected."""

    def decide(url):
        if "cursor" in url.lower():
            return build_fake_response(url, final_url="https://elsewhere.example/landing")
        return build_fake_response(url)

    code, out, _, _ = probe_live(
        ["--practitioners", "--field", "ai-engineering", "--check", "--live"], decide
    )
    assert code == 0
    cursor_lines = find_lines_naming(out, "Cursor")
    assert any("redirected" in line for line in cursor_lines), out
    engineer_lines = find_lines_naming(out, "AI Engineer")
    assert engineer_lines
    assert not any("redirected" in line for line in engineer_lines), out
    assert any(re.search(r"\breachable\b", line) for line in engineer_lines), out


def test_redirect_within_the_same_host_is_not_redirected():
    """Adversarial where: a redirect rule that compares full URLs instead of
    hosts marks a move to another path (or http to https) on the same host as
    redirected."""

    def decide(url):
        host_and_rest = url.split("://", 1)[1]
        host = host_and_rest.split("/", 1)[0]
        return build_fake_response(url, final_url=f"https://{host}/moved/elsewhere")

    code, out, _, urls = probe_live(
        ["--practitioners", "--field", "ai-engineering", "--check", "--live"], decide
    )
    assert code == 0
    assert urls
    assert find_lines_naming(out, "HumanLayer"), out
    assert "redirected" not in out
    assert re.search(r"\breachable\b", out), out


def test_failed_probe_is_not_reported_redirected_or_reachable():
    """Adversarial where: an HTTP error or a refused connection that aborts
    the whole listing, or reads as reachable, instead of becoming that
    URL's own row."""

    def decide(url):
        if "cursor" in url.lower():
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, io.BytesIO(b"gone"))
        if "deepseek" in url.lower():
            raise urllib.error.URLError("connection refused")
        return build_fake_response(url)

    code, out, _, _ = probe_live(
        ["--practitioners", "--field", "ai-engineering", "--check", "--live"], decide
    )
    assert code == 0
    for name in ("Cursor", "DeepSeek"):
        lines = find_lines_naming(out, name)
        assert lines, out
        assert not any("redirected" in line for line in lines), out
        assert not any(re.search(r"\breachable\b", line) for line in lines), out
    assert any(re.search(r"\breachable\b", line) for line in find_lines_naming(out, "OpenAI"))


def test_shipped_file_carries_a_tested_result_per_source():
    """Adversarial where: a source entered without the result of the
    retrieval that found its URLs cannot be told apart from a guessed one,
    and a date, when one leads the result, must be ISO and not in the future."""
    blocks = split_shipped_blocks()
    assert len(blocks) >= len(AI_ENGINEERING_NAMES)
    for name, block in blocks.items():
        match = re.search(r"^\s+tested:\s*(.+)$", block, flags=re.MULTILINE)
        assert match, f"{name} has no tested line"
        dated = re.match(r"(\d{4}-\d{2}-\d{2})\s", match.group(1))
        if dated:
            import datetime
            assert datetime.date.fromisoformat(dated.group(1)) <= datetime.date.today(), (name, match.group(1))
        assert "https://" in block, f"{name} has no URL"


def test_shipped_file_records_the_machine_readable_forms_found():
    """Adversarial where: an entry that names a source but not the
    machine-readable forms found for it sends the researcher to scrape pages
    the source already publishes as data."""
    blocks = split_shipped_blocks()
    openai = blocks["OpenAI"]
    deepmind = blocks["Google DeepMind"]
    engineer = blocks["AI Engineer"]
    assert "llms.txt" in openai
    assert "llms.txt" in deepmind
    lowered = engineer.lower()
    assert "json" in lowered
    assert "csv" in lowered
    assert "transcript" in lowered
    assert "automated" in lowered


def test_command_line_entry_point_lists_the_field():
    """Adversarial where: a listing that works when called in-process but is
    not reachable through the `compass` launcher the manual check uses."""
    launcher = CLI_DIR / "compass"
    result = subprocess.run(
        [sys.executable, str(launcher), "sources", "--practitioners",
         "--field", "ai-engineering"],
        capture_output=True, text=True, timeout=60,
        env={**os.environ, "CLAUDE_PROJECT_DIR": os.getcwd()},
    )
    assert result.returncode == 0, result.stderr
    for name in AI_ENGINEERING_NAMES:
        assert name in result.stdout
