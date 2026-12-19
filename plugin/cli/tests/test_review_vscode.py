"""Tests for the VS Code and Cursor review surfaces (`review_surfaces.vscode`
and the `cursor` surface that differs from it only in its command).

The surfaces launch an editor and install an extension, so every test replaces
`shutil.which` and the `subprocess` entry points with a recorder; no editor is
ever started. Calls to `git` pass through to the real program.

Adversarial themes: a command found for one editor and missing for the other,
a folder taken from the environment instead of from the document, a path with
a space reaching the editor as two arguments, an install that raises or claims
success when the editor failed, an extension listed under a longer name
counted as installed, and a shipped `.vsix` that no longer carries the sources
beside it.
"""

import importlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from contextlib import ExitStack, contextmanager, redirect_stderr, redirect_stdout
from html.parser import HTMLParser
from pathlib import Path
from unittest import mock

CLI = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CLI))

import review_surfaces  # noqa: E402
import reviewlib  # noqa: E402

PLUGIN = CLI.parent
VSCODE_DIR = PLUGIN / "vscode"
EXTENSION_DIR = VSCODE_DIR / "compass-review"
COMMANDS = {"vscode": "code", "cursor": "cursor"}

REAL_RUN = subprocess.run
REAL_POPEN = subprocess.Popen


def _stem(argv):
    return Path(str(argv[0])).stem.lower() if argv else ""


def surface(name):
    """The registered surface called `name`; fails the test when none is."""
    importlib.import_module("review_surfaces.vscode")
    found = review_surfaces.named(name)
    if found is None:
        raise AssertionError(f"no review surface is registered as {name!r}")
    return found


def extension_id():
    """The id VS Code lists the shipped extension under: lower-cased
    `publisher.name` from its package.json."""
    package = json.loads((EXTENSION_DIR / "package.json").read_text(encoding="utf-8"))
    return f"{package['publisher']}.{package['name']}".lower()


