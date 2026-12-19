"""Suite-wide fixtures.

No test starts or queries a real VS Code or Cursor: `code` and `cursor` are
hidden from `shutil.which` unless a test installs its own lookup (as
`test_review_vscode.py` does), so the VS Code family review surfaces read as
not set up on every machine. The browser is hidden the same way: `webbrowser.get`
raises `webbrowser.Error`, so `web.find_browser` finds none until a test
installs its own lookup. A test that reaches the real `webbrowser.open` (or
`open_new`, `open_new_tab`) fails at teardown, so no review opens a browser
window. `COMPASS_NO_LAUNCH` turns every launch off in this process and in
every process a test starts, so no test opens Obsidian, an editor or a page.

No test writes into the repository's own vault: the station log, the subagent
capture files and the capture state are write-guarded, and a test that reaches
one fails at teardown. A project directory with no `.compass` makes the vault
lookup climb from the working directory, which inside this repository ends at
the real vault.
"""

import os
import shutil
import sys
import tempfile
import webbrowser
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import capturelib  # noqa: E402
import stationlib  # noqa: E402
from commands import capture_signal  # noqa: E402

HIDDEN_EDITORS = {"code", "cursor"}
REAL_VAULT = Path(__file__).resolve().parents[3] / ".compass"


@pytest.fixture(autouse=True)
def no_real_editors(monkeypatch):
    real_which = shutil.which

    def which(cmd, *args, **kwargs):
        if Path(str(cmd)).stem.lower() in HIDDEN_EDITORS:
            return None
        return real_which(cmd, *args, **kwargs)

    monkeypatch.setattr(shutil, "which", which)


@pytest.fixture(autouse=True)
def no_real_browser(monkeypatch):
    """Hide the browser from `webbrowser.get`, and record every call of the
    real `webbrowser.open`; a call left in the record fails the test at
    teardown. A test that installs its own `webbrowser.open` replaces the
    recorder for its duration."""
    opened = []

    def no_browser(*args, **kwargs):
        raise webbrowser.Error("no browser in the test suite")

    def recorded(url, *args, **kwargs):
        opened.append(str(url))
        return False

    monkeypatch.setattr(webbrowser, "get", no_browser)
    monkeypatch.setattr(webbrowser, "open", recorded)
    yield opened
    if opened:
        pytest.fail("test reached the real webbrowser.open: " + "; ".join(opened))


LAUNCH_RECORD = Path(tempfile.gettempdir()) / f"compass-test-launches-{os.getpid()}.txt"
os.environ["COMPASS_NO_LAUNCH"] = str(LAUNCH_RECORD)


@pytest.fixture(autouse=True)
def no_window_opens():
    """`COMPASS_NO_LAUNCH` is set for this process and every process a test
    starts, so `launchguard` records each launch instead of opening a window;
    a launch recorded during a test fails it at teardown. A test that checks a
    launch installs its own `open_uri` or `open_browser` stand-in."""
    os.environ["COMPASS_NO_LAUNCH"] = str(LAUNCH_RECORD)
    LAUNCH_RECORD.write_text("", encoding="utf-8")
    yield
    launched = LAUNCH_RECORD.read_text(encoding="utf-8").strip()
    LAUNCH_RECORD.write_text("", encoding="utf-8")
    if launched:
        pytest.fail("test tried to open a window: " + launched.replace("\n", "; "))


def _in_real_vault(vault_root):
    try:
        return Path(vault_root).resolve().is_relative_to(REAL_VAULT)
    except (OSError, ValueError):
        return False


@pytest.fixture(autouse=True)
def real_vault_guard(monkeypatch):
    """Block and record every write the capture and station code aims at the
    repository's own vault. Yields the list of blocked writes; a test that
    expects some clears it, any entry left fails the test at teardown."""
    blocked = []

    def guarded(name, real, vault_arg):
        def wrapper(*args, **kwargs):
            if _in_real_vault(args[vault_arg]):
                blocked.append(f"{name}({args[vault_arg]})")
                return None
            return real(*args, **kwargs)
        return wrapper

    monkeypatch.setattr(stationlib, "append_row", guarded("append_row", stationlib.append_row, 0))
    monkeypatch.setattr(capturelib, "save_state", guarded("save_state", capturelib.save_state, 0))
    monkeypatch.setattr(
        capture_signal, "_write_capture", guarded("_write_capture", capture_signal._write_capture, 0)
    )
    yield blocked
    if blocked:
        pytest.fail("test wrote into the repository's real vault: " + "; ".join(blocked))
