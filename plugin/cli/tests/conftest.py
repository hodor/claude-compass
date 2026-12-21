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

One review service answers every test that only needs a running service:
`shared_review_service` starts a `reviewserve.Service` on one port the first
time a test asks and stops it when the run ends. A test attaches its project's
`.compass` folder to it with `attach`, which gives that project its own
secret and `serve.json` and clears every page, viewer and landing of an
earlier test, and detaches at the end of the test. A test of starting, stopping, port search or detaching starts
a service of its own.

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


def pytest_configure(config):
    config.addinivalue_line(
        "markers", "e2e_browser: end-to-end review flow in a headless browser; run alone with -m e2e_browser")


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

    def refuse_browser(*args, **kwargs):
        raise webbrowser.Error("no browser in the test suite")

    def record_open(url, *args, **kwargs):
        opened.append(str(url))
        return False

    monkeypatch.setattr(webbrowser, "get", refuse_browser)
    monkeypatch.setattr(webbrowser, "open", record_open)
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


class SharedReviewService:
    """The run's one `reviewserve.Service`. It binds on the first `attach` and
    never idles out; `close` ends it."""

    RUNTIME_FIELDS = frozenset({"port", "idle_seconds", "halted", "connections", "httpd", "thread", "lock",
                                "entered", "stopped", "begun"})

    def __init__(self, home):
        self.home = Path(home)
        self.service = None

    def is_running(self):
        service = self.service
        return service is not None and not service.stopped and service.thread.is_alive()

    def attach(self, compass_vault):
        """Serve the project whose `.compass` folder is `compass_vault`: the
        service answers for that vault with the secret its `serve.json` holds,
        or a new one, and keeps none of the page, viewer or landing state of an
        earlier test."""
        import reviewserve

        if not self.is_running():
            self.service = reviewserve.Service(self.home, port=0, idle_seconds=None)
            self.service.start()
        self.point_at(compass_vault)
        service = self.service
        reviewserve.write_info(compass_vault, {"port": service.port, "pid": os.getpid(), "secret": service.secret})
        return service

    def point_at(self, compass_vault):
        """Give the service the state a new `Service` for `compass_vault` holds
        in every field that belongs to a project; the port, the lock, the
        thread and the lifecycle flags stay."""
        import reviewserve

        fresh = reviewserve.Service(compass_vault)
        with self.service.lock:
            for name, value in vars(fresh).items():
                if name not in self.RUNTIME_FIELDS:
                    setattr(self.service, name, value)

    def release(self):
        """Point the service back at its own folder, so no later request reaches
        the project of a finished test."""
        if self.service is not None:
            self.point_at(self.home)

    def close(self):
        if self.service is not None:
            self.service.stop()


@pytest.fixture(scope="session")
def shared_review_service(tmp_path_factory):
    shared = SharedReviewService(tmp_path_factory.mktemp("review-service"))
    yield shared
    shared.close()
