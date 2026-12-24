"""The parts of the folder watch that `plugin/service/tests/watch.rs` cannot
check: the `selftest watch` command of the binary, `build.py --tests linux`, the
committed macOS binaries and the workflow that runs the service on four systems.

The contract:

- `compass-review-service selftest watch <folder>` runs the watch cases inside
  `<folder>` and writes one line per case on stdout, `ok <case>` or
  `FAIL <case>: <why>`, for the cases of `CASES`. It exits 0 when every case is
  ok and leaves `<folder>` as it found it. For a `<folder>` that is absent or is
  a file it exits 1, names it and reports no case ok.
- `python plugin/service/build.py --tests linux` builds the Linux x64 test
  binary of `tests/watch.rs`, the service binary it drives beside it, and prints
  the test binary's whole path.
- `.github/workflows/service.yml` runs on each push that changes
  `plugin/service/`.

Adversarial themes: a self-test that reports success without watching, a test
binary that only runs where it was built, a macOS binary that still holds the
watch that never reports, and a workflow that is green without having run.

Nothing here runs on a Mac; the macOS checks read files only.
"""

import itertools
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from tests import servicebin

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
REPO = servicebin.REPO
WORKFLOW = REPO / ".github" / "workflows" / "service.yml"
SHIPPED = REPO / "plugin" / "service" / "bin"
CASES = ("made", "written", "renamed", "removed", "link", "page-folder", "lost", "watched-again", "released")
RUNNERS = {"macos-15-intel": ("macOS", "X64"), "macos-15": ("macOS", "ARM64"),
           "ubuntu-latest": ("Linux", "X64"), "windows-latest": ("Windows", "X64")}
MACOS = {"macos-15-intel": "x86_64-apple-darwin", "macos-15": "aarch64-apple-darwin"}


# ----- selftest watch

@pytest.fixture(scope="module", name="binary")
def build_binary():
    return servicebin.build_host_binary()


def make_link(target, link):
    try:
        link.symlink_to(target, target_is_directory=True)
    except OSError:
        done = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True,
                              creationflags=NO_WINDOW)
        assert done.returncode == 0, done.stderr


def run_selftest(binary, folder):
    done = subprocess.run(servicebin.build_command(binary) + ["selftest", "watch", str(folder)],
                          capture_output=True, timeout=60, creationflags=NO_WINDOW)
    return done.returncode, done.stdout.decode("utf-8", "replace"), done.stderr.decode("utf-8", "replace")


def list_tree(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes() if path.is_file() else None
            for path in folder.rglob("*")}


@pytest.mark.parametrize("name", ["a folder", "a folder reached through a link"])
def test_selftest_watch_reports_every_case_ok_and_leaves_the_folder(binary, tmp_path, name):
    """Adversarial where: a case is dropped from the shipped binary's run, the
    run fails on a folder whose resolved path differs from the one given, as
    every temp folder of a Mac does, or it leaves its files behind."""
    folder = tmp_path / "jardim de verão"
    folder.mkdir()
    (folder / "plan de rega.txt").write_text("weekly\n", encoding="utf-8")
    given = folder
    if name != "a folder":
        given = tmp_path / "via"
        make_link(folder, given)
    before = list_tree(folder)
    code, out, err = run_selftest(binary, given)
    assert code == 0, f"exit {code}\n{out}\n{err}"
    assert sorted(out.splitlines()) == sorted(f"ok {case}" for case in CASES), out
    assert list_tree(folder) == before


@pytest.mark.parametrize("name", ["an absent folder", "a file"])
def test_selftest_watch_fails_on_what_it_cannot_watch(binary, tmp_path, name):
    """Adversarial where: the command prints its cases as passed without
    watching anything, so a binary whose watch is dead reads as healthy."""
    target = tmp_path / "nowhere-to-watch"
    if name == "a file":
        target.write_text("x", encoding="utf-8")
    code, out, err = run_selftest(binary, target)
    assert code == 1, f"exit {code}\n{out}\n{err}"
    assert target.name in out + err, f"the folder is not named\n{out}\n{err}"
    assert not [line for line in out.splitlines() if line.startswith("ok ")], out


# ----- build.py --tests linux

def find_missing_linux_tools():
    """Why this machine cannot build and run the Linux x64 tests, or None."""
    if sys.platform != "win32":
        return "build.py --tests linux serves the run under WSL, from Windows"
    if shutil.which("wsl") is None:
        return "wsl is not installed"
    listed = subprocess.run(["wsl", "-l", "-q"], capture_output=True, creationflags=NO_WINDOW).stdout
    if "Ubuntu" not in listed.decode("utf-16-le", "replace").split():
        return "WSL has no Ubuntu"
    if shutil.which("cargo") is None:
        return "cargo is not on PATH"
    return None


