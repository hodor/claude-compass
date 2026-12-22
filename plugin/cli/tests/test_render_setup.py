"""Tests for `compassapi.render` tool setup: Manim and a per-user LaTeX live
in the Compass system folder, never in a project, the vault or the system
Python.

Contract pinned here:

- the tool folder is `tools/` inside the Compass system folder
  (`COMPASS_HOME`, else `~/.compass`);
- `setup_manim` makes a Python environment at `tools/venvs/render`: with `uv`
  on PATH it calls `uv venv --python ">=3.11"` and `uv pip install --python
  <interpreter>`; without it, `-m venv` and the environment's own pip; it never
  runs `sys.executable -m pip`; it refuses a Python older than 3.11 by naming
  3.11; a second run that finds the pinned version installed installs nothing;
- `setup_latex` uses `latex` and `dvisvgm` from PATH when both are there;
  otherwise it downloads the platform's TinyTeX release archive, unpacks it
  under `tools/tinytex`, runs no install script, leaves `%APPDATA%\\TinyTeX`
  alone, and adds packages with that TinyTeX's own `tlmgr`; a Compass system
  folder whose path holds a space is refused, naming `COMPASS_HOME`;
- `dry_run=True` lists each download, folder and command and changes nothing;
- `run(..., tool="manim")` resolves the command against the environment's
  folder, puts TinyTeX's `bin` folder on PATH when present and sets
  `VIRTUAL_ENV`;
- a recorded Manim traceback for a `MathTex` scene with no LaTeX gets the LaTeX
  cause.

Every stand-in replaces the process runner, the downloader and the `which`
lookup; no test downloads, installs or starts a real tool. The Compass system
folder is a folder under `tmp_path`.
"""

import io
import os
import sys
import tarfile
from pathlib import Path

import pytest

CLI_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(CLI_DIR))

import renderlib  # noqa: E402
from compassapi import render  # noqa: E402

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "render"
MANIM_PIN = f"manim=={renderlib.MANIM_VERSION}"
ON_WINDOWS = sys.platform == "win32"
ENV_INTERPRETER = "Scripts/python.exe" if ON_WINDOWS else "bin/python"
SYSTEM = "Windows" if ON_WINDOWS else "Linux"


@pytest.fixture
def home(tmp_path, monkeypatch):
    """An empty Compass system folder."""
    folder = tmp_path / "compass-home"
    folder.mkdir()
    monkeypatch.setenv("COMPASS_HOME", str(folder))
    return folder


def list_tree(folder):
    return sorted(str(path.relative_to(folder)) for path in Path(folder).rglob("*"))


def make_finder(**found):
    """A `which` stand-in: names in `found` resolve to their path, others to None."""
    return lambda name, path=None: found.get(name)


class StandIn:
    """A stand-in process runner. It records every call as `(argv, env)`,
    answers a Python version probe from `versions`, answers the environment's
    package probe from `installed`, makes the interpreter for a `venv` call and
    the TinyTeX tree for an unpack call, and succeeds on anything else."""

    def __init__(self, home, versions=None, installed=None, system=SYSTEM):
        self.home = Path(home)
        self.versions = versions or {}
        self.installed = installed
        self.system = system
        self.calls = []
        self.envs = []
        self.tex_packages = set()
        self.refuse_installs = False

    def __call__(self, argv, timeout, env=None):
        argv = list(argv)
        self.calls.append(argv)
        self.envs.append(env)
        if len(argv) > 2 and argv[1] == "install" and not self.refuse_installs:
            self.tex_packages.update(argv[2:])
        if len(argv) > 2 and argv[1] == "info":
            blocks = [f"package:     {name}\ninstalled:   {'Yes' if name in self.tex_packages else 'No'}\n"
                      for name in argv[2:]]
            return renderlib.ProcessResult(0, "\n".join(blocks))
        if "-c" in argv and argv[0] in self.versions:
            return renderlib.ProcessResult(0, self.versions[argv[0]] + "\n")
        if "-c" in argv and argv[0].replace("\\", "/").endswith(ENV_INTERPRETER):
            if self.installed is None:
                return renderlib.ProcessResult(1, "importlib.metadata.PackageNotFoundError: manim\n")
            return renderlib.ProcessResult(0, self.installed + "\n")
        if "venv" in argv:
            target = Path(argv[-1])
            interpreter = target / ENV_INTERPRETER
            interpreter.parent.mkdir(parents=True, exist_ok=True)
            interpreter.write_bytes(b"")
        if argv[0].endswith(".exe") and "-y" in argv and any(a.startswith("-o") for a in argv):
            out = next(a[2:] for a in argv if a.startswith("-o"))
            lay_down_tinytex(Path(out), "Windows")
        return renderlib.ProcessResult(0, "")

    def list_commands(self):
        return [" ".join(call) for call in self.calls]


