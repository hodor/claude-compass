"""Every CLI source file compiles under the oldest Python the CLI supports.

Adversarial where: a file uses syntax only a newer Python accepts (a quote of
the same kind nested inside an f-string, a `match` statement, `except*`), the
suite passes on the developer's newer Python, and on a 3.9 to 3.11 install the
whole CLI fails to import, so every hook that calls it blocks the session.
"""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

CLI = Path(__file__).resolve().parents[1]
OLDEST = (3, 9)

COMPILE_ALL = (
    "import pathlib, sys\n"
    "bad = []\n"
    "for p in pathlib.Path(sys.argv[1]).rglob('*.py'):\n"
    "    if '__pycache__' in p.parts: continue\n"
    "    try: compile(p.read_text(encoding='utf-8'), str(p), 'exec')\n"
    "    except SyntaxError as e: bad.append(f'{p}:{e.lineno}: {e.msg}')\n"
    "print('\\n'.join(bad))\n"
    "sys.exit(1 if bad else 0)\n"
)


def oldest_interpreter():
    """A command that runs Python 3.9, or None when this machine has none."""
    candidates = []
    if shutil.which("py"):
        candidates.append(["py", "-%d.%d" % OLDEST])
    name = "python%d.%d" % OLDEST
    if shutil.which(name):
        candidates.append([name])
    for command in candidates:
        try:
            probe = subprocess.run(command + ["-c", "import sys; print(sys.version_info[:2])"],
                                   capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if probe.returncode == 0 and probe.stdout.strip() == str(OLDEST):
            return command
    return None


def test_every_cli_file_compiles_on_the_oldest_supported_python():
    command = oldest_interpreter()
    if command is None:
        pytest.skip("no Python %d.%d on this machine" % OLDEST)
    result = subprocess.run(command + ["-c", COMPILE_ALL, str(CLI)],
                            capture_output=True, text=True, timeout=300)
    assert result.returncode == 0, "files that do not compile on Python %d.%d:\n%s%s" % (
        OLDEST + (result.stdout, result.stderr))


def test_the_check_catches_a_nested_same_kind_quote(tmp_path):
    command = oldest_interpreter()
    if command is None:
        pytest.skip("no Python %d.%d on this machine" % OLDEST)
    (tmp_path / "bad.py").write_text("x = f'{\"a\".replace(\"a\", '')}'\n", encoding="utf-8")
    result = subprocess.run(command + ["-c", COMPILE_ALL, str(tmp_path)],
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and "bad.py" in result.stdout