# The scratch folder is made and removed on the Linux file system, and its kind
# is printed so that a Windows drive is told apart.
RUN_UNDER_WSL = """
scratch=$(mktemp -d /tmp/crs-watch.XXXXXX) || exit 90
echo "scratch file system: $(stat -f -c %T "$scratch")"
TMPDIR="$scratch" timeout 300 "$(wslpath -a "$1")" 2>&1
code=$?
rm -rf -- "$scratch"
exit $code
"""


def test_build_tests_linux_makes_a_test_binary_that_passes_under_wsl():
    """Adversarial where: the build prints a binary for this system, the test
    binary looks for the service at a path of the machine that built it, it runs
    no test, or inotify loses a case that Windows passes."""
    reason = find_missing_linux_tools()
    if reason:
        pytest.skip(reason)
    done = subprocess.run([sys.executable, str(servicebin.BUILD_PY), "--tests", "linux"], cwd=str(REPO),
                          capture_output=True, timeout=servicebin.BUILD_SECONDS, creationflags=NO_WINDOW)
    out = done.stdout.decode("utf-8", "replace")
    err = done.stderr.decode("utf-8", "replace")
    assert done.returncode == 0, f"exit {done.returncode}\n{out[-2000:]}\n{err[-3000:]}"
    paths = [Path(found) for found in re.findall(r"[A-Za-z]:[\\/][^\r\n]*?[\\/]watch(?:-[0-9a-f]+)?(?=\s|$)", out)]
    binaries = [path for path in paths if path.is_file()]
    assert len(binaries) == 1, f"one test binary's whole path, not {binaries}:\n{out}"
    head = binaries[0].read_bytes()[:20]
    assert head[:4] == b"\x7fELF" and head[18:20] == b"\x3e\x00", "not a Linux x64 binary"

    run = subprocess.run(["wsl", "-d", "Ubuntu", "--exec", "bash", "-c", RUN_UNDER_WSL, "bash", str(binaries[0])],
                         capture_output=True, timeout=400, creationflags=NO_WINDOW)
    said = run.stdout.decode("utf-8", "replace") + run.stderr.decode("utf-8", "replace")
    assert run.returncode == 0, said[-4000:]
    assert re.search(r"scratch file system: (?!v9fs|9p)\S", said), said[:400]
    source = (REPO / "plugin" / "service" / "tests" / "watch.rs").read_text(encoding="utf-8")
    tests = len(re.findall(r"^#\[test\]", source, re.M))
    assert f"test result: ok. {tests} passed; 0 failed; 0 ignored; 0 measured; 0 filtered out" in said, said[-2000:]


# ----- the committed macOS binaries

def read_shipped(target):
    """The bytes of the binary `manifest.json` names for `target`, which is the
    one Compass starts there."""
    manifest = json.loads((SHIPPED / "manifest.json").read_text(encoding="utf-8"))
    return (SHIPPED / manifest[target]["file"]).read_bytes()


@pytest.mark.parametrize("target", sorted(MACOS.values()))
def test_the_committed_macos_binary_uses_fsevents(target):
    """Adversarial where: the macOS build keeps the kqueue backend, whose folder
    watch never reports a change, or the binaries are not built again."""
    data = read_shipped(target)
    assert data[:4] == b"\xcf\xfa\xed\xfe", "not a 64-bit Mach-O file"
    assert b"_FSEventStreamCreate" in data, "the binary imports no FSEvents stream"


# ----- the workflow

TOKEN = re.compile(r"\s*(?:('(?:[^']|'')*')|(==|!=|&&|\|\||[!(),])|([\w.\-]+))")