def lay_down_tinytex(target, system):
    """The folder an unpacked TinyTeX archive leaves under `target`."""
    root, bindir, tlmgr = renderlib.TINYTEX_LAYOUT[system]
    path = Path(target) / root / bindir / tlmgr
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("stand-in", encoding="utf-8")


class Downloader:
    """A stand-in downloader: writes a tiny archive for the platform to the
    destination and records the address."""

    def __init__(self, system=SYSTEM):
        self.system = system
        self.urls = []

    def __call__(self, url, dest):
        self.urls.append(url)
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if self.system == "Windows":
            dest.write_bytes(b"MZ stand-in self-extracting archive")
            return
        root, bindir, tlmgr = renderlib.TINYTEX_LAYOUT[self.system]
        data = b"#!/bin/sh\n"
        with tarfile.open(dest, "w:xz") as archive:
            info = tarfile.TarInfo(f"{root}/{bindir}/{tlmgr}")
            info.size = len(data)
            info.mode = 0o755
            archive.addfile(info, io.BytesIO(data))


def setup_manim(home, dry_run=False, which=None, pythons=None, **kwargs):
    runner = kwargs.pop("runner", None) or StandIn(home, **kwargs)
    result = render.setup_manim(
        dry_run=dry_run, runner=runner, which=which or make_finder(), pythons=pythons or ["py311"])
    return runner, result


def setup_latex(home, system=SYSTEM, add=None, dry_run=False, which=None, downloader=None):
    runner = StandIn(home, system=system)
    downloader = downloader or Downloader(system)
    result = render.setup_latex(
        add=add, dry_run=dry_run, runner=runner, which=which or make_finder(),
        download=downloader, system=system, machine="x86_64")
    return runner, downloader, result


def test_the_tool_folder_is_tools_inside_the_compass_system_folder(home):
    assert render.find_tool_folder() == home / "tools"


def test_the_tool_folder_defaults_to_dot_compass_in_the_user_folder(monkeypatch):
    monkeypatch.delenv("COMPASS_HOME", raising=False)
    assert render.find_tool_folder() == Path.home() / ".compass" / "tools"


def test_looking_up_the_tool_folder_creates_nothing(home):
    render.find_tool_folder()
    assert list_tree(home) == []


@pytest.mark.parametrize("system, expected", [("Windows", "Scripts/python.exe"), ("Linux", "bin/python"), ("Darwin", "bin/python")])
def test_the_interpreter_path_follows_the_platform(system, expected):
    assert renderlib.find_venv_interpreter(Path("env"), system) == Path("env") / expected


def test_uv_makes_the_environment_and_installs_into_its_interpreter(home):
    runner, result = setup_manim(home, which=make_finder(uv="uv-path"))
    commands = runner.list_commands()
    venv = home / "tools" / "venvs" / "render"
    assert any(c.startswith("uv-path venv --python >=3.11") and c.endswith(str(venv)) for c in commands)
    install = [c for c in commands if " pip install " in c]
    assert len(install) == 1
    assert install[0].startswith("uv-path pip install --python ")
    assert install[0].replace("\\", "/").endswith(f"{ENV_INTERPRETER} {MANIM_PIN}")
    assert result.changed


def test_uv_venv_call_keeps_the_python_requirement_as_one_argument(home):
    runner, _ = setup_manim(home, which=make_finder(uv="uv-path"))
    call = next(c for c in runner.calls if c[:2] == ["uv-path", "venv"])
    assert call[call.index("--python") + 1] == ">=3.11"


