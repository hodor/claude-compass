"""Adversarial tests for the practitioner source list: the project change
file read from disk in awkward encodings and shapes, the field-header
parser, the `--field` option, and the live probe's handling of unusual URLs,
failures and secrets.

No test opens a connection: a socket guard is installed for every test and
every probe runs through a patched opener.
"""

import io
import os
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

import sourceslib  # noqa: E402

SENTINEL_KEY = "sentinel-research-key-value"


@pytest.fixture(autouse=True)
def isolate_environment(monkeypatch, tmp_path):
    """Run every test inside an empty project with every socket refused."""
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


def project_file_path():
    return Path(os.getcwd()) / ".compass" / "meta" / "practitioners.yaml"


def write_project_bytes(data):
    path = project_file_path()
    path.write_bytes(data)
    return path


def write_project_text(text):
    return write_project_bytes(text.encode("utf-8"))


def run_sources(args):
    """Run `compass sources` in-process; return (exit code, stdout, stderr)."""
    from commands import sources

    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = sources.run(args)
    return code, out.getvalue(), err.getvalue()


def build_fake_response(url, final_url=None, status=200):
    response = mock.MagicMock()
    response.status = status
    response.getcode.return_value = status
    response.geturl.return_value = final_url or url
    response.url = final_url or url
    response.headers = {"Content-Type": "text/plain"}
    response.read.return_value = b"ok"
    response.__enter__.return_value = response
    response.__exit__.return_value = False
    return response


def probe_live(args, decide):
    """Run with every probe answered by `decide(request)`, which returns a
    response or raises. Returns (code, stdout, stderr, requests)."""
    requests = []

    def fake_open(self, target, *rest, **named):
        requests.append(target)
        return decide(target)

    with mock.patch("urllib.request.OpenerDirector.open", fake_open):
        code, out, err = run_sources(args)
    return code, out, err, requests


def read_request_url(target):
    return getattr(target, "full_url", target)


def collect_listed_names(text):
    """The source names of a plain listing: lines indented exactly two."""
    return [line[2:] for line in text.splitlines()
            if line.startswith("  ") and not line.startswith("   ")]


ONE_ENTRY = (
    'extra-field:\n'
    '  - name: "Added Source"\n'
    '    kinds: "blog"\n'
    '    home: "https://added.example/"\n'
)


def test_project_file_with_byte_order_mark_adds_its_entry():
    """Adversarial where: a project file saved with a byte-order mark (the
    default of several Windows editors) has its first field header read as
    text outside the header pattern, so every row under it is dropped."""
    write_project_bytes(b"\xef\xbb\xbf" + ONE_ENTRY.encode("utf-8"))
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    names = [row["name"] for row in merged.get("extra-field", [])]
    assert names == ["Added Source"]


def test_project_file_with_crlf_line_endings_adds_and_removes():
    """Adversarial where: a carriage return left on the end of a header or
    value breaks the header match or leaves `remove: true` reading as not
    true."""
    text = (
        'extra-field:\r\n'
        '  - name: "Added Source"\r\n'
        '    home: "https://added.example/"\r\n'
        'ai-engineering:\r\n'
        '  - name: "Cursor"\r\n'
        '    remove: true\r\n'
    )
    write_project_bytes(text.encode("utf-8"))
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    assert [r["name"] for r in merged["extra-field"]] == ["Added Source"]
    assert merged["extra-field"][0]["home"] == "https://added.example/"
    assert "Cursor" not in [r["name"] for r in merged["ai-engineering"]]


def test_project_file_with_non_ascii_names_lists_them():
    """Adversarial where: a name outside ASCII read with the wrong codec, or
    dropped by a header or row pattern limited to ASCII letters."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Caf\u00e9 \u65e5\u672c\u8a9e"\n'
        '    home: "https://added.example/"\n'
    )
    code, out, err = run_sources(["--practitioners", "--field", "extra-field"])
    assert code == 0, err
    assert "Caf\u00e9 \u65e5\u672c\u8a9e" in out


def test_non_ascii_name_to_a_cp1252_pipe_prints_without_a_traceback():
    """Adversarial where: a name the Windows console code page cannot encode
    crashes the listing when its output goes to a pipe."""
    write_project_text(
        'extra-field:\n'
        '  - name: "\u65e5\u672c\u8a9e"\n'
        '    home: "https://added.example/"\n'
    )
    result = subprocess.run(
        [sys.executable, str(CLI_DIR / "compass"), "sources", "--practitioners",
         "--field", "extra-field"],
        capture_output=True, timeout=60,
        env={**os.environ, "CLAUDE_PROJECT_DIR": os.getcwd(),
             "PYTHONIOENCODING": "cp1252"},
    )
    assert result.returncode == 0, result.stderr.decode("cp1252", "replace")
    assert b"Traceback" not in result.stderr


def test_empty_project_file_leaves_the_shipped_list_unchanged():
    """Adversarial where: an empty override file read as a request to clear
    the list."""
    shipped = sourceslib.load_practitioners(project_file=None)
    write_project_text("")
    assert sourceslib.load_practitioners(project_file=project_file_path()) == shipped


def test_comment_only_project_file_leaves_the_shipped_list_unchanged():
    """Adversarial where: an override file of comments and blank lines read as
    a request to clear the list."""
    shipped = sourceslib.load_practitioners(project_file=None)
    write_project_text("# nothing changes here\n\n   \n")
    assert sourceslib.load_practitioners(project_file=project_file_path()) == shipped


def test_project_file_that_is_not_utf8_exits_one_without_a_traceback():
    """Adversarial where: a project file saved as UTF-16 (the default of a
    PowerShell redirect) raises a decode error that escapes the command."""
    write_project_bytes(ONE_ENTRY.encode("utf-16"))
    code, out, err = run_sources(["--practitioners"])
    assert code == 1
    assert out == ""
    assert "Traceback" not in err
    assert err.strip()


def test_duplicate_name_in_project_file_yields_one_entry_with_the_last_value():
    """Adversarial where: two rows of one name in the project file append two
    entries, so a source is printed and probed twice."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Twice"\n'
        '    home: "https://first.example/"\n'
        '  - name: "Twice"\n'
        '    home: "https://second.example/"\n'
    )
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    twice = [r for r in merged["extra-field"] if r["name"] == "Twice"]
    assert len(twice) == 1
    assert twice[0]["home"] == "https://second.example/"