class _FakeProcess:
    """What `subprocess.Popen` returns for an editor command."""

    def __init__(self, owner, args, argv, kwargs):
        owner.launched.append((args, kwargs))
        if owner.raises is not None:
            raise owner.raises
        if owner.on_launch:
            owner.on_launch(argv)
        code, out, err = owner._respond(argv)
        text = kwargs.get("text") or kwargs.get("universal_newlines") or kwargs.get("encoding")
        self.args, self.returncode, self.pid = args, code, 1
        self._streams = (out if text else out.encode(), err if text else err.encode())
        self.stdout = io.StringIO(out) if text else io.BytesIO(out.encode())
        self.stderr = io.StringIO(err) if text else io.BytesIO(err.encode())

    def communicate(self, *args, **kwargs):
        return self._streams

    def wait(self, *args, **kwargs):
        return self.returncode

    def poll(self):
        return self.returncode

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class EditorFakes(unittest.TestCase):
    """A temporary folder, a fake PATH and a recorder standing in for the
    editor's command line. `launched` holds `(args, kwargs)` for every call
    that is not `git`; `fakes()` installs the recorder for the length of a
    `with` block."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.on_path = {}
        self.launched = []
        self.extensions = []
        self.exit_code = 0
        self.stderr = ""
        self.raises = None
        self.on_launch = None
        self.crlf = False

    @contextmanager
    def fakes(self):
        with ExitStack() as stack:
            for target, replacement in (("shutil.which", self._which), ("subprocess.run", self._run),
                                        ("subprocess.Popen", self._popen), ("os.system", self._system)):
                stack.enter_context(mock.patch(target, replacement))
            yield

    def put_on_path(self, *commands):
        bin_dir = self.tmp / "bin"
        self.on_path = {command: str(bin_dir / command) for command in commands}

    def _which(self, cmd, *args, **kwargs):
        return self.on_path.get(Path(str(cmd)).stem.lower())

    def _respond(self, argv):
        if "--list-extensions" in argv:
            shown = [f"{e}@0.0.1" if "--show-versions" in argv else e for e in self.extensions]
            newline = "\r\n" if self.crlf else "\n"
            return self.exit_code, newline.join(shown) + (newline if shown else ""), self.stderr
        return self.exit_code, "", self.stderr

    def _run(self, args, *rest, **kwargs):
        argv = list(args) if not isinstance(args, str) else [args]
        if _stem(argv) == "git":
            return REAL_RUN(args, *rest, **kwargs)
        self.launched.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        if self.on_launch:
            self.on_launch(argv)
        code, out, err = self._respond(argv)
        if kwargs.get("check") and code:
            raise subprocess.CalledProcessError(code, args, out, err)
        text = kwargs.get("text") or kwargs.get("universal_newlines") or kwargs.get("encoding")
        return subprocess.CompletedProcess(
            args, code, out.replace("\r\n", "\n") if text else out.encode(), err if text else err.encode())

    def _popen(self, args, *rest, **kwargs):
        argv = list(args) if not isinstance(args, str) else [args]
        if _stem(argv) == "git":
            return REAL_POPEN(args, *rest, **kwargs)
        return _FakeProcess(self, args, argv, kwargs)

    def _system(self, command):
        self.launched.append((command, {}))
        return 0

    def opens(self):
        """The recorded launches that hand a folder to the editor, leaving out
        the extension listing and install that configuring a surface runs."""
        return [(args, kwargs) for args, kwargs in self.launched
                if not {"--list-extensions", "--install-extension"} & set(args if not isinstance(args, str) else [args])]

    def make_project(self, name="orchard"):
        project = self.tmp / name
        spec = project / ".compass" / "specs" / "SPEC-001-x.md"
        spec.parent.mkdir(parents=True)
        spec.write_text("# X\n", encoding="utf-8")
        return project, spec


class Registry(unittest.TestCase):
    def test_the_surfaces_are_registered_after_obsidian_under_their_own_names(self):
        """Adversarial where: a surface is missing from SURFACES, registered
        ahead of Obsidian among the Markdown editors (changing which editor a
        project without a browser gets), or both variants answer to one name."""
        module = importlib.import_module("review_surfaces.vscode")
        names = [s.NAME for s in review_surfaces.SURFACES if s.NAME != "web"]
        self.assertEqual(names[0], "obsidian")
        self.assertEqual(len(names), len(set(names)))
        for name in COMMANDS:
            self.assertIn(name, names)
        self.assertEqual(module.NAME, "vscode")


class Configuration(EditorFakes):
    def test_found_when_the_command_is_on_the_path_with_the_folder_holding_the_vault(self):
        """Adversarial where: the folder returned is the vault itself (or a
        parent of the project) instead of the folder holding `.compass`, a
        deep document is not traced back to its vault, or configuring the
        surface launches the editor."""
        project, spec = self.make_project()
        deep = project / ".compass" / "specs" / "network" / "cache" / "SPEC-001-eviction.md"
        deep.parent.mkdir(parents=True)
        deep.write_text("# E\n", encoding="utf-8")
        with self.fakes():
            for name, command in COMMANDS.items():
                self.put_on_path(command)
                for document in (spec, deep):
                    with self.subTest(surface=name, document=document.name):
                        context, reason = surface(name).configuration(document)
                        self.assertIsNone(reason)
                        self.assertEqual(Path(context["root"]).resolve(), project.resolve())
        self.assertEqual(self.opens(), [])

    def test_each_variant_needs_its_own_command(self):
        """Adversarial where: cursor is configured because `code` exists (or
        the reverse), or the reason for a missing command names neither
        command."""
        _, spec = self.make_project()
        rows = (
            ("only code", ("code",), {"vscode": True, "cursor": False}),
            ("only cursor", ("cursor",), {"vscode": False, "cursor": True}),
            ("both", ("code", "cursor"), {"vscode": True, "cursor": True}),
            ("neither", (), {"vscode": False, "cursor": False}),
        )
        with self.fakes():
            for label, commands, expected in rows:
                self.put_on_path(*commands)
                for name, command in COMMANDS.items():
                    with self.subTest(row=label, surface=name):
                        context, reason = surface(name).configuration(spec)
                        self.assertEqual(context is not None, expected[name])
                        if context is None:
                            self.assertIn(command, reason)

    def test_the_folder_comes_from_the_document_not_the_environment(self):
        """Adversarial where: the nearest `.compass` above the document is
        ignored for the one `CLAUDE_PROJECT_DIR` names, so a review of a file
        in one project opens another project's window; or an outer vault wins
        over the inner one."""
        outer, _ = self.make_project("outer")
        inner = outer / "inner"
        document = inner / ".compass" / "plans" / "PLAN-001-y.md"
        document.parent.mkdir(parents=True)
        document.write_text("# Y\n", encoding="utf-8")
        elsewhere, _ = self.make_project("elsewhere")
        self.put_on_path("code")
        with self.fakes(), mock.patch.dict(os.environ, {"CLAUDE_PROJECT_DIR": str(elsewhere)}):
            context, reason = surface("vscode").configuration(document)
        self.assertIsNone(reason)
        self.assertEqual(Path(context["root"]).resolve(), inner.resolve())

    def test_a_document_outside_every_vault_is_not_configured_even_with_the_command(self):
        """Adversarial where: a document with no `.compass` above it is
        accepted because the command exists, so a request would be written
        beside nothing."""
        stray = self.tmp / "stray" / "note.md"
        stray.parent.mkdir()
        stray.write_text("# N\n", encoding="utf-8")
        self.put_on_path("code", "cursor")
        with self.fakes():
            for name in COMMANDS:
                with self.subTest(surface=name):
                    context, reason = surface(name).configuration(stray)
                    self.assertIsNone(context)
                    self.assertTrue(reason)


class Deliver(EditorFakes):
    def test_runs_the_command_with_the_folder_holding_the_vault_as_one_argument(self):
        """Adversarial where: the editor is started through a shell string, so
        a folder with a space reaches it as two arguments; `deliver` passes
        the vault instead of the folder holding it; or it adds arguments
        beyond `<command> <folder>`."""
        for folder_name in ("orchard", "my orchard & co"):
            project, spec = self.make_project(folder_name)
            for name, command in COMMANDS.items():
                with self.subTest(surface=name, folder=folder_name), self.fakes():
                    self.put_on_path(command)
                    self.launched.clear()
                    context, reason = surface(name).configuration(spec)
                    self.assertIsNone(reason)
                    request = project / ".compass" / "tmp" / "review" / "r1.request.json"
                    surface(name).deliver(context, request)
                    (args, kwargs), = self.opens()
                    self.assertIsInstance(args, (list, tuple))
                    self.assertFalse(kwargs.get("shell"))
                    self.assertEqual(_stem(args), command)
                    self.assertEqual(len(args), 2)
                    self.assertEqual(Path(args[1]).resolve(), project.resolve())


class Install(EditorFakes):
    def shipped_root(self, with_vsix=True):
        root = self.tmp / "claude"
        shutil.rmtree(root, ignore_errors=True)
        for folder in (root / "vscode", root / "vscode" / "compass-review"):
            folder.mkdir(parents=True, exist_ok=True)
            if with_vsix:
                (folder / "compass-review-9.9.9.vsix").write_bytes(b"PK")
        return root

    def test_runs_install_extension_on_the_shipped_vsix(self):
        """Adversarial where: the install command is missing `--install-extension`,
        names a path that is not the shipped `.vsix`, runs the other editor's
        command, or returns no line saying what was done."""
        project, _ = self.make_project()
        root = self.shipped_root()
        for name, command in COMMANDS.items():
            with self.subTest(surface=name), self.fakes():
                self.put_on_path(command)
                self.launched.clear()
                line = surface(name).install(project / ".compass", root)
                (args, _kwargs), = self.launched
                self.assertEqual(_stem(args), command)
                vsix = Path(args[list(args).index("--install-extension") + 1])
                self.assertTrue(vsix.is_file())
                self.assertEqual(vsix.suffix, ".vsix")
                self.assertIn(root.resolve(), vsix.resolve().parents)
                self.assertTrue(line.strip())
                self.assertNotIn("\n", line.strip())

    def test_default_location_is_the_vsix_shipped_beside_the_extension(self):
        """Adversarial where: with no `shipped_root` the install looks in a
        folder where no `.vsix` ships, so a source checkout installs nothing."""
        project, _ = self.make_project()
        self.put_on_path("code")
        with self.fakes():
            surface("vscode").install(project / ".compass")
        (args, _kwargs), = self.launched
        vsix = Path(args[list(args).index("--install-extension") + 1])
        self.assertTrue(vsix.is_file(), vsix)
        self.assertIn(VSCODE_DIR.resolve(), vsix.resolve().parents)

    def test_install_reports_a_failure_in_a_line_and_never_raises(self):
        """Adversarial where: a missing command, a missing `.vsix`, a non-zero
        exit, a vanished executable or a hung editor raises out of
        `compass review --install`, or a failed install is reported as
        `installed`."""
        project, _ = self.make_project()
        rows = (
            ("command missing", {"commands": (), "vsix": True, "launches": 0}),
            ("no vsix shipped", {"commands": ("code",), "vsix": False, "launches": 0}),
            ("non-zero exit", {"commands": ("code",), "vsix": True, "launches": 1,
                               "exit_code": 1, "stderr": "boom"}),
            ("executable vanished", {"commands": ("code",), "vsix": True, "launches": 1,
                                     "raises": FileNotFoundError("code")}),
            ("editor hung", {"commands": ("code",), "vsix": True, "launches": 1,
                             "raises": subprocess.TimeoutExpired("code", 1)}),
        )
        for label, row in rows:
            with self.subTest(row=label), self.fakes():
                self.launched.clear()
                self.exit_code = row.get("exit_code", 0)
                self.stderr = row.get("stderr", "")
                self.raises = row.get("raises")
                self.put_on_path(*row["commands"])
                root = self.shipped_root(with_vsix=row["vsix"])
                line = surface("vscode").install(project / ".compass", root)
                self.assertEqual(len(self.launched), row["launches"])
                self.assertTrue(line.strip())
                self.assertNotRegex(line, r"(?i)^\s*installed")


class Doctor(EditorFakes):
    def test_the_extension_missing_warns_with_the_install_command_and_present_is_ok(self):
        """Adversarial where: the extension is judged installed because its id
        is a prefix of a longer id, because the listing's Windows line endings
        leave a stray character on the id, or it is never looked for; the fix
        does not name the command that installs it."""
        project, _ = self.make_project()
        eid = extension_id()
        self.put_on_path("code", "cursor")
        rows = (
            ("no extensions", [], False, "WARN"),
            ("other extensions", ["ms-python.python", "esbenp.prettier-vscode"], False, "WARN"),
            ("longer id with the same start", [eid + "-mockup"], False, "WARN"),
            ("listed exactly", ["ms-python.python", eid], False, "OK"),
            ("listed with Windows line endings", ["ms-python.python", eid], True, "OK"),
        )
        with self.fakes():
            for name in COMMANDS:
                for label, listed, crlf, expected in rows:
                    with self.subTest(surface=name, row=label):
                        self.extensions, self.crlf = listed, crlf
                        status, detail, fix = surface(name).doctor(project / ".compass")
                        self.assertEqual(status, expected, detail)
                        if expected == "WARN":
                            self.assertIn("compass review --install", fix)

    def test_doctor_without_the_command_or_with_a_failing_listing_neither_raises_nor_launches(self):
        """Adversarial where: a missing editor makes doctor run a command
        that does not exist, or a listing that fails (non-zero exit, vanished
        executable, timeout) crashes `compass doctor`."""
        project, _ = self.make_project()
        rows = (
            ("command missing", (), None, 0, 0),
            ("non-zero exit", ("code",), None, 2, 1),
            ("executable vanished", ("code",), FileNotFoundError("code"), 0, 1),
            ("editor hung", ("code",), subprocess.TimeoutExpired("code", 1), 0, 1),
        )
        for label, commands, raises, exit_code, launches in rows:
            with self.subTest(row=label), self.fakes():
                self.launched.clear()
                self.put_on_path(*commands)
                self.raises, self.exit_code = raises, exit_code
                result = surface("vscode").doctor(project / ".compass")
                self.assertEqual(len(result), 3)
                self.assertIn(result[0], ("OK", "WARN"))
                self.assertEqual(len(self.launched), launches)


class FocusAndResolve(EditorFakes):
    def test_has_focus_is_a_bool_and_false_off_windows(self):
        """Adversarial where: the focus check raises or returns a truthy
        non-bool where there is no Windows foreground API, so a review would
        wrongly ask the editor to stay in front."""
        for name in COMMANDS:
            with self.subTest(surface=name, platform="linux"), mock.patch.object(sys, "platform", "linux"):
                self.assertIs(surface(name).has_focus(), False)
            with self.subTest(surface=name, platform="this machine"):
                self.assertIsInstance(surface(name).has_focus(), bool)

    def test_resolve_and_the_review_guard_reach_every_listed_file_through_the_folder(self):
        """Adversarial where: `resolve` joins the file to the vault instead of
        the folder holding it (so `.compass/` is doubled), returns a path for a
        request with no usable `file`, or the guard misses a file that only
        the request's `files` list names."""
        project, spec = self.make_project()
        plan = project / ".compass" / "plans" / "PLAN-001-y.md"
        plan.parent.mkdir()
        plan.write_text("# Y\n", encoding="utf-8")
        other = project / ".compass" / "plans" / "PLAN-002-z.md"
        other.write_text("# Z\n", encoding="utf-8")
        vault = project / ".compass"
        for name in COMMANDS:
            with self.subTest(surface=name):
                found = surface(name).resolve({"file": ".compass/specs/SPEC-001-x.md"}, vault)
                self.assertEqual(Path(found).resolve(), spec.resolve())
                self.assertIsNone(surface(name).resolve({"file": 7}, vault))
                self.assertIsNone(surface(name).resolve({}, vault))
        directory = reviewlib.review_dir(vault)
        directory.mkdir(parents=True)
        (directory / "r1.request.json").write_text(json.dumps({
            "id": "r1", "surface": "vscode", "file": ".compass/specs/SPEC-001-x.md",
            "files": [{"file": ".compass/specs/SPEC-001-x.md", "why": None},
                      {"file": ".compass/plans/PLAN-001-y.md", "why": None}]}), encoding="utf-8")
        with mock.patch.object(review_surfaces, "SURFACES", [surface("vscode")]):
            self.assertEqual(reviewlib.under_review(vault, plan)["id"], "r1")
            self.assertIsNone(reviewlib.under_review(vault, other))