def test_without_uv_it_uses_venv_and_the_environments_own_pip(home):
    runner, _ = setup_manim(home, versions={"py311": "3.11"})
    commands = runner.list_commands()
    venv = home / "tools" / "venvs" / "render"
    assert any(c == f"py311 -m venv {venv}" for c in commands)
    install = [c for c in commands if " -m pip " in c]
    assert len(install) == 1
    assert install[0].replace("\\", "/").endswith(f"{ENV_INTERPRETER} -m pip install {MANIM_PIN}")


def test_no_call_runs_pip_with_the_running_interpreter(home):
    for which in (make_finder(), make_finder(uv="uv-path")):
        runner, _ = setup_manim(home, which=which, versions={"py311": "3.11"})
        for call in runner.calls:
            assert not (call[0] == sys.executable and "pip" in call)


def test_a_python_older_than_3_11_is_refused_naming_3_11(home):
    with pytest.raises(render.SetupError) as raised:
        setup_manim(home, versions={"py311": "3.10"})
    assert "3.11" in str(raised.value)
    assert "3.10" in str(raised.value)


def test_a_machine_with_no_usable_python_is_refused_naming_3_11(home):
    with pytest.raises(render.SetupError, match="3.11"):
        setup_manim(home, versions={})


def test_the_first_candidate_that_is_new_enough_wins(home):
    runner, _ = setup_manim(home, pythons=["old", "new"], versions={"old": "3.9", "new": "3.12"})
    assert any(c[0] == "new" and "venv" in c for c in runner.calls)
    assert not any(c[0] == "old" and "venv" in c for c in runner.calls)


def test_a_second_run_with_the_pinned_version_installed_installs_nothing(home):
    runner, first = setup_manim(home, which=make_finder(uv="uv-path"))
    interpreter = renderlib.find_venv_interpreter(home / "tools" / "venvs" / "render", SYSTEM)
    assert interpreter.exists()
    again = StandIn(home, installed=renderlib.MANIM_VERSION)
    _, second = setup_manim(home, which=make_finder(uv="uv-path"), runner=again)
    assert not any(" pip " in c or " venv" in c for c in again.list_commands())
    assert not second.changed
    assert renderlib.MANIM_VERSION in render.format_setup(second)


def test_a_different_installed_version_is_installed_over(home):
    setup_manim(home, which=make_finder(uv="uv-path"))
    again = StandIn(home, installed="0.18.0")
    setup_manim(home, which=make_finder(uv="uv-path"), runner=again)
    assert any(" pip install " in c and MANIM_PIN in c for c in again.list_commands())
    assert not any(c.startswith("uv-path venv") for c in again.list_commands())


def test_a_failed_install_raises_with_the_last_lines(home):
    class Failing(StandIn):
        def __call__(self, argv, timeout, env=None):
            if "install" in argv:
                return renderlib.ProcessResult(1, "resolving\nERROR: no matching distribution\n")
            return super().__call__(argv, timeout, env)

    with pytest.raises(render.SetupError, match="no matching distribution"):
        setup_manim(home, which=make_finder(uv="uv-path"), runner=Failing(home))


def test_installs_run_with_a_900_second_limit(home):
    seen = []

    class Recording(StandIn):
        def __call__(self, argv, timeout, env=None):
            seen.append(timeout)
            return super().__call__(argv, timeout, env)

    setup_manim(home, which=make_finder(uv="uv-path"), runner=Recording(home))
    assert 900 in seen


def test_dry_run_prints_each_command_and_writes_nothing(home):
    runner, result = setup_manim(home, which=make_finder(uv="uv-path"), dry_run=True)
    text = render.format_setup(result)
    assert "uv-path venv" in text and MANIM_PIN in text
    assert list_tree(home) == []
    assert not result.changed
    assert not any("venv" in c or "install" in c for c in runner.calls)


def test_setup_writes_nothing_under_the_project_or_its_vault(home, tmp_path, monkeypatch):
    project = tmp_path / "project"
    (project / ".compass").mkdir(parents=True)
    monkeypatch.chdir(project)
    before = list_tree(project)
    setup_manim(home, which=make_finder(uv="uv-path"))
    setup_latex(home)
    assert list_tree(project) == before
    assert (home / "tools").is_dir()