def test_remove_row_in_a_field_the_shipped_list_lacks_creates_no_field():
    """Adversarial where: a remove row naming no shipped source leaves an
    empty field behind that `--field` accepts and a listing prints."""
    write_project_text(
        'no-such-field:\n'
        '  - name: "Ghost"\n'
        '    remove: true\n'
    )
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    assert "no-such-field" not in merged
    code, out, _ = run_sources(["--practitioners"])
    assert code == 0
    assert "no-such-field" not in out


def test_header_with_trailing_comment_does_not_hand_its_rows_to_the_previous_field():
    """Adversarial where: a header the pattern rejects keeps the previous
    field current, so the rows under it silently join the wrong field."""
    write_project_text(
        'ai-engineering:\n'
        '  - name: "Alpha"\n'
        'second-field:  # a comment\n'
        '  - name: "Zed"\n'
    )
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    ai_names = [r["name"] for r in merged["ai-engineering"]]
    assert "Zed" not in ai_names
    assert "Zed" in [r["name"] for r in merged.get("second-field", [])]


def test_header_with_a_space_does_not_hand_its_rows_to_the_previous_field():
    """Adversarial where: a header written as words ('Data Science:') fails
    the header pattern and its rows join the field above it."""
    write_project_text(
        'ai-engineering:\n'
        '  - name: "Alpha"\n'
        'Data Science:\n'
        '  - name: "Zed"\n'
    )
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    assert "Zed" not in [r["name"] for r in merged["ai-engineering"]]


@pytest.mark.parametrize("header", ["data-science", "data_science", "2fa-sources", "A-B-C"])
def test_hyphen_underscore_and_digit_headers_are_listable_fields(header):
    """Adversarial where: a header pattern limited to letters rejects
    hyphens, underscores or a leading digit."""
    write_project_text(f'{header}:\n  - name: "Zed"\n    home: "https://z.example/"\n')
    code, out, err = run_sources(["--practitioners", "--field", header])
    assert code == 0, err
    assert "Zed" in collect_listed_names(out)


def test_field_option_with_surrounding_whitespace_is_unknown():
    """Adversarial where: a field value stripped or prefix-matched lists a
    field the caller did not name."""
    code, out, err = run_sources(["--practitioners", "--field", " ai-engineering"])
    assert code == 1
    assert out == ""
    assert "unknown field" in err


def test_field_option_equals_form_lists_the_field():
    """Adversarial where: the `--field=F` form is parsed as the whole token
    and reads as no field at all."""
    code, out, err = run_sources(["--practitioners", "--field=ai-engineering"])
    assert code == 0, err
    assert "AI Engineer" in out


def test_field_option_with_no_value_exits_one():
    """Adversarial where: a trailing `--field` reads past the end of the
    arguments or silently lists every field."""
    code, out, err = run_sources(["--practitioners", "--field"])
    assert code == 1
    assert out == ""
    assert "unknown field" in err


def test_unquoted_url_with_a_fragment_keeps_the_fragment():
    """Adversarial where: a `#` with no space before it is read as the start
    of a comment, so an unquoted machine URL loses its fragment and the probe
    tests a different address."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Fragment Source"\n'
        '    machine: https://added.example/page#section\n'
    )
    merged = sourceslib.load_practitioners(project_file=project_file_path())
    row = merged["extra-field"][0]
    assert row["machine"] == "https://added.example/page#section"


def test_project_row_with_a_new_field_key_does_not_break_the_listing():
    """Adversarial where: a key the shipped list never uses raises or is
    dropped along with the whole row."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Extra Key Source"\n'
        '    owner: "someone"\n'
        '    home: "https://added.example/"\n'
    )
    code, out, err = run_sources(["--practitioners", "--field", "extra-field"])
    assert code == 0, err
    assert "Extra Key Source" in out


