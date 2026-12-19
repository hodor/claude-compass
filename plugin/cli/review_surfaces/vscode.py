"""VS Code and Cursor as review surfaces, through the Compass Review extension.

The extension runs in every editor window and claims the requests under
`<folder>/.compass/tmp/review/` for the folders that window has open: a request
whose `surface` is `vscode` or `cursor` becomes a card in the extension's
panel, and the verdict is written beside the request. A request is delivered
by running `<command> <folder>`, which raises the window that holds the folder
or opens one on it. The extension never minimizes the window, so the editor
stays in front after an answer.

An editor is configured for a document when the document sits below a
`.compass` vault, the editor's command is on the PATH, and the editor lists the
Compass Review extension at the shipped version or later. A missing or older
extension is installed from the `.vsix` shipped beside it before the request is
written; a listing or an install that fails leaves the editor not configured.
The request's `file` is relative to the folder holding the vault. The
extension is installed once for the user.

`VSCODE` and `CURSOR` are the two surfaces; they differ in their name and
command. This module is itself the `vscode` surface.
"""

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import launchguard
import review_surfaces
from review_surfaces import foreground

EXTENSION_DIR_NAME = "compass-review"
INSTALL_TIMEOUT = 180
LIST_TIMEOUT = 60


def vault_folder(path):
    """The folder holding the nearest `.compass` at or above `path`, or None."""
    current = Path(path).resolve()
    for candidate in (current, *current.parents):
        if candidate.name == ".compass" and candidate.is_dir():
            return candidate.parent
    return None


def shipped_extension_dir(shipped_root=None):
    """The folder holding the extension and its `.vsix`: `vscode/compass-review`
    under `shipped_root` (an install's `.claude/`), else beside the CLI
    (`plugin/vscode/compass-review` in the source tree, `.claude/vscode/...`
    in an install)."""
    base = Path(shipped_root) if shipped_root else Path(__file__).resolve().parents[2]
    return base / "vscode" / EXTENSION_DIR_NAME


def shipped_vsix(shipped_root=None):
    """The newest `.vsix` in the extension folder, or None."""
    packed = sorted(shipped_extension_dir(shipped_root).glob("*.vsix"))
    return packed[-1] if packed else None


def extension_id(shipped_root=None):
    """The id an editor lists the extension under: lower-cased
    `publisher.name` from the shipped `package.json`, or None when it cannot
    be read."""
    try:
        package = json.loads((shipped_extension_dir(shipped_root) / "package.json").read_text(encoding="utf-8"))
        return f"{package['publisher']}.{package['name']}".lower()
    except (OSError, ValueError, KeyError, TypeError):
        return None