def test_latex_on_the_path_is_used_and_nothing_downloads(home):
    runner, downloader, result = setup_latex(home, which=make_finder(latex="/bin/latex", dvisvgm="/bin/dvisvgm"))
    assert downloader.urls == []
    assert runner.calls == []
    assert not result.changed
    assert "/bin/latex" in render.format_setup(result)
    assert list_tree(home) == []


def test_latex_without_dvisvgm_on_the_path_still_installs_tinytex(home):
    _, downloader, _ = setup_latex(home, which=make_finder(latex="/bin/latex"))
    assert len(downloader.urls) == 1


@pytest.mark.parametrize("system, fragment", [
    ("Windows", "TinyTeX-1-windows-v"),
    ("Linux", "TinyTeX-1-linux-x86_64-v"),
    ("Darwin", "TinyTeX-1-darwin-v"),
])
def test_the_release_archive_comes_from_the_tinytex_releases_page(home, system, fragment):
    _, downloader, _ = setup_latex(home, system=system)
    (url,) = downloader.urls
    assert url.startswith("https://github.com/rstudio/tinytex-releases/releases/download/v")
    assert fragment in url
    assert renderlib.TINYTEX_VERSION in url


@pytest.mark.skipif(ON_WINDOWS, reason="a tar archive of a POSIX layout")
def test_the_archive_is_unpacked_under_tools_tinytex_and_tlmgr_adds_the_packages(home):
    runner, _, result = setup_latex(home, system="Linux")
    unpacked = home / "tools" / "tinytex"
    tlmgr = unpacked / ".TinyTeX" / "bin" / "x86_64-linux" / "tlmgr"
    assert tlmgr.is_file()
    install = next(c for c in runner.calls if c[0] == str(tlmgr))
    assert install[1] == "install"
    assert "dvisvgm" in install and "physics" not in install[:2]
    for package in ("amsmath", "preview", "standalone", "xetex", "xkeyval"):
        assert package in install
    assert result.changed


def test_the_windows_archive_is_extracted_by_running_it_into_tools_tinytex(home):
    runner, _, _ = setup_latex(home, system="Windows")
    unpacked = home / "tools" / "tinytex"
    extraction = next(c for c in runner.calls if c[0].endswith(".exe"))
    assert extraction[1:] == ["-y", f"-o{unpacked}"]
    tlmgr = unpacked / "TinyTeX" / "bin" / "windows" / "tlmgr.bat"
    assert tlmgr.is_file()
    assert any(c[0] == str(tlmgr) and c[1] == "install" for c in runner.calls)


def test_no_install_script_runs_and_appdata_tinytex_is_untouched(home, tmp_path, monkeypatch):
    appdata = tmp_path / "appdata"
    kept = appdata / "TinyTeX" / "bin" / "windows" / "tlmgr.bat"
    kept.parent.mkdir(parents=True)
    kept.write_text("kept", encoding="utf-8")
    monkeypatch.setenv("APPDATA", str(appdata))
    before = list_tree(appdata)
    for system in ("Windows", "Linux"):
        runner, downloader, _ = setup_latex(home, system=system)
        everything = runner.list_commands() + downloader.urls
        assert not any("install-bin" in text or text.endswith(".ps1") for text in everything)
    assert kept.read_text(encoding="utf-8") == "kept"
    assert list_tree(appdata) == before


def test_add_installs_one_more_package_with_that_tinytexs_tlmgr(home):
    setup_latex(home)
    runner, downloader, result = setup_latex(home, add=["physics"])
    assert downloader.urls == []
    install = [c for c in runner.calls if len(c) > 1 and c[1] == "install"]
    assert len(install) == 1
    assert install[0][2:] == ["physics"]
    assert "tinytex" in install[0][0].lower()
    assert result.changed


def test_add_takes_several_packages_in_one_call(home):
    setup_latex(home)
    runner, _, _ = setup_latex(home, add=["physics", "braket"])
    (install,) = [c for c in runner.calls if len(c) > 1 and c[1] == "install"]
    assert install[2:] == ["physics", "braket"]


def test_add_of_a_package_manim_already_needs_is_listed_once(home):
    runner, _, _ = setup_latex(home, add=["physics"])
    (install,) = [c for c in runner.calls if len(c) > 1 and c[1] == "install"]
    assert install.count("physics") == 1