@pytest.mark.parametrize("url", [
    "file:///etc/hostname",
    "ftp://ftp.example/pub/list.txt",
    "gopher://old.example/",
])
def test_live_probe_does_not_open_a_url_that_is_not_http_or_https(url):
    """Adversarial where: the probe hands a project-supplied URL to
    `urlopen`, which reads local files and speaks ftp, so a project file can
    make the check read a path on this machine."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Odd Scheme"\n'
        f'    machine: "{url}"\n'
    )
    code, out, _, requests = probe_live(
        ["--practitioners", "--field", "extra-field", "--check", "--live"],
        lambda target: build_fake_response(read_request_url(target)),
    )
    assert requests == []
    assert "reachable" not in out.replace("unreachable", "")


def test_live_probe_after_a_hang_still_probes_the_remaining_urls():
    """Adversarial where: one URL that times out aborts the run so the
    sources after it are never checked."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Hangs"\n'
        '    machine: "https://hang.example/a https://after.example/b"\n'
    )

    def decide(target):
        url = read_request_url(target)
        if "hang.example" in url:
            raise TimeoutError("timed out")
        return build_fake_response(url)

    code, out, _, requests = probe_live(
        ["--practitioners", "--field", "extra-field", "--check", "--live"], decide)
    assert code == 0
    assert len(requests) == 2
    hang = [l for l in out.splitlines() if "hang.example" in l][0]
    after = [l for l in out.splitlines() if "after.example" in l][0]
    assert "unreachable" in hang
    assert after.rstrip().endswith("reachable")


@pytest.mark.parametrize("status", [404, 429, 500])
def test_http_error_status_reads_unreachable_with_the_status(status):
    """Adversarial where: an error status read as reachable because the
    response object exists, or reported without the status that says why."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Errors"\n'
        '    machine: "https://err.example/a"\n'
    )

    def decide(target):
        url = read_request_url(target)
        raise urllib.error.HTTPError(url, status, "err", {}, io.BytesIO(b""))

    code, out, _, _ = probe_live(
        ["--practitioners", "--field", "extra-field", "--check", "--live"], decide)
    assert code == 0
    line = [l for l in out.splitlines() if "err.example" in l][0]
    assert f"unreachable: HTTP {status}" in line


def test_redirect_to_a_subdomain_reads_redirected():
    """Adversarial where: a host comparison that ignores everything before
    the registered domain calls a move to `docs.` the same host."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Moved"\n'
        '    machine: "https://site.example/llms.txt"\n'
    )
    code, out, _, _ = probe_live(
        ["--practitioners", "--field", "extra-field", "--check", "--live"],
        lambda target: build_fake_response(
            read_request_url(target), final_url="https://docs.site.example/llms.txt"),
    )
    line = [l for l in out.splitlines() if "site.example/llms.txt" in l][0]
    assert "redirected to docs.site.example" in line


def test_probe_sends_no_research_key_and_output_holds_none(monkeypatch):
    """Adversarial where: a probe built on the research fetchers attaches the
    free-service key to a request to a third-party host, or prints it."""
    monkeypatch.setenv("OPENALEX_API_KEY", SENTINEL_KEY)
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", SENTINEL_KEY + "-s2")
    code, out, err, requests = probe_live(
        ["--practitioners", "--check", "--live"],
        lambda target: build_fake_response(read_request_url(target)),
    )
    assert code == 0
    assert requests
    for target in requests:
        serialized = read_request_url(target)
        if hasattr(target, "header_items"):
            serialized += repr(target.header_items())
            serialized += repr(target.data)
        assert SENTINEL_KEY not in serialized
    assert SENTINEL_KEY not in out + err


def test_check_without_live_prints_one_unchecked_row_per_machine_url():
    """Adversarial where: `--check` alone silently skips an entry or prints a
    verdict that was never probed."""
    write_project_text(
        'extra-field:\n'
        '  - name: "Two Urls"\n'
        '    machine: "https://one.example/a https://two.example/b"\n'
    )
    code, out, err, requests = probe_live(
        ["--practitioners", "--field", "extra-field", "--check"],
        lambda target: pytest.fail("opened a connection"),
    )
    assert code == 0, err
    assert requests == []
    rows = [l for l in out.splitlines() if "example/" in l]
    assert len(rows) == 2
    assert all("unchecked" in row for row in rows)


def test_plain_check_lists_only_the_catalog_and_no_practitioner_rows():
    """Adversarial where: the practitioner check leaks into the catalog's
    own `--check` output."""
    code, out, _ = run_sources(["--check"])
    assert code == 0
    assert out.splitlines()[0].split() == ["name", "verdict"]
    for name in ("HumanLayer", "Cursor", "AI Engineer", "llms.txt"):
        assert name not in out