def evaluate(expression, context):
    """The value of a GitHub Actions expression over `context`, for the
    comparisons and functions that select a step."""
    tokens, at = [], 0
    expression = expression.strip()
    while at < len(expression):
        found = TOKEN.match(expression, at)
        assert found, f"cannot read the expression {expression!r}"
        tokens.append(found.group(found.lastindex))
        at = found.end()

    def take(expected=None):
        token = tokens.pop(0)
        assert expected is None or token == expected, f"cannot read the expression {expression!r}"
        return token

    def peek():
        return tokens[0] if tokens else None

    def either():
        value = both()
        while peek() == "||":
            take()
            other = both()
            value = value or other
        return value

    def both():
        value = comparison()
        while peek() == "&&":
            take()
            other = comparison()
            value = value and other
        return value

    def comparison():
        value = single()
        if peek() in ("==", "!="):
            same = take() == "=="
            value = (str(value).lower() == str(single()).lower()) == same
        return value

    def single():
        token = take()
        if token == "!":
            return not single()
        if token == "(":
            value = either()
            take(")")
            return value
        if token.startswith("'"):
            return token[1:-1].replace("''", "'")
        if peek() == "(":
            take()
            arguments = []
            while peek() != ")":
                arguments.append(either())
                if peek() == ",":
                    take()
            take(")")
            functions = {"startsWith": lambda a, b: str(a).lower().startswith(str(b).lower()),
                         "endsWith": lambda a, b: str(a).lower().endswith(str(b).lower()),
                         "contains": lambda a, b: str(b).lower() in str(a).lower(),
                         "success": lambda: True, "always": lambda: True,
                         "failure": lambda: False, "cancelled": lambda: False}
            assert token in functions, f"unknown function {token} in {expression!r}"
            return functions[token](*arguments)
        if token in ("true", "false"):
            return token == "true"
        value = context
        for part in token.split("."):
            value = value.get(part, "") if isinstance(value, dict) else ""
        return value

    result = either()
    assert not tokens, f"cannot read the expression {expression!r}"
    return result


def expand(text, context):
    return re.sub(r"\$\{\{(.*?)\}\}", lambda found: str(evaluate(found.group(1), context)), str(text))


def is_selected(condition, context):
    if condition is None:
        return True
    text = str(condition).strip()
    wrapped = re.fullmatch(r"\$\{\{(.*)\}\}", text, re.S)
    if isinstance(condition, bool):
        return condition
    return bool(evaluate(wrapped.group(1) if wrapped else text, context))


def list_matrix(job):
    """The matrix combinations of `job`, `include` and `exclude` applied."""
    matrix = dict((job.get("strategy") or {}).get("matrix") or {})
    include, exclude = matrix.pop("include", []), matrix.pop("exclude", [])
    combos = [dict(zip(matrix, values)) for values in itertools.product(*matrix.values())] if matrix else []
    combos = [c for c in combos if not any(all(c.get(k) == v for k, v in out.items()) for out in exclude)]
    added = []
    for entry in include:
        fits = [c for c in combos if all(c[k] == v for k, v in entry.items() if k in matrix)]
        for combo in fits:
            combo.update(entry)
        if not fits:
            added.append(dict(entry))
    return combos + added or [{}]


def read_commands(step, context, folder, variables):
    """`(folder, words)` of each command of a step's `run`, with the folder it
    runs in, relative to the checkout, and its variables filled in. A command
    whose failure is swallowed is left out."""
    text = expand(step.get("run", ""), context).replace("\\\n", " ")
    variables = dict(variables)
    found = []
    for command in re.split(r"\n|&&|;", text):
        if re.search(r"\|\|\s*(true|:|exit 0|echo)", command):
            continue
        command = re.sub(r"\$(?:env:)?\{?([A-Za-z_]\w*)\}?", lambda m: variables.get(m.group(1), m.group(0)), command)
        words = [word.replace('"', "").replace("'", "") for word in command.split()]
        if not words or words[0].startswith("#"):
            continue
        assigned = re.fullmatch(r"(?:export\s+)?([A-Za-z_]\w*)=(\S*)", " ".join(words))
        if assigned:
            variables[assigned.group(1)] = assigned.group(2)
        elif words[0] in ("cd", "pushd"):
            folder = join_path(folder, words[1])
        else:
            found.append((folder, words))
    return found


def join_path(folder, path):
    parts = []
    path = path.replace("\\", "/")
    path = re.sub(r"^.*?\$\{?GITHUB_WORKSPACE\}?/", "", path)
    for part in f"{folder}/{path}".split("/"):
        if part == "..":
            parts = parts[:-1]
        elif part not in ("", "."):
            parts.append(part)
    return "/".join(parts)


def read_workflow():
    assert WORKFLOW.is_file(), f"{WORKFLOW} is missing"
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))


def list_runs(workflow):
    """`{runner label: [(folder, words)]}` of the commands each runner runs on
    a push and fails the workflow with."""
    runs = {}
    for job in workflow["jobs"].values():
        for combo in list_matrix(job):
            context = {"matrix": combo, "github": {"event_name": "push", "ref": "refs/heads/master"}}
            label = expand(job.get("runs-on", ""), context)
            system, arch = RUNNERS.get(label, ("", ""))
            context["runner"] = {"os": system, "arch": arch}
            if job.get("continue-on-error") or not is_selected(job.get("if"), context):
                continue
            commands = runs.setdefault(label, [])
            for step in job.get("steps", []):
                if step.get("continue-on-error") or not is_selected(step.get("if"), context):
                    continue
                variables = {}
                for scope in (workflow, job, step):
                    for name, value in (scope.get("env") or {}).items():
                        variables[name] = expand(value, {**context, "env": variables})
                context["env"] = variables
                folder = ""
                for scope in (workflow, job):
                    folder = ((scope.get("defaults") or {}).get("run") or {}).get("working-directory", folder)
                folder = join_path("", expand(step.get("working-directory", folder), context))
                commands += read_commands(step, context, folder, variables)
    return runs