def test_add_with_no_tinytex_installs_it_first(home):
    runner, downloader, _ = setup_latex(home, add=["braket"])
    assert len(downloader.urls) == 1
    installs = [c for c in runner.calls if len(c) > 1 and c[1] == "install"]
    assert installs[-1][-1] == "braket"


def list_tlmgr_calls(runner):
    return [c for c in runner.calls if len(c) > 1 and c[1] in ("update", "install", "info")]


def test_tlmgr_is_updated_before_it_installs_anything(home):
    runner, _, _ = setup_latex(home)
    kinds = [c[1] for c in list_tlmgr_calls(runner)]
    assert kinds[:2] == ["update", "install"]
    assert list_tlmgr_calls(runner)[0][2:] == ["--self"]


def test_each_package_is_checked_after_the_install(home):
    runner, _, _ = setup_latex(home, add=["braket"])
    (info,) = [c for c in runner.calls if len(c) > 1 and c[1] == "info"]
    assert "standalone" in info and info[-1] == "braket"


def test_an_install_tlmgr_refused_with_exit_0_is_an_error_naming_the_packages(home):
    runner = StandIn(home)
    runner.refuse_installs = True
    with pytest.raises(render.SetupError) as raised:
        render.setup_latex(runner=runner, which=make_finder(), download=Downloader(),
                           system=SYSTEM, machine="x86_64")
    assert "standalone" in str(raised.value)
    assert not (home / "tools" / "tinytex" / renderlib.TINYTEX_MARKER).exists()


def test_a_second_latex_setup_installs_nothing(home):
    setup_latex(home)
    runner, downloader, result = setup_latex(home)
    assert downloader.urls == []
    assert not any(len(c) > 1 and c[1] == "install" for c in runner.calls)
    assert not result.changed


def test_an_interrupted_latex_setup_runs_the_package_install_again(home):
    class FailsOnce(StandIn):
        failed = False

        def __call__(self, argv, timeout, env=None):
            if len(argv) > 1 and argv[1] == "install" and not FailsOnce.failed:
                FailsOnce.failed = True
                return renderlib.ProcessResult(1, "tlmgr: cannot reach the repository\n")
            return super().__call__(argv, timeout, env)

    with pytest.raises(render.SetupError, match="cannot reach"):
        render.setup_latex(runner=FailsOnce(home), which=make_finder(), download=Downloader(),
                           system=SYSTEM, machine="x86_64")
    runner, downloader, _ = setup_latex(home)
    assert downloader.urls == []
    assert any(len(c) > 1 and c[1] == "install" for c in runner.calls)


def test_add_with_system_latex_and_no_tlmgr_is_refused(home):
    with pytest.raises(render.SetupError, match="tlmgr"):
        setup_latex(home, add=["physics"], which=make_finder(latex="/bin/latex", dvisvgm="/bin/dvisvgm"))


def test_a_compass_system_folder_with_a_space_is_refused_naming_compass_home(tmp_path, monkeypatch):
    spaced = tmp_path / "my folder" / "compass"
    spaced.mkdir(parents=True)
    monkeypatch.setenv("COMPASS_HOME", str(spaced))
    with pytest.raises(render.SetupError, match="COMPASS_HOME"):
        setup_latex(spaced)
    assert list_tree(spaced) == []


def test_a_spaced_folder_does_not_block_system_latex(tmp_path, monkeypatch):
    spaced = tmp_path / "my folder"
    spaced.mkdir()
    monkeypatch.setenv("COMPASS_HOME", str(spaced))
    _, _, result = setup_latex(spaced, which=make_finder(latex="/bin/latex", dvisvgm="/bin/dvisvgm"))
    assert not result.changed


def test_latex_dry_run_lists_the_download_and_the_commands_and_writes_nothing(home):
    runner, downloader, result = setup_latex(home, dry_run=True, add=["physics"])
    text = render.format_setup(result)
    assert "TinyTeX-1-" in text and "tlmgr" in text and "physics" in text
    assert list_tree(home) == []
    assert downloader.urls == []
    assert runner.calls == []


def test_an_unsupported_platform_is_refused_naming_it(home):
    with pytest.raises(render.SetupError, match="Plan9"):
        render.setup_latex(runner=StandIn(home), which=make_finder(), download=Downloader(),
                           system="Plan9", machine="x86_64")