class ReviewThroughTheCli(EditorFakes):
    def setUp(self):
        super().setUp()
        self.project, self.spec = self.make_project()
        self.plan = self.project / ".compass" / "plans" / "PLAN-001-y.md"
        self.plan.parent.mkdir()
        self.plan.write_text("# Y\n", encoding="utf-8")
        (self.tmp / "gitconfig").write_text("", encoding="utf-8")
        env = {
            "CLAUDE_PROJECT_DIR": str(self.project),
            "CLAUDE_CODE_SESSION_ID": "7f3a91c2-4d1b-4e8a-9b2f-5c06d83e1a47",
            "GIT_CEILING_DIRECTORIES": str(self.tmp),
            "GIT_CONFIG_GLOBAL": str(self.tmp / "gitconfig"),
            "GIT_CONFIG_NOSYSTEM": "1",
        }
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        for args in (["init", "-q"], ["config", "user.name", "Tester"],
                     ["config", "user.email", "tester@example.invalid"],
                     ["add", ".compass"], ["commit", "-q", "-m", "first"]):
            REAL_RUN(["git", *args], cwd=self.project, check=True, capture_output=True)

    def test_a_several_file_review_reaches_the_editor_and_its_answer_comes_back(self):
        """Adversarial where: the request is written under a different folder
        than the one the editor is opened on (so the extension never sees
        it), its `file` paths are relative to the vault rather than to that
        folder, or its `surface` names the wrong editor."""
        module = importlib.import_module("commands.review")
        for name, command in COMMANDS.items():
            with self.subTest(surface=name), self.fakes():
                shutil.rmtree(self.project / ".compass" / "tmp", ignore_errors=True)
                self.launched.clear()
                self.put_on_path(command)
                seen = []

                def answer(argv):
                    folder = Path(argv[-1])
                    for path in sorted((folder / ".compass" / "tmp" / "review").glob("*.request.json")):
                        request = json.loads(path.read_text(encoding="utf-8"))
                        seen.append(request)
                        reviewlib.verdict_path(path).write_text(json.dumps({
                            "id": request["id"], "file": request["file"], "verdict": "approved",
                            "notes": "", "comments": [], "edited": [], "at": "t",
                            "files": [{"file": f["file"], "read": True} for f in request["files"]]}),
                            encoding="utf-8")

                self.on_launch = answer
                chosen = surface(name)
                out, err = io.StringIO(), io.StringIO()
                with mock.patch.object(review_surfaces, "SURFACES", [chosen]), \
                        mock.patch.object(chosen, "has_focus", lambda: False), \
                        redirect_stdout(out), redirect_stderr(err):
                    code = module.run([str(self.spec), str(self.plan), "--why", f"{self.spec}=The need",
                                       "--timeout", "5"])
                text = out.getvalue()
                self.assertEqual(code, 0, text + err.getvalue())
                self.assertTrue(text.startswith("requested "), text)
                self.assertIn("file .compass/specs/SPEC-001-x.md approved read", text)
                self.assertIn("file .compass/plans/PLAN-001-y.md approved read", text)
                request, = seen
                self.assertEqual(request["surface"], name)
                self.assertEqual(request["file"], ".compass/specs/SPEC-001-x.md")
                self.assertEqual(request["files"], [
                    {"file": ".compass/specs/SPEC-001-x.md", "why": "The need"},
                    {"file": ".compass/plans/PLAN-001-y.md", "why": None}])
                self.assertEqual(request["project"], "orchard")
                (args, _kwargs), = self.opens()
                self.assertEqual(_stem(args), command)