def match_path(pattern, path):
    """Whether a `paths` filter pattern of GitHub matches `path`."""
    parts = re.split(r"(\*\*/|\*\*|\*|\?)", pattern)
    wild = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]?"}
    return re.fullmatch("".join(wild.get(part, re.escape(part)) for part in parts), path) is not None


def test_the_workflow_runs_on_every_push_that_changes_the_service():
    """Adversarial where: the filter names the sources only, so new binaries or
    tests run nowhere, `*` stops at a folder, or the branch that is pushed is
    filtered out."""
    workflow = read_workflow()
    # YAML 1.1 reads the key `on` as true.
    events = workflow.get("on", workflow.get(True))
    assert isinstance(events, (dict, list)) and "push" in events, f"no run on push: {events}"
    push = events["push"] if isinstance(events, dict) else None
    push = push or {}
    assert "paths-ignore" not in push, "paths-ignore is not a filter for the service"
    if "branches" in push:
        assert any(match_path(pattern, "master") for pattern in push["branches"]), push["branches"]
    changed = ["plugin/service/src/watch.rs", "plugin/service/Cargo.toml", "plugin/service/build.py",
               "plugin/service/tests/watch.rs", "plugin/service/bin/manifest.json",
               "plugin/service/bin/aarch64-apple-darwin/compass-review-service"]
    for path in changed:
        chosen = "paths" not in push
        for pattern in push.get("paths", []):
            if match_path(pattern.lstrip("!"), path):
                chosen = not pattern.startswith("!")
        assert chosen, f"a push that changes {path} runs nothing: {push.get('paths')}"


def is_cargo_test(folder, words):
    """Whether `words` run every test of the service's crate."""
    if words[:2] != ["cargo", "test"] or "--no-run" in words:
        return False
    rest, manifest = words[2:], None
    while rest and rest[0] != "--":
        word = rest.pop(0)
        if word == "--manifest-path":
            manifest = join_path(folder, rest.pop(0))
        elif word in ("--target", "--features", "--target-dir", "--profile", "--jobs", "-j"):
            rest.pop(0)
        elif word == "--test" or not word.startswith("-"):
            return False
    if manifest is not None:
        return manifest == "plugin/service/Cargo.toml"
    return folder == "plugin/service"


def is_parity_test(folder, words):
    """Whether `words` run the waiting-list parity test with pytest."""
    if not any(word == "pytest" or word.endswith("/pytest") for word in words):
        return False
    wanted = "plugin/cli/tests/test_service_waiting_parity.py"
    covering = {wanted, "plugin/cli/tests", "plugin/cli", "plugin"}
    return any(join_path(folder, word) in covering for word in words if not word.startswith("-")) and "-k" not in words


@pytest.mark.parametrize("label", list(RUNNERS))
def test_the_workflow_runs_the_tests_on_each_runner(label):
    """Adversarial where: a system is missing from the matrix, a condition skips
    a step there, only one test file runs, or a failure is swallowed."""
    commands = list_runs(read_workflow()).get(label)
    assert commands is not None, f"no job runs on {label}"
    assert any(is_cargo_test(folder, words) for folder, words in commands), f"{label}: no `cargo test`: {commands}"
    assert any(is_parity_test(folder, words) for folder, words in commands), f"{label}: no parity test: {commands}"


@pytest.mark.parametrize("label", list(MACOS))
def test_the_workflow_runs_the_committed_macos_binary(label):
    """Adversarial where: the runner runs a binary it just built, the other
    architecture's binary, or only one of the two commands."""
    commands = list_runs(read_workflow()).get(label)
    assert commands is not None, f"no job runs on {label}"
    wanted = f"plugin/service/bin/{MACOS[label]}/compass-review-service"
    shipped = [words[1:] for folder, words in commands if join_path(folder, words[0]) == wanted]
    assert ["--version"] in shipped, f"{label} does not run `{wanted} --version`: {commands}"
    assert any(args[:2] == ["selftest", "watch"] and len(args) >= 3 for args in shipped), \
        f"{label} does not run `{wanted} selftest watch <folder>`: {commands}"
    assert not any("--ship" in words for _, words in commands), "a build replaces the committed binaries"