def make_environment(home):
    """A tool environment with a stand-in interpreter and a stand-in program,
    and a TinyTeX `bin` folder when `tinytex` is set in the caller."""
    env_dir = home / "tools" / "venvs" / "render"
    interpreter = renderlib.find_venv_interpreter(env_dir, SYSTEM)
    interpreter.parent.mkdir(parents=True)
    for name in (interpreter.name, "manim.exe" if ON_WINDOWS else "manim"):
        path = interpreter.parent / name
        path.write_bytes(b"")
        path.chmod(0o755)
    return env_dir, interpreter


class CommandRunner:
    def __init__(self):
        self.calls = []

    def __call__(self, argv, timeout, env=None):
        self.calls.append((list(argv), env))
        return renderlib.ProcessResult(0, "ok")


def test_a_tool_run_resolves_python_to_the_environments_interpreter(home):
    env_dir, interpreter = make_environment(home)
    runner = CommandRunner()
    render.run(["python", "-c", "pass"], tool="manim", runner=runner)
    ((argv, env),) = runner.calls
    assert Path(argv[0]) == interpreter
    assert argv[1:] == ["-c", "pass"]
    assert Path(env["VIRTUAL_ENV"]) == env_dir


def test_a_tool_run_resolves_a_program_from_the_environment_first(home):
    env_dir, interpreter = make_environment(home)
    runner = CommandRunner()
    render.run(["manim", "--version"], tool="manim", runner=runner)
    ((argv, env),) = runner.calls
    assert Path(argv[0]).parent == interpreter.parent


def test_a_tool_run_puts_the_environment_then_tinytex_first_on_the_path(home):
    env_dir, interpreter = make_environment(home)
    lay_down_tinytex(home / "tools" / "tinytex", SYSTEM)
    runner = CommandRunner()
    render.run(["python", "-c", "pass"], tool="manim", runner=runner)
    ((_, env),) = runner.calls
    parts = env["PATH"].split(os.pathsep)
    assert Path(parts[0]) == interpreter.parent
    assert "tinytex" in parts[1].lower()
    assert Path(parts[1]).is_dir()


def test_a_tool_run_without_tinytex_leaves_the_path_to_the_environment_alone(home):
    env_dir, interpreter = make_environment(home)
    runner = CommandRunner()
    render.run(["python", "-c", "pass"], tool="manim", runner=runner)
    ((_, env),) = runner.calls
    assert not any("tinytex" in part.lower() for part in env["PATH"].split(os.pathsep)[:1])


def test_a_tool_run_with_no_environment_says_how_to_set_it_up(home):
    with pytest.raises(render.SetupError, match="setup_manim"):
        render.run(["python", "-c", "pass"], tool="manim", runner=CommandRunner())


def test_an_unknown_tool_is_refused(home):
    with pytest.raises(ValueError, match="tool"):
        render.run(["python"], tool="blender", runner=CommandRunner())


def test_a_run_without_a_tool_passes_no_environment(home):
    runner = CommandRunner()
    render.run(["python", "-c", "pass"], runner=runner)
    assert runner.calls == [(["python", "-c", "pass"], None)]


def test_the_recorded_missing_class_log_gets_the_add_fix_for_that_package():
    text = (FIXTURES / "manim-mathtex-missing-cls.txt").read_text(encoding="utf-8")
    fixes = [fix for cause_id, _, fix in renderlib.match_traps(text) if cause_id == "latex-missing-sty"]
    assert len(fixes) == 1
    assert "add=['standalone']" in fixes[0]


def test_the_recorded_tlmgr_refusal_gets_the_update_cause():
    text = (FIXTURES / "tlmgr-needs-update.txt").read_text(encoding="utf-8")
    ids = [cause_id for cause_id, _, _ in renderlib.match_traps(text)]
    assert ids == ["tlmgr-needs-update"]


def test_the_recorded_mathtex_traceback_gets_the_latex_cause(home):
    text = (FIXTURES / "manim-mathtex-no-latex.txt").read_text(encoding="utf-8")
    causes = renderlib.match_traps(text)
    ids = [cause_id for cause_id, _, _ in causes]
    assert "latex-not-installed" in ids
    fix = dict((cause_id, fix) for cause_id, _, fix in causes)["latex-not-installed"]
    assert "setup_latex" in fix