def extension_version(shipped_root=None):
    """The version in the shipped `package.json`, or None when it cannot be
    read."""
    try:
        package = json.loads((shipped_extension_dir(shipped_root) / "package.json").read_text(encoding="utf-8"))
        return str(package["version"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def version_parts(version):
    """The leading dotted number of `version` as a tuple of ints (`1.10.2-beta`
    gives `(1, 10, 2)`), or None when it does not start with one."""
    found = re.match(r"\d+(?:\.\d+)*", version.strip())
    return tuple(int(part) for part in found.group().split(".")) if found else None


def at_least(listed, shipped):
    """True when version `listed` is the same as or later than `shipped`,
    compared part by part as numbers. A version that does not parse is not."""
    have, need = version_parts(listed), version_parts(shipped)
    if have is None or need is None:
        return False
    width = max(len(have), len(need))
    return have + (0,) * (width - len(have)) >= need + (0,) * (width - len(need))


def _no_console():
    """Popen/run flags that keep a console window from flashing when the
    editor's `.cmd` shim starts on Windows."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0) if sys.platform == "win32" else 0


def _command_line(command, *arguments):
    """What to run to start the editor with `arguments`: an argument list,
    except for a Windows `.cmd` or `.bat` shim, where it is a command line with
    the command quoted as needed and every argument in double quotes so cmd.exe
    reads `&`, `^` and the like as part of a name."""
    if sys.platform == "win32" and command.lower().endswith((".cmd", ".bat")):
        backslash = "\\"
        quoted = " ".join(f'"{a + backslash if a.endswith(backslash) else a}"' for a in arguments)
        return f'"{command}" {quoted}'.rstrip()
    return [command, *arguments]


def _first_line(*texts):
    for text in texts:
        for line in (text or "").splitlines():
            if line.strip():
                return line.strip()[:200]
    return "no output"


class Editor:
    """One editor of the VS Code family as a review surface."""

    def __init__(self, name, command, label, executables):
        self.NAME = name
        self.command = command
        self.label = label
        self.executables = executables

    def listed_extensions(self, command):
        """`([(id, version)], None)` from `<command> --list-extensions
        --show-versions`, ids lower-cased, or `(None, problem)` when the
        listing cannot run or exits non-zero. Inside
        `review_surfaces.shared_listings()` the answer is kept per command, so
        the editor is asked once."""
        cache = review_surfaces.listing_cache()
        if cache is not None and command in cache:
            return cache[command]
        result = self._list(command)
        if cache is not None:
            cache[command] = result
        return result

    def _list(self, command):
        try:
            listed = subprocess.run(
                _command_line(command, "--list-extensions", "--show-versions"),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=LIST_TIMEOUT, check=False, creationflags=_no_console(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return None, f"`{self.command} --list-extensions` could not run ({exc})"
        if listed.returncode != 0:
            return None, (f"`{self.command} --list-extensions` exited {listed.returncode}: "
                          f"{_first_line(listed.stderr, listed.stdout)}")
        entries = []
        for line in listed.stdout.splitlines():
            if line.strip():
                ident, _, version = line.strip().partition("@")
                entries.append((ident.lower(), version))
        return entries, None

    def configuration(self, document):
        """`({"root", "command"}, None)` when `document` can be reviewed in
        this editor, else `(None, reason)` naming what is missing. `root` is
        the folder holding the vault; `command` is the editor's executable.
        An extension the editor does not list, or lists at a version below the
        shipped one, is installed first; a listing or install that fails is
        the reason."""
        root = vault_folder(document)
        if root is None:
            return None, f"no .compass vault contains {document}"
        command = shutil.which(self.command)
        if command is None:
            return None, f"`{self.command}` is not on the PATH, so {self.label} cannot be opened"
        wanted, version = extension_id(), extension_version()
        if wanted is None or version is None:
            return None, "the shipped Compass Review extension has no readable package.json; run /compass:update"
        entries, problem = self.listed_extensions(command)
        if problem:
            return None, problem
        if not any(ident == wanted and at_least(have, version) for ident, have in entries):
            if not review_surfaces.may_install():
                return None, f"the Compass Review extension is missing or out of date in {self.label}"
            done = self.install(root / ".compass")
            cache = review_surfaces.listing_cache()
            if cache is not None:
                cache.pop(command, None)
            if not done.startswith("installed"):
                return None, f"installing the Compass Review extension into {self.label} did not work: {done}"
        return {"root": root, "command": command}, None

    def unconfirmed_fix(self):
        """One line saying what to do when the extension in a running window
        has not picked up a request."""
        return (f"reload the {self.label} window (command palette: \"Developer: Reload Window\") "
                "so it loads the Compass Review extension")

    def deliver(self, context, request_path):
        """Raise the editor window holding the folder, or open one on it. The
        extension in that window finds the request on its own."""
        if launchguard.blocked_program(context["command"], f"{context['command']} {context['root']}"):
            return
        subprocess.Popen(
            _command_line(context["command"], str(context["root"])),
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=_no_console(),
        )

    def resolve(self, request, compass_vault):
        """The document `request` names: its `file` under the folder holding
        `compass_vault`, or None."""
        root = vault_folder(compass_vault)
        if root is None or not isinstance(request.get("file"), str):
            return None
        return root / request["file"]

    def has_focus(self):
        """True when the foreground window belongs to this editor. Windows
        only; elsewhere False."""
        return foreground.executable() in self.executables

    def install(self, compass_vault, shipped_root=None):
        """Install the shipped `.vsix` into the editor with
        `<command> --install-extension`. Returns one line saying what was
        done or why nothing was; never raises."""
        command = shutil.which(self.command)
        if command is None:
            return f"skipped: `{self.command}` is not on the PATH"
        vsix = shipped_vsix(shipped_root)
        if vsix is None:
            return f"skipped: no .vsix is shipped in {shipped_extension_dir(shipped_root)}"
        try:
            done = subprocess.run(
                _command_line(command, "--install-extension", str(vsix), "--force"),
                capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=INSTALL_TIMEOUT, check=False, creationflags=_no_console(),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return f"failed: `{self.command}` could not install {vsix.name} ({exc})"
        if done.returncode != 0:
            return f"failed: `{self.command}` exited {done.returncode}: {_first_line(done.stderr, done.stdout)}"
        return f"installed {vsix.name} with `{self.command}`"

    def installable(self, compass_vault):
        """True when the editor's command is on the PATH and the extension is
        shipped, so a review can install it."""
        return shutil.which(self.command) is not None and shipped_vsix() is not None

    def pending_step(self, compass_vault):
        """The editor needs no step from the human; always None."""
        return None

    def prepare(self, compass_vault):
        """Install the extension, as `--editor` asks; one line saying what was
        done."""
        return self.install(compass_vault)

    def doctor(self, compass_vault):
        """`(status, detail, fix)` for reviewing in this editor. An editor
        whose command is not on the PATH is OK (reviews go elsewhere); an
        extension the editor does not list, or a listing that cannot be read,
        WARNs."""
        command = shutil.which(self.command)
        if command is None:
            return "OK", f"`{self.command}` is not on the PATH; reviews do not open in {self.label}", None
        wanted = extension_id()
        if wanted is None:
            return "WARN", "the shipped Compass Review extension has no readable package.json", "run /compass:update"
        entries, problem = self.listed_extensions(command)
        if problem:
            return "WARN", problem, f"check that `{self.command}` starts"
        ids = {ident for ident, _ in entries}
        if wanted not in ids:
            return ("WARN", f"the Compass Review extension is not installed in {self.label}",
                    "run `compass review --install`")
        return "OK", f"the Compass Review extension is installed in {self.label}", None


VSCODE = Editor("vscode", "code", "VS Code", ("code.exe", "code - insiders.exe"))
CURSOR = Editor("cursor", "cursor", "Cursor", ("cursor.exe",))

NAME = VSCODE.NAME
label = VSCODE.label
configuration = VSCODE.configuration
deliver = VSCODE.deliver
resolve = VSCODE.resolve
has_focus = VSCODE.has_focus
install = VSCODE.install
installable = VSCODE.installable
pending_step = VSCODE.pending_step
prepare = VSCODE.prepare
unconfirmed_fix = VSCODE.unconfirmed_fix
doctor = VSCODE.doctor
