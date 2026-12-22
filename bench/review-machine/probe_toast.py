"""Shows three Windows notifications that open a scratch review, and records
what Windows does with each.

    python probe_toast.py --run [--dry-run]    show the three, ask about each, then remove the probe
    python probe_toast.py --undo [--dry-run]   remove what a run that stopped early left
    python probe_toast.py --dry-run            print every step of both

Notification 1 uses the identity of Windows PowerShell, notification 2 the
identity `Compass` of a Start menu shortcut the probe makes, and notification 3
that identity while Do not disturb is on. Each opens the address of a scratch
review with `#first-question`: the garden-planner page of the CLI's browser
tests, served on a port of its own with a scratch Compass home. `results.json`
stays in `%LOCALAPPDATA%/compass-probe-toast`.
"""

import contextlib
import ctypes
import functools
import json
import os
import subprocess
import sys
import tempfile
import time
import uuid
from ctypes import wintypes
from pathlib import Path
from xml.sax.saxutils import quoteattr

sys.dont_write_bytecode = True

import probe_start  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
CLI = REPO / "plugin" / "cli"
sys.path.insert(0, str(CLI))

import tmplib  # noqa: E402

NAME = "compass-probe-toast"
POWERSHELL_ID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"
COMPASS_ID = "CompassProbe.Review"
SHORTCUT_NAME = "Compass.lnk"
SETTINGS_KEY = rf"Software\Microsoft\Windows\CurrentVersion\Notifications\Settings\{COMPASS_ID}"
# The ports of the machine's own review services, which the probe never uses.
OWNER_PORTS = range(8760, 8970)
REGISTER_SECONDS = 10
DRY_ADDRESS = "http://127.0.0.1:PORT/r/ID/TOKEN#first-question"

LOAD_TOASTS = ("[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, "
               "ContentType = WindowsRuntime] | Out-Null")

SHOW_SCRIPT = f"""$ErrorActionPreference = 'Stop'
try {{
  {LOAD_TOASTS}
  [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime] | Out-Null
  $xml = New-Object Windows.Data.Xml.Dom.XmlDocument
  $xml.LoadXml($env:PROBE_XML)
  $toast = New-Object Windows.UI.Notifications.ToastNotification $xml
  $toast.Tag = $env:PROBE_TAG
  $toast.Group = 'compass-probe'
  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($env:PROBE_APP)
  $notifier.Show($toast)
  try {{ $setting = [string]$notifier.Setting }} catch {{ $setting = 'unreadable' }}
  Write-Output ('shown, setting ' + $setting)
}} catch {{
  Write-Output ('failed: ' + $_.Exception.Message)
  exit 1
}}"""

CLEAR_SCRIPT = f"""$ErrorActionPreference = 'Stop'
{LOAD_TOASTS}
[Windows.UI.Notifications.ToastNotificationManager]::History.RemoveGroup('compass-probe', $env:PROBE_APP)"""


def state_folder():
    return Path(os.environ["LOCALAPPDATA"]) / NAME


def shortcut_path():
    return probe_start.known_folder(probe_start.PROGRAMS_FOLDER) / SHORTCUT_NAME


def read_json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=1), encoding="utf-8")


# ----- the shortcut that carries the identity `Compass`


class Guid(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]


def guid(text):
    return Guid((ctypes.c_ubyte * 16).from_buffer_copy(uuid.UUID(text).bytes_le))


class PropertyKey(ctypes.Structure):
    _fields_ = [("format", Guid), ("id", wintypes.DWORD)]


class PropVariant(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3),
                ("value", ctypes.c_void_p), ("more", ctypes.c_void_p)]


CLSID_SHELL_LINK = guid("00021401-0000-0000-C000-000000000046")
IID_SHELL_LINK = guid("000214F9-0000-0000-C000-000000000046")
IID_PROPERTY_STORE = guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99")
IID_PERSIST_FILE = guid("0000010B-0000-0000-C000-000000000046")
# System.AppUserModel.ID, a string property.
APP_ID_KEY = PropertyKey(guid("9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3"), 5)
VT_LPWSTR = 31


def method(interface, index, *types):
    """Function number `index` of the COM interface `interface`; it raises on a
    failed result."""
    table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    function = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, *types)(table[index])
    return functools.partial(function, interface)