class ShippedFiles(unittest.TestCase):
    def test_exactly_one_vsix_ships_carrying_the_current_sources_and_is_not_ignored(self):
        """Adversarial where: the `.vsix` was packed before the last edit to
        extension.js or card.js, an older `.vsix` lingers beside the new one,
        the archive lacks the files an editor needs to install it, or git
        ignores the artifact so a fresh checkout ships none."""
        packed = sorted(p for p in VSCODE_DIR.rglob("*.vsix") if "node_modules" not in p.parts)
        self.assertEqual(len(packed), 1, [str(p) for p in packed])
        ignored = REAL_RUN(["git", "check-ignore", "-q", str(packed[0])], cwd=PLUGIN, capture_output=True)
        self.assertEqual(ignored.returncode, 1, "git ignores the shipped .vsix")
        with zipfile.ZipFile(packed[0]) as archive:
            names = set(archive.namelist())
            self.assertIn("extension.vsixmanifest", names)
            self.assertIn("[Content_Types].xml", names)
            for member, source in (("extension/package.json", EXTENSION_DIR / "package.json"),
                                   ("extension/extension.js", EXTENSION_DIR / "extension.js"),
                                   ("extension/media/card.js", EXTENSION_DIR / "media" / "card.js")):
                with self.subTest(member=member):
                    self.assertEqual(archive.read(member).replace(b"\r\n", b"\n"),
                                     source.read_bytes().replace(b"\r\n", b"\n"))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class ExtensionHarness(unittest.TestCase):
    """Runs the extension's Node harness inside the Python suite, as the
    Obsidian plugin's is, so a broken extension fails the same run."""

    def test_the_extension_and_its_card_parse(self):
        """Adversarial where: a syntax error in extension.js or card.js that
        only a real VS Code would reveal."""
        for source in (EXTENSION_DIR / "extension.js", EXTENSION_DIR / "media" / "card.js"):
            with self.subTest(source=source.name):
                result = subprocess.run(["node", "--check", str(source)], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_the_node_harness_passes(self):
        """Adversarial where: the extension's behavior tests fail while the
        Python suite alone reads green."""
        harness = VSCODE_DIR / "tests" / "test_extension.js"
        result = subprocess.run(["node", "--test", str(harness)], capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0, result.stdout[-4000:] + result.stderr[-2000:])
        self.assertIn("# fail 0", result.stdout)


SHIM_SOURCE = '@echo off\necho ARGS=[%*]>>"%~dp0args.log"\n'


@unittest.skipUnless(sys.platform == "win32", "the editor command is a .cmd shim only on Windows")
class DeliverThroughTheWindowsShim(unittest.TestCase):
    def test_a_folder_name_with_cmd_metacharacters_reaches_the_editor_unchanged(self):
        """Adversarial where: `deliver` hands the folder to the editor's `.cmd`
        shim unquoted, so cmd.exe reads `&` as a command separator and drops
        `^`, and the editor opens (or runs) something other than the folder
        holding the vault. The shim is a stand-in that logs its argument and
        is the only `code` the lookup returns, so no editor is started."""
        import time

        for folder_name in ("R&D", "R^D", "R&D plain"):
            with self.subTest(folder=folder_name), tempfile.TemporaryDirectory() as raw:
                tmp = Path(raw)
                shim_dir = tmp / "bin"
                shim_dir.mkdir()
                log = shim_dir / "args.log"
                shim = shim_dir / "code.cmd"
                shim.write_text(SHIM_SOURCE, encoding="ascii", newline="\r\n")
                folder = tmp / folder_name
                (folder / ".compass").mkdir(parents=True)
                with mock.patch.object(shutil, "which", lambda cmd, *a, **k: str(shim) if cmd == "code" else None):
                    context, reason = surface("vscode").configuration(folder / ".compass" / "note.md")
                    self.assertIsNone(reason)
                    self.assertEqual(context["command"], str(shim))
                    log.write_text("")
                    surface("vscode").deliver(context, folder / ".compass" / "tmp" / "review" / "r.request.json")
                deadline = time.time() + 15
                while time.time() < deadline and not (log.exists() and log.read_text().strip()):
                    time.sleep(0.1)
                received = log.read_text().strip() if log.exists() else ""
                self.assertTrue(received.startswith("ARGS=[") and received.endswith("]"), received)
                self.assertEqual(received[len("ARGS=["):-1].strip('"'), str(folder))


# ---- icons in the VS Code add-on (the side bar icon, the card's icon and word) ----

MEDIA_DIR = EXTENSION_DIR / "media"
CLI_ICONS_DIR = CLI / "icons"
SHIPPED_VERSION = "0.6.0"
GEOMETRY_ATTRIBUTES = ("d", "cx", "cy", "r", "rx", "ry", "x", "y", "x1", "y1", "x2", "y2", "points", "width", "height")
SHAPE_TAGS = ("path", "circle", "ellipse", "line", "polyline", "polygon", "rect")
UNIT_TEXT_LIMIT = 40


def read_lf(path):
    return Path(path).read_bytes().replace(b"\r\n", b"\n")


def read_meaning(meaning_id):
    """The `word` and icon key (`compass-<picture>`) the meaning list gives `meaning_id`."""
    text = (CLI_ICONS_DIR / "meanings.yaml").read_text(encoding="utf-8")
    found = re.search(
        r'- id: "%s"\n\s+word: "([^"]+)"\n\s+icon: "([^"]+)\.svg"' % re.escape(meaning_id), text)
    if found is None:
        raise AssertionError(f"meanings.yaml has no meaning {meaning_id!r} with an icon")
    return found.group(1), f"compass-{found.group(2)}"


class MarkupNode:
    def __init__(self, tag, attrs, parent):
        self.tag = tag
        self.attrs = dict(attrs)
        self.parent = parent
        self.children = []

    def walk(self):
        yield self
        for child in self.children:
            if isinstance(child, MarkupNode):
                yield from child.walk()

    def text(self):
        parts = []
        for child in self.children:
            parts.append(child.text() if isinstance(child, MarkupNode) else child)
        return re.sub(r"\s+", " ", "".join(parts)).strip()

    def shapes(self):
        return {read_shape(node) for node in self.walk() if node.tag in SHAPE_TAGS}

    def ancestors(self):
        node = self.parent
        while node is not None:
            yield node
            node = node.parent


class MarkupParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = MarkupNode("#root", [], None)
        self.open = self.root

    def handle_starttag(self, tag, attrs):
        node = MarkupNode(tag, [(k, v if v is not None else "") for k, v in attrs], self.open)
        self.open.children.append(node)
        self.open = node

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        self.handle_endtag(tag)

    def handle_endtag(self, tag):
        node = self.open
        while node is not None and node.tag != tag:
            node = node.parent
        if node is not None and node.parent is not None:
            self.open = node.parent

    def handle_data(self, data):
        self.open.children.append(data)


def parse_markup(markup):
    parser = MarkupParser()
    parser.feed(markup)
    parser.close()
    return parser.root


def read_shape(node):
    """A drawing's shape as a comparable value: its tag and geometry attributes, spacing collapsed."""
    return (node.tag, tuple(sorted(
        (name, re.sub(r"\s+", " ", node.attrs[name]).strip()) for name in GEOMETRY_ATTRIBUTES if name in node.attrs)))


def find_units(scope, word, shapes):
    """The deepest elements of `scope` whose text holds `word` and whose subtree draws all of `shapes`."""
    pattern = re.compile(r"\b%s\b" % re.escape(word), re.IGNORECASE)
    holders = [node for node in scope.walk()
               if pattern.search(node.text()) and shapes <= node.shapes()]
    return [node for node in holders
            if not any(other is not node and node in other.ancestors() for other in holders)]


CARD_PROBE = r""""use strict";
// Drives the real extension.js and media scripts against a stub editor and a small tolerant DOM,
// then prints the card's markup as JSON.
const fs = require("node:fs");
const os = require("node:os");
const path = require("node:path");
const vm = require("node:vm");
const Module = require("node:module");

const extDir = path.resolve(process.argv[2]);
const scenario = JSON.parse(process.argv[3]);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

class El {
  constructor(tag) {
    this.tag = String(tag).toLowerCase();
    this.attrs = {};
    this.children = [];
    this.parent = null;
    this.handlers = {};
    this.raw = "";
    this.text = "";
    this.value = "";
    this.dataset = {};
    this.style = {};
    this.className = "";
    this.hidden = false;
    this.disabled = false;
  }
  get textContent() { return this.text + this.raw.replace(/<[^>]*>/g, "") + this.children.map((c) => c.textContent).join(""); }
  set textContent(v) { this.children = []; this.raw = ""; this.text = String(v); }
  get innerHTML() { return this.raw + this.children.map((c) => c.html()).join(""); }
  set innerHTML(v) { this.children = []; this.text = ""; this.raw = String(v); }
  get innerText() { return this.textContent; }
  set innerText(v) { this.textContent = v; }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get classList() {
    const el = this;
    const list = () => el.className.split(/\s+/).filter(Boolean);
    const api = {
      add: (...c) => { el.className = [...new Set([...list(), ...c])].join(" "); },
      remove: (...c) => { el.className = list().filter((x) => !c.includes(x)).join(" "); },
      contains: (c) => list().includes(c),
      toggle: (c, force) => { const on = force === undefined ? !list().includes(c) : !!force; if (on) api.add(c); else api.remove(c); return on; },
    };
    return api;
  }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "class") this.className = String(v); if (k.startsWith("data-")) this.dataset[k.slice(5).replace(/-([a-z])/g, (_, c) => c.toUpperCase())] = String(v); }
  setAttributeNS(_ns, k, v) { this.setAttribute(k, v); }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : (k === "class" && this.className ? this.className : null); }
  hasAttribute(k) { return this.getAttribute(k) !== null; }
  removeAttribute(k) { delete this.attrs[k]; }
  _take(n) { if (typeof n === "string") { const t = new El("#text"); t.text = n; n = t; } if (n.parent) n.parent.children = n.parent.children.filter((c) => c !== n); n.parent = this; return n; }
  append(...items) { items.forEach((i) => this.children.push(this._take(i))); }
  appendChild(i) { this.append(i); return i; }
  prepend(...items) { this.children.unshift(...items.map((i) => this._take(i))); }
  insertBefore(i, ref) { const n = this._take(i); const at = ref ? this.children.indexOf(ref) : -1; if (at < 0) this.children.push(n); else this.children.splice(at, 0, n); return n; }
  replaceChildren(...items) { this.textContent = ""; this.append(...items); }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parent = null; return c; }
  remove() { if (this.parent) this.parent.removeChild(this); }
  insertAdjacentHTML(_where, html) { const holder = new El("#html"); holder.raw = String(html); this.children.push(this._take(holder)); }
  cloneNode() { const c = new El(this.tag); Object.assign(c, { attrs: { ...this.attrs }, raw: this.raw, text: this.text, className: this.className }); c.children = this.children.map((k) => { const d = k.cloneNode(); d.parent = c; return d; }); return c; }
  contains(n) { return this.all().includes(n); }
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
  matchesSel(sel) {
    return sel.split(",").some((s) => {
      const m = /^([a-zA-Z][\w-]*|\*)?((?:[.#][\w-]+)*)$/.exec(s.trim().split(/\s+/).pop());
      if (!m) return false;
      if (m[1] && m[1] !== "*" && this.tag !== m[1].toLowerCase()) return false;
      for (const part of (m[2] || "").match(/[.#][\w-]+/g) || []) {
        if (part[0] === "." && !this.className.split(/\s+/).includes(part.slice(1))) return false;
        if (part[0] === "#" && this.attrs.id !== part.slice(1)) return false;
      }
      return true;
    });
  }
  querySelector(s) { return this.all().slice(1).find((e) => e.matchesSel(s)) || null; }
  querySelectorAll(s) { return this.all().slice(1).filter((e) => e.matchesSel(s)); }
  addEventListener(t, fn) { (this.handlers[t] = this.handlers[t] || []).push(fn); }
  removeEventListener(t, fn) { this.handlers[t] = (this.handlers[t] || []).filter((f) => f !== fn); }
  focus() {} blur() {} scrollIntoView() {} select() {} setSelectionRange() {}
  getBoundingClientRect() { return { top: 0, left: 0, width: 0, height: 0, right: 0, bottom: 0 }; }
  dispatch(type, extra = {}) {
    const ev = Object.assign({ type, target: this, currentTarget: this, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; }, stopPropagation() { this.stopped = true; }, key: "", button: 0 }, extra);
    for (let n = this; n; n = n.parent) {
      ev.currentTarget = n;
      for (const fn of [...(n.handlers[type] || [])]) fn.call(n, ev);
      if (ev.stopped) break;
    }
  }
  html() {
    if (this.tag === "#text") return this.text.replace(/&/g, "&amp;").replace(/</g, "&lt;");
    if (this.tag === "#html") return this.raw;
    const attrs = Object.entries(this.attrs).filter(([k]) => k !== "class").map(([k, v]) => ` ${k}="${v}"`).join("");
    const cls = this.className ? ` class="${this.className}"` : "";
    return `<${this.tag}${cls}${attrs}>${this.text.replace(/&/g, "&amp;").replace(/</g, "&lt;")}${this.raw}${this.children.map((c) => c.html()).join("")}</${this.tag}>`;
  }
}

const sink = () => new Proxy(function () {}, {
  get: (_t, k) => (typeof k === "symbol" || k === "then" ? undefined : sink()),
  apply: () => sink(), construct: () => sink(),
});
const disposable = { dispose() {} };
const event = () => disposable;
const uriOf = (fsPath) => ({ fsPath, scheme: "file", path: fsPath, toString: () => `file:///${String(fsPath).replace(/\\/g, "/")}` });
const open = (target) => new Proxy(target, { get: (t, k) => (k in t ? t[k] : (typeof k === "symbol" || k === "then" ? undefined : sink())) });

const root = fs.mkdtempSync(path.join(os.tmpdir(), "compass-card-probe-"));
const project = path.join(root, "orchard");
const review = path.join(project, ".compass", "tmp", "review");
fs.mkdirSync(review, { recursive: true });
const files = scenario.files;
for (const rel of files) { fs.mkdirSync(path.dirname(path.join(project, rel)), { recursive: true }); fs.writeFileSync(path.join(project, rel), "x\n"); }
const ID = "20261028T101500-a1b2c3";
fs.writeFileSync(path.join(review, `${ID}.request.json`), JSON.stringify({
  id: ID, surface: "vscode", file: files[0], files: files.map((file) => ({ file, why: "a reason" })),
  title: "Approve the spec", return: true, commit: "abc1234", session: "7f3a91c2-4d1b-4e8a-9b2f-5c06d83e1a47", project: "orchard",
}));

const state = { provider: null, received: [], toCard: [] };
const webview = {
  options: {}, html: "", cspSource: "csp-source", listeners: [],
  asWebviewUri(uri) { const s = `webview-resource://x/${encodeURIComponent(uri.fsPath)}`; resources.set(s, uri.fsPath); return { toString: () => s, fsPath: uri.fsPath }; },
  onDidReceiveMessage(fn) { this.listeners.push(fn); return disposable; },
  async postMessage(msg) { const copy = JSON.parse(JSON.stringify(msg)); setImmediate(() => deliver(copy)); return true; },
};
const resources = new Map();
let win = null;
let dom = null;
const errors = [];

function deliver(msg) { for (const fn of (dom.winHandlers.message || [])) { try { fn.call(win, { type: "message", data: msg }); } catch (e) { errors.push(String(e && e.stack || e)); } } }
function fromCard(msg) { for (const fn of [...webview.listeners]) { try { const r = fn(JSON.parse(JSON.stringify(msg))); if (r && r.catch) r.catch((e) => errors.push(String(e))); } catch (e) { errors.push(String(e && e.stack || e)); } } }

function buildPage(html) {
  dom = { winHandlers: {}, docHandlers: {} };
  const body = new El("body");
  const doc = {
    body, documentElement: body, activeElement: null,
    createElement: (t) => new El(t), createElementNS: (_ns, t) => new El(t), createTextNode: (t) => { const n = new El("#text"); n.text = String(t); return n; },
    createDocumentFragment: () => new El("#fragment"),
    getElementById: (id) => { let f = body.all().find((e) => e.attrs.id === id); if (!f) { f = new El("div"); f.attrs.id = id; body.append(f); } return f; },
    querySelector: (s) => body.querySelector(s), querySelectorAll: (s) => body.querySelectorAll(s),
    addEventListener: (t, fn) => { (dom.docHandlers[t] = dom.docHandlers[t] || []).push(fn); },
    removeEventListener: () => {}, hasFocus: () => true,
  };
  dom.doc = doc;
  win = { document: doc, console, URL, queueMicrotask, setTimeout, setInterval, clearTimeout, clearInterval,
    requestAnimationFrame: (fn) => setTimeout(fn, 0), cancelAnimationFrame: clearTimeout,
    getComputedStyle: () => ({ getPropertyValue: () => "" }), location: { href: "" }, navigator: { userAgent: "node" },
    DOMParser: class { parseFromString(s) { const e = new El("#html"); e.raw = s; return { documentElement: e, body: e }; } },
    addEventListener: (t, fn) => { (dom.winHandlers[t] = dom.winHandlers[t] || []).push(fn); }, removeEventListener: () => {},
    acquireVsCodeApi: () => ({ postMessage: fromCard, getState: () => undefined, setState: () => {} }) };
  win.window = win; win.self = win; win.globalThis = win;
  vm.createContext(win);
  const loaded = [];
  for (const m of html.matchAll(/<script\b([^>]*)>/gi)) {
    const src = /\bsrc=(?:"([^"]+)"|'([^']+)')/.exec(m[1]);
    if (!src) continue;
    const file = resources.get(src[1] || src[2]);
    if (!file) { errors.push(`script ${src[1] || src[2]} was not made by asWebviewUri`); continue; }
    loaded.push(path.basename(file));
    try { vm.runInContext(fs.readFileSync(file, "utf8"), win, { filename: file }); } catch (e) { errors.push(String(e && e.stack || e)); }
  }
  return loaded;
}

let htmlValue = "";
let loadedScripts = [];
Object.defineProperty(webview, "html", { get: () => htmlValue, set: (v) => { htmlValue = v; setImmediate(() => { loadedScripts = buildPage(v); }); } });

const vscode = open({
  window: open({ registerWebviewViewProvider(_id, provider) { state.provider = provider; return disposable; },
    onDidChangeActiveTextEditor: event, onDidChangeVisibleTextEditors: event, onDidChangeWindowState: event,
    visibleTextEditors: [], activeTextEditor: undefined, state: { focused: true } }),
  workspace: open({ workspaceFolders: [{ uri: uriOf(project), name: "orchard", index: 0 }],
    onDidChangeTextDocument: event, onDidChangeWorkspaceFolders: event, onDidSaveTextDocument: event, onDidOpenTextDocument: event, onDidCloseTextDocument: event,
    textDocuments: [], createFileSystemWatcher: () => ({ onDidCreate: event, onDidChange: event, onDidDelete: event, dispose() {} }),
    getWorkspaceFolder: () => ({ uri: uriOf(project), name: "orchard", index: 0 }) }),
  commands: open({ registerCommand: () => disposable, executeCommand: async () => undefined }),
  Uri: { file: uriOf, joinPath: (base, ...parts) => uriOf(path.join(base.fsPath, ...parts)) },
  env: { appName: "Visual Studio Code" }, version: "1.100.0",
  extensions: open({ all: [], getExtension: () => undefined }),
  RelativePattern: class { constructor(base, pattern) { this.base = base; this.pattern = pattern; } },
  ViewColumn: { Active: -1, One: 1, Two: 2 },
});
const load = Module._load;
Module._load = function (request, ...rest) { return request === "vscode" ? vscode : load.call(this, request, ...rest); };

const cardUnits = () => dom.doc.body.all().filter((e) => e.dataset.id !== undefined);
const flat = () => cardUnits().map((c) => c.html()).join("\n");

(async () => {
  const ext = require(path.join(extDir, "extension.js"));
  await ext.activate({ subscriptions: [], extensionUri: uriOf(extDir), extensionPath: extDir,
    asAbsolutePath: (p) => path.join(extDir, p), globalState: { get: () => undefined, update: async () => {} },
    workspaceState: { get: () => undefined, update: async () => {} }, extension: { packageJSON: JSON.parse(fs.readFileSync(path.join(extDir, "package.json"), "utf8")) } });
  const view = { webview, visible: true, onDidDispose: event, onDidChangeVisibility: event, show() {} };
  await state.provider.resolveWebviewView(view, {}, { isCancellationRequested: false, onCancellationRequested: event });
  for (let i = 0; i < 100 && !(dom && cardUnits().length); i++) await sleep(20);
  await sleep(100);
  const iconContext = vm.createContext({});
  vm.runInContext(fs.readFileSync(path.join(extDir, "media", "icons.js"), "utf8"), iconContext);
  const out = { loaded: loadedScripts, html: htmlValue, errors, snapshots: {},
    icons: iconContext.COMPASS_ICONS ? Object.fromEntries(Object.entries(iconContext.COMPASS_ICONS)) : {},
    options: { enableScripts: webview.options.enableScripts, roots: (webview.options.localResourceRoots || []).map((u) => u.fsPath) } };
  out.snapshots.initial = flat();
  for (const step of scenario.steps || []) {
    if (step.message) fromCard(step.message);
    if (step.click) {
      const b = dom.doc.body.all().filter((e) => e.matchesSel(step.click.sel))[step.click.index || 0];
      if (b) b.dispatch("click"); else errors.push("no element for " + step.click.sel);
    }
    if (step.type) {
      const ta = dom.doc.body.all().filter((e) => e.tag === "textarea")[step.type.index || 0];
      if (ta) { ta.value = step.type.text; ta.dispatch("input"); ta.dispatch("change"); }
    }
    await sleep(150);
    out.snapshots[step.name] = flat();
  }
  out.errors = errors;
  out.verdictFiles = fs.readdirSync(review).filter((n) => n.includes(".verdict"));
  process.stdout.write(JSON.stringify(out));
  fs.rmSync(root, { recursive: true, force: true });
  process.exit(0);
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
"""

PROBE_SCENARIO = {
    "files": [".compass/a.md", ".compass/b.md", ".compass/c.md"],
    "steps": [
        {"name": "noted", "type": {"index": 0, "text": "a note on the first file"}},
        {"name": "approved", "click": {"sel": "button.row-approved", "index": 0}},
        {"name": "typed", "type": {"index": 1, "text": "change this"}},
        {"name": "changes", "click": {"sel": "button.row-changes", "index": 1}},
    ],
}


def run_card_probe():
    """Runs the real extension.js and the page scripts it serves against a stub editor and a small
    DOM, and returns what the probe printed: the scripts loaded in order, the page markup, the card's
    markup after each step and the icons `media/icons.js` defines."""
    with tempfile.TemporaryDirectory() as raw:
        script = Path(raw) / "card_probe.js"
        script.write_text(CARD_PROBE, encoding="utf-8")
        result = subprocess.run(["node", str(script), str(EXTENSION_DIR), json.dumps(PROBE_SCENARIO)],
                                capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise AssertionError(f"the card probe failed: {result.stderr[-3000:]}")
    return json.loads(result.stdout)


class ShippedIconFiles(unittest.TestCase):
    def find_vsix(self):
        packed = sorted(p for p in EXTENSION_DIR.glob("*.vsix"))
        self.assertTrue(packed, "no .vsix ships")
        return packed[-1]

    def test_the_package_steps_to_0_6_0_and_only_the_vsix_for_it_remains(self):
        """Adversarial where: the version in package.json stays at 0.5.0, or steps while the 0.5.0
        package stays in the folder (one package then ships whose name disagrees with the manifest
        inside it), or the new package is named for another version so `--install-extension` takes
        a package whose version the editor does not read."""
        package = json.loads((EXTENSION_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(package["version"], SHIPPED_VERSION)
        self.assertEqual(sorted(p.name for p in EXTENSION_DIR.glob("*.vsix")),
                         [f"{package['name']}-{SHIPPED_VERSION}.vsix"])
        with zipfile.ZipFile(self.find_vsix()) as archive:
            inside = json.loads(archive.read("extension/package.json").decode("utf-8"))
            manifest = archive.read("extension.vsixmanifest").decode("utf-8")
        self.assertEqual(inside["version"], SHIPPED_VERSION)
        self.assertIn(f'Version="{SHIPPED_VERSION}"', manifest)

    def test_the_vsix_carries_every_loose_file_the_add_on_needs_byte_for_byte(self):
        """Adversarial where: the package was packed before the icon build or the last card edit, so
        `media/icons.js`, `media/icon.svg`, the licence file or `media/card.css` is missing from it
        or differs from the loose copy, and the installed card runs without its icons or ships
        Lucide drawings without the licence that must travel with them."""
        required = ("package.json", "extension.js", "media/card.js", "media/card.css",
                    "media/icon.svg", "media/icons.js", "LICENSE-lucide.txt")
        with zipfile.ZipFile(self.find_vsix()) as archive:
            names = set(archive.namelist())
            for member in required:
                with self.subTest(member=member):
                    self.assertIn(f"extension/{member}", names)
                    self.assertEqual(archive.read(f"extension/{member}").replace(b"\r\n", b"\n"),
                                     read_lf(EXTENSION_DIR / member))
            for name in sorted(names):
                if not name.startswith("extension/") or name.endswith("/"):
                    continue
                with self.subTest(packed=name):
                    loose = EXTENSION_DIR / name[len("extension/"):]
                    self.assertTrue(loose.is_file(), f"{name} has no loose source")
                    self.assertEqual(archive.read(name).replace(b"\r\n", b"\n"), read_lf(loose))

    def test_the_licence_beside_the_extension_is_lucides_licence_unchanged(self):
        """Adversarial where: the add-on ships Lucide drawings without Lucide's licence, or with a
        shortened or reworded copy, so the notice the ISC and MIT texts require does not travel
        with the add-on."""
        shipped = EXTENSION_DIR / "LICENSE-lucide.txt"
        self.assertTrue(shipped.is_file(), "LICENSE-lucide.txt is missing beside package.json")
        self.assertEqual(read_lf(shipped), read_lf(CLI_ICONS_DIR / "LICENSE-lucide.txt"))

    def test_the_side_bar_icon_is_the_built_review_icon(self):
        """Adversarial where: the side bar keeps a hand-drawn check in a circle (a 1.6 line) beside
        the card's built drawing, so the two add-ons show two drawings of one meaning, or
        `media/icon.svg` falls behind the icon folder after a drawing changes."""
        sys.path.insert(0, str(CLI))
        import iconlib

        built = iconlib.build_outputs()[MEDIA_DIR / "icon.svg"]
        self.assertEqual(read_lf(MEDIA_DIR / "icon.svg"), built.replace(b"\r\n", b"\n"))
        package = json.loads((EXTENSION_DIR / "package.json").read_text(encoding="utf-8"))
        icons = [container["icon"] for container in package["contributes"]["viewsContainers"]["activitybar"]]
        self.assertEqual(icons, ["media/icon.svg"])

    def test_every_packed_file_type_has_a_declared_content_type(self):
        """Adversarial where: the licence is a `.txt` file and the archive's content-type list names
        no `.txt` default, so a packed part has no declared type and a strict reader of the
        package refuses or drops it."""
        with zipfile.ZipFile(self.find_vsix()) as archive:
            declared = {name.lstrip(".") for name in re.findall(
                r'<Default Extension="([^"]+)"', archive.read("[Content_Types].xml").decode("utf-8"))}
            extensions = {Path(name).suffix.lstrip(".").lower() for name in archive.namelist()
                          if name.startswith("extension/") and not name.endswith("/")}
        self.assertEqual(sorted(extensions - {e.lower() for e in declared}), [])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CardIcons(unittest.TestCase):
    """The real extension and its page scripts, run against a stub editor and a small DOM with a
    three-file review: a note typed on the first file, the first file approved, a note typed on the
    second file, the second file sent as needs changes, the third file left open."""

    @classmethod
    def setUpClass(cls):
        cls.probe = run_card_probe()

    def read_card(self, step):
        return parse_markup(self.probe["snapshots"][step])

    def find_row(self, step, index):
        rows = [node for node in self.read_card(step).walk() if "row" in node.attrs.get("class", "").split()]
        self.assertGreater(len(rows), index, f"no row {index} after {step}")
        return rows[index]

    def test_the_page_loads_icons_js_before_card_js_under_the_nonce_policy(self):
        """Adversarial where: `media/icons.js` is not loaded, loaded after `card.js` (the card reads
        a global that is not there yet), loaded without the nonce the policy requires (the editor
        blocks it silently), or served from outside `localResourceRoots`, so the card draws no
        icons while its own tests stay green."""
        html = self.probe["html"]
        self.assertEqual(self.probe["errors"], [])
        loaded = self.probe["loaded"]
        self.assertIn("icons.js", loaded)
        self.assertIn("card.js", loaded)
        self.assertLess(loaded.index("icons.js"), loaded.index("card.js"))
        meta = next(m for m in re.findall(r"<meta\b[^>]*>", html) if "Content-Security-Policy" in m)
        policy = re.search(r'content="([^"]*)"', meta).group(1)
        script_src = re.search(r"(?:^|;)\s*script-src([^;]*)", policy).group(1)
        self.assertNotRegex(script_src, r"unsafe-inline|unsafe-eval|\*")
        for attrs in re.findall(r"<script\b([^>]*)>", html):
            with self.subTest(script=re.search(r'src="([^"]+)"', attrs).group(1)[-40:]):
                nonce = re.search(r'\bnonce="([^"]+)"', attrs)
                self.assertIsNotNone(nonce, "a script tag carries no nonce")
                self.assertIn(f"'nonce-{nonce.group(1)}'", script_src.split())
        roots = [Path(root).resolve() for root in self.probe["options"]["roots"]]
        for name in ("icons.js", "card.js"):
            with self.subTest(root_holds=name):
                self.assertTrue(any(root in (MEDIA_DIR / name).resolve().parents for root in roots), roots)

    def test_the_card_shows_each_icon_beside_its_word_for_a_sent_verdict_and_a_note_count(self):
        """Adversarial where: the sent mark and the note count stay words alone, the icon sits in the
        row but apart from its word, the icon is another meaning's drawing (circle-check for
        approved), or the sent mark of a needs-changes row reads `changes` instead of the
        meaning's word."""
        icons = self.probe["icons"]
        approved_word, approved_icon = read_meaning("approved")
        changes_word, changes_icon = read_meaning("needs-changes")
        _note_word, note_icon = read_meaning("note")
        rows = [
            ("sent approved", "approved", 0, approved_word, approved_icon),
            ("sent needs changes", "changes", 1, changes_word, changes_icon),
            ("note count of one", "noted", 0, "1 note", note_icon),
        ]
        for name, step, index, word, icon in rows:
            with self.subTest(case=name):
                wanted = parse_markup(icons[icon]).shapes()
                self.assertTrue(wanted, f"{icon} has no shapes in icons.js")
                row = self.find_row(step, index)
                units = find_units(row, word, wanted)
                self.assertTrue(units, f"no element of row {index} holds the word {word!r} and the drawing of {icon}")
                unit = units[0]
                self.assertIsNot(unit, row, f"the word {word!r} and its icon share only the whole row")
                self.assertLessEqual(len(unit.text()), UNIT_TEXT_LIMIT, unit.text())
                for other, markup in icons.items():
                    other_shapes = parse_markup(markup).shapes()
                    if other == icon or other_shapes <= wanted:
                        continue
                    self.assertFalse(other_shapes <= unit.shapes(), f"{word!r} also carries the drawing of {other}")

    def test_an_icon_beside_its_word_is_hidden_from_screen_readers(self):
        """Adversarial where: the icon is announced as well as the word (or announced alone as
        an unnamed graphic), so a screen reader says the meaning twice."""
        icons = self.probe["icons"]
        rows = [("approved", 0, read_meaning("approved")), ("changes", 1, read_meaning("needs-changes"))]
        for step, index, (word, icon) in rows:
            with self.subTest(word=word):
                wanted = parse_markup(icons[icon]).shapes()
                units = find_units(self.find_row(step, index), word, wanted)
                self.assertTrue(units, f"no icon beside {word!r}")
                unit = units[0]
                svgs = [node for node in unit.walk() if node.tag == "svg"]
                self.assertTrue(svgs, "the icon is not an svg element")
                for svg in svgs:
                    hidden = [node for node in [svg, *svg.ancestors()]
                              if node.attrs.get("aria-hidden") == "true"]
                    self.assertTrue(hidden, "no aria-hidden=\"true\" on the icon or its wrapper")

    def test_icons_are_inline_and_take_the_theme_icon_colour(self):
        """Adversarial where: an icon is loaded as an `<img>` of a file (invisible on a dark
        high-contrast theme), carries a fixed colour, or the card's stylesheet never gives it the
        theme's icon colour, so the high-contrast themes cannot recolour it."""
        for step in ("approved", "changes"):
            with self.subTest(step=step):
                card = self.read_card(step)
                self.assertEqual([n for n in card.walk() if n.tag == "img"], [])
                drawn = [n for n in card.walk() if n.tag == "svg"]
                self.assertTrue(drawn, "the card draws no inline svg icon")
                for svg in drawn:
                    self.assertIn(svg.attrs.get("stroke", "currentColor"), ("currentColor", "inherit"))
                    style = svg.attrs.get("style", "")
                    self.assertNotRegex(style, r"#[0-9a-fA-F]{3,8}|rgb|hsl")
        css = (MEDIA_DIR / "card.css").read_text(encoding="utf-8")
        self.assertIn("--vscode-icon-foreground", css)



# ---- the VS Code icons: a damaged icon file, a hostile one, the page
# policy, colour, reading order, the counts, and the package as a whole ----

ALLOWED_ICON_TAGS = {"svg", *SHAPE_TAGS}
ALLOWED_ROOT_ATTRIBUTES = {"xmlns", "width", "height", "viewBox", "viewbox", "fill", "stroke", "stroke-width",
                           "stroke-linecap", "stroke-linejoin", "aria-hidden", "focusable", "class"}
ALLOWED_SHAPE_ATTRIBUTES = {*GEOMETRY_ATTRIBUTES, "fill", "stroke", "stroke-width", "stroke-linecap",
                            "stroke-linejoin"}
PAINT_WORDS = {"currentColor", "none"}
TABBABLE_TAGS = ("button", "a", "textarea", "input", "select")
PACKED_NAMES = ("package.json", "extension.js", "media/card.js", "media/card.css", "media/icon.svg",
                "media/icons.js", "LICENSE-lucide.txt")
FIXED_STAMP = (2020, 1, 1, 0, 0, 0)

COUNT_SCENARIO = {
    "files": [".compass/a.md", ".compass/b.md", ".compass/c.md"],
    "steps": [
        {"name": "one_note", "type": {"index": 0, "text": "first note"}},
        {"name": "two_notes", "type": {"index": 1, "text": "second note"}},
        {"name": "note_cleared", "type": {"index": 0, "text": ""}},
        {"name": "note_again", "type": {"index": 0, "text": "again"}},
        {"name": "approved", "click": {"sel": "button.row-approved", "index": 0}},
        {"name": "changes", "click": {"sel": "button.row-changes", "index": 1}},
    ],
}


def run_probe_with_icons(icons_source, scenario=None):
    """Runs the card probe against a copy of the extension whose `media/icons.js` is `icons_source`,
    and returns what the probe printed; `icons_source=None` leaves the shipped icon file as it is."""
    with tempfile.TemporaryDirectory() as raw:
        folder = Path(raw) / "compass-review"
        shutil.copytree(EXTENSION_DIR, folder, ignore=shutil.ignore_patterns("*.vsix"))
        if icons_source is not None:
            (folder / "media" / "icons.js").write_text(icons_source, encoding="utf-8")
        script = Path(raw) / "card_probe.js"
        script.write_text(CARD_PROBE, encoding="utf-8")
        result = subprocess.run(["node", str(script), str(folder), json.dumps(scenario or COUNT_SCENARIO)],
                                capture_output=True, text=True, timeout=120)
    if result.returncode != 0:
        raise AssertionError(f"the card probe failed: {result.stderr[-3000:]}")
    return json.loads(result.stdout)


def icons_source_for(table):
    return "globalThis.COMPASS_ICONS = Object.freeze(%s);\n" % json.dumps(table)


def rows_of(probe, step):
    root = parse_markup(probe["snapshots"][step])
    return [node for node in root.walk() if "row" in node.attrs.get("class", "").split()]


def part_of(row, cls):
    found = [node for node in row.walk() if cls in node.attrs.get("class", "").split()]
    assert found, f"row has no {cls}"
    return found[0]


def drawings_in(node):
    return [n for n in node.walk() if n.tag == "svg"]


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CardWithDamagedIcons(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.real = run_probe_with_icons(None)["icons"]

    def test_every_word_shows_and_nothing_throws_when_the_icon_table_is_absent_empty_or_one_short(self):
        """Adversarial where: `window.COMPASS_ICONS` is absent (icons.js empty, blocked or failed to
        load), `null`, an empty table, lacks just the approved icon, or holds a non-string entry, and the card throws on the
        missing entry, drops the word with the icon, or loses the other rows' icons because one was
        missing."""
        without_thumbs = {k: v for k, v in self.real.items() if k != "compass-thumbs-up"}
        cases = [
            ("icons.js is empty", "", 0, 0),
            ("table is null", "globalThis.COMPASS_ICONS = null;\n", 0, 0),
            ("table is empty", icons_source_for({}), 0, 0),
            ("the approved icon is missing", icons_source_for(without_thumbs), 1, 2),
            ("the approved entry is not a string", icons_source_for({**self.real, "compass-thumbs-up": 5}), 1, 2),
        ]
        for name, source, row0_drawings, row1_drawings in cases:
            with self.subTest(case=name):
                probe = run_probe_with_icons(source)
                self.assertEqual(probe["errors"], [])
                rows = rows_of(probe, "changes")
                self.assertEqual(len(rows), 3)
                self.assertEqual(part_of(rows[0], "row-count").text(), "1 note")
                self.assertEqual(part_of(rows[0], "row-sent").text(), "sent: approved")
                self.assertEqual(part_of(rows[1], "row-count").text(), "1 note")
                self.assertEqual(part_of(rows[1], "row-sent").text(), "sent: needs changes")
                self.assertEqual(part_of(rows[2], "row-count").text(), "no note")
                self.assertEqual(part_of(rows[2], "row-sent").text(), "")
                self.assertEqual(len(drawings_in(rows[0])), row0_drawings)
                self.assertEqual(len(drawings_in(rows[1])), row1_drawings)

    def test_a_hostile_icon_entry_builds_only_the_shapes_and_attributes_the_template_allows(self):
        """Adversarial where: icons.js holds an entry with a `script` element, event-handler
        attributes (`onload`), a `href`, a `style`, a `tabindex`, a fixed colour, an `a`, an `image`
        and a `foreignObject`, and card.js builds each of them into the page because it makes one
        element per tag and copies every attribute, so the entry reaches the DOM as live markup."""
        hostile = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" viewBox="0 0 24 24" fill="none" '
            'stroke="currentColor" onload="evil(1)" style="color:#f00" href="javascript:evil(2)" tabindex="0">'
            '<script>evil(3)</script>'
            '<path d="M0 0h4" onclick="evil(4)" href="https://evil.test/x" style="stroke:#f00" fill="red" stroke="#00ff00"/>'
            '<foreignObject><iframe src="https://evil.test"></iframe></foreignObject>'
            '<image href="https://evil.test/p.png"/>'
            '<a href="javascript:evil(5)"><circle cx="1" cy="1" r="1" onmouseover="evil(6)"/></a></svg>')
        table = {**self.real, "compass-thumbs-up": hostile, "compass-message-square": hostile,
                 "compass-pencil-line": hostile}
        probe = run_probe_with_icons(icons_source_for(table))
        self.assertEqual(probe["errors"], [])
        problems = []
        for step in ("approved", "changes"):
            rows = rows_of(probe, step)
            self.assertEqual(part_of(rows[0], "row-sent").text(), "sent: approved", "the word must survive")
            for root in (n for row in rows for n in drawings_in(row)):
                for node in root.walk():
                    if node.tag not in ALLOWED_ICON_TAGS:
                        problems.append(f"{step}: element <{node.tag}> was built")
                        continue
                    allowed = ALLOWED_ROOT_ATTRIBUTES if node.tag == "svg" else ALLOWED_SHAPE_ATTRIBUTES
                    for name, value in node.attrs.items():
                        if name not in allowed:
                            problems.append(f"{step}: <{node.tag}> carries {name}={value!r}")
                        elif name in ("fill", "stroke") and value not in PAINT_WORDS:
                            problems.append(f"{step}: <{node.tag}> paints {name}={value!r}")
        self.assertEqual(sorted(set(problems)), [])

    def test_every_icon_beside_a_word_is_hidden_and_adds_no_tab_stop(self):
        """Adversarial where: an icon is announced by a screen reader, can take keyboard focus
        (`tabindex`, `focusable="true"`, a link or button around it), or its presence changes which
        elements of the card are tab stops compared with the same card drawn without icons."""
        with_icons = run_probe_with_icons(None)
        without_icons = run_probe_with_icons("")
        for step in ("one_note", "two_notes", "note_again", "approved", "changes"):
            rows = rows_of(with_icons, step)
            for row in rows:
                for svg in drawings_in(row):
                    with self.subTest(step=step, where="icon"):
                        self.assertEqual(svg.attrs.get("aria-hidden"), "true")
                        self.assertNotIn("tabindex", svg.attrs)
                        self.assertNotEqual(svg.attrs.get("focusable"), "true")
                        self.assertTrue(re.search(r"[A-Za-z]{3}", svg.parent.text()),
                                        "an icon stands without its word")
                        self.assertNotIn(svg.parent.tag, TABBABLE_TAGS)
            def stops(probe):
                card = parse_markup(probe["snapshots"][step])
                tags = sorted(n.tag for n in card.walk() if n.tag in TABBABLE_TAGS)
                return tags, sum(1 for n in card.walk() if "tabindex" in n.attrs)
            with self.subTest(step=step, where="tab stops"):
                self.assertEqual(stops(with_icons), stops(without_icons))

    def test_a_note_count_and_a_sent_mark_follow_the_rows_state_through_every_redraw(self):
        """Adversarial where: the icon of a note stays after the note is cleared, a row collects a
        second icon each time the card is redrawn, an unsent row shows a sent mark, or the sent mark
        of a needs-changes row carries the approved row's drawing."""
        probe = run_probe_with_icons(None)
        icons = probe["icons"]
        note = parse_markup(icons[read_meaning("note")[1]]).shapes()
        approved = parse_markup(icons[read_meaning("approved")[1]]).shapes()
        changes = parse_markup(icons[read_meaning("needs-changes")[1]]).shapes()
        self.assertNotEqual(approved, changes)
        expectations = [
            ("initial", [("no note", None, "", None)] * 3),
            ("one_note", [("1 note", note, "", None), ("no note", None, "", None), ("no note", None, "", None)]),
            ("two_notes", [("1 note", note, "", None), ("1 note", note, "", None), ("no note", None, "", None)]),
            ("note_cleared", [("no note", None, "", None), ("1 note", note, "", None), ("no note", None, "", None)]),
            ("note_again", [("1 note", note, "", None), ("1 note", note, "", None), ("no note", None, "", None)]),
            ("approved", [("1 note", note, "sent: approved", approved), ("1 note", note, "", None),
                          ("no note", None, "", None)]),
            ("changes", [("1 note", note, "sent: approved", approved),
                         ("1 note", note, "sent: needs changes", changes), ("no note", None, "", None)]),
        ]
        for step, wanted_rows in expectations:
            rows = rows_of(probe, step)
            self.assertEqual(len(rows), 3, step)
            for index, (count_word, count_shapes, sent_word, sent_shapes) in enumerate(wanted_rows):
                with self.subTest(step=step, row=index):
                    count, sent = part_of(rows[index], "row-count"), part_of(rows[index], "row-sent")
                    self.assertEqual(count.text(), count_word)
                    self.assertEqual(sent.text(), sent_word)
                    self.assertEqual(len(drawings_in(count)), 0 if count_shapes is None else 1)
                    self.assertEqual(len(drawings_in(sent)), 0 if sent_shapes is None else 1)
                    if count_shapes is not None:
                        self.assertEqual(count.shapes(), count_shapes)
                    if sent_shapes is not None:
                        self.assertEqual(sent.shapes(), sent_shapes)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class PagePolicyAndColour(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.probe = run_card_probe()

    def test_the_page_policy_forbids_inline_script_and_remote_sources_and_every_script_is_a_nonced_local_file(self):
        """Adversarial where: adding the icon script loosened the policy (`unsafe-inline`, a remote
        or `data:` source, a wildcard), a script tag was added inline or without the nonce the
        policy holds, or a page element carries an event-handler attribute."""
        html = self.probe["html"]
        meta = next(m for m in re.findall(r"<meta\b[^>]*>", html) if "Content-Security-Policy" in m)
        policy = re.search(r'content="([^"]*)"', meta).group(1)
        directives = {d.split()[0]: d.split()[1:] for d in policy.split(";") if d.strip()}
        self.assertEqual(directives["default-src"], ["'none'"])
        self.assertEqual(len(directives["script-src"]), 1)
        nonce = re.fullmatch(r"'nonce-([^']+)'", directives["script-src"][0]).group(1)
        for token in re.findall(r"\S+", policy):
            self.assertNotRegex(token, r"(?i)unsafe-|^\*$|^https?:|^wss?:|^data:|^blob:|^ftp:")
        self.assertNotIn("unsafe-", (EXTENSION_DIR / "extension.js").read_text(encoding="utf-8"))
        scripts = re.findall(r"<script\b([^>]*)>(.*?)</script>", html, re.S)
        self.assertEqual(len(scripts), 2)
        for attrs, body in scripts:
            self.assertEqual(body.strip(), "", "an inline script body")
            self.assertEqual(re.findall(r'\bnonce="([^"]+)"', attrs), [nonce])
            self.assertRegex(re.search(r'\bsrc="([^"]+)"', attrs).group(1), r"^webview-resource://")
        self.assertNotRegex(html, r"(?i)\son[a-z]+\s*=|javascript:|<script[^>]*\bsrc=\"https?:")

    def test_no_icon_has_a_fixed_colour_and_the_icon_colour_variable_has_a_fallback(self):
        """Adversarial where: an icon in icons.js paints a fixed colour (`#fff`, `rgb(...)`, a named
        colour, a `style`), which the high-contrast themes cannot recolour, or the stylesheet reads
        `--vscode-icon-foreground` with no fallback so a host that does not define it leaves the
        icon without a colour of the theme's choosing."""
        for name, markup in sorted(self.probe["icons"].items()):
            with self.subTest(icon=name):
                self.assertNotRegex(markup, r"#[0-9a-fA-F]{3,8}\b|rgba?\(|hsla?\(|\bstyle=")
                for attr, value in re.findall(r'\b(fill|stroke|color|stop-color)="([^"]*)"', markup):
                    self.assertIn(value, PAINT_WORDS, f"{name} paints {attr}={value}")
        css = (MEDIA_DIR / "card.css").read_text(encoding="utf-8")
        blocks = re.findall(r"(?m)^([^{}\n]*\.icon[^{}\n]*)\{([^}]*)\}", css)
        self.assertTrue(blocks, "card.css styles no .icon")
        colours = [value for _sel, body in blocks for value in re.findall(r"(?<![-\w])color\s*:\s*([^;]+);", body)]
        self.assertTrue(colours, "no .icon rule sets a colour")
        for value in colours:
            self.assertNotRegex(value, r"#[0-9a-fA-F]{3,8}\b|rgb|hsl")
            self.assertRegex(value, r"var\(\s*--vscode-icon-foreground\s*,\s*[^)\s]+")


def archive_members(path):
    with zipfile.ZipFile(path) as archive:
        return {info.filename: (archive.read(info.filename), info.date_time) for info in archive.infolist()}


class ShippedPackageAsAWhole(unittest.TestCase):
    def shipped(self):
        packed = sorted(EXTENSION_DIR.glob("*.vsix"))
        self.assertEqual(len(packed), 1, [p.name for p in packed])
        return packed[0]

    def test_the_package_holds_exactly_the_listed_files_with_no_stray_or_machine_specific_content(self):
        """Adversarial where: the archive carries a test file, a source map, a directory entry, a
        backslash or absolute member name, a variable timestamp, or text that names an absolute path,
        the repository checkout or the packer's home folder."""
        members = archive_members(self.shipped())
        expected = {"[Content_Types].xml", "extension.vsixmanifest", *(f"extension/{n}" for n in PACKED_NAMES)}
        self.assertEqual(sorted(members), sorted(expected))
        home = os.path.expanduser("~")
        for name, (data, stamp) in members.items():
            with self.subTest(member=name):
                self.assertNotRegex(name, r"\\|^/|\.\.|\.map$|(?i:test)")
                self.assertEqual(stamp, FIXED_STAMP)
                text = data.decode("utf-8")
                for needle in (str(PLUGIN.parent), str(PLUGIN.parent).replace("\\", "/"), home, home.replace("\\", "/")):
                    self.assertNotIn(needle, text)
                self.assertNotRegex(text, r"(?<![A-Za-z0-9])[A-Za-z]:[\\/](?!/)|/Users/|/home/|\\Users\\")

    def test_packing_the_same_sources_gives_the_same_bytes_whatever_the_clock_folder_or_line_endings(self):
        """Adversarial where: the archive depends on file modification times, the folder it was packed
        from, or CRLF line endings of a Windows checkout, so two packs of one source differ and the
        committed package is not the one the sources produce."""
        builder = VSCODE_DIR / "build_vsix.py"

        def pack(folder_name, mtime, crlf):
            with tempfile.TemporaryDirectory() as raw:
                folder = Path(raw) / folder_name
                shutil.copytree(EXTENSION_DIR, folder)
                for name in PACKED_NAMES:
                    file = folder / name
                    if crlf:
                        file.write_bytes(file.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
                    os.utime(file, (mtime, mtime))
                result = subprocess.run([sys.executable, str(builder), str(folder)], capture_output=True,
                                        text=True, cwd=raw, timeout=120)
                self.assertEqual(result.returncode, 0, result.stderr)
                made = sorted(folder.glob("*.vsix"))
                self.assertEqual([p.name for p in made], [self.shipped().name])
                return made[0].read_bytes(), archive_members(made[0])

        first, first_members = pack("one", 946684800, False)
        second, _ = pack("another-folder-name", 1893456000, False)
        crlf, _ = pack("crlf", 1500000000, True)
        self.assertEqual(first, second)
        self.assertEqual(first, crlf)
        self.assertEqual(first_members, archive_members(self.shipped()))

    def test_the_installer_finds_the_package_by_its_new_name_and_no_other_file_still_names_the_old_one(self):
        """Adversarial where: `shipped_vsix` still resolves a 0.5.0 package or none, the version the
        installer compares against the editor's listing is not the packed one, or a test, doc or
        skill still names the 0.5.0 package by its file name."""
        module = importlib.import_module("review_surfaces.vscode")
        package = json.loads((EXTENSION_DIR / "package.json").read_text(encoding="utf-8"))
        self.assertEqual(module.shipped_vsix().name, f"{package['name']}-{package['version']}.vsix")
        self.assertEqual(module.shipped_vsix().name, "compass-review-0.6.0.vsix")
        self.assertEqual(module.extension_version(), "0.6.0")
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            shutil.copytree(EXTENSION_DIR, root / "vscode" / "compass-review")
            self.assertEqual(module.shipped_vsix(root).name, "compass-review-0.6.0.vsix")
            self.assertEqual(module.extension_version(root), "0.6.0")
        tracked = subprocess.run(["git", "ls-files", "plugin", "README.md", "docs"], cwd=PLUGIN.parent,
                                 capture_output=True, text=True).stdout.split()
        old_package = "compass-review-0." + "5.0"
        stale = []
        for name in tracked:
            path = PLUGIN.parent / name
            if path.suffix in (".vsix", ".png", ".gif", ".ico") or not path.is_file():
                continue
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if old_package in line:
                    stale.append(f"{name}:{number}: {line.strip()[:100]}")
                elif "0." + "5.0" in line and "tests" not in Path(name).parts and re.search(r"(?i)vsix|vscode|vs code|extension", line):
                    stale.append(f"{name}:{number}: {line.strip()[:100]}")
        self.assertEqual(stale, [])

    def test_icons_build_check_still_agrees_with_the_shipped_outputs(self):
        """Adversarial where: the shipped `media/icons.js`, `media/icon.svg` or the card's licence
        file drifted from what `compass icons build` makes from the icon folder."""
        result = subprocess.run([sys.executable, str(CLI / "compass"), "icons", "build", "--check"],
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