def release(interface):
    table = ctypes.cast(interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    ctypes.WINFUNCTYPE(wintypes.ULONG, ctypes.c_void_p)(table[2])(interface)


@contextlib.contextmanager
def shell_link():
    """A new shell link as its three interfaces: the link, its property store
    and its file."""
    ole32 = ctypes.OleDLL("ole32")
    ole32.CoUninitialize.restype = None
    ole32.CoInitialize(None)
    held = []
    try:
        link = ctypes.c_void_p()
        in_process = 1
        ole32.CoCreateInstance(ctypes.byref(CLSID_SHELL_LINK), None, in_process, ctypes.byref(IID_SHELL_LINK),
                               ctypes.byref(link))
        held.append(link)
        for wanted in (IID_PROPERTY_STORE, IID_PERSIST_FILE):
            found = ctypes.c_void_p()
            method(link, 0, ctypes.POINTER(Guid), ctypes.POINTER(ctypes.c_void_p))(
                ctypes.byref(wanted), ctypes.byref(found))
            held.append(found)
        yield tuple(held)
    finally:
        for interface in reversed(held):
            release(interface)
        ole32.CoUninitialize()


def create_shortcut(path, target, arguments, app_id):
    with shell_link() as (link, store, file):
        method(link, 20, wintypes.LPCWSTR)(target)
        method(link, 11, wintypes.LPCWSTR)(arguments)
        text = ctypes.create_unicode_buffer(app_id)
        value = PropVariant(type=VT_LPWSTR, value=ctypes.addressof(text))
        method(store, 6, ctypes.POINTER(PropertyKey), ctypes.POINTER(PropVariant))(
            ctypes.byref(APP_ID_KEY), ctypes.byref(value))
        method(store, 7)()
        method(file, 6, wintypes.LPCWSTR, wintypes.BOOL)(str(path), True)


def read_app_id(path):
    """The identity the shortcut at `path` carries, or None."""
    with shell_link() as (_link, store, file):
        method(file, 5, wintypes.LPCWSTR, wintypes.DWORD)(str(path), 0)
        value = PropVariant()
        method(store, 5, ctypes.POINTER(PropertyKey), ctypes.POINTER(PropVariant))(
            ctypes.byref(APP_ID_KEY), ctypes.byref(value))
        try:
            return ctypes.wstring_at(value.value) if value.type == VT_LPWSTR else None
        finally:
            ctypes.OleDLL("ole32").PropVariantClear(ctypes.byref(value))


# ----- the scratch review


def serve_review(steps, scratch):
    """A scratch project with one open review that holds a question, served in
    `scratch`; returns the review's address."""
    steps.say("Serve a scratch review:")
    steps.make_folder(scratch)
    steps.say("  in it: a git project with an invented garden-planner record, and its own Compass home;")
    steps.say("  COMPASS_NO_LAUNCH is set, so no window opens")
    for line in ("git init; git config user.name, user.email, core.autocrlf", "git add -A; git commit",
                 "compass deck build <cards.json>", "git add -A; git commit",
                 "compass review --serve --detach --port <free port from 20000 to 50000>",
                 "compass review <record> <page> --no-wait", "compass review --serve --port <that port>"):
        steps.say(f"  run in the scratch project: {line}")
    if steps.dry:
        return DRY_ADDRESS
    for name in ("TMPDIR", "TEMP", "TMP"):
        os.environ[name] = str(scratch)
    tempfile.tempdir = str(scratch)
    sys.path.insert(0, str(CLI / "tests"))
    import review_browser

    project = review_browser.GardenProject()
    state = read_json(state_folder() / "state.json")
    state["base"] = str(project.base)
    save_json(state_folder() / "state.json", state)
    project.build_page(review_browser.garden_cards())
    project.commit_all("garden planner page")
    project.serve()
    if project.port in OWNER_PORTS:
        raise RuntimeError(f"the scratch service took port {project.port}, one of the machine's own")
    address = project.bar_url(project.request_review()) + "#first-question"
    steps.say(f"  address: {address}")
    return address


# ----- the notifications and the questions


def toast_xml(number, address):
    return (f'<toast activationType="protocol" launch={quoteattr(address)}>'
            '<visual><binding template="ToastGeneric">'
            f'<text>Compass probe {number} of 3</text>'
            '<text>A review waits for you. Click to open it.</text>'
            '</binding></visual></toast>')


def show(steps, number, app_id, address):
    """Show notification `number` under the identity `app_id`; returns whether
    the call showed it, its time, its peak memory and what it printed."""
    xml = toast_xml(number, address)
    steps.say(f"Notification {number} of 3, XML:")
    steps.say("  " + xml)
    argv = probe_start.powershell()
    env = {"PROBE_APP": app_id, "PROBE_TAG": f"probe{number}", "PROBE_XML": xml}
    steps.describe(argv, env, SHOW_SCRIPT)
    if steps.dry:
        return {}
    began = time.perf_counter()
    process = subprocess.Popen([*argv, SHOW_SCRIPT], stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               text=True, errors="replace", env={**os.environ, **env})
    try:
        output = process.communicate(timeout=probe_start.CALL_SECONDS)[0].strip()
    except subprocess.TimeoutExpired:
        process.kill()
        output = f"no end within {probe_start.CALL_SECONDS} s; " + process.communicate()[0].strip()
    seconds = round(time.perf_counter() - began, 2)
    memory = probe_start.memory_of(int(process._handle)) or {}
    steps.say(f"       {output} ({seconds} s, peak working set {memory.get('peak_working_set_mb')} MB)")
    return {"identity": app_id, "shown": process.returncode == 0, "call_seconds": seconds, "output": output,
            "peak_working_set_mb": memory.get("peak_working_set_mb"),
            "peak_private_mb": memory.get("peak_private_mb")}


def choose(steps, question, options):
    steps.say(question)
    for number, option in enumerate(options, 1):
        steps.say(f"  {number}. {option}")
    if steps.dry:
        return None
    while True:
        reply = input("  your number: ").strip()
        if reply.isdigit() and 1 <= int(reply) <= len(options):
            return options[int(reply) - 1]


def ask(steps, question):
    steps.say(question)
    return None if steps.dry else input("  > ").strip()


def wait_for_enter(steps, instruction):
    steps.say(instruction + " Then press Enter here.")
    if not steps.dry:
        input()


def ask_click(steps, result):
    result["click"] = choose(
        steps, "Click the notification now (if it has gone, find it with Win+N). What happens?",
        ["the browser comes forward on the review", "the review opens but the browser stays behind",
         "nothing opens", "something else"])
    if steps.dry or result["click"] in ("the browser comes forward on the review",
                                        "the review opens but the browser stays behind"):
        result["at_first_question"] = choose(
            steps, "Is the page scrolled to its question (the Yes and No choice in view)?", ["yes", "no"])


def ask_about(steps, result, do_not_disturb=False):
    """What the human saw of one notification; `do_not_disturb` marks the one
    shown while Do not disturb is on."""
    if not steps.dry and not result["shown"]:
        steps.say("The call failed, so there is nothing to look for.")
        return
    result["popped_up"] = choose(steps, "Did the notification pop up on screen?", ["yes", "no"])
    if steps.dry or do_not_disturb or result["popped_up"] == "no":
        result["in_notification_centre"] = choose(
            steps, "Open the notification centre (Win+N). Is this notification there?", ["yes", "no"])
        if not steps.dry and result["popped_up"] == result["in_notification_centre"] == "no":
            return
    result["name_shown"] = ask(steps, "Which app name does Windows show on it?")
    ask_click(steps, result)


def make_identity(steps):
    link = shortcut_path()
    target = probe_start.windowless_python()
    steps.say(f"  make a Start menu shortcut: {link}")
    steps.say(f"       target {target} -c pass, AppUserModelID {COMPASS_ID}")
    steps.say("       through IShellLinkW, IPropertyStore and IPersistFile, then read the identity back")
    steps.say(f"  wait {REGISTER_SECONDS} s for Windows to register the shortcut")
    if steps.dry:
        return
    try:
        create_shortcut(link, target, "-c pass", COMPASS_ID)
        if read_app_id(link) != COMPASS_ID:
            raise RuntimeError(f"{link} does not carry the identity {COMPASS_ID}")
    except BaseException:
        link.unlink(missing_ok=True)
        raise
    time.sleep(REGISTER_SECONDS)


def table(results):
    columns = [("Notification", "number"), ("Call, s", "call_seconds"), ("Peak working set, MB", "peak_working_set_mb"),
               ("Peak private, MB", "peak_private_mb"), ("Call said", "output"), ("Popped up", "popped_up"),
               ("Name shown", "name_shown"), ("In the notification centre", "in_notification_centre"),
               ("Click", "click"), ("At the question", "at_first_question")]
    lines = ["| " + " | ".join(title for title, _ in columns) + " |", "|" + "---|" * len(columns)]
    for number, result in sorted(results.items()):
        row = {"number": number, **result}
        cells = ["-" if row.get(key) is None else str(row[key]).replace("|", "/").replace("\n", " ")
                 for _, key in columns]
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


# ----- the two runs


def run_probe(steps):
    folder, link = state_folder(), shortcut_path()
    steps.say("Show the three notifications.")
    steps.say(f"  check: this terminal takes typing, is not elevated, and no {link} exists")
    if not steps.dry:
        if not sys.stdin.isatty():
            steps.say("Run this in a terminal you type in: it asks questions.")
            return 2
        if probe_start.is_elevated():
            steps.say("This shell is elevated. Run from a shell that is not.")
            return 2
        if link.exists():
            steps.say(f"{link} exists. Run --undo if the probe made it; the probe overwrites no shortcut.")
            return 2
        left = read_json(folder / "state.json").get("base")
        if left and Path(left).exists():
            steps.say("A run that stopped early left its scratch project. Run --undo first.")
            return 2
    stamp = time.strftime("%Y%m%d-%H%M%S")
    scratch = tmplib.project_temp(REPO) / f"probe-toast-{stamp}"
    steps.make_folder(folder)
    for old in ("state.json", "results.json"):
        steps.keep_aside(folder / old, stamp)
    if not steps.dry:
        save_json(folder / "state.json", {"scratch": str(scratch)})
    results = {}
    removed = 0

    def keep():
        if not steps.dry:
            save_json(folder / "results.json", results)

    try:
        address = serve_review(steps, scratch)

        results["1"] = show(steps, 1, POWERSHELL_ID, address)
        ask_about(steps, results["1"])
        keep()

        make_identity(steps)
        results["2"] = show(steps, 2, COMPASS_ID, address)
        ask_about(steps, results["2"])
        keep()

        wait_for_enter(steps, "Turn Do not disturb ON: press Win+N, click the bell at the top, press Win+N again.")
        results["3"] = show(steps, 3, COMPASS_ID, address)
        ask_about(steps, results["3"], do_not_disturb=True)
        keep()
        wait_for_enter(steps, "Turn Do not disturb OFF again (Win+N, the bell).")
    finally:
        keep()
        removed = run_undo(steps)
    if not steps.dry:
        steps.say("")
        steps.say(table(results))
        steps.say("")
    steps.say(f"Results: {folder / 'results.json'}")
    return removed


def run_undo(steps):
    folder, link = state_folder(), shortcut_path()
    state = read_json(folder / "state.json")
    steps.say("Remove the probe.")
    code = 0
    for app_id in (POWERSHELL_ID, COMPASS_ID):
        steps.command(probe_start.powershell(), env={"PROBE_APP": app_id}, script=CLEAR_SCRIPT)

    steps.say(f"  remove {link} if it carries the identity {COMPASS_ID}")
    if not steps.dry and link.exists():
        if read_app_id(link) == COMPASS_ID:
            steps.remove(link)
        else:
            steps.say("       left: another program's shortcut")

    steps.say(f"  remove the registry key HKCU\\{SETTINGS_KEY}, Windows' settings of that identity")
    if not steps.dry:
        import winreg

        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, SETTINGS_KEY)
        except FileNotFoundError:
            steps.say("       there was none")
        except OSError as error:
            steps.say(f"       NOT removed: {error}")
            code = 1

    base = state.get("base")
    root = Path(base or "<scratch>") / "project"
    stop = [sys.executable, str(CLI / "compass"), "review", "--serve", "--stop"]
    if steps.dry or (base and root.exists()):
        steps.command(stop, cwd=root, env={
            "CLAUDE_PROJECT_DIR": str(root), "COMPASS_HOME": str(root.parent / "home" / ".compass"),
            "COMPASS_NO_LAUNCH": str(root.parent / "launches.txt")})

    scratch = state.get("scratch")
    steps.say(f"  remove the scratch folder {scratch or '<scratch folder>'}")
    if not steps.dry and scratch and not tmplib.remove_tree(scratch):
        steps.say("       NOT removed: a process still holds it; run --undo again")
        code = 1
    return code


def main(argv):
    import argparse

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    mode = parser.add_mutually_exclusive_group()
    for name in ("run", "undo"):
        mode.add_argument(f"--{name}", action="store_true")
    parser.add_argument("--dry-run", action="store_true", help="print every step and change nothing")
    options = parser.parse_args(argv)
    if sys.platform != "win32":
        print("This probe runs on Windows.")
        return 2
    if not (options.run or options.undo or options.dry_run):
        parser.error("give --run, --undo or --dry-run")
    steps = probe_start.Steps(options.dry_run)
    return run_undo(steps) if options.undo else run_probe(steps)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
